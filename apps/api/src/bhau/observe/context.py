"""Which user and scan the current work belongs to.

Set once by the pipeline when a scan starts, and read by whatever needs it
further down without being passed through every call: the model-call
recorder to attribute cost, and the log filter to tag every line with its
scan. A context variable rather than a thread-local, so it would follow the
work into async code too; each scan runs in its own thread, so scans never
see each other's context.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True, slots=True)
class CallContext:
    user_id: UUID
    scan_id: UUID | None = None


_current: ContextVar[CallContext | None] = ContextVar("bhau_call_context", default=None)


def current() -> CallContext | None:
    return _current.get()


@contextmanager
def scan_context(user_id: UUID, scan_id: UUID | None = None) -> Iterator[CallContext]:
    """Attribute everything inside the block to this user and scan."""
    context = CallContext(user_id=user_id, scan_id=scan_id)
    token = _current.set(context)
    try:
        yield context
    finally:
        _current.reset(token)
