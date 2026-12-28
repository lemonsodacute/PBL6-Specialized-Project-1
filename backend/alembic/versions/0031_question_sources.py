"""Private provenance for teacher imports. Never backfill guessed sources."""
from alembic import op
import sqlalchemy as sa

revision = '0031_question_sources'
down_revision = '0030_classroom_chat'
branch_labels = depends_on = None


def upgrade():
    op.add_column('questions', sa.Column('source_record', sa.JSON(), nullable=True))


def downgrade():
    op.drop_column('questions', 'source_record')
