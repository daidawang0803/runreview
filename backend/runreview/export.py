"""Export a completed classification evaluation to a connected research project."""

from collections.abc import Iterable, Mapping
from hashlib import sha256
from operator import index
from pathlib import Path
from tempfile import TemporaryDirectory
import tomllib

from .contracts import Prediction, Run, canonical_json, classification_measurements, read_package, split_fingerprint


def write_classification_run(
    workspace: Path | str,
    run_id: str,
    *,
    sample_ids: Iterable[str],
    y_true: Iterable[int],
    y_pred: Iterable[int],
    model: str,
    code_version: str,
    dataset_snapshot_id: str,
    eval_protocol_version: str,
    train_seed: int,
    params: dict | None = None,
    label_names: Mapping[int, str] | None = None,
    checkpoint_ref: str | None = None,
) -> Path:
    """Write one immutable run. Reuse the same sample IDs for the same evaluation split."""
    if not dataset_snapshot_id or not eval_protocol_version or not code_version:
        raise ValueError("dataset snapshot, evaluation protocol and code version are required")
    workspace = Path(workspace)
    with (workspace / "project/profile.toml").open("rb") as file:
        profile = tomllib.load(file)
    home = workspace / "experiments"
    rows = [Prediction(sample_id=key, y_true=index(truth), y_pred=index(prediction))
            for key, truth, prediction in zip(sample_ids, y_true, y_pred, strict=True)]
    rows.sort(key=lambda item: item.sample_id)
    raw = b"".join(canonical_json(row.model_dump(mode="json")) + b"\n" for row in rows)
    results = classification_measurements(rows)
    slices = {label: {"recall": item.value, "true_positive": int(item.numerator), "support": item.support}
              for (metric, label), item in results.items() if metric == "recall" and label}
    run = Run.model_validate({
        "schema_version": 1, "project_id": profile.get("project_id") or "workspace", "run_id": run_id,
        "task": "classification", "model": model, "code_version": code_version,
        "checkpoint_ref": checkpoint_ref,
        "dataset_snapshot_id": dataset_snapshot_id, "eval_protocol_version": eval_protocol_version,
        "metric_registry_version": "metrics-v1", "train_seed": train_seed, "params": params or {},
        "test_n": len(rows), "split_fingerprint": split_fingerprint(row.sample_id for row in rows),
        "metrics": {key: item.value for (key, label), item in results.items() if label is None},
        "slice_metrics": slices,
        "label_names": {f"label_{index(key)}": name for key, name in label_names.items()} if label_names else None,
        "artifacts": {"predictions": {"name": "predictions.jsonl", "sha256": sha256(raw).hexdigest()}},
    })
    manifest = canonical_json(run.model_dump(mode="json", exclude_none=True)) + b"\n"
    read_package(manifest, raw)
    destination = home / run.run_id
    with TemporaryDirectory(dir=home, prefix=".runreview-") as temporary:
        draft = Path(temporary) / run.run_id
        draft.mkdir()
        (draft / "run.json").write_bytes(manifest)
        (draft / "predictions.jsonl").write_bytes(raw)
        try:
            if destination.exists():
                raise FileExistsError(destination)
            draft.rename(destination)
        except OSError:
            if not destination.is_dir():
                raise
            old_manifest, old_predictions = destination / "run.json", destination / "predictions.jsonl"
            if not (old_manifest.is_file() and old_predictions.is_file() and
                    old_manifest.read_bytes() == manifest and old_predictions.read_bytes() == raw):
                raise FileExistsError(f"Experiment {run.run_id} already has different results. Use a new run ID.") from None
    return destination
