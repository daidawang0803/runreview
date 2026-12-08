from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import Field

from .contracts import (
    AnswerSample, Contract, DIGITS_PROTOCOL, JsonObject, Measurement, Prediction, Registry, Rule, RuleSet, Run,
    SplitFingerprint, answer_measurements, classification_measurements, digest,
)

ComparisonStatus = Literal["comparable", "incompatible", "unverified"]
Side = Literal["baseline", "candidate"]


class Source(Contract):
    side: Side
    run_id: str
    path: str
    provenance: Literal["manifest", "predictions"] = "manifest"
    artifact_sha256: str | None = None


class Evidence(Contract):
    evidence_id: str
    kind: str
    data: JsonObject
    sources: list[Source]


class Check(Contract):
    evidence_id: str
    metric: str
    definition_version: str
    slice_key: str | None = None
    slice_label: str | None = None
    rule_id: str | None = None
    threshold: Decimal | None = None
    baseline: Decimal | None = None
    candidate: Decimal | None = None
    raw_delta: Decimal | None = None
    delta_display: Decimal | None = None
    delta_unit: str
    improvement: Decimal | None = None
    baseline_support: int | None = None
    candidate_support: int | None = None
    baseline_count: int | None = None
    candidate_count: int | None = None
    status: Literal["triggered", "clear", "observed", "unavailable"]
    reason: str | None = None
    missing_sides: list[Side] = Field(default_factory=list)
    support_status: Literal["low_support", "unknown_support"] | None = None
    baseline_measurement: Measurement | None = None
    candidate_measurement: Measurement | None = None


class ComparisonResult(Contract):
    status: ComparisonStatus
    reasons: list[str]
    primary_metric: str
    rule_version: str
    metric_registry_version: str
    baseline_run: str
    candidate_run: str
    checks: list[Check]
    evidence: list[Evidence]

    def investigation_needed(self) -> bool:
        return self.status == "comparable" and any(check.status == "triggered" for check in self.checks)


def _source(side: Side, run: Run, path: str, metric: str | None = None, *, measured=False) -> Source:
    artifact = run.artifacts.predictions
    verified = (
        artifact is not None and (measured or (
            run.eval_protocol_version == DIGITS_PROTOCOL and metric in {"accuracy", "macro_f1", "recall"}
        ))
    )
    return Source(
        side=side, run_id=run.run_id, path=path,
        provenance="predictions" if verified else "manifest",
        artifact_sha256=artifact.sha256 if verified and artifact else None,
    )


def _scope_task(run: Run) -> str | None:
    if run.task:
        return run.task
    if run.eval_protocol_version == DIGITS_PROTOCOL or {"accuracy", "macro_f1"} & run.metrics.keys():
        return "classification"
    if "rmse" in run.metrics:
        return "regression"
    if {"faithfulness", "hallucination_rate"} & run.metrics.keys():
        return "qa"
    return None


def prediction_rows(run: Run, payload: bytes | None) -> list[Prediction] | list[AnswerSample] | None:
    task = _scope_task(run)
    if payload is None or task not in {"classification", "qa"}:
        return None
    shape = AnswerSample if task == "qa" else Prediction
    return [shape.model_validate_json(line) for line in payload.splitlines()]


