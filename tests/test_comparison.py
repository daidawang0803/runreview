import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from runreview.comparison import compare
from runreview.contracts import Architecture, Registry, RuleSet, Run, split_fingerprint
from runreview.readiness import inspect_pair
from runreview.reporting import Finding, build_report

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = Registry.model_validate_json((ROOT / "config/metrics-v1.json").read_bytes())


def make_run(run_id, **updates):
    data = {
        "schema_version": 1, "project_id": "digits", "run_id": run_id,
        "model": "forest", "code_version": "example-v1", "dataset_snapshot_id": "sample",
        "eval_protocol_version": "digits-classification-v1", "metric_registry_version": "metrics-v1",
        "split_fingerprint": split_fingerprint(["example-a", "example-b"]),
        "test_n": 100, "train_seed": 42, "metrics": {"accuracy": "0.9"},
        "slice_metrics": {"label_8": {"recall": "0.75", "support": 36, "true_positive": 27}},
    }
    return Run.model_validate(data | updates)


def rule_set(primary="accuracy", metric="recall", group="label_8", threshold="0.02"):
    return RuleSet.model_validate({
        "version": "v1", "primary_metric": primary,
        "rules": [{
            "rule_id": "regression", "metric_key": metric, "slice_key": group,
            "regression_threshold": threshold, "min_support": 50 if group else None,
        }],
    })

def test_comparison_readiness_lists_both_sides_and_accepts_verified_aggregates():
    old_ids, new_ids = ["a", "b", "c"], ["b", "d"]
    baseline = make_run("baseline", test_n=3, split_fingerprint=split_fingerprint(old_ids), slice_metrics={})
    candidate = make_run("candidate", test_n=2, split_fingerprint=split_fingerprint(new_ids), slice_metrics={})

    def rows(ids):
        return "\n".join(json.dumps({"sample_id": key, "y_true": 0, "y_pred": 0}) for key in ids).encode()

    readiness = inspect_pair(baseline, candidate, rule_set(), REGISTRY, splits=(None, None),
                             predictions=(rows(old_ids), rows(new_ids)))
    assert readiness["status"] == "incompatible"
    assert set(readiness["reasons"]) == {"split_fingerprint_mismatch", "test_n_mismatch"}
    assert readiness["sample_diff"] == {
        "baseline_only": 2, "candidate_only": 1, "baseline_examples": ["a", "c"], "candidate_examples": ["d"],
    }
    same_scope = baseline.model_copy(update={"run_id": "metrics-only"})
    readiness = inspect_pair(baseline, same_scope, rule_set(), REGISTRY, splits=(None, None),
                             predictions=(None, None))
    assert readiness["status"] == "comparable"
    assert not readiness["sides"]["candidate"]["has_predictions"]
    assert readiness["primary_check"] is None
    assert compare(same_scope, baseline, rule_set(), REGISTRY, complete_slices=True).status == "unverified"
    assert compare(same_scope, baseline, rule_set(), REGISTRY,
                   complete_slices=True, allow_aggregate_comparison=True).status == "comparable"


def test_tradeoff_retains_low_support_and_linked_evidence():
    candidate = make_run("next", metrics={"accuracy": "0.92"}, slice_metrics={
        "label_8": {"recall": "0.6944444444444444", "support": 36, "true_positive": 25},
    })
    comparison = compare(candidate, make_run("base"), rule_set(), REGISTRY)
    report = build_report(comparison)
    assert comparison.investigation_needed()
    assert report.checks[0].delta_display == 2
    assert "改善" in report.summary
    assert {"threshold_exceeded", "low_support"} <= {item.finding_code for item in report.findings}
    lookup = {item.evidence_id: item for item in comparison.evidence}
    detail = lookup[report.checks[1].evidence_id]
    assert detail.sources[1].path == "/slice_metrics/label_8"
    assert detail.data["candidate_count"] == 25


