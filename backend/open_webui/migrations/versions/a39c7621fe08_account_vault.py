"""Opt-in client-encrypted storage. Existing accounts keep their original storage."""

import sqlalchemy as sa
from alembic import op

revision = 'a39c7621fe08'
down_revision = '5e7a2c9d4b13'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('user', sa.Column('encrypted_storage', sa.Boolean(), server_default=sa.false(), nullable=False))
    op.create_table(
        'vault_key',
        sa.Column('user_id', sa.String(), sa.ForeignKey('user.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('envelope', sa.JSON(), nullable=False),
        sa.Column('proof_hash', sa.String(64), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('migrating', sa.Boolean(), nullable=False),
    )
    op.create_table(
        'vault_record',
        sa.Column('user_id', sa.String(), sa.ForeignKey('vault_key.user_id', ondelete='CASCADE'), primary_key=True),
        sa.Column('kind', sa.String(8), primary_key=True),
        sa.Column('id', sa.String(), primary_key=True),
        sa.Column('revision', sa.Integer(), nullable=False),
        sa.Column('label', sa.Text(), nullable=False),
        sa.Column('payload', sa.Text(), nullable=False),
        sa.Column('source_hash', sa.String(64)),
        sa.Column('cleaning', sa.Boolean(), nullable=False),
        sa.Column('updated_at', sa.BigInteger(), nullable=False),
    )


def downgrade():
    if op.get_bind().execute(sa.text('SELECT 1 FROM vault_key LIMIT 1')).first():
        raise RuntimeError('Restore a pre-migration backup to avoid losing encrypted records.')
    op.drop_table('vault_record')
    op.drop_table('vault_key')
    op.drop_column('user', 'encrypted_storage')
