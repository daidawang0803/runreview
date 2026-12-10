"""Find previously recorded configurations under the same experiment protocol."""

from typing import Annotated
from uuid import UUID

from pydantic import Field, JsonValue
from sqlalchemy import and_, or_, select

from .contracts import Contract, Key
from .repository import Problem
from .schema import reviews, runs

CandidateChanges = Annotated[dict[Key, JsonValue], Field(min_length=1, max_length=16)]
REQUIRED_SCOPE = ("dataset_snapshot_id", "eval_protocol_version")
CONFIG_SCOPE = (
    "model", "code_version", *REQUIRED_SCOPE, "task", "test_n", "metric_registry_version",
    "metric_definition_versions", "label_names", "architecture",
)


class HistoryInput(Contract):
    baseline_id: UUID
    candidate_changes: CandidateChanges


def get_run(conn, project_id: str, run_id: str):
    row = conn.execute(select(runs).where(runs.c.project_id == project_id, runs.c.id == run_id)).mappings().one_or_none()
    if row is None:
        raise Problem(404, "RUN_NOT_FOUND", "找不到当前项目里的这次运行")
    return row


def matching_runs(conn, project_id: str, reference, params: dict, *, exclude_id: str | None = None) -> dict:
    manifest = reference["manifest"]
    split = reference["verified_split"] or manifest.get("split_fingerprint")
    if not split or any(not manifest.get(key) for key in REQUIRED_SCOPE):
        return {"status": "unverified", "matches": []}
    scope = {key: manifest.get(key) for key in CONFIG_SCOPE}
    match_scope = {key: value for key, value in scope.items() if value is not None}
    # Match within this project and use JSONB equality for the full parameter object.
    query = select(runs.c.id, runs.c.manifest, runs.c.created_at).where(
        runs.c.project_id == project_id,
        runs.c.manifest["params"] == params,
        runs.c.manifest.contains(match_scope),
        or_(runs.c.verified_split == split,
            and_(runs.c.verified_split["digest"].astext.is_(None), runs.c.manifest["split_fingerprint"] == split)),
    ).order_by(runs.c.created_at.desc(), runs.c.id.desc())
    if exclude_id:
        query = query.where(runs.c.id != exclude_id, runs.c.created_at < reference["created_at"])
    matches = []
    for row in conn.execute(query).mappings():
        previous = row["manifest"]
        if any(previous.get(key) != value for key, value in scope.items()):
            continue
        matches.append({
            "id": row["id"], "run_id": previous["run_id"], "created_at": row["created_at"],
            "train_seed": previous["train_seed"], "same_seed": previous["train_seed"] == manifest["train_seed"],
            "metrics": previous["metrics"],
        })
        if len(matches) == 5:
            break
    return {"status": "already_run" if matches else "clear", "matches": matches}


def candidate_history(conn, project_id: str, baseline_id: str, changes: dict) -> dict:
    reference = get_run(conn, project_id, baseline_id)
    return matching_runs(conn, project_id, reference, reference["manifest"]["params"] | changes)


def run_history(conn, project_id: str, run_id: str) -> dict:
    run = get_run(conn, project_id, run_id)
    return matching_runs(conn, project_id, run, run["manifest"]["params"], exclude_id=run_id)


def run_record(conn, project_id: str, run_id: str) -> dict:
    row = get_run(conn, project_id, run_id)
    related = conn.execute(select(reviews.c.id, reviews.c.created_at, reviews.c.baseline_id, reviews.c.candidate_id).where(
        reviews.c.project_id == project_id, reviews.c.status == "finished",
        or_(reviews.c.baseline_id == run_id, reviews.c.candidate_id == run_id),
    ).order_by(reviews.c.created_at.desc(), reviews.c.id.desc()).limit(8)).mappings().all()
    return dict(row["manifest"]) | {"id": run_id, "created_at": row["created_at"], "reviews": [dict(item) for item in related]}