def compare(
    candidate: Run,
    baseline: Run,
    rules: RuleSet,
    metric_specs: Registry,
    *,
    sample_splits: tuple[SplitFingerprint | None, SplitFingerprint | None] = (None, None),
    predictions: tuple[bytes | None, bytes | None] = (None, None),
    complete_slices: bool = False,
    allow_aggregate_comparison: bool = False,
) -> ComparisonResult:
    if candidate.project_id != baseline.project_id or candidate.run_id == baseline.run_id:
        raise ValueError("baseline and candidate must be distinct runs in the same project")
    rules.validate_registry(metric_specs)
    reasons: list[str] = []
    missing: list[str] = []
    evidence: list[Evidence] = []
    fields = {key: (getattr(baseline, key), getattr(candidate, key))
              for key in ("dataset_snapshot_id", "eval_protocol_version", "split_fingerprint")}
    if baseline.test_n != candidate.test_n:
        fields["test_n"] = (baseline.test_n, candidate.test_n)
    if baseline.task or candidate.task:
        fields["task"] = (_scope_task(baseline), _scope_task(candidate))
    old_labels, new_labels = baseline.label_names or {}, candidate.label_names or {}
    if any(old_labels[key] != new_labels[key] for key in old_labels.keys() & new_labels.keys()):
        fields["class_labels"] = (old_labels, new_labels)
    rows = tuple(prediction_rows(run, payload) for run, payload in zip((baseline, candidate), predictions))
    if (complete_slices and not allow_aggregate_comparison and not all(rows)
            and _scope_task(baseline) == _scope_task(candidate) == "classification"):
        fields["prediction_artifacts"] = tuple("available" if side else None for side in rows)
    if all(rows):
        labels = tuple(digest(sorted((row.sample_id, row.question if isinstance(row, AnswerSample) else row.y_true)
                                     for row in side)) for side in rows)
        current_splits = sample_splits if all(sample_splits) else fields["split_fingerprint"]
        if current_splits[0] == current_splits[1] and labels[0] != labels[1]:
            fields["test_labels"] = labels
    for field, (old, new) in fields.items():
        if field == "split_fingerprint" and all(sample_splits):
            old, new = sample_splits
        if old is None or new is None:
            missing.append(f"{field}_missing")
        elif isinstance(old, SplitFingerprint) and isinstance(new, SplitFingerprint) and old.algo != new.algo:
            missing.append("split_algorithm_mismatch")
        elif old != new:
            reasons.append(f"{field}_mismatch")
        evidence.append(Evidence(
            evidence_id=f"scope-{field}", kind="comparability",
            data={
                "field": field,
                "baseline": old.model_dump(mode="json") if isinstance(old, SplitFingerprint) else old,
                "candidate": new.model_dump(mode="json") if isinstance(new, SplitFingerprint) else new,
            },
            sources=[_source(side, run, {"class_labels": "/label_names", "prediction_artifacts": "/artifacts/predictions"}.get(field, "/" + field))
                     for side, run in (("baseline", baseline), ("candidate", candidate))],
        ))
    status: ComparisonStatus = "incompatible" if reasons else "unverified" if missing else "comparable"
    checks = []
    primary = rules.primary_metric
    if status == "comparable":
        specs = {item.key: item for item in metric_specs.metrics}
        task = baseline.task if baseline.task == candidate.task else None
        if task and specs[primary].task not in {task, None}:
            primary = next((item.key for item in metric_specs.metrics if item.task == task and
                            item.key in (baseline.metrics.keys() | candidate.metrics.keys())), primary)
        measures = tuple(
            (answer_measurements(side) if isinstance(side[0], AnswerSample) else
             classification_measurements(side, digits=run.eval_protocol_version == DIGITS_PROTOCOL)) if side else {}
            for run, side in zip((baseline, candidate), rows)
        )
        definitions = [(rule.metric_key, rule.slice_key, rule) for rule in rules.rules
                       if task is None or specs[rule.metric_key].task in {task, None}]
        covered = {(metric, label) for metric, label, _ in definitions}
        if (primary, None) not in covered:
            definitions.insert(0, (primary, None, None))
            covered.add((primary, None))
        for metric in specs:
            if (metric, None) not in covered and (metric in baseline.metrics or metric in candidate.metrics
                                            or any((metric, None) in measured for measured in measures)):
                definitions.append((metric, None, None))
        if complete_slices and _scope_task(baseline) == _scope_task(candidate) == "classification" and "recall" in specs:
            slices = set(baseline.slice_metrics) | set(candidate.slice_metrics)
            slices.update(label for side in measures for metric, label in side if metric == "recall" and label)
            definitions.extend(("recall", key, None) for key in sorted(slices) if ("recall", key) not in covered)
        for metric, slice_key, rule in definitions:
            measured = tuple(side.get((metric, slice_key)) for side in measures)
            check, fact = _measurement(baseline, candidate, metric, slice_key, rule, specs[metric], metric_specs.registry_version, measured)
            checks.append(check)
            evidence.append(fact)
    return ComparisonResult(
        status=status, reasons=reasons + missing, primary_metric=primary, rule_version=rules.version,
        metric_registry_version=metric_specs.registry_version, baseline_run=baseline.run_id,
        candidate_run=candidate.run_id, checks=checks, evidence=evidence,
    )