def test_summary_links_a_verified_config_change_to_the_declared_component():
    graph = {"nodes": [{"id": "trees", "label": "分类树集成", "kind": "model", "parameter_keys": ["min_samples_leaf"]}], "edges": []}
    baseline = make_run("base", architecture=graph)
    candidate = make_run("next", architecture=graph, slice_metrics={
        "label_8": {"recall": "0.6944444444444444", "support": 36, "true_positive": 25},
    })
    comparison = compare(candidate, baseline, rule_set(), REGISTRY)
    from runreview.agent import Answer, Toolbox
    box = Toolbox(comparison, baseline.model_copy(update={"params": {"min_samples_leaf": 5}}),
                  candidate.model_copy(update={"params": {"min_samples_leaf": 1}}))
    ids = [box.call("get_run_config", json.dumps({"side": side, "fields": ["min_samples_leaf"]})).evidence_id
           for side in ("baseline", "candidate")]
    answer = Answer.model_validate({"findings": [{"finding_code": "config_change", "evidence_ids": ids,
                                                   "suggested_action": "rerun_one_parameter"}], "summary_focus": ["investigation"]})
    report = build_report(comparison, box.validate(answer), list(box.extra.values()), inputs=(baseline, candidate),
                          focus=answer.summary_focus)
    assert report.architecture["candidate"].graph.nodes[0].id == "trees"
    assert report.metric_digest.origin == "agent"
    assert report.metric_digest.points[0].finding_code == "config_change"
    assert report.metric_digest.targets[0].node_id == "trees"
    assert report.metric_digest.targets[0].evidence_ids == ids
    rules_report = build_report(comparison, inputs=(baseline, candidate))
    assert rules_report.metric_digest.targets[0].node_id is None
    assert rules_report.metric_digest.origin == "rules"


def test_architecture_rejects_a_cycle_and_unregistered_edge():
    nodes = [{"id": "trees", "label": "Trees", "kind": "model"},
             {"id": "output", "label": "Prediction", "kind": "output"}]
    with pytest.raises(ValidationError, match="acyclic"):
        Architecture.model_validate({"nodes": nodes, "edges": [{"source": "trees", "target": "output"},
                                                                 {"source": "output", "target": "trees"}]})
    with pytest.raises(ValidationError, match="endpoints"):
        Architecture.model_validate({"nodes": nodes, "edges": [{"source": "model", "target": "output"}]})


def test_missing_slice_does_not_hide_primary_or_claim_full_coverage():
    result = compare(make_run("next", slice_metrics={}), make_run("base"), rule_set(), REGISTRY)
    report = build_report(result)
    assert result.checks[0].delta_display == 0
    assert report.checks[1].missing_sides == ["candidate"]
    assert report.checks[1].candidate is None
    assert "完整核对" not in report.summary


@pytest.mark.parametrize("updated,expected,reason", [
    ({"split_fingerprint": split_fingerprint(["another"])}, "incompatible", "split_fingerprint_mismatch"),
    ({"split_fingerprint": None}, "unverified", "split_fingerprint_missing"),
    ({"eval_protocol_version": "different-v1"}, "incompatible", "eval_protocol_version_mismatch"),
])
def test_comparability_checks_hide_deltas(updated, expected, reason):
    result = compare(make_run("next", **updated), make_run("base"), rule_set(), REGISTRY)
    assert (result.status, result.reasons, result.checks) == (expected, [reason], [])
    assert build_report(result).findings[0].evidence_ids


def test_lower_is_better_and_threshold_equality():
    rules = rule_set("rmse", "rmse", None, "1")
    base = make_run("base", metrics={"rmse": 10})
    improved = compare(make_run("next", metrics={"rmse": 9}), base, rules, REGISTRY).checks[0]
    regressed = compare(make_run("next", metrics={"rmse": 11}), base, rules, REGISTRY).checks[0]
    assert (improved.raw_delta, improved.improvement, improved.status) == (-1, 1, "clear")
    assert regressed.status == "triggered"


def test_fingerprint_contract_excludes_duplicates_and_is_order_invariant():
    samples = ["文", "a"]
    assert split_fingerprint(samples) == split_fingerprint(reversed(samples))
    with pytest.raises(ValueError, match="unique"):
        split_fingerprint(["a", "a"])


@pytest.mark.parametrize("updates", [
    {"metrics": {"accuracy": True}}, {"metrics": {"accuracy": 1.1}},
    {"schema_version": 2}, {"metrics": {"accuracy": "NaN"}}, {"train_seed": True},
])
def test_bad_manifests_are_rejected(updates):
    with pytest.raises(ValidationError):
        make_run("next", **updates)


def test_cli_is_reusable_with_manifest_only(tmp_path, capsys):
    from runreview.cli import main
    for name in ("base", "next"):
        path = tmp_path / name
        path.mkdir()
        (path / "run.json").write_text(make_run(name).model_dump_json(), encoding="utf-8")
    code = main([
        "compare", str(tmp_path / "base"), str(tmp_path / "next"),
        "--rules", str(ROOT / "config/default-rules.json"), "--registry", str(ROOT / "config/metrics-v1.json"),
    ])
    assert code == 0
    report = json.loads(capsys.readouterr().out)
    assert report["report"]["comparison_status"] == "comparable"
    assert report["evidence"][0]["sources"][0]["provenance"] == "manifest"
