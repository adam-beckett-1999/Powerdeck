"""Add managed device connections and audit events."""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "managed_devices",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("host", sa.String(253), nullable=False),
        sa.Column("port", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("model", sa.String(128), nullable=True),
        sa.Column("snmp_version", sa.String(4), nullable=False),
        sa.Column("community_encrypted", sa.String(1024), nullable=False),
        sa.Column("connection_status", sa.String(16), nullable=False, server_default="untested"),
        sa.Column("last_test_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sys_description", sa.String(512), nullable=True),
        sa.Column("sys_object_id", sa.String(256), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("host", "port"),
    )
    op.create_table(
        "device_audit_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "device_id",
            sa.Integer(),
            sa.ForeignKey("managed_devices.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("device_name", sa.String(128), nullable=False),
        sa.Column("actor_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("actor_name", sa.String(64), nullable=False),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("outcome", sa.String(16), nullable=False),
        sa.Column("details", sa.String(512), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_device_audit_events_device_id", "device_audit_events", ["device_id"])


def downgrade() -> None:
    op.drop_index("ix_device_audit_events_device_id", table_name="device_audit_events")
    op.drop_table("device_audit_events")
    op.drop_table("managed_devices")
