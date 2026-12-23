"""Store trusted reverse proxy settings."""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "proxy_settings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("trusted_proxies", sa.String(2048), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("proxy_settings")
