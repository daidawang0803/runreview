"""PostgreSQL schema for the first application revision."""

from sqlalchemy import (
    BigInteger, CheckConstraint, Column, DateTime, ForeignKey, ForeignKeyConstraint,
    Identity, Index, Integer, LargeBinary, MetaData, String, Table, Text, UniqueConstraint, func, literal_column, text,
)
from sqlalchemy.dialects.postgresql import JSONB
from pgvector.sqlalchemy import Vector

metadata = MetaData()
instant = DateTime(timezone=True)

projects = Table(
    "projects", metadata,
    Column("id", String(96), primary_key=True),
    Column("name", String(150), nullable=False),
    Column("active_rule_version", Integer, nullable=False, server_default="1"),
)
rules = Table(
    "rule_versions", metadata,
    Column("project_id", ForeignKey("projects.id"), primary_key=True),
    Column("version", Integer, primary_key=True),
    Column("config", JSONB, nullable=False),
    Column("config_hash", String(64), nullable=False),
    Column("created_at", instant, nullable=False, server_default=func.clock_timestamp()),
)
runs = Table(
    "runs", metadata,
    Column("id", String(36), primary_key=True),
    Column("project_id", ForeignKey("projects.id"), nullable=False),
    Column("external_id", String(96), nullable=False),
    Column("content_hash", String(64), nullable=False),
    Column("manifest", JSONB, nullable=False),
    Column("verified_split", JSONB),
    Column("created_at", instant, nullable=False, server_default=func.clock_timestamp()),
    UniqueConstraint("project_id", "external_id", name="unique_external_run"),
    UniqueConstraint("project_id", "id", name="unique_project_run"),
)
Index("run_project_order", runs.c.project_id, runs.c.created_at.desc(), runs.c.id.desc())

artifacts = Table(
    "run_artifacts", metadata,
    Column("run_id", ForeignKey("runs.id"), primary_key=True),
    Column("sha256", String(64), nullable=False),
    Column("payload", LargeBinary, nullable=False),
)

reviews = Table(
    "reviews", metadata,
    Column("id", String(36), primary_key=True),
    Column("project_id", ForeignKey("projects.id"), nullable=False),
    Column("baseline_id", String(36), nullable=False),
    Column("candidate_id", String(36), nullable=False),
    Column("rule_version", Integer, nullable=False),
    Column("review_key", String(64), nullable=False, unique=True),
    Column("snapshot", JSONB, nullable=False),
    Column("status", String(20), nullable=False, server_default="queued"),
    Column("step", String(20), nullable=False, server_default="compare"),
    Column("lease_owner", String(120)),
    Column("lease_until", instant),
    Column("lease_generation", Integer, nullable=False, server_default="0"),
    Column("next_run_at", instant, nullable=False, server_default=func.clock_timestamp()),
    Column("failures", Integer, nullable=False, server_default="0"),
    Column("model_calls", Integer, nullable=False, server_default="0"),
    Column("tool_calls", Integer, nullable=False, server_default="0"),
    Column("approval_status", String(20), nullable=False, server_default="pending_review"),
    Column("failure_code", String(80)),
    Column("created_at", instant, nullable=False, server_default=func.clock_timestamp()),
    ForeignKeyConstraint(["project_id", "baseline_id"], ["runs.project_id", "runs.id"]),
    ForeignKeyConstraint(["project_id", "candidate_id"], ["runs.project_id", "runs.id"]),
    ForeignKeyConstraint(["project_id", "rule_version"], ["rule_versions.project_id", "rule_versions.version"]),
    CheckConstraint("baseline_id <> candidate_id", name="distinct_review_runs"),
    CheckConstraint("status IN ('queued', 'running', 'retry_wait', 'finished', 'failed')", name="valid_review_status"),
    CheckConstraint("step IN ('compare', 'investigate', 'publish')", name="valid_review_step"),
    CheckConstraint(
        "(status = 'running') = (lease_owner IS NOT NULL AND lease_until IS NOT NULL)",
        name="running_has_lease",
    ),
)
Index("review_pair", reviews.c.project_id, reviews.c.baseline_id, reviews.c.candidate_id)
Index("review_project_candidate", reviews.c.project_id, reviews.c.candidate_id)
Index("review_project_rules", reviews.c.project_id, reviews.c.rule_version)
Index("review_project_history", reviews.c.project_id, reviews.c.created_at.desc(), reviews.c.id.desc())
Index("review_queue_due", reviews.c.next_run_at, reviews.c.id, postgresql_where=text("status IN ('queued','retry_wait')"))
Index("review_lease_due", reviews.c.lease_until, reviews.c.id, postgresql_where=text("status = 'running'"))

