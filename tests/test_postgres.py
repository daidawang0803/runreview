from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import os
from pathlib import Path
from shutil import copytree
import subprocess
import sys
from time import monotonic, sleep
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import func, select

from runreview.api import create_app
from runreview.cli import load_package
from runreview.queue import LostLease
from runreview.repository import Repository
from runreview.schema import reports, reviews
from runreview.settings import Settings
from runreview.worker import Worker

from test_comparison import make_run

pytestmark = pytest.mark.postgres
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def application():
    test_url = os.getenv("RUNREVIEW_TEST_DATABASE_URL")
    if not test_url:
        pytest.skip("set RUNREVIEW_TEST_DATABASE_URL to a migrated disposable PostgreSQL instance")
    settings = replace(Settings.from_env(), database_url=test_url, lease_seconds=2, model_provider="off")
    repo = Repository(settings)
    project_id = "test-" + uuid4().hex
    repo.ensure_project(project_id, "Integration test")
    yield repo, project_id
    repo.engine.dispose()


def submit_runs(repo, project_id, *, baseline=None, candidate=None):
    old_id, _ = repo.store_run(project_id, baseline or make_run("old", project_id=project_id), None)
    new_id, _ = repo.store_run(project_id, candidate or make_run("new", project_id=project_id), None)
    return old_id, new_id


def wait_until(condition, timeout=12):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        value = condition()
        if value:
            return value
        sleep(0.05)
    raise AssertionError("expected state was not reached before the deadline")


