"""Join the independently shipped review inbox and password session migrations."""
revision = '0033_merge_reviews_sessions'
down_revision = ('0032_review_notifications', '0032_user_session_version')
branch_labels = depends_on = None


def upgrade():
    pass


def downgrade():
    pass
