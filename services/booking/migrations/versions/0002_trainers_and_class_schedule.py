"""Add local trainer records and preserve legacy instructor snapshots."""

import sqlalchemy as sa
from alembic import op


revision = "0002_trainers_and_class_schedule"
down_revision = "0001_booking"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "trainers",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("trainer_code", sa.String(20), nullable=False, unique=True),
        sa.Column("full_name", sa.String(120), nullable=False),
        sa.Column("phone", sa.String(20)),
        sa.Column("specialization", sa.String(150), nullable=False),
        sa.Column("bio", sa.Text()),
        sa.Column("avatar_object_key", sa.String(400)),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_trainers_active_name", "trainers", ["is_active", "full_name", "id"])
    op.add_column("gym_classes", sa.Column("trainer_id", sa.Uuid()))
    op.add_column("gym_classes", sa.Column("cancellation_reason", sa.String(500)))
    op.add_column("gym_classes", sa.Column("completed_at", sa.DateTime(timezone=True)))
    op.create_foreign_key("fk_classes_trainer_id", "gym_classes", "trainers", ["trainer_id"], ["id"])
    op.create_index("ix_classes_trainer_status_start", "gym_classes", ["trainer_id", "status", "starts_at"])
    op.execute("""
        INSERT INTO trainers (id, trainer_code, full_name, specialization)
        SELECT md5('gymflow:legacy-trainer:' || instructor)::uuid,
               'LT' || lpad(row_number() OVER (ORDER BY instructor COLLATE "C")::text, 12, '0'),
               instructor,
               ''
        FROM (SELECT DISTINCT instructor COLLATE "C" AS instructor FROM gym_classes) AS labels
        ORDER BY instructor COLLATE "C"
    """)
    op.execute("""
        UPDATE gym_classes
        SET trainer_id = md5('gymflow:legacy-trainer:' || instructor)::uuid
    """)
    op.alter_column("gym_classes", "status", existing_type=sa.String(9), type_=sa.String(16))
    op.drop_constraint("ck_classes_status", "gym_classes", type_="check")
    op.create_check_constraint("ck_classes_status", "gym_classes", "status IN ('SCHEDULED', 'CANCELLED', 'COMPLETED')")
    op.create_check_constraint(
        "ck_classes_completed_at", "gym_classes",
        "(status = 'COMPLETED') = (completed_at IS NOT NULL) AND (completed_at IS NULL OR completed_at >= ends_at)",
    )
    op.create_check_constraint(
        "ck_classes_cancel_reason", "gym_classes", "cancellation_reason IS NULL OR status = 'CANCELLED'",
    )


def downgrade() -> None:
    op.drop_constraint("ck_classes_cancel_reason", "gym_classes", type_="check")
    op.drop_constraint("ck_classes_completed_at", "gym_classes", type_="check")
    op.drop_constraint("ck_classes_status", "gym_classes", type_="check")
    op.create_check_constraint("ck_classes_status", "gym_classes", "status IN ('SCHEDULED', 'CANCELLED')")
    op.alter_column("gym_classes", "status", existing_type=sa.String(16), type_=sa.String(9))
    op.drop_index("ix_classes_trainer_status_start", table_name="gym_classes")
    op.drop_constraint("fk_classes_trainer_id", "gym_classes", type_="foreignkey")
    op.drop_column("gym_classes", "completed_at")
    op.drop_column("gym_classes", "cancellation_reason")
    op.drop_column("gym_classes", "trainer_id")
    op.drop_table("trainers")
