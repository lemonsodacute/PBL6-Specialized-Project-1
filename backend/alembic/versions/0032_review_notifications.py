"""Link in-app notices to a single explanation or grade appeal."""
from alembic import op
import sqlalchemy as sa

revision = '0032_review_notifications'
down_revision = '0031_question_sources'
branch_labels = depends_on = None


def upgrade():
    op.execute("ALTER TYPE notification_type ADD VALUE IF NOT EXISTS 'proctor_review'")
    op.execute("ALTER TYPE notification_type ADD VALUE IF NOT EXISTS 'grade_review'")
    op.add_column('notifications', sa.Column('related_review_id', sa.Uuid(),
        sa.ForeignKey('learning_review_requests.id', ondelete='CASCADE'), nullable=True))
    op.create_index('uq_notifications_review', 'notifications', ['recipient_user_id', 'related_review_id'],
                    unique=True, postgresql_where=sa.text('related_review_id IS NOT NULL'))


def downgrade():
    op.execute("DELETE FROM notifications WHERE type::text IN ('proctor_review','grade_review')")
    op.drop_index('uq_notifications_review', table_name='notifications')
    op.drop_column('notifications', 'related_review_id')
    # PostgreSQL retains the unused enum labels.
