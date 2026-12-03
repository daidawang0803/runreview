import json
import pytest

from runreview.repository import Problem
from runreview.workspace_context import context_history, context_revision, update_context, update_profile_fields
from runreview.workspaces import init_workspace, load_experiment


def test_workspace_init_and_two_conventional_experiment_formats(tmp_path):
    root = tmp_path.resolve()
    init_workspace(root)
    profile = root / "project/profile.toml"
    profile.write_text('name = "Different workspace"\nquestion = "Which design improves recognition?"\n', encoding="utf-8")
    assert init_workspace(root).question == "Which design improves recognition?"
    base = root / "experiments" / "baseline"
    base.mkdir()
    source = base / "result.json"
    source.write_text(json.dumps({
        "run_id": "baseline", "model": "forest", "code_version": "v1",
        "test_n": 20, "metrics": {"accuracy": "0.8"},
    }), encoding="utf-8")
    run, prediction = load_experiment(root, source, "current-project", "metrics-v1")
    assert prediction is None and (run.project_id, run.run_id) == ("current-project", "baseline")
    candidate = root / "experiments" / "candidate"
    candidate.mkdir()
    source = candidate / "result.csv"
    source.write_text("run_id,model,code_version,test_n,metric_accuracy\ncandidate,forest,v2,20,0.9\n", encoding="utf-8")
    run, prediction = load_experiment(root, source, "current-project", "metrics-v1")
    assert prediction is None and float(run.metrics["accuracy"]) == 0.9
    with pytest.raises(ValueError, match="暂时|无法读取"):
        load_experiment(root, root / "experiments/unknown.json", "current-project", "metrics-v1")


def test_context_snapshots_keep_old_revision_and_conflict(tmp_path):
    init_workspace(tmp_path)
    old = context_revision(tmp_path, "profile")
    current = update_context(tmp_path, "demo", "profile", old["version"], 'name = "New"\nquestion = "What?"\n')
    assert current["version"] != old["version"]
    assert {item["version"] for item in context_history(tmp_path, "profile")} == {old["version"], current["version"]}
    with pytest.raises(Problem, match="已被更新"):
        update_context(tmp_path, "demo", "profile", old["version"], 'name = "Stale"')


def test_profile_patches_keep_pinned_run_and_original_notes(tmp_path):
    init_workspace(tmp_path)
    profile_file = tmp_path / "project/profile.toml"
    profile_file.write_text('name = "Local" # keep this comment\nconstraints = ["Fixed split"]\n', encoding="utf-8")
    initial = context_revision(tmp_path, "profile")
    pinned = update_profile_fields(tmp_path, "demo", initial["version"], {"baseline_run_id": "run-original"})
    saved = update_profile_fields(tmp_path, "demo", pinned["version"], {"question": "Does it transfer?", "primary_metric": "macro_f1"})
    assert 'baseline_run_id = "run-original"' in saved["text"]
    assert '# keep this comment' in saved["text"]
    assert 'constraints = ["Fixed split"]' in saved["text"]
    with pytest.raises(Problem, match="已更新"):
        update_profile_fields(tmp_path, "demo", initial["version"], {"baseline_run_id": "other-run"})
