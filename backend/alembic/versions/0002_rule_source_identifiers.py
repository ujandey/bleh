"""Preserve complete standard identifiers."""

from alembic import op
import sqlalchemy as sa

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("technical_rules") as table:
        table.alter_column("standard_id", existing_type=sa.String(80), type_=sa.Text(), existing_nullable=True)


def downgrade():
    with op.batch_alter_table("technical_rules") as table:
        table.alter_column("standard_id", existing_type=sa.Text(), type_=sa.String(80), existing_nullable=True)
