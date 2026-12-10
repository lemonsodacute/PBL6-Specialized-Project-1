"""Personal practice, grade appeals, proctor explanations and lesson summaries."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0029_learning_extensions'
down_revision = '0028_proctor_inbox_groups'
branch_labels = depends_on = None


def upgrade():
    uuid = postgresql.UUID(as_uuid=True)
    op.create_table('learning_review_requests',
        sa.Column('id', uuid, primary_key=True),
        sa.Column('attempt_id', uuid, sa.ForeignKey('exam_attempts.id', ondelete='CASCADE'), nullable=False),
        sa.Column('question_id', uuid, sa.ForeignKey('questions.id', ondelete='RESTRICT')),
        sa.Column('event_id', uuid, sa.ForeignKey('detection_events.id', ondelete='CASCADE')),
        sa.Column('kind', sa.String(10), nullable=False),
        sa.Column('reason', sa.String(4000), nullable=False),
        sa.Column('status', sa.String(12), nullable=False),
        sa.Column('response', sa.String(4000)),
        sa.Column('previous_points', sa.Numeric(6, 2)), sa.Column('revised_points', sa.Numeric(6, 2)),
        sa.Column('reviewed_by', uuid, sa.ForeignKey('users.id', ondelete='SET NULL')),
        sa.Column('reviewed_at', sa.DateTime(timezone=True)),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("kind IN ('GRADE','PROCTOR')", name='ck_learning_review_kind'),
        sa.CheckConstraint("status IN ('PENDING','ACCEPTED','REJECTED')", name='ck_learning_review_status'),
        sa.CheckConstraint("(kind = 'GRADE' AND question_id IS NOT NULL AND event_id IS NULL) OR (kind = 'PROCTOR' AND event_id IS NOT NULL AND question_id IS NULL)", name='ck_learning_review_target'),
        sa.UniqueConstraint('attempt_id', 'question_id', name='uq_learning_grade_review'),
        sa.UniqueConstraint('event_id', name='uq_learning_event_review'))
    op.create_index('ix_learning_review_requests_attempt_id', 'learning_review_requests', ['attempt_id'])
    op.create_index('idx_learning_review_queue', 'learning_review_requests', ['status', 'created_at'])
    op.create_table('learning_notebook_notes',
        sa.Column('student_id', uuid, sa.ForeignKey('users.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('question_id', uuid, sa.ForeignKey('questions.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('note', sa.String(2000), nullable=False), sa.Column('mastered', sa.Boolean(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))
    op.create_table('learning_practice_sessions',
        sa.Column('id', uuid, primary_key=True),
        sa.Column('student_id', uuid, sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('items', sa.JSON(), nullable=False), sa.Column('responses', sa.JSON()),
        sa.Column('correct_count', sa.Integer()),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('submitted_at', sa.DateTime(timezone=True)))
    op.create_index('ix_learning_practice_sessions_student_id', 'learning_practice_sessions', ['student_id'])
    op.create_table('recording_summaries',
        sa.Column('recording_id', uuid, sa.ForeignKey('class_recordings.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('status', sa.String(12), nullable=False), sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('job_id', uuid), sa.Column('transcript', sa.Text()), sa.Column('content', sa.JSON()),
        sa.Column('source', sa.String(16), nullable=False), sa.Column('error_message', sa.String(500)),
        sa.Column('updated_by', uuid, sa.ForeignKey('users.id', ondelete='SET NULL')),
        sa.Column('published_at', sa.DateTime(timezone=True)),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("status IN ('PROCESSING','DRAFT','PUBLISHED','FAILED')", name='ck_recording_summary_status'))


def downgrade():
    for table in ('recording_summaries', 'learning_practice_sessions', 'learning_notebook_notes', 'learning_review_requests'):
        op.drop_table(table)
