"""What the pipeline persists.

Two decisions here are load-bearing and neither is obvious from the shape of
the tables.

**Every stage's output is stored separately.** A scan is not one row that
either worked or did not; it is a row per stage, each retryable on its own.
Model requests cost money and count against a daily limit, so a failure in
matching that re-ran the vision call from stage 1 would pay again for work
that already succeeded.

**Every user-owned table carries ``user_id`` directly**, even where it could
be reached by joining through its parent. The duplication buys a structural
guarantee: :mod:`bhau.core.scoping` filters on that column for every query, so
a new endpoint that forgets a ``WHERE`` cannot return another user's data. A
normalised schema would make that filter impossible to apply uniformly, and
the leak it prevents is the kind nobody notices until it matters.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from enum import Enum as PyEnum
from enum import StrEnum
from typing import Any, ClassVar

from sqlalchemy import (
    JSON,
    Date,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, declared_attr, mapped_column, relationship


def _now() -> datetime:
    return datetime.now(UTC)


def _enum_column(enum: type[PyEnum]) -> Enum:
    """Store an enum as its value, and read it back as the enum.

    ``native_enum=False`` keeps this a VARCHAR with a check constraint rather
    than a Postgres ENUM type. Adding a pipeline stage then costs a constraint
    change instead of an ``ALTER TYPE``, which is the difference between a
    migration anyone can review and one nobody wants to run.

    ``values_callable`` stores ``.value`` rather than SQLAlchemy's default of
    ``.name``, so the rows read as "succeeded" rather than "SUCCEEDED" and a
    human looking at the table sees what the API returns.
    """
    return Enum(
        enum,
        native_enum=False,
        validate_strings=True,
        values_callable=lambda members: [member.value for member in members],
    )


class Base(DeclarativeBase):
    """Declarative base with dialect-neutral column types.

    ``JSON`` becomes ``JSONB`` on Postgres and stays plain JSON elsewhere, so
    the production database gets the indexable type while the test suite runs
    on in-memory SQLite. That matters more than it sounds: these tests run on
    every save, and a suite that needs a database daemon running is a suite
    people stop running.
    """

    type_annotation_map: ClassVar[dict[Any, Any]] = {
        dict[str, Any]: JSON().with_variant(JSONB, "postgresql"),
        datetime: DateTime(timezone=True),
        date: Date,
        uuid.UUID: Uuid,
    }


class Owned:
    """Mixin for rows that belong to exactly one user.

    Inheriting this is what subjects a table to :mod:`bhau.core.scoping`.
    A model that holds user data and does not inherit it is invisible to the
    ownership filter, which is the one way to get this wrong -- so the test
    suite asserts that every table with a ``user_id`` column inherits it.
    """

    @declared_attr
    def user_id(cls) -> Mapped[uuid.UUID]:  # noqa: N805
        return mapped_column(
            ForeignKey("users.id", ondelete="CASCADE"),
            index=True,
            nullable=False,
        )


class ScanStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETE = "complete"
    FAILED = "failed"


class Stage(StrEnum):
    """One retryable step of the pipeline.

    Named rather than numbered so a reordering does not silently remap the
    history of every scan already stored.
    """

    INGEST = "ingest"
    VISION = "vision"
    OCR = "ocr"
    EXTRACT = "extract"
    SEARCH = "search"
    MATCH = "match"
    REASON = "reason"


class ModelCallOutcome(StrEnum):
    """How one model request ended. Mirrors the provider error types, so a
    failure on the usage page says what kind of thing went wrong."""

    OK = "ok"
    AUTH_ERROR = "auth_error"
    UNAVAILABLE = "unavailable"
    REQUEST_ERROR = "request_error"
    REFUSAL = "refusal"
    OUTPUT_ERROR = "output_error"


class StageStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    SKIPPED = "skipped"
    """Deliberately not run -- a PDF with a text layer needs no OCR, and a
    duplicate upload needs no vision call. Distinct from failure, because the
    UI should say "not needed" rather than report a problem."""


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    password_hash: Mapped[str | None] = mapped_column(String(255), default=None)
    """``None`` for accounts that sign in through Google and have no password
    of their own to store."""

    display_name: Mapped[str | None] = mapped_column(String(100), default=None)
    created_at: Mapped[datetime] = mapped_column(default=_now)


class ApiSession(Base, Owned):
    """A live login.

    Inherits ``Owned`` like every other table holding user data, which has one
    consequence worth stating: resolving a token must happen on an *unscoped*
    database session. Scoping is by user, and this is the lookup that
    establishes which user -- a scoped session would need the answer to find
    it. :func:`bhau.core.auth.resolve_session` is the only place that is true,
    and it says so.
    """

    __tablename__ = "api_sessions"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    """SHA-256 of the token. The token itself is never stored, so a copy of
    this table grants nobody a session."""

    expires_at: Mapped[datetime] = mapped_column(index=True)
    revoked_at: Mapped[datetime | None] = mapped_column(default=None)
    """Set on sign-out. Separate from deletion so "this session ended" and
    "this session never existed" stay distinguishable while debugging."""

    created_at: Mapped[datetime] = mapped_column(default=_now)
    user_agent: Mapped[str | None] = mapped_column(String(255), default=None)
    """Shown on a sessions list so somebody can recognise a device they do
    not expect to see."""


class Upload(Base, Owned):
    """A file someone sent us, stored once however many times it is sent.

    ``sha256`` and ``phash`` are both indexed because they answer different
    questions. The hash finds the identical file -- the same screenshot sent
    twice. The perceptual hash finds the same photograph re-encoded, resized
    or re-shot, which is what actually happens when somebody scans a product
    they already scanned. Either hit lets a scan be answered from cache
    without spending a model request.
    """

    __tablename__ = "uploads"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    phash: Mapped[str | None] = mapped_column(String(64), index=True, default=None)
    """``None`` for PDFs, which are deduplicated by content hash alone -- a
    perceptual hash of a rendered page says little about the document."""

    mime_type: Mapped[str] = mapped_column(String(100))
    byte_size: Mapped[int] = mapped_column(Integer)
    storage_key: Mapped[str] = mapped_column(String(512))
    """Where the original lives in object storage. The bytes are never in the
    database."""

    original_filename: Mapped[str | None] = mapped_column(String(255), default=None)
    created_at: Mapped[datetime] = mapped_column(default=_now)

    __table_args__ = (Index("ix_uploads_user_sha256", "user_id", "sha256"),)


class Scan(Base, Owned):
    """One attempt to answer "what is this and what should it cost"."""

    __tablename__ = "scans"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    upload_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("uploads.id", ondelete="CASCADE"))
    status: Mapped[ScanStatus] = mapped_column(_enum_column(ScanStatus), default=ScanStatus.PENDING)

    cached_from_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("scans.id", ondelete="SET NULL"), default=None
    )
    """The earlier scan this one was answered from, when the upload was a
    duplicate.

    Recorded rather than silently reusing the old scan, so the user still gets
    a scan of their own in their history and we can see how often the cache is
    doing its job -- the single most important number for staying inside the
    daily request cap.
    """

    failure_reason: Mapped[str | None] = mapped_column(Text, default=None)
    created_at: Mapped[datetime] = mapped_column(default=_now)
    completed_at: Mapped[datetime | None] = mapped_column(default=None)

    stages: Mapped[list[StageResult]] = relationship(
        back_populates="scan",
        cascade="all, delete-orphan",
        lazy="selectin",
    )

    @property
    def was_cached(self) -> bool:
        return self.cached_from_id is not None


class StageResult(Base, Owned):
    """What one stage produced, kept so it never has to be produced twice.

    The payload is whatever that stage's dataclass serialises to. It is stored
    as JSON rather than as columns per stage because the stages' outputs have
    nothing in common and a table per stage would be seven tables that are
    only ever read one row at a time.
    """

    __tablename__ = "stage_results"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    scan_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("scans.id", ondelete="CASCADE"), index=True
    )
    stage: Mapped[Stage] = mapped_column(_enum_column(Stage))
    status: Mapped[StageStatus] = mapped_column(
        _enum_column(StageStatus), default=StageStatus.PENDING
    )

    payload: Mapped[dict[str, Any] | None] = mapped_column(default=None)
    error: Mapped[str | None] = mapped_column(Text, default=None)

    attempts: Mapped[int] = mapped_column(Integer, default=0)
    """Counted so a stage that fails repeatedly can be stopped rather than
    retried into the daily request cap."""

    started_at: Mapped[datetime | None] = mapped_column(default=None)
    finished_at: Mapped[datetime | None] = mapped_column(default=None)

    scan: Mapped[Scan] = relationship(back_populates="stages")

    __table_args__ = (
        # One result per stage per scan. A retry updates the row rather than
        # appending a second one, so "what did stage 5 produce" always has a
        # single answer.
        UniqueConstraint("scan_id", "stage", name="uq_stage_results_scan_stage"),
    )

    @property
    def is_reusable(self) -> bool:
        """Whether a retry of the scan may skip this stage."""
        return self.status in (StageStatus.SUCCEEDED, StageStatus.SKIPPED)


class QuotaUsage(Base, Owned):
    """Model requests one user spent on one day.

    A row per user per day rather than a running total, because the limit that
    binds is a daily one and a total that never resets cannot express it.
    """

    __tablename__ = "quota_usage"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    day: Mapped[date] = mapped_column(index=True)
    model_requests: Mapped[int] = mapped_column(Integer, default=0)
    """Calls that actually reached a model. A scan answered from cache spends
    none, which is the entire point of the cache."""

    scans_started: Mapped[int] = mapped_column(Integer, default=0)

    __table_args__ = (UniqueConstraint("user_id", "day", name="uq_quota_usage_user_day"),)


class ModelCall(Base, Owned):
    """One request to a model provider: what it cost, how long it took, how
    it ended.

    Written in its own transaction as the call finishes, not with the scan.
    A scan that fails rolls back, and the calls it made are exactly the ones
    worth seeing. That is also why ``scan_id`` has no foreign key: the scan
    row is not committed yet when its first call is recorded.
    """

    __tablename__ = "model_calls"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    scan_id: Mapped[uuid.UUID | None] = mapped_column(index=True, default=None)

    stage: Mapped[str] = mapped_column(String(32))
    """Which part of the pipeline asked: vision, reader or verdict."""

    provider: Mapped[str] = mapped_column(String(32))
    model: Mapped[str] = mapped_column(String(128))
    """The model that answered, or the one asked for when nothing did."""

    outcome: Mapped[ModelCallOutcome] = mapped_column(_enum_column(ModelCallOutcome))
    error: Mapped[str | None] = mapped_column(Text, default=None)

    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_read_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_write_tokens: Mapped[int] = mapped_column(Integer, default=0)

    cost_usd: Mapped[float | None] = mapped_column(Float, default=None)
    """Estimated from list prices. ``None`` when the model's price is not
    known -- an honest gap rather than a guessed number."""

    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    request_id: Mapped[str | None] = mapped_column(String(128), default=None)
    """The provider's id for the request, for a support ticket."""

    created_at: Mapped[datetime] = mapped_column(default=_now, index=True)
