from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic, sleep
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import func, select

from runreview.api import create_app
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
