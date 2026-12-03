"""Add QueryDR tracking fields, review resolution audit fields, and payment audit log."""

from datetime import UTC, datetime, timedelta, timezone

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0005_querydr_review_audit"
down_revision = "0004_payment_receipts_review"
branch_labels = None
depends_on = None

VIETNAM_TIME = timezone(timedelta(hours=7))


def upgrade() -> None:
    with op.batch_alter_table("payment_attempts") as attempts:
        attempts.add_column(sa.Column("provider_transaction_date", sa.String(14)))
        attempts.add_column(sa.Column("last_reconciled_at", sa.DateTime(timezone=True)))
        attempts.add_column(sa.Column("last_reconcile_outcome", sa.String(32)))
        attempts.add_column(sa.Column("last_reconcile_request_id", sa.String(32)))

    # Backfill provider_transaction_date (GMT+7 yyyyMMddHHmmss) for existing VNPAY attempts.
    connection = op.get_bind()
    rows = connection.execute(
        sa.text("SELECT id, created_at FROM payment_attempts WHERE provider = 'VNPAY' AND provider_transaction_date IS NULL")
    ).fetchall()
    for row_id, created_at in rows:
        if isinstance(created_at, str):
            parsed = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
        else:
            parsed = created_at
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        vn_stamp = parsed.astimezone(VIETNAM_TIME).strftime("%Y%m%d%H%M%S")
        connection.execute(
            sa.text("UPDATE payment_attempts SET provider_transaction_date = :stamp WHERE id = :id"),
            {"stamp": vn_stamp, "id": row_id},
        )

    with op.batch_alter_table("payment_review_records") as review:
        review.add_column(sa.Column("source", sa.String(16), nullable=False, server_default=sa.text("'IPN'")))
        review.add_column(
            sa.Column("resolution_status", sa.String(24), nullable=False, server_default=sa.text("'UNRESOLVED'"))
        )
        review.add_column(sa.Column("resolved_at", sa.DateTime(timezone=True)))
        review.add_column(sa.Column("resolved_by", sa.Uuid()))
        review.add_column(sa.Column("resolution_note", sa.String(500)))
        review.add_column(sa.Column("resolution_evidence_ref", sa.String(120)))
        review.create_check_constraint("ck_payment_review_records_source", "source IN ('IPN', 'QUERYDR', 'SYSTEM')")
        review.create_check_constraint(
            "ck_payment_review_records_resolution_status",
            "resolution_status IN ('UNRESOLVED', 'ACKNOWLEDGED', 'RESOLVED_WITH_EVIDENCE')",
        )
        review.create_check_constraint(
            "ck_payment_review_records_resolution_fields",
            "(resolution_status = 'UNRESOLVED' AND resolved_at IS NULL AND resolved_by IS NULL "
            "AND resolution_note IS NULL AND resolution_evidence_ref IS NULL) OR "
            "(resolution_status = 'ACKNOWLEDGED' AND resolved_at IS NOT NULL AND resolved_by IS NOT NULL "
            "AND resolution_note IS NOT NULL) OR "
            "(resolution_status = 'RESOLVED_WITH_EVIDENCE' AND resolved_at IS NOT NULL AND resolved_by IS NOT NULL "
            "AND resolution_note IS NOT NULL AND resolution_evidence_ref IS NOT NULL)",
        )

    op.create_table(
        "payment_audit_logs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("actor_id", sa.Uuid()),
        sa.Column("actor_role", sa.String(16), nullable=False),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("resource_type", sa.String(40), nullable=False),
        sa.Column("resource_id", sa.String(64), nullable=False),
        sa.Column("reason", sa.String(500)),
        sa.Column("before_state", sa.JSON().with_variant(JSONB(), "postgresql")),
        sa.Column("after_state", sa.JSON().with_variant(JSONB(), "postgresql")),
        sa.Column("correlation_id", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_payment_audit_created", "payment_audit_logs", ["created_at", "id"])
    op.create_index("ix_payment_audit_resource", "payment_audit_logs", ["resource_type", "resource_id"])


def downgrade() -> None:
    raise RuntimeError("Downgrade would remove reconciliation and audit history. Restore a verified pre-upgrade backup.")
