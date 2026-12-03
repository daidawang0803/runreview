from alembic import op

from runreview.schema import paper_chunks

revision = "0003_research_index"
down_revision = "0002_research_workspaces"


def upgrade():
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    paper_chunks.create(op.get_bind())


def downgrade():
    paper_chunks.drop(op.get_bind())
