"""Add email verification cohort, Google identities, action tokens, and rotating auth sessions."""

import sqlalchemy as sa
from alembic import op


revision = "0005_auth_sessions"
down_revision = "0004_plans_security_audit"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Existing/legacy users keep email_verified_at=NULL and email_verification_required=false
    # so they are neither falsely marked verified nor locked out.
    with op.batch_alter_table("users") as users:
        users.alter_column("password_hash", existing_type=sa.String(255), nullable=True)
        users.add_column(sa.Column("email_verified_at", sa.DateTime(timezone=True), nullable=True))
        users.add_column(
            sa.Column(
                "email_verification_required",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )

    with op.batch_alter_table("login_rate_limits") as rate_limits:
        rate_limits.drop_constraint("ck_login_rate_limits_scope", type_="check")
        rate_limits.create_check_constraint(
            "ck_login_rate_limits_scope",
            "scope in ('ACCOUNT_IP', 'IP', 'ACTION_EMAIL', 'ACTION_IP')",
        )

    op.create_table(
        "auth_identities",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("subject", sa.String(255), nullable=False),
        sa.Column("email", sa.String(254), nullable=True),
        sa.Column("hosted_domain", sa.String(255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("provider in ('google')", name="ck_auth_identities_provider"),
        sa.UniqueConstraint("provider", "subject", name="uq_auth_identities_provider_subject"),
        sa.UniqueConstraint("user_id", "provider", name="uq_auth_identities_user_provider"),
    )

    op.create_table(
        "auth_action_tokens",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("purpose", sa.String(32), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("target_email", sa.String(254), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("purpose in ('EMAIL_VERIFY', 'PASSWORD_RESET')", name="ck_auth_action_tokens_purpose"),
        sa.UniqueConstraint("token_hash", name="uq_auth_action_tokens_hash"),
    )
    op.create_index("ix_auth_action_tokens_user_purpose", "auth_action_tokens", ["user_id", "purpose"])
    op.create_index("ix_auth_action_tokens_expires", "auth_action_tokens", ["expires_at"])

    op.create_table(
        "auth_sessions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("family_id", sa.Uuid(), nullable=False),
        sa.Column("user_agent", sa.String(255), nullable=True),
        sa.Column("ip_address", sa.String(64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revocation_reason", sa.String(64), nullable=True),
    )
    op.create_index("ix_auth_sessions_user", "auth_sessions", ["user_id", "revoked_at"])
    op.create_index("ix_auth_sessions_family", "auth_sessions", ["family_id"])

    op.create_table(
        "auth_refresh_tokens",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("session_id", sa.Uuid(), sa.ForeignKey("auth_sessions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("family_id", sa.Uuid(), nullable=False),
        sa.Column("parent_id", sa.Uuid(), sa.ForeignKey("auth_refresh_tokens.id", ondelete="SET NULL"), nullable=True),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("rotated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("token_hash", name="uq_auth_refresh_tokens_hash"),
    )
    op.create_index("ix_auth_refresh_tokens_session", "auth_refresh_tokens", ["session_id"])
    op.create_index("ix_auth_refresh_tokens_family", "auth_refresh_tokens", ["family_id"])

    op.create_table(
        "google_auth_challenges",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("nonce_hash", sa.String(64), nullable=False),
        sa.Column("cookie_hash", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("nonce_hash", name="uq_google_challenges_nonce"),
        sa.UniqueConstraint("cookie_hash", name="uq_google_challenges_cookie"),
    )
    op.create_index("ix_google_challenges_expires", "google_auth_challenges", ["expires_at"])


def downgrade() -> None:
    op.drop_index("ix_google_challenges_expires", table_name="google_auth_challenges")
    op.drop_table("google_auth_challenges")
    op.drop_index("ix_auth_refresh_tokens_family", table_name="auth_refresh_tokens")
    op.drop_index("ix_auth_refresh_tokens_session", table_name="auth_refresh_tokens")
    op.drop_table("auth_refresh_tokens")
    op.drop_index("ix_auth_sessions_family", table_name="auth_sessions")
    op.drop_index("ix_auth_sessions_user", table_name="auth_sessions")
    op.drop_table("auth_sessions")
    op.drop_index("ix_auth_action_tokens_expires", table_name="auth_action_tokens")
    op.drop_index("ix_auth_action_tokens_user_purpose", table_name="auth_action_tokens")
    op.drop_table("auth_action_tokens")
    op.drop_table("auth_identities")

    with op.batch_alter_table("login_rate_limits") as rate_limits:
        rate_limits.drop_constraint("ck_login_rate_limits_scope", type_="check")
        rate_limits.create_check_constraint("ck_login_rate_limits_scope", "scope in ('ACCOUNT_IP', 'IP')")

    with op.batch_alter_table("users") as users:
        users.drop_column("email_verification_required")
        users.drop_column("email_verified_at")
        users.alter_column("password_hash", existing_type=sa.String(255), nullable=False)
