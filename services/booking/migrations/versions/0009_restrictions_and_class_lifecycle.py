"""Add 7-day booking restrictions and class automatic lifecycle/review state."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import sqlalchemy as sa
from alembic import op


revision = "0009_restrictions_lifecycle"
down_revision = "0008_waitlist_and_strikes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "gym_classes",
        sa.Column("finalization_status", sa.String(16), nullable=False, server_default=sa.text("'PENDING'")),
    )
    op.add_column("gym_classes", sa.Column("finalized_by_role", sa.String(16), nullable=True))
    op.add_column(
        "gym_classes",
        sa.Column("has_attendance_incident", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.add_column("gym_classes", sa.Column("incident_note", sa.String(500), nullable=True))
    op.add_column("gym_classes", sa.Column("incident_reported_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("gym_classes", sa.Column("incident_reported_by", sa.Uuid(), nullable=True))
    op.add_column("gym_classes", sa.Column("review_reason", sa.String(500), nullable=True))
    op.add_column(
        "gym_classes",
        sa.Column("schedule_version", sa.Integer(), nullable=False, server_default=sa.text("1")),
    )

    op.execute(
        sa.text(
            "UPDATE gym_classes "
            "SET finalization_status = 'FINALIZED', finalized_by_role = 'STAFF' "
            "WHERE status = 'COMPLETED'"
        )
    )

    op.create_check_constraint(
        "ck_classes_finalization_status",
        "gym_classes",
        "finalization_status IN ('PENDING', 'FINALIZED', 'NEEDS_REVIEW')",
    )
    op.create_check_constraint(
        "ck_classes_finalization_state",
        "gym_classes",
        "(status = 'COMPLETED' AND finalization_status = 'FINALIZED') OR "
        "(status <> 'COMPLETED' AND finalization_status <> 'FINALIZED')",
    )
    op.create_check_constraint(
        "ck_classes_finalized_by_role",
        "gym_classes",
        "finalized_by_role IS NULL OR finalized_by_role IN ('STAFF', 'ADMIN', 'SYSTEM')",
    )
    op.create_check_constraint(
        "ck_classes_schedule_version",
        "gym_classes",
        "schedule_version >= 1",
    )
    op.create_index("ix_classes_status_end", "gym_classes", ["status", "ends_at", "finalization_status"])

    op.create_table(
        "booking_restrictions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("member_id", sa.Uuid(), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "trigger_strike_id",
            sa.Uuid(),
            sa.ForeignKey("booking_strikes.id", name="fk_restrictions_trigger_strike_id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("status", sa.String(16), nullable=False, server_default=sa.text("'ACTIVE'")),
        sa.Column(
            "reason",
            sa.String(200),
            nullable=False,
            server_default=sa.text("'THREE_ACTIVE_STRIKES_IN_30_DAYS'"),
        ),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_by", sa.Uuid(), nullable=True),
        sa.Column("reversal_reason", sa.String(500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("status IN ('ACTIVE', 'EXPIRED', 'REVOKED')", name="ck_booking_restrictions_status"),
        sa.CheckConstraint("ends_at > starts_at", name="ck_booking_restrictions_window"),
        sa.CheckConstraint(
            "(status = 'REVOKED' AND revoked_at IS NOT NULL) OR "
            "(status <> 'REVOKED' AND revoked_at IS NULL AND revoked_by IS NULL AND reversal_reason IS NULL)",
            name="ck_booking_restrictions_revoke_state",
        ),
    )
    op.create_index(
        "uq_booking_restrictions_active_member",
        "booking_restrictions",
        ["member_id"],
        unique=True,
        postgresql_where=sa.text("status = 'ACTIVE'"),
    )
    op.create_index("ix_booking_restrictions_member_ends", "booking_restrictions", ["member_id", "ends_at"])

    op.create_table(
        "booking_restriction_strikes",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "restriction_id",
            sa.Uuid(),
            sa.ForeignKey("booking_restrictions.id", name="fk_restriction_strikes_restriction_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "strike_id",
            sa.Uuid(),
            sa.ForeignKey("booking_strikes.id", name="fk_restriction_strikes_strike_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("released_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("restriction_id", "strike_id", name="uq_restriction_strikes_pair"),
    )
    op.create_index(
        "uq_restriction_strikes_consumed",
        "booking_restriction_strikes",
        ["strike_id"],
        unique=True,
        postgresql_where=sa.text("released_at IS NULL"),
    )
    op.create_index("ix_restriction_strikes_restriction", "booking_restriction_strikes", ["restriction_id"])

    # Safe legacy transition: if any member already has >= 3 active unexpired strikes,
    # anchor their 7-day restriction on the 3rd strike's occurred_at (never extend 7 days from deploy date).
    bind = op.get_bind()
    now = bind.execute(sa.text("SELECT NOW()")).scalar()
    if now is None:
        now = datetime.now(UTC)
    elif now.tzinfo is None:
        now = now.replace(tzinfo=UTC)

    rows = bind.execute(
        sa.text(
            "SELECT id, member_id, occurred_at "
            "FROM booking_strikes "
            "WHERE is_active = TRUE AND expires_at > :now "
            "ORDER BY member_id, occurred_at ASC, id ASC"
        ),
        {"now": now},
    ).fetchall()

    by_member: dict = {}
    for strike_id, member_id, occurred_at in rows:
        by_member.setdefault(member_id, []).append((strike_id, occurred_at))

    for member_id, member_strikes in by_member.items():
        if len(member_strikes) < 3:
            continue
        batch = member_strikes[:3]
        trigger_id, starts_at = batch[2]
        if starts_at.tzinfo is None:
            starts_at = starts_at.replace(tzinfo=UTC)
        ends_at = starts_at + timedelta(days=7)
        status = "ACTIVE" if ends_at > now else "EXPIRED"
        restriction_id = uuid4()
        bind.execute(
            sa.text(
                "INSERT INTO booking_restrictions "
                "(id, member_id, starts_at, ends_at, trigger_strike_id, status, reason, created_at) "
                "VALUES (:id, :member_id, :starts_at, :ends_at, :trigger_strike_id, :status, :reason, :now)"
            ),
            {
                "id": restriction_id,
                "member_id": member_id,
                "starts_at": starts_at,
                "ends_at": ends_at,
                "trigger_strike_id": trigger_id,
                "status": status,
                "reason": "LEGACY_MIGRATION_THREE_STRIKES",
                "now": now,
            },
        )
        for sid, _ in batch:
            bind.execute(
                sa.text(
                    "INSERT INTO booking_restriction_strikes (id, restriction_id, strike_id, released_at) "
                    "VALUES (:id, :restriction_id, :strike_id, NULL)"
                ),
                {"id": uuid4(), "restriction_id": restriction_id, "strike_id": sid},
            )


def downgrade() -> None:
    raise RuntimeError("Downgrade would drop restriction and class lifecycle history. Restore a verified backup.")
