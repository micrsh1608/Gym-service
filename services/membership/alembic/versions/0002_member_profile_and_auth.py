"""Add member identity, contact data, and token revocation fields."""

import sqlalchemy as sa
from alembic import op


revision = "0002_member_profile_and_auth"
down_revision = "0001_membership"
branch_labels = None
depends_on = None


def upgrade() -> None:
    numbers = op.create_table(
        "member_code_numbers",
        sa.Column(
            "number", sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            sa.Identity(maxvalue=999_999_999_999_999_999), primary_key=True,
        ),
        sqlite_autoincrement=True,
    )
    op.add_column("users", sa.Column("member_code", sa.String(20)))
    op.add_column("users", sa.Column("phone", sa.String(20)))
    op.add_column("users", sa.Column("date_of_birth", sa.Date()))
    op.add_column("users", sa.Column("token_version", sa.Integer(), server_default=sa.text("1"), nullable=False))
    op.add_column("users", sa.Column("updated_at", sa.DateTime(timezone=True)))
    op.add_column("users", sa.Column("must_change_password", sa.Boolean(), server_default=sa.false(), nullable=False))
    op.execute(sa.text("UPDATE users SET updated_at = created_at"))

    database = op.get_bind()
    if database.dialect.name == "postgresql":
        op.execute(sa.text("""
            WITH codes AS (
                SELECT id, nextval(pg_get_serial_sequence('member_code_numbers', 'number')::regclass) AS number
                FROM users WHERE role = 'MEMBER' ORDER BY created_at, id
            )
            UPDATE users SET member_code = 'GF' || lpad(codes.number::text, greatest(6, length(codes.number::text)), '0')
            FROM codes WHERE users.id = codes.id
        """))
    else:
        users = sa.table("users", sa.column("id", sa.Uuid()), sa.column("role", sa.String()),
                         sa.column("created_at", sa.DateTime()), sa.column("member_code", sa.String(20)))
        member_ids = database.scalars(
            sa.select(users.c.id).where(users.c.role == "MEMBER").order_by(users.c.created_at, users.c.id)
        ).all()
        for member_id in member_ids:
            number = database.execute(sa.insert(numbers).returning(numbers.c.number)).scalar_one()
            database.execute(sa.update(users).where(users.c.id == member_id).values(member_code=f"GF{number:06d}"))

    with op.batch_alter_table("users") as users:
        users.alter_column("updated_at", existing_type=sa.DateTime(timezone=True), nullable=False)
        users.create_unique_constraint("uq_users_member_code", ["member_code"])
        users.create_check_constraint("ck_users_member_code", "role <> 'MEMBER' or member_code is not null")
        users.create_check_constraint("ck_users_token_version", "token_version >= 1")


def downgrade() -> None:
    with op.batch_alter_table("users") as users:
        users.drop_constraint("ck_users_token_version", type_="check")
        users.drop_constraint("ck_users_member_code", type_="check")
        users.drop_constraint("uq_users_member_code", type_="unique")
        for name in ("must_change_password", "updated_at", "token_version", "date_of_birth", "phone", "member_code"):
            users.drop_column(name)
    op.drop_table("member_code_numbers")
