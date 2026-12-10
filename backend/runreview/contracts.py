from __future__ import annotations

from collections import Counter
from decimal import Decimal
from hashlib import sha256
import json
from typing import Annotated, Iterable, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, JsonValue, StringConstraints, model_validator

JsonObject = dict[str, JsonValue]
Key = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}$")]
Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
Count = Annotated[int, Field(strict=True, ge=0)]
SPLIT_ALGORITHM = "sha256-json-v1"
DIGITS_PROTOCOL = "digits-classification-v1"
METRIC_TOLERANCE = Decimal("0.00000001")
MAX_MANIFEST_BYTES = 128 * 1024
MAX_PREDICTION_BYTES = 2 * 1024 * 1024


def reject_boolean(value: object) -> object:
    if isinstance(value, bool):
        raise ValueError("expected a number")
    return value


Number = Annotated[Decimal, BeforeValidator(reject_boolean), Field(allow_inf_nan=False)]
Ratio = Annotated[Number, Field(ge=0, le=1)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SplitFingerprint(Contract):
    algo: Key
    digest: Digest


class Artifact(Contract):
    name: Literal["predictions.jsonl"]
    sha256: Digest


class Artifacts(Contract):
    predictions: Artifact | None = None


class Slice(Contract):
    recall: Ratio | None = None
    support: Count | None = None
    true_positive: Count | None = None

    @model_validator(mode="after")
    def check_counts(self) -> Slice:
        if self.support == 0 and self.recall is not None:
            raise ValueError("recall is unavailable for zero support")
        if self.true_positive is not None:
            if self.support is None or self.true_positive > self.support:
                raise ValueError("true_positive needs support and cannot exceed it")
            if self.support and self.recall is not None:
                if abs(self.recall - Decimal(self.true_positive) / self.support) > METRIC_TOLERANCE:
                    raise ValueError("recall does not agree with the supplied counts")
        return self


class ArchitectureNode(Contract):
    id: Key
    label: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    kind: Literal["input", "preprocessing", "model", "aggregation", "output"]
    parameter_keys: list[Key] = Field(default_factory=list, max_length=20)


class ArchitectureEdge(Contract):
    source: Key
    target: Key


class Architecture(Contract):
    nodes: list[ArchitectureNode] = Field(min_length=1, max_length=16)
    edges: list[ArchitectureEdge] = Field(max_length=32)

    @model_validator(mode="after")
    def validate_graph(self) -> Architecture:
        ids = {node.id for node in self.nodes}
        links = {(edge.source, edge.target) for edge in self.edges}
        if len(ids) != len(self.nodes) or len(links) != len(self.edges):
            raise ValueError("architecture needs unique node IDs and edges")
        if any(source not in ids or target not in ids for source, target in links):
            raise ValueError("architecture edges need declared endpoints")
        remaining = ids.copy()
        while remaining:
            roots = remaining - {target for source, target in links if source in remaining}
            if not roots:
                raise ValueError("architecture must be acyclic")
            remaining -= roots
        return self


class Run(Contract):
    schema_version: Literal[1]
    project_id: Key
    run_id: Key
    model: Key
    code_version: Key
    checkpoint_ref: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=800)] | None = None
    dataset_snapshot_id: Key | None = None
    split_fingerprint: SplitFingerprint | None = None
    eval_protocol_version: Key | None = None
    metric_registry_version: Key
    test_n: Annotated[int, Field(strict=True, gt=0)]
    train_seed: Count
    params: JsonObject = Field(default_factory=dict)
    metrics: dict[Key, Number]
    slice_metrics: dict[Key, Slice] = Field(default_factory=dict)
    artifacts: Artifacts = Field(default_factory=Artifacts)
    architecture: Architecture | None = None
    task: Key | None = None
    reproduces: Key | None = None
    metric_definition_versions: dict[Key, Key] | None = None
    label_names: dict[Key, Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]] | None = None

    @model_validator(mode="after")
    def validate_measurements(self) -> Run:
        if self.label_names and any(not key.startswith("label_") or not key[6:].isascii() or not key[6:].isdigit()
                                    for key in self.label_names):
            raise ValueError("label_names must use label_<integer> keys")
        for key in ("accuracy", "macro_f1", "weighted_f1", "precision", "recall", "faithfulness", "hallucination_rate"):
            if key in self.metrics and not 0 <= self.metrics[key] <= 1:
                raise ValueError(f"{key} must be a ratio between zero and one")
        if "rmse" in self.metrics and self.metrics["rmse"] < 0:
            raise ValueError("rmse must be nonnegative")
        if any(value.support is not None and value.support > self.test_n for value in self.slice_metrics.values()):
            raise ValueError("slice support cannot exceed test_n")
        return self


