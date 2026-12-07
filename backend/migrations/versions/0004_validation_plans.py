"""Persist verification plans and the results linked to them."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0004_validation_plans"
down_revision = "0003_research_index"


def upgrade():
    timestamp = sa.DateTime(timezone=True)
    op.create_table(
        "validation_plans",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("project_id", sa.String(96), sa.ForeignKey("projects.id"), nullable=False),
        sa.Column("source_review_id", sa.String(36), sa.ForeignKey("reviews.id"), nullable=False),
        sa.Column("baseline_id", sa.String(36), nullable=False),
        sa.Column("plan_key", sa.String(64), nullable=False, unique=True),
        sa.Column("spec", JSONB, nullable=False),
        sa.Column("created_at", timestamp, nullable=False, server_default=sa.func.clock_timestamp()),
        sa.ForeignKeyConstraint(["project_id", "baseline_id"], ["runs.project_id", "runs.id"]),
    )
    op.create_index("validation_plans_source", "validation_plans", ["source_review_id", "created_at"])
    op.create_table(
        "validation_attempts",
        sa.Column("plan_id", sa.String(36), sa.ForeignKey("validation_plans.id"), primary_key=True),
        sa.Column("candidate_id", sa.String(36), sa.ForeignKey("runs.id"), primary_key=True),
        sa.Column("review_id", sa.String(36), sa.ForeignKey("reviews.id"), nullable=False),
        sa.Column("changes", JSONB, nullable=False),
        sa.Column("verdict", sa.String(20)),
        sa.Column("notes", sa.Text()),
        sa.Column("assessed_at", timestamp),
        sa.Column("created_at", timestamp, nullable=False, server_default=sa.func.clock_timestamp()),
        sa.CheckConstraint("verdict IN ('supported', 'unsupported', 'inconclusive')", name="valid_validation_verdict"),
    )


def downgrade():
    op.drop_table("validation_attempts")
    op.drop_table("validation_plans")
