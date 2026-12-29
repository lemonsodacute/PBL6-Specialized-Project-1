"""Keep academic history when an administrator removes a login."""
from alembic import op
import sqlalchemy as sa

revision = '0034_user_soft_delete'
down_revision = '0033_merge_reviews_sessions'
branch_labels = depends_on = None


def upgrade():
    op.add_column('users', sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True))


def downgrade():
    op.drop_column('users', 'deleted_at')
