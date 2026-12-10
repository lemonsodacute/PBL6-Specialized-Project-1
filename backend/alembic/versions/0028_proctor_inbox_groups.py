"""Group historical AI notifications in place and retain superseded inbox rows."""
from alembic import op
import sqlalchemy as sa

revision = '0028_proctor_inbox_groups'
down_revision = '0027_gaze_baseline'
branch_labels = depends_on = None

AI_EVENT = """NOT e.is_simulated
    AND e.source NOT IN ('LEGACY', 'BROWSER', 'TAB_SWITCH', 'TEST_SIMULATOR')"""


def upgrade():
    op.add_column('notifications', sa.Column('proctor_updated_at', sa.DateTime(timezone=True)))
    op.add_column('notifications', sa.Column('proctor_archived', sa.Boolean(), nullable=False, server_default=sa.false()))
    # Choose an existing item, preserving its ID, creation time and email history.
    # If any old item is unread the consolidated item is unread.
    op.execute(f"""
        WITH candidates AS (
            SELECT n.id, n.recipient_user_id, e.exam_id, e.student_id,
                   bool_and(n.is_read) OVER scope AS all_read,
                   row_number() OVER (
                       PARTITION BY n.recipient_user_id, e.exam_id, e.student_id
                       ORDER BY n.created_at DESC, n.id
                   ) AS position
            FROM notifications n JOIN detection_events e ON e.id = n.related_proctor_event_id
            WHERE n.type = 'violation_alert' AND NOT n.proctor_event_simulated
              AND e.exam_id IS NOT NULL AND e.student_id IS NOT NULL AND {AI_EVENT}
            WINDOW scope AS (PARTITION BY n.recipient_user_id, e.exam_id, e.student_id)
        ), totals AS (
            SELECT e.exam_id, e.student_id,
                   max(COALESCE(e.last_seen, e.occurred_at)) AS latest,
                   max(CASE e.severity::text WHEN 'critical' THEN 4 WHEN 'high' THEN 3
                            WHEN 'medium' THEN 2 WHEN 'low' THEN 1 ELSE 0 END) AS rank
            FROM detection_events e JOIN (
                SELECT DISTINCT exam_id, student_id FROM candidates
            ) g ON g.exam_id = e.exam_id AND g.student_id = e.student_id
            WHERE {AI_EVENT}
            GROUP BY e.exam_id, e.student_id
        )
        UPDATE notifications n SET
            related_exam_id = c.exam_id, related_student_id = c.student_id,
            proctor_updated_at = GREATEST(n.created_at, t.latest), is_read = c.all_read,
            severity = (ARRAY['info', 'low', 'medium', 'high', 'critical'])[t.rank + 1]
        FROM candidates c JOIN totals t USING (exam_id, student_id)
        WHERE n.id = c.id AND c.position = 1
    """)
    op.execute(f"""
        UPDATE notifications old SET proctor_archived = true
        FROM detection_events e JOIN notifications grouped
          ON grouped.related_exam_id = e.exam_id AND grouped.related_student_id = e.student_id
        WHERE old.related_proctor_event_id = e.id AND {AI_EVENT}
          AND old.recipient_user_id = grouped.recipient_user_id
          AND old.type = 'violation_alert' AND NOT old.proctor_event_simulated
          AND old.proctor_updated_at IS NULL AND grouped.proctor_updated_at IS NOT NULL
    """)
    op.create_index('uq_notifications_proctor_group', 'notifications',
        ['recipient_user_id', 'related_exam_id', 'related_student_id'], unique=True,
        postgresql_where=sa.text('proctor_updated_at IS NOT NULL'))


def downgrade():
    op.drop_index('uq_notifications_proctor_group', table_name='notifications')
    op.drop_column('notifications', 'proctor_archived')
    op.drop_column('notifications', 'proctor_updated_at')
