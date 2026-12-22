"""users.password_changed_at (token revocation on password change)

Revision ID: 0002_pwd_changed
Revises: 0001
"""

import sqlalchemy as sa
from alembic import op

revision = "0002_pwd_changed"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.add_column(sa.Column("password_changed_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.drop_column("password_changed_at")
