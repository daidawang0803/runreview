"""Connect a reported hypothesis to the runs that test it."""

from collections import defaultdict
from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import Field, StringConstraints, model_validator
from sqlalchemy import and_, func, select
from sqlalchemy.dialects.postgresql import insert

from .contracts import Contract, Key, digest
from .repository import Problem, Repository
from .run_history import CandidateChanges, candidate_history, matching_runs
from .schema import reports, reviews, runs, validation_attempts as attempts, validation_plans as plans

Description = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=800)]


class MetricRef(Contract):
    metric: Key
    slice_key: Key | None = None

    @property
    def key(self):
        return self.metric, self.slice_key


class PlanInput(Contract):
    source_kind: Literal["suggestion", "question", "method_trial"]
    source_index: Annotated[int, Field(ge=0, le=1)]
    baseline_id: UUID
    hypothesis: Description
    parameter: Key
    controls: Description
    procedure: Description | None = None
    criterion: Description
    target: MetricRef
    guards: Annotated[list[MetricRef], Field(min_length=1, max_length=2)]
    candidate_changes: CandidateChanges | None = None
    repeat_reason: Description | None = None

    @model_validator(mode="after")
    def distinct_metrics(self):
        if len({self.target.key, *(item.key for item in self.guards)}) != 1 + len(self.guards):
            raise ValueError("目标指标和守护指标必须不同。")
        if self.candidate_changes is not None and self.candidate_changes.keys() != {self.parameter}:
            raise ValueError("候选配置须与验证计划的唯一变量一致。")
        return self


class AttemptInput(Contract):
    candidate_id: UUID
    baseline_id: UUID | None = None


class VerdictInput(Contract):
    verdict: Literal["supported", "unsupported", "inconclusive"]
    notes: Description


def tracked_changes(baseline: dict, candidate: dict, parameter: str) -> dict:
    old, new = baseline.get("params", {}), candidate.get("params", {})
    keys = sorted(key for key in old.keys() | new.keys()
                  if key not in old or key not in new or digest(old[key]) != digest(new[key]))
    fixed = [key for key in ("model", "code_version", "train_seed", "architecture") if baseline.get(key) != candidate.get(key)]
    return {
        "parameter_present": parameter in old and parameter in new,
        "parameter_changed": parameter in old and parameter in new and parameter in keys,
        "parameters": [{"key": key, "before": old.get(key), "after": new.get(key),
                        "before_present": key in old, "after_present": key in new} for key in keys],
        "fixed_fields_changed": fixed,
    }


def metric_checks(spec: dict, report: dict) -> list[dict]:
    checks = {(item["metric"], item.get("slice_key")): item for item in reversed(report["checks"])}
    return [ref | {"check": checks.get((ref["metric"], ref.get("slice_key")))}
            for ref in [spec["target"], *spec["guards"]]]


def ready_for_verdict(spec: dict, report: dict, changes: dict) -> bool:
    return (report["comparison_status"] == "comparable"
            and changes.get("reference_preserves_evaluation", True)
            and changes.get("matches_planned_value", True)
            and changes["parameter_changed"] and len(changes["parameters"]) == 1 and not changes["fixed_fields_changed"]
            and all(item["check"] is not None and item["check"]["delta_display"] is not None
                    for item in metric_checks(spec, report)))