def test_validation_links_new_run_and_freezes_rule_scope(application, tmp_path):
    repo, project_id = application
    root = tmp_path / project_id
    copytree(ROOT / "examples/public-traffic-class-weight", root)
    profile = root / "project/profile.toml"
    profile.write_text(profile.read_text(encoding="utf-8").replace('"public-traffic-class-weight"', f'"{project_id}"'),
                       encoding="utf-8")
    url = f"/api/v1/projects/{project_id}"
    with TestClient(create_app(replace(repo.settings, workspace_root=tmp_path))) as client:
        assert client.post("/api/v1/research/workspaces", json={"directory": project_id}).status_code == 201
        def visible_runs():
            items = client.get(url + "/runs").json()
            return items if len(items) == 2 else None

        imported = {item["run_id"]: item["id"] for item in wait_until(visible_runs)}
        base_id, current_id = (imported[name] for name in ("cnn-lstm-unweighted", "cnn-lstm-balanced"))
        version = client.get(url + "/context/profile").json()["version"]
        assert client.put(url + "/research-baseline", json={"run_id": base_id, "expected": version}).is_success
        submitted = client.post(url + "/reviews", json={"baseline_id": base_id, "candidate_id": current_id,
                                                       "mode": "research", "use_project_baseline": True})
        assert submitted.status_code == 202, submitted.text
        source_id = submitted.json()["review_id"]
        assert Worker(repo).run_one()
        source = f"{url}/reviews/{source_id}"
        original = client.get(source).json()["report"]
        endpoint = source + "/validation-plans"
        plan = {
            "source_kind": "question", "source_index": 0, "baseline_id": current_id, "parameter": "class_weight",
            "hypothesis": "减小权重强度能改善 VPN-CHAT 召回。", "controls": "保持模型、数据、训练种子和参数一致。",
            "criterion": "目标召回改善，同时 Macro-F1 至少维持原值。",
            "target": {"metric": "recall", "slice_key": "label_8"}, "guards": [{"metric": "macro_f1"}],
        }
        created = client.post(endpoint, json=plan)
        assert created.is_success, created.text
        plan_id = created.json()["plan_id"]
        assert client.post(endpoint, json=plan).json()["plan_id"] == plan_id
        current_rules = client.get(url + "/rules").json()
        change = current_rules["config"] | {"primary_metric": "accuracy"}
        assert client.put(url + "/rules", json={"expected_version": current_rules["active_version"], "config": change}).is_success
        attempts = f"{endpoint}/{plan_id}/attempts"
        assert client.post(attempts, json={"candidate_id": base_id}).status_code == 422
        assert client.post(attempts.replace(project_id, "digits"), json={"candidate_id": base_id}).status_code == 404
        run, _, blob = load_package(root / "experiments/cnn-lstm-balanced")
        run = run.model_copy(update={"project_id": project_id, "params": run.params | {"class_weight": "sqrt-balanced"}})
        for name, update, comparable in (
            ("new-output-fixture", {}, True), ("changed-data-fixture", {"dataset_snapshot_id": "other"}, False),
        ):
            candidate_id, _ = repo.store_run(project_id, run.model_copy(update={"run_id": name} | update), blob)
            payload = {"candidate_id": candidate_id}
            attached = client.post(attempts, json=payload)
            assert attached.status_code == 202, attached.text
            result_id = attached.json()["review_id"]
            assert client.post(attempts, json=payload).json()["review_id"] == result_id
            assert Worker(repo).run_one()
            assert client.get(f"{url}/reviews/{result_id}").json()["report"]["rules_version"] == original["rules_version"]
            records = client.get(endpoint).json()[0]["attempts"]
            result = next(item for item in records if item["candidate_id"] == candidate_id)
            assert result["can_decide"] is comparable
            assert result["comparison_status"] == ("comparable" if comparable else "incompatible")
            if comparable:
                assert result["metrics"][0]["check"]["candidate_count"] == 33
            assertion = {"verdict": "unsupported", "notes": "本测试数据的目标召回没有变化。"}
            put = client.put(f"{attempts}/{candidate_id}/verdict", json=assertion)
            assert put.status_code == (204 if comparable else 422), put.text

        sampling_plan = plan | {"parameter": "sampling_strategy", "procedure": "在训练集上比较默认和重采样。"}
        saved = client.post(endpoint, json=sampling_plan)
        assert saved.is_success, saved.text
        sampling_attempts = f"{endpoint}/{saved.json()['plan_id']}/attempts"
        reference_id, _ = repo.store_run(project_id, run.model_copy(update={
            "run_id": "sampling-reference", "params": run.params | {"sampling_strategy": "none"},
        }), blob)
        sampling_id, _ = repo.store_run(project_id, run.model_copy(update={
            "run_id": "sampling-candidate", "params": run.params | {"sampling_strategy": "smote-enn"},
        }), blob)
        payload = {"candidate_id": sampling_id, "baseline_id": reference_id}
        attached = client.post(sampling_attempts, json=payload)
        assert attached.status_code == 202, attached.text
        assert client.post(sampling_attempts, json=payload).json() == attached.json()
        assert client.post(sampling_attempts, json=payload | {"baseline_id": base_id}).status_code == 409
        assert Worker(repo).run_one()
        saved_plan = next(item for item in client.get(endpoint).json() if item["id"] == saved.json()["plan_id"])
        assert saved_plan["spec"]["procedure"] == sampling_plan["procedure"]
        assert saved_plan["attempts"][0]["baseline_run"] == "sampling-reference"
        assert saved_plan["attempts"][0]["can_decide"]
        assert client.get(source).json()["report"] == original

        trial = {"variable": "单独验证训练集重采样", "evidence_ids": original["research_diagnosis"]["pending_questions"][0]["evidence_ids"]}
        fixture_report = original | {"research_diagnosis": original["research_diagnosis"] | {"method_trial": trial}}
        with repo.engine.begin() as conn:
            conn.execute(reports.update().where(reports.c.review_id == source_id).values(payload=fixture_report))
        from_trial = client.post(endpoint, json=sampling_plan | {"source_kind": "method_trial"})
        assert from_trial.is_success, from_trial.text
        trial_plan = next(item for item in client.get(endpoint).json() if item["id"] == from_trial.json()["plan_id"])
        assert trial_plan["spec"]["source_text"] == trial["variable"]

        baseline_record = client.get(f"{url}/runs/{base_id}").json()
        assert baseline_record["default_run"] == "cnn-lstm-unweighted"
        assert baseline_record["reviews"][0]["id"] == source_id
        stored_candidate = client.get(f"{url}/runs/{current_id}").json()
        duplicate_plan = plan | {"baseline_id": base_id, "candidate_changes": {
            "class_weight": stored_candidate["params"]["class_weight"],
        }}
        rejected = client.post(endpoint, json=duplicate_plan)
        assert rejected.status_code == 409 and rejected.json()["code"] == "EXPERIMENT_REPEAT_REASON_REQUIRED", rejected.text
        repeat = client.post(endpoint, json=duplicate_plan | {"repeat_reason": "换一组配对种子检查稳定性。"})
        assert repeat.is_success, repeat.text
        repeat_plan = next(item for item in client.get(endpoint).json() if item["id"] == repeat.json()["plan_id"])
        assert repeat_plan["spec"]["repeat_reason"] == "换一组配对种子检查稳定性。"

        version = client.get(url + "/context/profile").json()["version"]
        policy = client.put(url + "/research-profile", json={"expected": version, "question": "复查已有流量预测",
            "primary_metric": "macro_f1", "allow_external_model": True, "review_saved_outputs_only": True})
        assert policy.is_success, policy.text
        assert client.get(source).json()["training_plan_blocked"]
        denied = client.post(endpoint, json=plan)
        assert denied.status_code == 409 and denied.json()["code"] == "PROJECT_REVIEW_ONLY"
        revised = client.post(source + "/feedback", json={"text": "请提出重新训练方案", "prefer_saved_outputs": False})
        assert revised.status_code == 202, revised.text
        assert Worker(repo).run_one()
        result = client.get(f"{url}/reviews/{revised.json()['review_id']}").json()
        diagnosis = result["report"]["research_diagnosis"]
        assert result["model_calls"] == 0
        assert diagnosis["reason_code"] == "project_saved_outputs_only" and diagnosis["policy_source"] == "project"
        assert "已保存的预测" in diagnosis["pending_questions"][0]["variable"]
        assert not diagnosis["suggestions"] and not diagnosis.get("method_trial")
        steps = diagnosis["trace_steps"]
        assert [step["id"] for step in steps] == ["scope", "choose", "collect", "literature", "draft"]
        assert "项目限制" in steps[0]["inputs"][0]
        assert "local-errors" in steps[2]["evidence_ids"]
        assert steps[3]["status"] == "skipped" and not steps[3]["paper_ids"]
        assert all(step["duration_ms"] >= 0 and not step["model_calls"] for step in steps)