def _measurement(baseline, candidate, metric, slice_key, rule, spec, registry_version, measures):
    side_values, supports, counts, sources, missing_sides = [], [], [], [], []
    definitions = []
    for (side, run), measured in zip((("baseline", baseline), ("candidate", candidate)), measures):
        grouped = run.slice_metrics.get(slice_key) if slice_key else None
        value = (grouped.recall if grouped else None) if slice_key else run.metrics.get(metric)
        version = (run.metric_definition_versions or {}).get(metric, spec.definition_version)
        definitions.append(version)
        if measured is not None and version == spec.definition_version:
            value = measured.value
        if value is None:
            missing_sides.append(side)
        support = measured.support if measured else (grouped.support if grouped else None) if slice_key else run.test_n
        side_values.append(value)
        supports.append(support)
        count = grouped.true_positive if grouped else None
        if measured and (slice_key or metric == "accuracy") and value is not None:
            count = int(measured.numerator)
        if not slice_key and metric == "accuracy" and value is not None and run.artifacts.predictions:
            if run.eval_protocol_version == DIGITS_PROTOCOL:
                count = round(value * run.test_n)
        counts.append(count)
        path = f"/slice_metrics/{slice_key}" if slice_key else f"/metrics/{metric}"
        sources.append(_source(side, run, path, metric if value is not None else None,
                               measured=measured is not None and version == spec.definition_version))
    reason = None
    if any(item != spec.definition_version for item in definitions) or (
        baseline.metric_registry_version != registry_version or candidate.metric_registry_version != registry_version
    ):
        reason = "metric_definition_mismatch"
    elif missing_sides:
        reason = "metric_missing"

    delta = improvement = shown_delta = None
    status = "unavailable"
    if reason is None:
        delta = side_values[1] - side_values[0]
        improvement = delta if spec.direction == "higher" else -delta
        shown_delta = delta * 100 if spec.delta_unit == "pp" else delta
        status = "observed"
        if rule:
            status = "triggered" if improvement <= -rule.regression_threshold else "clear"
    support_status = None
    if rule and rule.min_support is not None and any(value is not None for value in side_values):
        if any(count is not None and count < rule.min_support for count in supports):
            support_status = "low_support"
        elif None in supports:
            support_status = "unknown_support"
    check = Check(
        evidence_id="metric-" + digest([metric, slice_key, rule.rule_id if rule else None])[:24],
        metric=metric, definition_version=spec.definition_version, slice_key=slice_key,
        slice_label=(candidate.label_names or {}).get(slice_key) or (baseline.label_names or {}).get(slice_key),
        rule_id=rule.rule_id if rule else None, threshold=rule.regression_threshold if rule else None,
        baseline=side_values[0], candidate=side_values[1], raw_delta=delta,
        delta_display=shown_delta, delta_unit=spec.delta_unit, improvement=improvement,
        baseline_support=supports[0], candidate_support=supports[1], baseline_count=counts[0],
        candidate_count=counts[1], reason=reason, missing_sides=missing_sides, support_status=support_status,
        status=status,
        baseline_measurement=measures[0] if definitions[0] == spec.definition_version else None,
        candidate_measurement=measures[1] if definitions[1] == spec.definition_version else None,
    )
    return check, Evidence(
        evidence_id=check.evidence_id, kind="metric_delta", data=check.model_dump(mode="json"), sources=sources,
    )
