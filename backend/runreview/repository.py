from __future__ import annotations

from datetime import timedelta
from hashlib import sha256
from uuid import uuid4

from sqlalchemy import and_, create_engine, exists, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Connection

from .contracts import AnswerSample, Registry, RuleSet, Run, SplitFingerprint, digest, known_split_fingerprint
from .readiness import inspect_pair
from .sample_review import analyze_samples
from .schema import artifacts, evidence, events, projects, reports, research_workspaces, reviews, rules, runs, schedules
from .settings import Settings


class Problem(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.status = status
        self.code = code
        super().__init__(message)


def add_event(conn: Connection, review_id: str, kind: str, **details) -> None:
    conn.execute(insert(events).values(review_id=review_id, type=kind, details=details))


class Repository:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.engine = create_engine(settings.database_url, pool_pre_ping=True)
        self.registry = settings.registry()
        self.default_rules = settings.default_rules()
        self.default_rules.validate_registry(self.registry)

    def ensure_project(self, project_id: str, name: str, initial_rules: RuleSet | None = None) -> None:
        selected = initial_rules or self.default_rules
        selected.validate_registry(self.registry)
        initial = selected.model_copy(update={"version": "v1"}).model_dump(mode="json")
        with self.engine.begin() as conn:
            conn.execute(insert(projects).values(id=project_id, name=name).on_conflict_do_nothing())
            conn.execute(insert(rules).values(
                project_id=project_id, version=1, config=initial, config_hash=digest(initial),
            ).on_conflict_do_nothing())

    def store_run(self, project_id: str, run: Run, predictions: bytes | None):
        if run.project_id != project_id:
            raise Problem(422, "PROJECT_MISMATCH", "实验包的项目与当前项目不同。")
        optional_fields = ("architecture", "task", "reproduces", "metric_definition_versions", "label_names", "checkpoint_ref")
        manifest = run.model_dump(mode="json", exclude={name for name in optional_fields if getattr(run, name) is None})
        content_hash = digest(manifest)
        verified = known_split_fingerprint(predictions, run.task)
        with self.engine.begin() as conn:
            self.require_project(conn, project_id)
            inserted = conn.execute(insert(runs).values(
                id=str(uuid4()), project_id=project_id, external_id=run.run_id, manifest=manifest,
                content_hash=content_hash, verified_split=verified.model_dump() if verified else None,
            ).on_conflict_do_nothing(
                index_elements=[runs.c.project_id, runs.c.external_id],
            ).returning(runs.c.id)).scalar_one_or_none()
            if inserted is not None:
                if predictions is not None:
                    conn.execute(insert(artifacts).values(run_id=inserted, sha256=sha256(predictions).hexdigest(), payload=predictions))
                return inserted, True
            previous = conn.execute(select(runs.c.id, runs.c.content_hash).where(
                runs.c.project_id == project_id, runs.c.external_id == run.run_id,
            )).one()
            if previous.content_hash != content_hash:
                raise Problem(409, "RUN_CONTENT_CONFLICT", "已有相同运行 ID，实验内容不同。")
            return previous.id, False

    @staticmethod
    def require_project(conn, project_id: str):
        project = conn.execute(select(projects).where(projects.c.id == project_id)).mappings().one_or_none()
        if project is None:
            raise Problem(404, "PROJECT_NOT_FOUND", "找不到项目。")
        return project

    def list_projects(self):
        with self.engine.connect() as conn:
            internal = and_(projects.c.id.op("~")(r"^eval-[0-9a-f]{24}$"), projects.c.name.startswith("研究评测 · "))
            rows = conn.execute(select(projects).where(~internal).order_by(projects.c.name)).mappings()
            return [dict(item) for item in rows]

    def list_runs(self, project_id: str, limit: int, offset: int):
        with self.engine.connect() as conn:
            self.require_project(conn, project_id)
            result = conn.execute(select(runs).where(runs.c.project_id == project_id)
                                  .order_by(runs.c.created_at.desc(), runs.c.id.desc()).limit(limit).offset(offset)).mappings()
            return [
                {"id": row["id"], "created_at": row["created_at"], **row["manifest"]}
                for row in result
            ]

    def _workspace_rules(self, config: dict, workspace_profile: dict | None) -> dict:
        primary = (workspace_profile or {}).get("primary_metric")
        return config | {"primary_metric": primary} if primary in {spec.key for spec in self.registry.metrics} else config

    def comparison_readiness(self, project_id: str, baseline_id: str, candidate_id: str) -> dict:
        if baseline_id == candidate_id:
            raise Problem(422, "SAME_RUN", "请选择两次不同的实验。")
        with self.engine.connect().execution_options(isolation_level="REPEATABLE READ") as conn:
            project = self.require_project(conn, project_id)
            query = select(runs.c.id, runs.c.manifest, runs.c.verified_split, artifacts.c.payload).outerjoin(
                artifacts, runs.c.id == artifacts.c.run_id,
            ).where(runs.c.project_id == project_id, runs.c.id.in_((baseline_id, candidate_id)))
            by_id = {row.id: row for row in conn.execute(query)}
            if len(by_id) != 2:
                raise Problem(404, "RUN_NOT_FOUND", "找不到该项目下的参照或本次运行。")
            config = conn.execute(select(rules.c.config).where(
                rules.c.project_id == project_id, rules.c.version == project["active_rule_version"],
            )).scalar_one()
            profile = conn.scalar(select(research_workspaces.c.profile).where(research_workspaces.c.project_id == project_id))
        before, after = by_id[baseline_id], by_id[candidate_id]
        selected_rules = RuleSet.model_validate(self._workspace_rules(config, profile))
        splits = tuple(SplitFingerprint.model_validate(row.verified_split) if row.verified_split else None
                       for row in (before, after))
        return inspect_pair(
            Run.model_validate(before.manifest), Run.model_validate(after.manifest),
            selected_rules, self.registry, splits=splits, predictions=(before.payload, after.payload),
        )

    def create_review(self, project_id: str, baseline_id: str, candidate_id: str, provider_override: str | None = None,
                      *, research: bool = False, preferences=(), preference_owner: str | None = None,
                      use_project_baseline: bool = False, saved_output_preference: str | None = None,
                      paper_path: str | None = None):
        with self.engine.begin() as conn:
            return self.enqueue(conn, project_id, baseline_id, candidate_id, provider_override, research=research,
                                preferences=preferences, preference_owner=preference_owner, use_project_baseline=use_project_baseline,
                                saved_output_preference=saved_output_preference, paper_path=paper_path)

    def run_external_id(self, project_id: str, run_id: str) -> str:
        with self.engine.connect() as conn:
            external_id = conn.scalar(select(runs.c.external_id).where(runs.c.project_id == project_id, runs.c.id == run_id))
        if external_id is None:
            raise Problem(404, "RUN_NOT_FOUND", "找不到当前项目的这次实验")
        return external_id

    def enqueue(self, conn, project_id: str, baseline_id: str, candidate_id: str, provider_override: str | None = None,
                *, research: bool = False, preferences=(), preference_owner: str | None = None,
                use_project_baseline: bool = False, saved_output_preference: str | None = None,
                paper_path: str | None = None):
        if baseline_id == candidate_id:
            raise Problem(422, "SAME_RUN", "请选择两次不同的实验。")
        project = self.require_project(conn, project_id)
        inputs = dict(conn.execute(select(runs.c.id, runs.c.external_id).where(
            runs.c.project_id == project_id, runs.c.id.in_([baseline_id, candidate_id]),
        )).all())
        if len(inputs) != 2:
            raise Problem(404, "RUN_NOT_FOUND", "找不到该项目下的基线或候选实验。")
        version = project["active_rule_version"]
        rule_version = conn.execute(select(rules.c.config).where(
            rules.c.project_id == project_id, rules.c.version == version,
        )).scalar_one()
        profile = self.settings.profile()
        if provider_override:
            profile = profile | {"provider": provider_override}
        snapshot = {"rules": rule_version, "registry": self.registry.model_dump(mode="json"), "profile": profile}
        workspace = conn.execute(select(research_workspaces).where(research_workspaces.c.project_id == project_id)).mappings().one_or_none()
        if (research or use_project_baseline) and workspace is None:
            raise Problem(422, "WORKSPACE_REQUIRED", "请先连接科研项目目录")
        if workspace is not None:
            snapshot["workspace"] = workspace["profile"]
            snapshot["rules"] = self._workspace_rules(rule_version, workspace["profile"])
            if not research and workspace["profile"].get("review_saved_outputs_only"):
                snapshot["profile"] = profile | {"provider": "off"}
        if use_project_baseline:
            pinned = workspace["profile"].get("baseline_run_id")
            if not pinned or pinned != inputs[baseline_id]:
                raise Problem(409, "BASELINE_CHANGED", "项目基线尚未保存或已变更，请重新确认基线后复盘")
            snapshot["complete_slices"] = True
        if research:
            from .research_agent import PROMPT_HASH

            if not use_project_baseline:
                snapshot.update(complete_slices=True, allow_aggregate_comparison=True)
            papers = workspace["papers"]
            if paper_path:
                papers = [paper for paper in papers if paper["path"] == paper_path]
                if not papers:
                    raise Problem(422, "PAPER_NOT_IN_WORKSPACE", "请选择当前项目已同步的论文")
            snapshot["research"] = {"directory": workspace["directory"], "papers": papers,
                                    "pipeline_version": "research-graph-v4",
                                    "prompt_hash": PROMPT_HASH,
                                    "embedding_model": self.settings.embedding_model}
            if preferences:
                snapshot["research"].update(preferences=list(preferences), preference_owner=preference_owner)
            if saved_output_preference:
                snapshot["research"]["saved_output_preference"] = saved_output_preference
        return self._insert_review(conn, project_id, baseline_id, candidate_id, version, snapshot)

    def create_feedback_review(self, project_id: str, source_id: str, owner: str, feedback: dict):
        from .research_agent import PROMPT_HASH

        with self.engine.begin() as conn:
            source = self.require_review(conn, project_id, source_id)
            saved = conn.scalar(select(reports.c.payload).where(reports.c.review_id == source_id))
            diagnosis = (saved or {}).get("research_diagnosis")
            original = source["snapshot"].get("research")
            if not diagnosis or not original:
                raise Problem(409, "FEEDBACK_UNAVAILABLE", "请在已完成的科研复盘报告中提交反馈。")
            if original.get("feedback_owner") not in {None, owner}:
                raise Problem(404, "REVIEW_NOT_FOUND", "找不到可修改的复盘。")
            target = feedback.get("target")
            if target:
                field = "suggestions" if target["kind"] == "suggestion" else "pending_questions"
                items = diagnosis.get(field, [])
                if target["index"] >= len(items):
                    raise Problem(422, "FEEDBACK_TARGET_MISSING", "这条建议在来源报告中已不可用。")
                item = items[target["index"]]
                label = item.get("variable") if field == "suggestions" else item.get("question")
                valid_checks = {check["evidence_id"] for check in saved["checks"]}
                feedback = feedback | {"target": target | {"label": label or "", "evidence_ids": [
                    key for key in item.get("evidence_ids", []) if key in valid_checks
                ]}}
            workspace = conn.scalar(select(research_workspaces.c.profile).where(research_workspaces.c.project_id == project_id))
            research = original | {"prompt_hash": PROMPT_HASH, "pipeline_version": "research-graph-v4",
                                   "feedback": feedback | {"source_review_id": source_id},
                                   "feedback_owner": owner}
            if research.get("preference_owner") != owner:
                research = {key: value for key, value in research.items()
                            if key not in {"preferences", "preference_owner", "saved_output_preference"}}
            snapshot = source["snapshot"] | {
                "research": research, "profile": self.settings.profile(),
                "workspace": source["snapshot"]["workspace"] | {
                    "allow_external_model": bool((workspace or {}).get("allow_external_model")),
                    "review_saved_outputs_only": bool((workspace or {}).get("review_saved_outputs_only") or
                                                      source["snapshot"]["workspace"].get("review_saved_outputs_only")),
                },
            }
            return self._insert_review(conn, project_id, source["baseline_id"], source["candidate_id"],
                                       source["rule_version"], snapshot)

    @staticmethod
    def _insert_review(conn, project_id: str, baseline_id: str, candidate_id: str, version: int, snapshot: dict):
        key = digest([project_id, baseline_id, candidate_id, snapshot])
        inserted = conn.execute(insert(reviews).values(
            id=str(uuid4()), project_id=project_id, baseline_id=baseline_id, candidate_id=candidate_id,
            rule_version=version, review_key=key, snapshot=snapshot,
        ).on_conflict_do_nothing(index_elements=[reviews.c.review_key]).returning(reviews.c.id)).scalar_one_or_none()
        if inserted is not None:
            add_event(conn, inserted, "queued")
            return inserted, True
        previous = conn.execute(select(reviews.c.id).where(reviews.c.review_key == key)).scalar_one()
        return previous, False

    def list_reviews(self, project_id: str, limit: int, offset: int):
        with self.engine.connect() as conn:
            self.require_project(conn, project_id)
            return [
                dict(row) for row in conn.execute(select(
                    reviews.c.id, reviews.c.baseline_id, reviews.c.candidate_id, reviews.c.status, reviews.c.step,
                    reviews.c.rule_version, reviews.c.approval_status, reviews.c.created_at,
                ).where(reviews.c.project_id == project_id)
                    .order_by(reviews.c.created_at.desc(), reviews.c.id.desc()).limit(limit).offset(offset)).mappings()
            ]

    @staticmethod
    def require_review(conn, project_id: str, review_id: str, *, lock=False):
        query = select(reviews).where(reviews.c.id == review_id, reviews.c.project_id == project_id)
        found = conn.execute(query.with_for_update() if lock else query).mappings().one_or_none()
        if found is None:
            raise Problem(404, "REVIEW_NOT_FOUND", "找不到该项目下的复盘。")
        return found

    def review_project(self, review_id: str) -> str:
        with self.engine.connect() as conn:
            project_id = conn.execute(select(reviews.c.project_id).where(reviews.c.id == review_id)).scalar_one_or_none()
        if project_id is None:
            raise Problem(404, "REVIEW_NOT_FOUND", "找不到这份复盘。")
        return project_id

    def details(self, project_id: str, review_id: str, before_event: int | None = None):
        with self.engine.connect().execution_options(isolation_level="REPEATABLE READ") as conn:
            row = self.require_review(conn, project_id, review_id)
            payload = conn.execute(select(reports.c.payload).where(reports.c.review_id == review_id)).scalar_one_or_none()
            query = select(events).where(events.c.review_id == review_id)
            if before_event is not None:
                query = query.where(events.c.id < before_event)
            history = conn.execute(query.order_by(events.c.id.desc()).limit(61)).mappings().all()
            return {
                "review_id": review_id, "project_id": project_id, "baseline_id": row["baseline_id"],
                "candidate_id": row["candidate_id"], "execution_status": row["status"], "step": row["step"],
                "rules_version": row["snapshot"]["rules"]["version"], "approval_status": row["approval_status"],
                "comparison_status": payload["comparison_status"] if payload else None,
                "report_mode": payload["report_mode"] if payload else None,
                "fallback_reason": payload["fallback_reason"] if payload else None,
                "report": payload, "failure_code": row["failure_code"], "model_calls": row["model_calls"],
                "model_profile": {key: row["snapshot"]["profile"].get(key) for key in ("provider", "model")},
                "events": [dict(item) for item in history[:60]],
                "next_event_cursor": history[59]["id"] if len(history) > 60 else None,
            }

    def get_evidence(self, project_id: str, review_id: str, evidence_id: str):
        with self.engine.connect() as conn:
            self.require_review(conn, project_id, review_id)
            fact = conn.execute(select(evidence.c.fact).where(
                evidence.c.review_id == review_id, evidence.c.id == evidence_id,
            )).scalar_one_or_none()
            if fact is None:
                raise Problem(404, "EVIDENCE_NOT_FOUND", "找不到本次复盘的证据。")
            return fact

    def export_report(self, project_id: str, review_id: str) -> tuple[dict, list[dict]]:
        with self.engine.connect() as conn:
            self.require_review(conn, project_id, review_id)
            report = conn.scalar(select(reports.c.payload).where(reports.c.review_id == review_id))
            if report is None:
                raise Problem(409, "REPORT_PENDING", "复盘完成后可以导出报告。")
            rows = conn.scalars(select(evidence.c.fact).where(evidence.c.review_id == review_id).order_by(evidence.c.id)).all()
        return report, list(rows)

    def sample_review(self, project_id: str, review_id: str, category: str, offset: int, limit: int,
                      label: int | None = None, *, summary_only: bool = False):
        with self.engine.connect() as conn:
            review = self.require_review(conn, project_id, review_id)
            report = conn.scalar(select(reports.c.payload).where(reports.c.review_id == review_id))
            if not report:
                return {"status": "report_pending"}
            if report["comparison_status"] != "comparable":
                return {"status": "not_comparable"}
            ids = [review["baseline_id"], review["candidate_id"]]
            query = select(runs.c.id, runs.c.manifest, artifacts.c.payload, artifacts.c.sha256).join(artifacts).where(runs.c.id.in_(ids))
            rows = {row.id: row for row in conn.execute(query)}
        if len(rows) != 2:
            return {"status": "missing_predictions"}
        baseline, candidate = (rows[run_id] for run_id in ids)
        if any(
            row.sha256 != (row.manifest.get("artifacts", {}).get("predictions") or {}).get("sha256")
            or sha256(row.payload).hexdigest() != row.sha256
            for row in (baseline, candidate)
        ):
            return {"status": "invalid_predictions"}
        if baseline.manifest.get("task") == candidate.manifest.get("task") == "qa":
            answers = [{row.sample_id: row for line in run.payload.splitlines() if (row := AnswerSample.model_validate_json(line))}
                       for run in (baseline, candidate)]
            if answers[0].keys() != answers[1].keys():
                return {"status": "invalid_predictions"}
            ids = sorted(answers[1])
            return {"status": "qa_ready", "total": len(ids), "questions": [{
                "question": answers[1][key].question, "id": key,
                "baseline": [item.model_dump(mode="json") for item in answers[0][key].claims],
                "candidate": [item.model_dump(mode="json") for item in answers[1][key].claims],
            } for key in ids[offset:offset + limit]]}
        try:
            result = analyze_samples(baseline.payload, candidate.payload, report, baseline.manifest, candidate.manifest,
                                     category=category, offset=offset, limit=limit, label=label, summary_only=summary_only)
        except ValueError:
            return {"status": "invalid_predictions"}
        return result | {"sources": [{"run_id": row.manifest["run_id"], "sha256": row.sha256} for row in (baseline, candidate)]}

    def set_approval(self, project_id: str, review_id: str, status: str):
        with self.engine.begin() as conn:
            current = self.require_review(conn, project_id, review_id, lock=True)
            if current["status"] != "finished":
                raise Problem(409, "REVIEW_UNFINISHED", "报告生成后才可审核。")
            if current["approval_status"] != status:
                conn.execute(reviews.update().where(reviews.c.id == review_id).values(approval_status=status))
                add_event(conn, review_id, "approval_changed", status=status)
        return {"approval_status": status}

    def get_rules(self, project_id: str, version: int | None = None):
        with self.engine.connect() as conn:
            project = self.require_project(conn, project_id)
            active_version = project["active_rule_version"]
            config = conn.execute(select(rules.c.config).where(
                rules.c.project_id == project_id, rules.c.version == (version or active_version),
            )).scalar_one_or_none()
            if config is None:
                raise Problem(404, "RULE_VERSION_NOT_FOUND", "找不到该规则版本。")
            return {"active_version": active_version, "config": config, "registry": self.registry.model_dump(mode="json")}

    def set_rules(self, project_id: str, expected_version: int, supplied: RuleSet):
        supplied.validate_registry(self.registry)
        with self.engine.begin() as conn:
            current = conn.execute(select(projects.c.active_rule_version).where(
                projects.c.id == project_id,
            ).with_for_update()).scalar_one_or_none()
            if current is None:
                raise Problem(404, "PROJECT_NOT_FOUND", "找不到项目。")
            if current != expected_version:
                raise Problem(409, "RULE_VERSION_CONFLICT", "规则已更新，请刷新后再编辑。")
            new_version = current + 1
            config = supplied.model_copy(update={"version": f"v{new_version}"}).model_dump(mode="json")
            conn.execute(insert(rules).values(
                project_id=project_id, version=new_version, config=config, config_hash=digest(config),
            ))
            conn.execute(projects.update().where(projects.c.id == project_id).values(active_rule_version=new_version))
        return {"active_version": new_version, "config": config, "registry": self.registry.model_dump(mode="json")}

    def get_schedule(self, project_id: str):
        with self.engine.connect() as conn:
            self.require_project(conn, project_id)
            row = conn.execute(select(schedules).where(schedules.c.project_id == project_id)).mappings().one_or_none()
            return dict(row) if row else None

    def set_schedule(self, project_id: str, baseline_id: str, interval_seconds: int):
        with self.engine.begin() as conn:
            self.require_project(conn, project_id)
            baseline = conn.execute(select(runs.c.id).where(
                runs.c.project_id == project_id, runs.c.id == baseline_id,
            )).scalar_one_or_none()
            if baseline is None:
                raise Problem(404, "RUN_NOT_FOUND", "找不到基线实验。")
            values = dict(baseline_id=baseline_id, interval_seconds=interval_seconds, next_check_at=func.clock_timestamp())
            conn.execute(insert(schedules).values(project_id=project_id, **values).on_conflict_do_update(
                index_elements=[schedules.c.project_id], set_=values,
            ))
        return self.get_schedule(project_id)

    def scan_due(self) -> int | None:
        with self.engine.begin() as conn:
            schedule = conn.execute(select(schedules).where(schedules.c.next_check_at <= func.now())
                                    .order_by(schedules.c.next_check_at).limit(1)
                                    .with_for_update(skip_locked=True)).mappings().one_or_none()
            if schedule is None:
                return None
            project_id, baseline_id = schedule["project_id"], schedule["baseline_id"]
            baseline_time = conn.execute(select(runs.c.created_at).where(runs.c.id == baseline_id)).scalar_one()
            already_submitted = exists(select(1).where(and_(
                reviews.c.project_id == project_id, reviews.c.baseline_id == baseline_id,
                reviews.c.candidate_id == runs.c.id,
            )))
            candidates = conn.execute(select(runs.c.id).where(
                runs.c.project_id == project_id, runs.c.created_at > baseline_time, ~already_submitted,
            ).order_by(runs.c.created_at, runs.c.id).limit(12)).scalars().all()
            created = 0
            for candidate in candidates:
                _, inserted = self.enqueue(conn, project_id, baseline_id, candidate)
                created += inserted
            conn.execute(schedules.update().where(schedules.c.project_id == project_id).values(
                last_checked_at=func.clock_timestamp(), last_created_count=created,
                next_check_at=func.clock_timestamp() + timedelta(seconds=schedule["interval_seconds"]),
            ))
            return created
