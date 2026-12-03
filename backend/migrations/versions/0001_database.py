"""Create RunReview storage."""
from alembic import op

from runreview.schema import artifacts, evidence, events, metadata, projects, reports, reviews, rules, runs, schedules, steps

revision = "0001_database"
down_revision = None
INITIAL_TABLES = [projects, rules, runs, artifacts, reviews, steps, events, evidence, reports, schedules]


def upgrade():
    metadata.create_all(bind=op.get_bind(), tables=INITIAL_TABLES, checkfirst=False)


def downgrade():
    metadata.drop_all(bind=op.get_bind(), tables=INITIAL_TABLES, checkfirst=False)
