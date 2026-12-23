"""Owner-only writing styles for ordinary accounts. Vaults use encrypted records."""

import sqlalchemy as sa
from alembic import op

revision = '403c38a6c75d'
down_revision = 'f0bc5a0332bb'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'writing_styles',
        sa.Column('user_id', sa.String(), sa.ForeignKey('user.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('revision', sa.Integer(), nullable=False),
        sa.Column('payload', sa.Text(), nullable=False),
    )


def downgrade():
    if op.get_bind().execute(sa.text('SELECT 1 FROM writing_styles LIMIT 1')).first() or op.get_bind().execute(
        sa.text("SELECT 1 FROM vault_record WHERE kind = 'styles' LIMIT 1")
    ).first():
        raise RuntimeError('Preserve writing styles before reverting the storage upgrade.')
    op.drop_table('writing_styles')