def test_run_history_detects_full_configuration_cycles_across_run_ids(application):
    repo, project_id = application
    base = f"/api/v1/projects/{project_id}"
    old = make_run("original", project_id=project_id, params={"class_weight": "none", "dropout": 0.1},
                   checkpoint_ref="checkpoints/original.pt")
    original_id, _ = repo.store_run(project_id, old, None)
    intermediate_id, _ = repo.store_run(project_id, old.model_copy(update={
        "run_id": "intermediate", "params": {"class_weight": "balanced", "dropout": 0.3},
    }), None)
    later_id, _ = repo.store_run(project_id, old.model_copy(update={"run_id": "back-to-original", "train_seed": 17}), None)
    repo.store_run(project_id, old.model_copy(update={"run_id": "different-scope", "dataset_snapshot_id": "new-data"}), None)
    with TestClient(create_app(repo.settings)) as client:
        path = base + "/experiment-history/check"
        changes = {"baseline_id": intermediate_id, "candidate_changes": old.params}
        both = client.post(path, json=changes)
        assert both.is_success, both.text
        matches = both.json()["matches"]
        assert both.json()["status"] == "already_run"
        assert [(item["id"], item["same_seed"]) for item in matches] == [(later_id, False), (original_id, True)]
        assert client.post(path, json=changes | {"candidate_changes": {"class_weight": "none"}}).json()["status"] == "clear"
        readiness = base + "/comparison-readiness"
        result = client.get(readiness, params={"baseline_id": intermediate_id, "candidate_id": later_id}).json()
        assert [row["id"] for row in result["candidate_history"]["matches"]] == [original_id]
        result = client.get(readiness, params={"baseline_id": intermediate_id, "candidate_id": original_id}).json()
        assert result["candidate_history"]["matches"] == []
        assert client.get(base + f"/runs/{original_id}").json()["checkpoint_ref"] == "checkpoints/original.pt"


