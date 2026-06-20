"""session share_token

Revision ID: 0003
Revises: 0002
Create Date: 2026-06-21 00:55:28.004693

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # share_token is a random secret; uniqueness is guaranteed by the generator,
    # so we skip a DB-level UNIQUE (SQLite can't ALTER ADD CONSTRAINT in place).
    op.add_column("session", sa.Column("share_token", sa.String(length=64), nullable=True))


def downgrade() -> None:
    op.drop_column("session", "share_token")
