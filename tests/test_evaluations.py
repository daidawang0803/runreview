import json

from runreview.contracts import digest
from runreview.evaluations import research_catalog


def test_research_catalog_keeps_prior_versions_and_prefers_the_full_run(tmp_path):
    specs = tmp_path / "evals"
    bundled = specs / "evidence"
    live = tmp_path / "artifacts"
    bundled.mkdir(parents=True)
    live.mkdir()
    for number in (1, 2):
        version = f"research-cases-v{number}"
        spec = {"version": version, "cases": []}
        (specs / f"{version}.json").write_text(json.dumps(spec), encoding="utf-8")
        run = {"dataset_version": version, "dataset_hash": digest(spec), "model": "test-model",
               "partition": "holdout", "prompt_version": f"v{number}", "recorded_at": "2026-01-01T00:00:00Z"}
        name = f"research-eval-v{number}.json"
        (live / name).write_text(json.dumps(run | {"rows": [{"full": True}]}), encoding="utf-8")
        if number == 2:
            (bundled / name).write_text(json.dumps(run | {"published_snapshot": True}), encoding="utf-8")
    result = research_catalog(specs / "research-cases-v1.json", live)
    assert list(result["case_sets"]) == ["research-cases-v1", "research-cases-v2"]
    assert len(result["results"]) == 2
    assert result["results"][0]["rows"] == [{"full": True}]