def test_public_literature_is_imported_explicitly_and_review_can_focus_on_it(application, tmp_path, monkeypatch):
    from hashlib import sha256

    repo, project_id = application
    root = tmp_path / project_id
    (root / "project").mkdir(parents=True)
    (root / "project/profile.toml").write_text(f'name = "Citation demo"\nproject_id = "{project_id}"\n', encoding="utf-8")
    raw = b"%PDF-1.7\nTest document"
    source = {"provider": "OpenAlex", "id": "W123", "title": "Public paper", "url": "https://openalex.org/W123",
              "pdf_url": "https://arxiv.org/pdf/1911.12046", "sha256": sha256(raw).hexdigest()}
    queries = []

    def search(query):
        queries.append(query)
        return [{"id": "W123", "title": "Public paper", "pdf_url": source["pdf_url"]},
                {"id": "W456", "title": "Metadata only", "pdf_url": None}]

    monkeypatch.setattr("runreview.api.search_papers", search)
    monkeypatch.setattr("runreview.api.fetch_paper", lambda _: (source, raw))
    with TestClient(create_app(replace(repo.settings, workspace_root=tmp_path))) as client:
        assert client.post("/api/v1/research/workspaces", json={"directory": project_id}).is_success
        base = f"/api/v1/projects/{project_id}"
        found = client.post(base + "/literature/search", json={"query": "training dataset balance"})
        assert found.is_success and found.json()["items"][1]["pdf_url"] is None
        assert queries == ["training dataset balance"] and not list((root / "papers").glob("*.pdf"))
        (root / "papers/local.pdf").write_bytes(b"%PDF-1.7\nExisting project paper")
        added = client.post(base + "/literature/import", json={"work_id": "W123"})
        assert added.is_success, added.text
        paper_path = added.json()["path"]
        assert (root / paper_path).read_bytes() == raw
        assert client.post(base + "/literature/import", json={"work_id": "W123"}).json() == added.json()
        assert client.get(base + "/paper", params={"path": paper_path}).content == raw
        baseline, candidate = submit_runs(repo, project_id)
        body = {"baseline_id": baseline, "candidate_id": candidate, "mode": "research", "paper_path": paper_path}
        submitted = client.post(base + "/reviews", json=body)
        assert submitted.status_code == 202, submitted.text
        with repo.engine.connect() as conn:
            report = repo.require_review(conn, project_id, submitted.json()["review_id"])
        papers = report["snapshot"]["research"]["papers"]
        assert [item["path"] for item in papers] == [paper_path]
        assert papers[0]["source"]["url"] == source["url"]
        assert client.post(base + "/reviews", json=body | {"paper_path": "papers/foreign.pdf"}).status_code == 422
        assert Worker(repo).run_one()
        assert repo.details(project_id, submitted.json()["review_id"])["execution_status"] == "finished"


