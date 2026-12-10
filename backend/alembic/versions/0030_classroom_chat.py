"""Persistent meeting messages and private document attachments."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0030_classroom_chat'
down_revision = '0029_learning_extensions'
branch_labels = depends_on = None


def upgrade():
    uuid = postgresql.UUID(as_uuid=True)
    op.create_table('classroom_chat_messages',
        sa.Column('id', uuid, primary_key=True),
        sa.Column('live_class_id', uuid, sa.ForeignKey('live_classes.id', ondelete='CASCADE'), nullable=False),
        sa.Column('sender_id', uuid, sa.ForeignKey('users.id', ondelete='SET NULL')),
        sa.Column('sender_name', sa.String(255), nullable=False),
        sa.Column('client_id', uuid, nullable=False),
        sa.Column('sequence', sa.BigInteger(), nullable=False),
        sa.Column('text', sa.String(1000), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('file_name', sa.String(180)), sa.Column('file_type', sa.String(120)),
        sa.Column('file_size', sa.BigInteger()), sa.Column('file_data', sa.LargeBinary()),
        sa.UniqueConstraint('live_class_id', 'sequence', name='uq_classroom_chat_sequence'),
        sa.UniqueConstraint('live_class_id', 'sender_id', 'client_id', name='uq_classroom_chat_retry'),
        sa.CheckConstraint('file_size IS NULL OR (file_size > 0 AND file_size <= 10485760)', name='ck_classroom_chat_file_size'))
    op.create_index('idx_classroom_chat_sender', 'classroom_chat_messages', ['sender_id'])


def downgrade():
    op.drop_table('classroom_chat_messages')
