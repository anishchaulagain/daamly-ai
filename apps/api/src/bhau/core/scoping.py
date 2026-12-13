"""Making one user's data unreachable from another user's session.

The plan is specific about where this belongs: *at the repository layer, not
per-route, so a forgotten filter in a new endpoint can't leak another user's
scans*. The distinction matters because the per-route version works perfectly
until the day somebody adds a route and forgets, and nothing about that day
looks different from any other.

So the filter is not something a query opts into. A session is opened *for* a
user, and SQLAlchemy applies the ownership criteria to every ORM query that
session executes, including the ones loaded through relationships. Writing
``select(Scan)`` with no ``where`` clause at all returns that user's scans,
because there is no way to express the other thing.

What this does not defend against, stated plainly so nobody assumes otherwise:

- Raw SQL and Core-level ``connection.execute``. The hook is an ORM hook. Code
  that drops to raw SQL is outside it and has to scope itself.
- Writes. Nothing here stops code *assigning* the wrong ``user_id``; it stops
  the wrong rows being read back. :func:`owned_session` sets ``user_id`` on
  new objects to close most of that gap.
- A session opened with :func:`unscoped_session`, which is the deliberate
  escape hatch for background work that is nobody's in particular.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import event, orm
from sqlalchemy.orm import ORMExecuteState, Session, with_loader_criteria

from .models import Owned

logger = logging.getLogger(__name__)

# Marker put on a session to say whose it is. Read by the event hook below.
_OWNER_KEY = "bhau_owner_id"

# Set on an individual query to let it past the filter deliberately.
_UNSCOPED_KEY = "bhau_unscoped"


class OwnershipError(RuntimeError):
    """A scoped session was used in a way that would defeat the scoping."""


def owner_of(session: Session) -> uuid.UUID | None:
    """Whose session this is, or ``None`` if it is unscoped."""
    owner = session.info.get(_OWNER_KEY)
    return owner if isinstance(owner, uuid.UUID) else None


@event.listens_for(Session, "do_orm_execute")
def _apply_ownership(state: ORMExecuteState) -> None:
    """Add the ownership filter to every ORM read on a scoped session.

    ``include_aliases`` matters: a query that joins a table to itself, or
    aliases it, would otherwise filter only the unaliased copy and quietly
    return everything through the alias.
    """
    if not state.is_select or state.is_column_load:
        # Column loads are refreshes of a row already fetched -- already
        # filtered on the way in, and filtering again breaks the refresh.
        return

    if state.execution_options.get(_UNSCOPED_KEY):
        return

    owner = owner_of(state.session)
    if owner is None:
        return

    state.statement = state.statement.options(
        with_loader_criteria(
            Owned,
            lambda cls: cls.user_id == owner,
            include_aliases=True,
        )
    )


@event.listens_for(Session, "before_flush")
def _stamp_ownership(session: Session, flush_context: Any, instances: Any) -> None:
    """Fill in ``user_id`` on new rows, and refuse ones belonging elsewhere.

    Without this, a scoped session could write a row owned by somebody else
    and then be unable to read it back -- data that exists, belongs to a user
    who never created it, and is invisible to the person who did.
    """
    owner = owner_of(session)
    if owner is None:
        return

    for instance in session.new:
        if not isinstance(instance, Owned):
            continue

        current = getattr(instance, "user_id", None)
        if current is None:
            instance.user_id = owner
        elif current != owner:
            raise OwnershipError(
                f"{type(instance).__name__} was given user_id {current} on a "
                f"session owned by {owner}"
            )


@contextmanager
def owned_session(factory: orm.sessionmaker[Session], user_id: uuid.UUID) -> Iterator[Session]:
    """A session that can only see and write one user's rows.

    This is what every request handler should use. The user id comes from the
    authenticated principal, and nothing downstream needs to remember to pass
    it anywhere.
    """
    session = factory()
    session.info[_OWNER_KEY] = user_id
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@contextmanager
def unscoped_session(factory: orm.sessionmaker[Session]) -> Iterator[Session]:
    """A session with no owner, for work that belongs to no user.

    Scheduled re-scrapes, adapter health checks, admin tooling. Named so that
    it is obvious in a diff: a reviewer seeing ``unscoped_session`` in a
    request handler knows immediately that something is wrong, which is not
    true of a missing ``where`` clause.
    """
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def unscoped(statement: Any) -> Any:
    """Let one query past the ownership filter on a scoped session.

    For the rare query that legitimately spans users -- looking up a cached
    scan of the same photograph uploaded by somebody else, which is the whole
    reason the cache saves requests at all.

    Deliberately verbose at the call site. Every use is a decision to read
    another user's row, and should read like one.
    """
    return statement.execution_options(**{_UNSCOPED_KEY: True})
