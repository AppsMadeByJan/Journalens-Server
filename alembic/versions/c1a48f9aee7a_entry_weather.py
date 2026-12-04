"""entry weather cache (weather_code, weather_temperature)

Revision ID: c1a48f9aee7a
Revises: f950ad0c1872
Create Date: 2026-08-22 17:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c1a48f9aee7a'
down_revision: Union[str, None] = 'f950ad0c1872'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('entries', schema=None) as batch_op:
        batch_op.add_column(sa.Column('weather_code', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('weather_temperature', sa.Float(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('entries', schema=None) as batch_op:
        batch_op.drop_column('weather_temperature')
        batch_op.drop_column('weather_code')