class Prediction(Contract):
    sample_id: Annotated[str, StringConstraints(min_length=1, max_length=160)]
    y_true: Count
    y_pred: Count


class AnswerClaim(Contract):
    text: Annotated[str, StringConstraints(min_length=1, max_length=1500)]
    context_supported: bool | None
    adjudication: Literal["supported", "unsupported", "contradicted"] | None
    context_ref: Annotated[str, StringConstraints(max_length=500)] = ""


class AnswerSample(Contract):
    sample_id: Annotated[str, StringConstraints(min_length=1, max_length=160)]
    question: Annotated[str, StringConstraints(min_length=1, max_length=600)]
    claims: Annotated[list[AnswerClaim], Field(max_length=25)]


class MetricSpec(Contract):
    key: Key
    definition_version: Key
    direction: Literal["higher", "lower"]
    unit: Literal["ratio", "target_units"]
    delta_unit: Literal["pp", "target_units"]
    name: str = ""
    formula: str = ""
    aggregation: str = ""
    observation_unit: str = ""
    range_description: str = ""
    source: str = ""
    task: Key | None = None


class Measurement(Contract):
    numerator: Number
    denominator: Count
    support: Count

    @property
    def value(self) -> Decimal | None:
        return self.numerator / self.denominator if self.denominator else None


def answer_measurements(rows: list[AnswerSample]) -> dict[tuple[str, str | None], Measurement]:
    claims = [claim for row in rows for claim in row.claims]
    context = [claim.context_supported for claim in claims if claim.context_supported is not None]
    adjudicated = [claim.adjudication for claim in claims if claim.adjudication is not None]
    return {
        ("faithfulness", None): Measurement(numerator=sum(context), denominator=len(context), support=len(rows)),
        ("hallucination_rate", None): Measurement(numerator=sum(item in {"unsupported", "contradicted"} for item in adjudicated),
                                                  denominator=len(adjudicated), support=len(rows)),
    }


class Registry(Contract):
    registry_version: Key
    metrics: list[MetricSpec]

    @model_validator(mode="after")
    def unique_metrics(self) -> Registry:
        if len({spec.key for spec in self.metrics}) != len(self.metrics):
            raise ValueError("metric keys must be unique")
        return self


class Rule(Contract):
    rule_id: Key
    metric_key: Key
    slice_key: Key | None = None
    regression_threshold: Annotated[Number, Field(gt=0)]
    min_support: Count | None = None


class RuleSet(Contract):
    version: Key
    primary_metric: Key
    rules: Annotated[list[Rule], Field(max_length=40)]

    @model_validator(mode="after")
    def unique_rules(self) -> RuleSet:
        if len({rule.rule_id for rule in self.rules}) != len(self.rules):
            raise ValueError("rule IDs must be unique")
        return self

    def validate_registry(self, registry: Registry) -> None:
        metrics = {spec.key: spec for spec in registry.metrics}
        if self.primary_metric not in metrics:
            raise ValueError("unknown primary metric")
        for rule in self.rules:
            spec = metrics.get(rule.metric_key)
            if spec is None or (rule.slice_key is not None and rule.metric_key != "recall"):
                raise ValueError(f"unsupported metric or slice in {rule.rule_id}")
            if spec.unit == "ratio" and rule.regression_threshold > 1:
                raise ValueError(f"ratio threshold exceeds one in {rule.rule_id}")


