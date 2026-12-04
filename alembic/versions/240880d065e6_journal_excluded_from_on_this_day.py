"""journal excluded_from_on_this_day

Revision ID: 240880d065e6
Revises: c1a48f9aee7a
Create Date: 2026-08-23 09:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '240880d065e6'
down_revision: Union[str, None] = 'c1a48f9aee7a'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('journals', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column('excluded_from_on_this_day', sa.Boolean(), nullable=False, server_default=sa.false())
        )


def downgrade() -> None:
    with op.batch_alter_table('journals', schema=None) as batch_op:
        batch_op.drop_column('excluded_from_on_this_day')
