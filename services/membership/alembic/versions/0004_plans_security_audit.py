"""Enforce active plan gym benefit, persistent login rate limiting, and audit logs."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB


revision = "0004_plans_security_audit"
down_revision = "0003_plan_benefits_and_purchase"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Deactivate any legacy active plan that grants zero gym access without modifying historical purchase snapshots.
    op.execute(sa.text("UPDATE membership_plans SET is_active = false WHERE is_active = true AND allows_gym = false"))

    with op.batch_alter_table("membership_plans") as plans:
        plans.create_check_constraint("ck_plans_active_benefits", "not is_active or allows_gym")

    op.create_table(
        "login_rate_limits",
        sa.Column("bucket_key", sa.String(128), primary_key=True),
        sa.Column("scope", sa.String(16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("window_started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("blocked_until", sa.DateTime(timezone=True)),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("scope in ('ACCOUNT_IP', 'IP')", name="ck_login_rate_limits_scope"),
        sa.CheckConstraint("attempts >= 0", name="ck_login_rate_limits_attempts"),
    )
    op.create_index("ix_login_rate_limits_blocked", "login_rate_limits", ["blocked_until"])

    op.create_table(
        "membership_audit_logs",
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
    op.create_index("ix_membership_audit_created", "membership_audit_logs", ["created_at", "id"])
    op.create_index("ix_membership_audit_resource", "membership_audit_logs", ["resource_type", "resource_id"])


def downgrade() -> None:
    op.drop_index("ix_membership_audit_resource", table_name="membership_audit_logs")
    op.drop_index("ix_membership_audit_created", table_name="membership_audit_logs")
    op.drop_table("membership_audit_logs")
    op.drop_index("ix_login_rate_limits_blocked", table_name="login_rate_limits")
    op.drop_table("login_rate_limits")
    with op.batch_alter_table("membership_plans") as plans:
        plans.drop_constraint("ck_plans_active_benefits", type_="check")