steps = Table(
    "review_steps", metadata,
    Column("review_id", ForeignKey("reviews.id"), primary_key=True),
    Column("step", String(20), primary_key=True),
    Column("generation", Integer, nullable=False),
    Column("result", JSONB, nullable=False),
    Column("created_at", instant, nullable=False, server_default=func.clock_timestamp()),
)
events = Table(
    "review_events", metadata,
    Column("id", BigInteger, Identity(), primary_key=True),
    Column("review_id", ForeignKey("reviews.id"), nullable=False),
    Column("type", String(50), nullable=False),
    Column("details", JSONB, nullable=False),
    Column("created_at", instant, nullable=False, server_default=func.clock_timestamp()),
)
Index("event_review_order", events.c.review_id, events.c.id.desc())
evidence = Table(
    "evidence", metadata,
    Column("review_id", String(36), primary_key=True),
    Column("id", String(96), primary_key=True),
    Column("step", String(20), nullable=False),
    Column("fact", JSONB, nullable=False),
    ForeignKeyConstraint(["review_id", "step"], ["review_steps.review_id", "review_steps.step"]),
)
Index("evidence_review_step", evidence.c.review_id, evidence.c.step)
reports = Table(
    "reports", metadata,
    Column("review_id", ForeignKey("reviews.id"), primary_key=True),
    Column("payload", JSONB, nullable=False),
    Column("created_at", instant, nullable=False, server_default=func.clock_timestamp()),
)
schedules = Table(
    "review_schedules", metadata,
    Column("project_id", ForeignKey("projects.id"), primary_key=True),
    Column("baseline_id", String(36), nullable=False),
    Column("interval_seconds", Integer, nullable=False),
    Column("next_check_at", instant, nullable=False, server_default=func.clock_timestamp()),
    Column("last_checked_at", instant),
    Column("last_created_count", Integer),
    ForeignKeyConstraint(["project_id", "baseline_id"], ["runs.project_id", "runs.id"]),
    CheckConstraint("interval_seconds >= 5", name="minimum_schedule_interval"),
)
Index("schedule_due", schedules.c.next_check_at, schedules.c.project_id)

research_workspaces = Table(
    "research_workspaces", metadata,
    Column("project_id", ForeignKey("projects.id"), primary_key=True),
    Column("directory", String(480), nullable=False, unique=True),
    Column("profile", JSONB, nullable=False),
    Column("papers", JSONB, nullable=False),
    Column("issues", JSONB, nullable=False),
    Column("synced_at", instant),
)

paper_chunks = Table(
    "research_paper_chunks", metadata,
    Column("project_id", ForeignKey("projects.id"), primary_key=True),
    Column("id", String(64), primary_key=True),
    Column("path", Text, nullable=False),
    Column("file_hash", String(64), nullable=False),
    Column("page", Integer, nullable=False),
    Column("title", Text, nullable=False),
    Column("section", Text, nullable=False),
    Column("body", Text, nullable=False),
    Column("embedding_model", String(120)),
    Column("embedding", Vector(1024)),
)
paper_lexical_index = func.to_tsvector(
    literal_column("'simple'::regconfig"),
    paper_chunks.c.section.concat(literal_column("' '")).concat(paper_chunks.c.body),
)
Index("research_chunks_document", paper_chunks.c.project_id, paper_chunks.c.file_hash)
Index("research_chunks_lexical", paper_lexical_index, postgresql_using="gin")

validation_plans = Table(
    "validation_plans", metadata,
    Column("id", String(36), primary_key=True),
    Column("project_id", ForeignKey("projects.id"), nullable=False),
    Column("source_review_id", ForeignKey("reviews.id"), nullable=False),
    Column("baseline_id", String(36), nullable=False),
    Column("plan_key", String(64), nullable=False, unique=True),
    Column("spec", JSONB, nullable=False),
    Column("created_at", instant, nullable=False, server_default=func.clock_timestamp()),
    ForeignKeyConstraint(["project_id", "baseline_id"], ["runs.project_id", "runs.id"]),
)
Index("validation_plans_source", validation_plans.c.source_review_id, validation_plans.c.created_at)

validation_attempts = Table(
    "validation_attempts", metadata,
    Column("plan_id", ForeignKey("validation_plans.id"), primary_key=True),
    Column("candidate_id", ForeignKey("runs.id"), primary_key=True),
    Column("review_id", ForeignKey("reviews.id"), nullable=False),
    Column("changes", JSONB, nullable=False),
    Column("verdict", String(20)),
    Column("notes", Text),
    Column("assessed_at", instant),
    Column("created_at", instant, nullable=False, server_default=func.clock_timestamp()),
    CheckConstraint("verdict IN ('supported', 'unsupported', 'inconclusive')", name="valid_validation_verdict"),
)
