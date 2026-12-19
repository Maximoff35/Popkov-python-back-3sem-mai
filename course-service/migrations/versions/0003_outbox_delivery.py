"""Store the delivery attempt and the expiry of a worker's claim."""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Keep earlier pending events eligible for their first attempt."""
    op.add_column(
        "outbox",
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column("outbox", sa.Column("lease_until", sa.DateTime(timezone=True)))


def downgrade() -> None:
    """Keep all pending submission IDs."""
    with op.batch_alter_table("outbox") as table:
        table.drop_column("lease_until")
        table.drop_column("attempts")
