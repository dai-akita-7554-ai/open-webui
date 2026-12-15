"""Short-lived per-owner browser Python lease."""

import sqlalchemy as sa
from alembic import op

revision = 'b48f67e01acd'
down_revision = 'a39c7621fe08'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('vault_key', sa.Column('python_run', sa.String(36), nullable=True))
    op.add_column('vault_key', sa.Column('python_until', sa.BigInteger(), nullable=True))


def downgrade():
    with op.batch_alter_table('vault_key') as batch:
        batch.drop_column('python_until')
        batch.drop_column('python_run')