class ValidationPlans:
    def __init__(self, repo: Repository):
        self.repo = repo

    def create(self, project_id: str, source_id: str, body: PlanInput):
        with self.repo.engine.begin() as conn:
            source = self.repo.require_review(conn, project_id, source_id)
            report = conn.scalar(select(reports.c.payload).where(reports.c.review_id == source_id))
            if not report or report["comparison_status"] != "comparable" or not report.get("research_diagnosis"):
                raise Problem(409, "PLAN_SOURCE_UNAVAILABLE", "请从已完成、可比较的科研报告创建验证计划。")
            baseline_id = str(body.baseline_id)
            if conn.scalar(select(runs.c.id).where(runs.c.id == baseline_id, runs.c.project_id == project_id)) is None:
                raise Problem(422, "PLAN_BASELINE_MISMATCH", "请选择当前项目里的验证基线。")
            diagnosis = report["research_diagnosis"]
            if diagnosis.get("status") == "local_review":
                raise Problem(409, "PLAN_REVIEW_ONLY", "这次复盘只核对已有结果")
            if body.source_kind == "method_trial":
                entries = [diagnosis["method_trial"]] if diagnosis.get("method_trial") else []
            else:
                field = "suggestions" if body.source_kind == "suggestion" else "pending_questions"
                entries = diagnosis.get(field, [])
            if body.source_index >= len(entries):
                raise Problem(422, "PLAN_SOURCE_MISSING", "来源建议已不可用。")
            item = entries[body.source_index]
            candidate_changes = body.candidate_changes
            suggested = item.get("candidate_changes")
            if candidate_changes is None and baseline_id == source["baseline_id"] and suggested and suggested.keys() == {body.parameter}:
                candidate_changes = suggested
            if candidate_changes:
                history = candidate_history(conn, project_id, baseline_id, candidate_changes)
                if history["matches"] and not body.repeat_reason:
                    raise Problem(409, "EXPERIMENT_REPEAT_REASON_REQUIRED", "已有相同配置的运行。请先查看已有结果，或填写复跑目的。")
            excluded = {"baseline_id", "procedure"} if body.procedure is None else {"baseline_id"}
            spec = body.model_dump(mode="json", exclude=excluded, exclude_none=True) | {
                "source_text": item.get("question") or item["variable"],
                "source_evidence": item["evidence_ids"],
            }
            if candidate_changes:
                spec["candidate_changes"] = candidate_changes
            if any(item["check"] is None or item["check"]["delta_display"] is None for item in metric_checks(spec, report)):
                raise Problem(422, "PLAN_METRIC_UNAVAILABLE", "请选用原报告中具有可核对差值的指标。")
            key = digest([source_id, baseline_id, spec])
            row = conn.scalar(insert(plans).values(
                id=str(uuid4()), project_id=project_id, source_review_id=source_id, baseline_id=baseline_id,
                plan_key=key, spec=spec,
            ).on_conflict_do_nothing(index_elements=[plans.c.plan_key]).returning(plans.c.id))
            return row or conn.scalar(select(plans.c.id).where(plans.c.plan_key == key))

    def list(self, project_id: str, source_id: str):
        with self.repo.engine.connect().execution_options(isolation_level="REPEATABLE READ") as conn:
            self.repo.require_review(conn, project_id, source_id)
            items = conn.execute(select(plans.c.id, plans.c.baseline_id, plans.c.spec, plans.c.created_at,
                                        runs.c.external_id.label("baseline_run")).select_from(
                plans.join(runs, plans.c.baseline_id == runs.c.id)
            ).where(plans.c.project_id == project_id, plans.c.source_review_id == source_id)
               .order_by(plans.c.created_at.desc(), plans.c.id)).mappings().all()
            reference = runs.alias("validation_reference")
            query = select(attempts, runs.c.external_id.label("candidate_run"), reference.c.external_id.label("baseline_run"),
                           reviews.c.status, reports.c.payload).select_from(
                attempts.join(plans).join(runs, attempts.c.candidate_id == runs.c.id)
                .join(reviews, attempts.c.review_id == reviews.c.id).join(reference, reviews.c.baseline_id == reference.c.id)
                .outerjoin(reports, reports.c.review_id == reviews.c.id)
            ).where(plans.c.project_id == project_id, plans.c.source_review_id == source_id).order_by(attempts.c.created_at.desc())
            linked = defaultdict(list)
            specs = {item["id"]: item["spec"] for item in items}
            for row in conn.execute(query).mappings():
                report = row["payload"]
                spec = specs[row["plan_id"]]
                linked[row["plan_id"]].append({key: value for key, value in row.items() if key != "payload"} | {
                    "comparison_status": report["comparison_status"] if report else None,
                    "summary": report["summary"] if report else None,
                    "metrics": metric_checks(spec, report) if report else [],
                    "can_decide": ready_for_verdict(spec, report, row["changes"]) if report else False,
                })
        return [dict(item) | {"attempts": linked[item["id"]]} for item in items]

    @staticmethod
    def scoped_plan(conn, project_id: str, source_id: str, plan_id: str, *, lock=False):
        query = select(plans).where(plans.c.project_id == project_id, plans.c.source_review_id == source_id, plans.c.id == plan_id)
        row = conn.execute(query.with_for_update() if lock else query).mappings().one_or_none()
        if row is None:
            raise Problem(404, "VALIDATION_PLAN_NOT_FOUND", "找不到当前报告的验证计划。")
        return row

    def attach(self, project_id: str, source_id: str, plan_id: str, candidate_id: str, baseline_override: str | None = None):
        with self.repo.engine.begin() as conn:
            plan = self.scoped_plan(conn, project_id, source_id, plan_id, lock=True)
            baseline_id = baseline_override or plan["baseline_id"]
            prior = conn.execute(select(attempts.c.review_id, reviews.c.baseline_id).join(reviews).where(
                attempts.c.plan_id == plan_id, attempts.c.candidate_id == candidate_id)).one_or_none()
            if prior:
                if baseline_override and prior.baseline_id != baseline_id:
                    raise Problem(409, "VALIDATION_BASELINE_ALREADY_SET", "这次运行已经关联到了另一验证基线。")
                return prior.review_id
            source = self.repo.require_review(conn, project_id, source_id)
            if candidate_id in (source["baseline_id"], source["candidate_id"], plan["baseline_id"], baseline_id):
                raise Problem(422, "EXPERIMENT_ALREADY_REVIEWED", "请选择原报告和验证基线以外的一次运行。")
            inputs = {item.id: item for item in conn.execute(select(runs.c.id, runs.c.manifest, runs.c.created_at, runs.c.verified_split).where(
                runs.c.project_id == project_id, runs.c.id.in_([source["baseline_id"], baseline_id, candidate_id]),
            ))}
            if candidate_id not in inputs:
                raise Problem(404, "RUN_NOT_FOUND", "找不到当前项目的这次运行。")
            if baseline_id not in inputs:
                raise Problem(422, "PLAN_BASELINE_MISMATCH", "请选择当前项目里的验证基线。")
            candidate = inputs[candidate_id]
            reference, original = inputs[baseline_id], inputs[source["baseline_id"]]
            changes = tracked_changes(reference.manifest, candidate.manifest, plan["spec"]["parameter"])
            planned = plan["spec"].get("candidate_changes")
            if planned:
                actual = candidate.manifest["params"]
                changes["matches_planned_value"] = all(key in actual and digest(actual[key]) == digest(value)
                                                       for key, value in planned.items())
            history = matching_runs(conn, project_id, candidate._mapping, candidate.manifest["params"], exclude_id=candidate_id)
            changes["previous_runs"] = [{"id": match["id"], "run_id": match["run_id"]} for match in history["matches"]]
            if reference.id != original.id:
                changes["reference_preserves_evaluation"] = all(
                    reference.manifest.get(key) == original.manifest.get(key)
                    for key in ("dataset_snapshot_id", "eval_protocol_version", "task")
                ) and (reference.verified_split or reference.manifest.get("split_fingerprint")) == (
                    original.verified_split or original.manifest.get("split_fingerprint"))
            changes["imported_after_plan"] = candidate.created_at >= plan["created_at"]
            frozen = source["snapshot"]
            snapshot = {"rules": frozen["rules"], "registry": frozen["registry"], "complete_slices": True,
                        "profile": frozen["profile"] | {"model": "rules-only", "provider": "off"}}
            review_id, _ = self.repo._insert_review(conn, project_id, baseline_id, candidate_id,
                                                    source["rule_version"], snapshot)
            conn.execute(insert(attempts).values(plan_id=plan_id, candidate_id=candidate_id, review_id=review_id, changes=changes))
            return review_id

    def assess(self, project_id: str, source_id: str, plan_id: str, candidate_id: str, body: VerdictInput):
        with self.repo.engine.begin() as conn:
            plan = self.scoped_plan(conn, project_id, source_id, plan_id, lock=True)
            condition = and_(attempts.c.plan_id == plan_id, attempts.c.candidate_id == candidate_id)
            attempt = conn.execute(select(attempts).where(condition)).mappings().one_or_none()
            if attempt is None:
                raise Problem(404, "VALIDATION_ATTEMPT_NOT_FOUND", "找不到本次验证运行。")
            report = conn.scalar(select(reports.c.payload).where(reports.c.review_id == attempt["review_id"]))
            if not report:
                raise Problem(409, "VALIDATION_PENDING", "等验证报告发布后再判读。")
            if body.verdict != "inconclusive" and not ready_for_verdict(plan["spec"], report, attempt["changes"]):
                raise Problem(422, "VALIDATION_INCONCLUSIVE", "口径、指标或单变量条件尚未核实，当前只能记录证据不足。")
            conn.execute(attempts.update().where(condition).values(**body.model_dump(), assessed_at=func.clock_timestamp()))