def canonical_json(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def digest(value: object) -> str:
    return sha256(canonical_json(value)).hexdigest()


def split_fingerprint(sample_ids: Iterable[str]) -> SplitFingerprint:
    ids = sorted(sample_ids)
    if not ids or any(not value for value in ids) or len(ids) != len(set(ids)):
        raise ValueError("split must have nonempty and unique sample IDs")
    return SplitFingerprint(algo=SPLIT_ALGORITHM, digest=digest(ids))


def classification_measurements(rows: list[Prediction], *, digits=False) -> dict[tuple[str, str | None], Measurement]:
    if not rows:
        raise ValueError("classification predictions are empty")
    if digits and any(row.y_true > 9 or row.y_pred > 9 for row in rows):
        raise ValueError("digits predictions require labels from 0 to 9")
    actual = Counter(row.y_true for row in rows)
    predicted = Counter(row.y_pred for row in rows)
    correct = Counter(row.y_true for row in rows if row.y_true == row.y_pred)
    labels = list(range(10)) if digits else sorted(actual.keys() | predicted.keys())
    result = {}
    totals = dict.fromkeys(("precision", "recall", "macro_f1", "weighted_f1"), Decimal(0))
    for label in labels:
        tp, support, predictions = correct[label], actual[label], predicted[label]
        part = {"precision": (tp, predictions), "recall": (tp, support), "f1": (2 * tp, support + predictions)}
        for metric, (numerator, denominator) in part.items():
            result[metric, f"label_{label}"] = Measurement(numerator=numerator, denominator=denominator, support=support)
        totals["precision"] += result["precision", f"label_{label}"].value or Decimal(0)
        totals["recall"] += result["recall", f"label_{label}"].value or Decimal(0)
        f1 = result["f1", f"label_{label}"].value or Decimal(0)
        totals["macro_f1"] += f1
        totals["weighted_f1"] += f1 * support
    for metric, numerator in totals.items():
        result[metric, None] = Measurement(numerator=numerator,
            denominator=len(rows) if metric == "weighted_f1" else len(labels), support=len(rows))
    result["accuracy", None] = Measurement(numerator=sum(correct.values()), denominator=len(rows), support=len(rows))
    return result


def prediction_metrics(rows: list[Prediction]) -> tuple[dict[str, Decimal], dict[str, Slice]]:
    measured = classification_measurements(rows, digits=True)
    metrics = {metric: measured[metric, None].value for metric in ("accuracy", "macro_f1")}
    slices = {label: Slice(support=item.support, true_positive=int(item.numerator), recall=item.value)
              for (metric, label), item in measured.items() if label is not None and metric == "recall"}
    return metrics, slices


def read_package(manifest: bytes, predictions: bytes | None = None) -> Run:
    if len(manifest) > MAX_MANIFEST_BYTES:
        raise ValueError("run.json exceeds the import limit")
    run = Run.model_validate_json(manifest)
    reference = run.artifacts.predictions
    if reference is None and predictions is None:
        return run
    if reference is None or predictions is None:
        raise ValueError("prediction reference and uploaded file must be supplied together")
    if len(predictions) > MAX_PREDICTION_BYTES or sha256(predictions).hexdigest() != reference.sha256:
        raise ValueError("prediction artifact size or checksum did not match")
    shape = AnswerSample if run.task == "qa" else Prediction
    rows = [shape.model_validate_json(line) for line in predictions.splitlines()]
    computed_split = split_fingerprint(row.sample_id for row in rows)
    if len(rows) != run.test_n:
        raise ValueError("prediction count does not match test_n")
    if run.split_fingerprint and run.split_fingerprint.algo == SPLIT_ALGORITHM:
        if run.split_fingerprint != computed_split:
            raise ValueError("split fingerprint did not match prediction IDs")
    if run.task == "qa":
        for (metric, _), measurement in answer_measurements(rows).items():
            if metric in run.metrics and (measurement.value is None or abs(run.metrics[metric] - measurement.value) > METRIC_TOLERANCE):
                raise ValueError(f"{metric} does not match adjudicated answer claims")
        return run
    if run.eval_protocol_version != DIGITS_PROTOCOL and run.task != "classification":
        return run

    measures = classification_measurements(rows, digits=run.eval_protocol_version == DIGITS_PROTOCOL)
    metrics = {metric: item.value for (metric, label), item in measures.items() if label is None}
    for key in run.metrics.keys() & metrics.keys():
        if abs(run.metrics[key] - metrics[key]) > METRIC_TOLERANCE:
            raise ValueError(f"{key} does not match the prediction artifact")
    for key, reported in run.slice_metrics.items():
        expected = measures.get(("recall", key))
        if expected is None:
            raise ValueError(f"unknown classification slice {key}")
        for field, recomputed in (("support", expected.support), ("true_positive", expected.numerator), ("recall", expected.value)):
            observed = getattr(reported, field)
            if observed is not None and (recomputed is None or abs(observed - recomputed) > METRIC_TOLERANCE):
                raise ValueError(f"{key}.{field} does not match the prediction artifact")
    return run


def known_split_fingerprint(predictions: bytes | None, task: str | None = None) -> SplitFingerprint | None:
    if predictions is None:
        return None
    shape = AnswerSample if task == "qa" else Prediction
    return split_fingerprint(shape.model_validate_json(line).sample_id for line in predictions.splitlines())
