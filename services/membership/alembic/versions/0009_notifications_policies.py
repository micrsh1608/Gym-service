"""Add Notification Center tables, email notification preference, and versioned member policy consents."""

import sqlalchemy as sa
from alembic import op


revision = "0009_notifications_policies"
down_revision = "0008_entitlements_addon_review"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("email_notifications_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
    )

    op.create_table(
        "notifications",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "member_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", name="fk_notifications_member_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("notification_type", sa.String(64), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("action_route", sa.String(200), nullable=True),
        sa.Column("dedup_key", sa.String(160), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("dedup_key", name="uq_notifications_dedup_key"),
    )
    op.create_index("ix_notifications_member_created", "notifications", ["member_id", "created_at", "id"])
    op.create_index("ix_notifications_member_unread", "notifications", ["member_id", "read_at"])

    op.create_table(
        "notification_deliveries",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "notification_id",
            sa.Uuid(),
            sa.ForeignKey("notifications.id", name="fk_deliveries_notification_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("channel", sa.String(16), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default=sa.text("'PENDING'")),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_code", sa.String(64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("channel in ('IN_APP', 'EMAIL')", name="ck_notification_deliveries_channel"),
        sa.CheckConstraint("status in ('PENDING', 'SENT', 'SKIPPED', 'FAILED')", name="ck_notification_deliveries_status"),
        sa.CheckConstraint("attempts >= 0", name="ck_notification_deliveries_attempts"),
        sa.UniqueConstraint("notification_id", "channel", name="uq_delivery_notification_channel"),
    )
    op.create_index("ix_deliveries_pending", "notification_deliveries", ["channel", "status", "next_retry_at"])

    op.create_table(
        "member_policy_consents",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "member_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", name="fk_policy_consents_member_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("policy_version", sa.String(32), nullable=False),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "source in ('REGISTER', 'GOOGLE_REGISTER', 'PURCHASE_PROMPT', 'POLICY_PAGE')",
            name="ck_policy_consents_source",
        ),
        sa.UniqueConstraint("member_id", "policy_version", name="uq_policy_consent_member_version"),
    )
    op.create_index("ix_policy_consent_member", "member_policy_consents", ["member_id", "accepted_at"])


def downgrade() -> None:
    raise RuntimeError("Downgrade would drop member notifications and policy consents. Restore a verified backup.")