def test_duplicate_upload_and_concurrent_submission(application):
    repo, project_id = application
    url = f"/api/v1/projects/{project_id}"
    with TestClient(create_app(repo.settings)) as client:
        baseline = make_run("old", project_id=project_id)
        files = {"run": ("run.json", baseline.model_dump_json(), "application/json")}
        first = client.post(url + "/runs", files=files)
        replay = client.post(url + "/runs", files=files)
        assert (first.status_code, replay.status_code) == (201, 200)
        assert first.json() == replay.json()
        different = baseline.model_copy(update={"code_version": "changed"})
        conflict = client.post(url + "/runs", files={"run": ("run.json", different.model_dump_json())})
        assert conflict.status_code == 409
        old_id, new_id = submit_runs(repo, project_id)
        body = {"baseline_id": old_id, "candidate_id": new_id}
        with ThreadPoolExecutor(2) as pool:
            responses = list(pool.map(lambda _: client.post(url + "/reviews", json=body), range(2)))
        assert sorted(response.status_code for response in responses) == [200, 202]
        review_id = responses[0].json()["review_id"]
        assert review_id == responses[1].json()["review_id"]
        assert Worker(repo).run_one()
        details = client.get(f"{url}/reviews/{review_id}").json()
        assert details["execution_status"] == "finished"
        assert client.put(f"{url}/reviews/{review_id}/approval", json={"status": "approved"}).status_code == 200
        evidence_id = details["report"]["checks"][0]["evidence_id"]
        evidence_url = f"{url}/reviews/{review_id}/evidence/{evidence_id}"
        assert client.get(evidence_url).json()["sources"][0]["run_id"] == "old"
        assert client.get(evidence_url.replace(project_id, "digits")).status_code == 404
        samples_url = f"{url}/reviews/{review_id}/sample-review"
        assert client.get(samples_url).json() == {"status": "missing_predictions"}
        assert client.get(samples_url.replace(project_id, "digits")).status_code == 404


def test_real_process_restart_after_comparison_checkpoint(application):
    repo, project_id = application
    old_id, new_id = submit_runs(repo, project_id)
    review_id, _ = repo.create_review(project_id, old_id, new_id)
    env = os.environ | {
        "DATABASE_URL": repo.settings.database_url, "RUNREVIEW_MODEL_PROVIDER": "off",
        "PYTHONPATH": str(ROOT / "backend"), "RUNREVIEW_LEASE_SECONDS": "2",
    }
    command = [sys.executable, "-m", "runreview.worker", "--once"]
    with subprocess.Popen(command + ["--pause-after-compare"], cwd=ROOT, env=env) as original:
        try:
            def checkpoint():
                result = repo.details(project_id, review_id)
                return result if result["step"] == "investigate" else None
            initial = wait_until(checkpoint)
            assert initial["report"] is None
            saved_fact = repo.get_evidence(project_id, review_id, "scope-split_fingerprint")
            original.kill()
            original.wait(timeout=5)
            def due():
                with repo.engine.connect() as conn:
                    return conn.scalar(select(reviews.c.lease_until <= func.clock_timestamp()).where(reviews.c.id == review_id))
            wait_until(due)
            subprocess.run(command, cwd=ROOT, env=env, check=True, timeout=15)
            details = repo.details(project_id, review_id)
            assert details["execution_status"] == "finished"
            assert sum(event["type"] == "report_published" for event in details["events"]) == 1
            assert any(event["type"] == "lease_reclaimed" for event in details["events"])
            assert repo.get_evidence(project_id, review_id, "scope-split_fingerprint") == saved_fact
        finally:
            if original.poll() is None:
                original.kill()
                original.wait(timeout=5)


def test_old_worker_cannot_write_after_takeover(application):
    repo, project_id = application
    old_id, new_id = submit_runs(repo, project_id)
    review_id, _ = repo.create_review(project_id, old_id, new_id)
    original = Worker(repo, "worker-a")
    stale = original.queue.claim(original.owner)
    assert stale and stale.review_id == review_id
    original.advance(stale)
    with repo.engine.begin() as conn:
        conn.execute(reviews.update().where(reviews.c.id == review_id).values(lease_until=func.clock_timestamp()))
    assert Worker(repo, "worker-b").run_one()
    with pytest.raises(LostLease):
        original.advance(stale)
    with repo.engine.connect() as conn:
        assert conn.scalar(select(func.count()).select_from(reports).where(reports.c.review_id == review_id)) == 1


