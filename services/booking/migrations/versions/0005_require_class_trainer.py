"""Require trainer links after preserving all classes written during the G1 transition."""

import sqlalchemy as sa
from alembic import op


revision = "0005_require_class_trainer"
down_revision = "0004_gym_attendance_sessions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        INSERT INTO trainers (id, trainer_code, full_name, specialization)
        SELECT md5('gymflow:legacy-trainer:' || instructor)::uuid,
               'LX' || left(md5('gymflow:legacy-trainer:' || instructor), 18), instructor, ''
        FROM (SELECT DISTINCT instructor COLLATE "C" AS instructor FROM gym_classes WHERE trainer_id IS NULL) AS labels
        ON CONFLICT (id) DO NOTHING
    """)
    op.execute("""
        UPDATE gym_classes SET trainer_id = md5('gymflow:legacy-trainer:' || instructor)::uuid
        WHERE trainer_id IS NULL
    """)
    op.alter_column("gym_classes", "trainer_id", existing_type=sa.Uuid(), nullable=False)


def downgrade() -> None:
    op.alter_column("gym_classes", "trainer_id", existing_type=sa.Uuid(), nullable=True)
