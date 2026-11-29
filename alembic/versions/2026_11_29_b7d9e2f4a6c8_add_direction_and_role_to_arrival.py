"""Add direction and role to arrival.

Revision ID: b7d9e2f4a6c8
Revises: a1b2c3d4e5f6
Create Date: 2026-11-29 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "b7d9e2f4a6c8"
down_revision: Union[str, None] = "a1b2c3d4e5f6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("arrival", sa.Column("direction_id", sa.Integer(), nullable=True))
    op.add_column("arrival", sa.Column("role_code", sa.String(), nullable=True))
    op.create_foreign_key(
        op.f("fk_arrival_direction_id_direction"),
        "arrival",
        "direction",
        ["direction_id"],
        ["nocode_int_id"],
    )
    op.create_foreign_key(
        op.f("fk_arrival_role_code_participation_role"),
        "arrival",
        "participation_role",
        ["role_code"],
        ["code"],
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("fk_arrival_role_code_participation_role"),
        "arrival",
        type_="foreignkey",
    )
    op.drop_constraint(
        op.f("fk_arrival_direction_id_direction"),
        "arrival",
        type_="foreignkey",
    )
    op.drop_column("arrival", "role_code")
    op.drop_column("arrival", "direction_id")
