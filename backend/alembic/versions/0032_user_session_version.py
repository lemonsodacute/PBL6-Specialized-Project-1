"""End existing sessions when a password is reset."""
from alembic import op
import sqlalchemy as sa

revision = '0032_user_session_version'
down_revision = '0031_question_sources'
branch_labels = depends_on = None


def upgrade():
    op.add_column('users', sa.Column('session_version', sa.Integer(), nullable=False, server_default=sa.text('0')))


def downgrade():
    op.drop_column('users', 'session_version')
