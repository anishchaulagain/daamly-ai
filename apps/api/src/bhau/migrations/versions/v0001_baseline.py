"""Baseline: the schema as it stood when migrations began.

Databases created earlier by ``create_all`` already have exactly this, and
are stamped at this revision on start rather than migrated (see
``bhau.core.db.migrate``). Constraint and index names are left to the
database, as ``create_all`` left them, so a stamped database and a migrated
one name things the same way.

Revision ID: 0001
Revises:
Create Date: 2026-12-24 22:37:33.723339
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=True),
        sa.Column("display_name", sa.String(length=100), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_users_email"), "users", ["email"], unique=True)

    op.create_table(
        "api_sessions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("user_agent", sa.String(length=255), nullable=True),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_api_sessions_expires_at"), "api_sessions", ["expires_at"], unique=False
    )
    op.create_index(op.f("ix_api_sessions_token_hash"), "api_sessions", ["token_hash"], unique=True)
    op.create_index(op.f("ix_api_sessions_user_id"), "api_sessions", ["user_id"], unique=False)

    op.create_table(
        "model_calls",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("scan_id", sa.Uuid(), nullable=True),
        sa.Column("stage", sa.String(length=32), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("model", sa.String(length=128), nullable=False),
        sa.Column(
            "outcome",
            sa.Enum(
                "ok",
                "auth_error",
                "unavailable",
                "request_error",
                "refusal",
                "output_error",
                name="modelcalloutcome",
                native_enum=False,
            ),
            nullable=False,
        ),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=False),
        sa.Column("output_tokens", sa.Integer(), nullable=False),
        sa.Column("cache_read_tokens", sa.Integer(), nullable=False),
        sa.Column("cache_write_tokens", sa.Integer(), nullable=False),
        sa.Column("cost_usd", sa.Float(), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
        sa.Column("request_id", sa.String(length=128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_model_calls_created_at"), "model_calls", ["created_at"], unique=False)
    op.create_index(op.f("ix_model_calls_scan_id"), "model_calls", ["scan_id"], unique=False)
    op.create_index(op.f("ix_model_calls_user_id"), "model_calls", ["user_id"], unique=False)

    op.create_table(
        "quota_usage",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("model_requests", sa.Integer(), nullable=False),
        sa.Column("scans_started", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "day", name="uq_quota_usage_user_day"),
    )
    op.create_index(op.f("ix_quota_usage_day"), "quota_usage", ["day"], unique=False)
    op.create_index(op.f("ix_quota_usage_user_id"), "quota_usage", ["user_id"], unique=False)

    op.create_table(
        "uploads",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("phash", sa.String(length=64), nullable=True),
        sa.Column("mime_type", sa.String(length=100), nullable=False),
        sa.Column("byte_size", sa.Integer(), nullable=False),
        sa.Column("storage_key", sa.String(length=512), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_uploads_phash"), "uploads", ["phash"], unique=False)
    op.create_index(op.f("ix_uploads_sha256"), "uploads", ["sha256"], unique=False)
    op.create_index(op.f("ix_uploads_user_id"), "uploads", ["user_id"], unique=False)
    op.create_index("ix_uploads_user_sha256", "uploads", ["user_id", "sha256"], unique=False)

    op.create_table(
        "scans",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("upload_id", sa.Uuid(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "pending", "running", "complete", "failed", name="scanstatus", native_enum=False
            ),
            nullable=False,
        ),
        sa.Column("cached_from_id", sa.Uuid(), nullable=True),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(["cached_from_id"], ["scans.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["upload_id"], ["uploads.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_scans_user_id"), "scans", ["user_id"], unique=False)

    op.create_table(
        "stage_results",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("scan_id", sa.Uuid(), nullable=False),
        sa.Column(
            "stage",
            sa.Enum(
                "ingest",
                "vision",
                "ocr",
                "extract",
                "search",
                "match",
                "reason",
                name="stage",
                native_enum=False,
            ),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.Enum(
                "pending",
                "running",
                "succeeded",
                "failed",
                "skipped",
                name="stagestatus",
                native_enum=False,
            ),
            nullable=False,
        ),
        sa.Column(
            "payload",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=True,
        ),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(["scan_id"], ["scans.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("scan_id", "stage", name="uq_stage_results_scan_stage"),
    )
    op.create_index(op.f("ix_stage_results_scan_id"), "stage_results", ["scan_id"], unique=False)
    op.create_index(op.f("ix_stage_results_user_id"), "stage_results", ["user_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_stage_results_user_id"), table_name="stage_results")
    op.drop_index(op.f("ix_stage_results_scan_id"), table_name="stage_results")

    op.drop_table("stage_results")
    op.drop_index(op.f("ix_scans_user_id"), table_name="scans")

    op.drop_table("scans")
    op.drop_index("ix_uploads_user_sha256", table_name="uploads")
    op.drop_index(op.f("ix_uploads_user_id"), table_name="uploads")
    op.drop_index(op.f("ix_uploads_sha256"), table_name="uploads")
    op.drop_index(op.f("ix_uploads_phash"), table_name="uploads")

    op.drop_table("uploads")
    op.drop_index(op.f("ix_quota_usage_user_id"), table_name="quota_usage")
    op.drop_index(op.f("ix_quota_usage_day"), table_name="quota_usage")

    op.drop_table("quota_usage")
    op.drop_index(op.f("ix_model_calls_user_id"), table_name="model_calls")
    op.drop_index(op.f("ix_model_calls_scan_id"), table_name="model_calls")
    op.drop_index(op.f("ix_model_calls_created_at"), table_name="model_calls")

    op.drop_table("model_calls")
    op.drop_index(op.f("ix_api_sessions_user_id"), table_name="api_sessions")
    op.drop_index(op.f("ix_api_sessions_token_hash"), table_name="api_sessions")
    op.drop_index(op.f("ix_api_sessions_expires_at"), table_name="api_sessions")

    op.drop_table("api_sessions")
    op.drop_index(op.f("ix_users_email"), table_name="users")

    op.drop_table("users")
