"""Drop the journal entry type and the tables nothing uses anymore.

Every journal takes entries with and without photos. Notifications are scheduled
by the app and imports are read by the app, so those tables stay empty.

Revision ID: b7d21c4e9a10
Revises: f5f7906bb244
Create Date: 2026-12-13
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "b7d21c4e9a10"
down_revision: Union[str, None] = "f5f7906bb244"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("journals") as batch_op:
        batch_op.drop_column("entry_type")
    for table in ("import_jobs", "notification_log", "notification_settings", "push_subscriptions"):
        op.drop_table(table)


def downgrade() -> None:
    raise NotImplementedError("Restore a backup of the data folder to go back.")
