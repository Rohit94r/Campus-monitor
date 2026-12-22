"""cameras.zone and cameras.unknown_policy

Revision ID: 0003
Revises: 0002_pwd_changed
"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002_pwd_changed"
branch_labels = None
depends_on = None

ZONES = "('gate', 'entrance', 'corridor', 'classroom', 'common', 'perimeter', 'other')"


def upgrade() -> None:
    with op.batch_alter_table("cameras", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("zone", sa.String(length=16), server_default="other", nullable=False)
        )
        batch_op.add_column(
            sa.Column("unknown_policy", sa.String(length=16), server_default="store", nullable=False)
        )
        batch_op.create_check_constraint("ck_cameras_zone", f"zone IN {ZONES}")
        batch_op.create_check_constraint(
            "ck_cameras_unknown_policy", "unknown_policy IN ('store', 'discard')"
        )


def downgrade() -> None:
    with op.batch_alter_table("cameras", schema=None) as batch_op:
        batch_op.drop_constraint("ck_cameras_unknown_policy", type_="check")
        batch_op.drop_constraint("ck_cameras_zone", type_="check")
        batch_op.drop_column("unknown_policy")
        batch_op.drop_column("zone")
