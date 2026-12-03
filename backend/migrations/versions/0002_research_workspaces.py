from alembic import op

from runreview.schema import research_workspaces

revision = "0002_research_workspaces"
down_revision = "0001_database"


def upgrade():
    research_workspaces.create(op.get_bind())


def downgrade():
    research_workspaces.drop(op.get_bind())