def test_rule_update_applies_to_explicit_rerun_preserving_old_report(application):
    repo, project_id = application
    trigger = {"label_1": {"recall": "0.6944444444444444", "support": 36, "true_positive": 25}}
    baseline = make_run("old", project_id=project_id, slice_metrics={
        "label_1": {"recall": "0.75", "support": 36, "true_positive": 27},
    })
    candidate = make_run("new", project_id=project_id, slice_metrics=trigger)
    old_id, new_id = submit_runs(repo, project_id, baseline=baseline, candidate=candidate)
    v1, _ = repo.create_review(project_id, old_id, new_id)
    assert Worker(repo).run_one()
    historical = repo.details(project_id, v1)["report"]
    assert "threshold_exceeded" in {item["finding_code"] for item in historical["findings"]}
    modified = repo.get_rules(project_id)["config"]
    modified["rules"][2]["regression_threshold"] = "0.06"
    with TestClient(create_app(repo.settings)) as client:
        update = {"expected_version": 1, "config": modified}
        assert client.put(f"/api/v1/projects/{project_id}/rules", json=update).json()["active_version"] == 2
        assert client.put(f"/api/v1/projects/{project_id}/rules", json=update).status_code == 409
    v2, created = repo.create_review(project_id, old_id, new_id)
    assert created and v2 != v1
    assert Worker(repo).run_one()
    current = repo.details(project_id, v2)["report"]
    assert current["rules_version"] == "v2"
    assert "threshold_exceeded" not in {item["finding_code"] for item in current["findings"]}
    assert "low_support" in {item["finding_code"] for item in current["findings"]}
    assert repo.details(project_id, v1)["report"] == historical
    assert repo.get_rules(project_id, 1)["config"]["rules"][2]["regression_threshold"] == "0.02"


def test_schedule_finds_new_candidate_once_and_does_not_invoke_model_for_empty_scan(application):
    from runreview.schema import schedules

    original, project_id = application
    repo = Repository(replace(original.settings, model_provider="fake", model_name="fake-timeout"))
    baseline_id, _ = repo.store_run(project_id, make_run("old", project_id=project_id), None)
    repo.set_schedule(project_id, baseline_id, 5)

    def due():
        with repo.engine.begin() as conn:
            conn.execute(schedules.update().where(schedules.c.project_id == project_id).values(next_check_at=func.now()))

    def total_calls():
        with repo.engine.connect() as conn:
            return conn.scalar(select(func.coalesce(func.sum(reviews.c.model_calls), 0)).where(reviews.c.project_id == project_id))

    assert repo.scan_due() == 0
    assert total_calls() == 0
    candidate_id, _ = repo.store_run(project_id, make_run("new", project_id=project_id, metrics={"accuracy": "0.80"}), None)
    due()
    assert repo.scan_due() == 1
    [job] = repo.list_reviews(project_id, 10, 0)
    assert job["candidate_id"] == candidate_id
    assert Worker(repo).run_one()
    result = repo.details(project_id, job["id"])
    assert result["report_mode"] == "rules_fallback" and result["fallback_reason"] == "model_timeout"
    assert total_calls() == 1
    due()
    assert repo.scan_due() == 0
    assert len(repo.list_reviews(project_id, 10, 0)) == 1
    assert total_calls() == 1
    repo.engine.dispose()


def test_model_request_budget_survives_investigation_interruption(application):
    original, project_id = application
    repo = Repository(replace(original.settings, model_provider="fake", model_name="fake-v1"))
    baseline = make_run("old", project_id=project_id, params={"min_samples_leaf": 5})
    candidate = make_run("new", project_id=project_id, metrics={"accuracy": "0.80"}, params={"min_samples_leaf": 1})
    old_id, new_id = submit_runs(repo, project_id, baseline=baseline, candidate=candidate)
    review_id, _ = repo.create_review(project_id, old_id, new_id)
    worker = Worker(repo, "model-worker-a")
    lease = worker.queue.claim(worker.owner)
    assert lease and lease.review_id == review_id
    worker.advance(lease)
    assert worker.queue.reserve(lease, "model", 4)
    with repo.engine.begin() as conn:
        conn.execute(reviews.update().where(reviews.c.id == review_id).values(lease_until=func.clock_timestamp()))
    assert Worker(repo, "model-worker-b").run_one()
    result = repo.details(project_id, review_id)
    assert result["model_calls"] == 3
    assert result["report_mode"] == "agent_enriched"
    with pytest.raises(LostLease):
        worker.queue.checkpoint(lease, {}, "publish")
    repo.engine.dispose()
