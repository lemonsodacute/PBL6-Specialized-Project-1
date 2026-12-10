"""Persist the first neutral gaze baseline for each exam attempt."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0027_gaze_baseline'
down_revision = '0026_browser_event_history'
branch_labels = depends_on = None


def upgrade():
    op.create_table('proctor_gaze_baselines',
        sa.Column('attempt_id', postgresql.UUID(as_uuid=True),
                  sa.ForeignKey('exam_attempts.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('values_json', postgresql.JSONB(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))


def downgrade():
    op.drop_table('proctor_gaze_baselines')
