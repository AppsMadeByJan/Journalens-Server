"""location stats fields (country_code, excluded_from_stats)

Revision ID: 64ec67d64d2a
Revises: 96df4a2ea607
Create Date: 2026-08-22 15:30:00.000000

"""
import json
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '64ec67d64d2a'
down_revision: Union[str, None] = '96df4a2ea607'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('locations', schema=None) as batch_op:
        batch_op.add_column(sa.Column('country_code', sa.String(length=2), nullable=True))
        batch_op.add_column(
            sa.Column('excluded_from_stats', sa.Boolean(), nullable=False, server_default=sa.false())
        )

    # Backfill country_code for existing rows from the raw Photon feature
    # already stored in raw_geocode (properties.countrycode) — avoids a
    # re-geocode of every location just to add this column.
    conn = op.get_bind()
    rows = conn.execute(sa.text("SELECT id, raw_geocode FROM locations WHERE raw_geocode IS NOT NULL")).fetchall()
    for row in rows:
        raw = row.raw_geocode
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except ValueError:
                continue
        if not isinstance(raw, dict):
            continue
        cc = raw.get("properties", {}).get("countrycode")
        if cc:
            conn.execute(sa.text("UPDATE locations SET country_code = :cc WHERE id = :id"), {"cc": cc, "id": row.id})


def downgrade() -> None:
    with op.batch_alter_table('locations', schema=None) as batch_op:
        batch_op.drop_column('excluded_from_stats')
        batch_op.drop_column('country_code')
