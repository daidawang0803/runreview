"""Read-only diagnostics for the selected pair before a review is queued."""

from .comparison import compare, prediction_rows
from .contracts import Registry, RuleSet, Run, SplitFingerprint


def inspect_pair(
    baseline: Run, candidate: Run, rules: RuleSet, registry: Registry, *,
    splits: tuple[SplitFingerprint | None, SplitFingerprint | None],
    predictions: tuple[bytes | None, bytes | None],
) -> dict:
    comparison = compare(candidate, baseline, rules, registry, sample_splits=splits, predictions=predictions)
    primary = next((check for check in comparison.checks
                    if check.metric == comparison.primary_metric and check.slice_key is None), None)
    sample_diff = None
    if any(reason in comparison.reasons for reason in ("split_fingerprint_mismatch", "split_algorithm_mismatch", "test_n_mismatch")):
        before = prediction_rows(baseline, predictions[0])
        after = prediction_rows(candidate, predictions[1])
        if before and after and "task_mismatch" not in comparison.reasons:
            before_ids = {row.sample_id for row in before}
            after_ids = {row.sample_id for row in after}
            baseline_only = sorted(before_ids - after_ids)
            candidate_only = sorted(after_ids - before_ids)
            if baseline_only or candidate_only:
                sample_diff = {
                    "baseline_only": len(baseline_only), "candidate_only": len(candidate_only),
                    "baseline_examples": baseline_only[:4], "candidate_examples": candidate_only[:4],
                }
    return {
        "status": comparison.status,
        "reasons": comparison.reasons,
        "task": baseline.task or candidate.task or next(
            spec.task for spec in registry.metrics if spec.key == comparison.primary_metric
        ),
        "sides": {
            side: {"run_id": run.run_id, "test_n": run.test_n, "has_predictions": payload is not None}
            for side, run, payload in zip(("baseline", "candidate"), (baseline, candidate), predictions, strict=True)
        },
        "primary_metric": comparison.primary_metric,
        "primary_check": {"reason": primary.reason, "missing_sides": primary.missing_sides}
        if primary and primary.delta_display is None else None,
        "sample_diff": sample_diff,
    }
