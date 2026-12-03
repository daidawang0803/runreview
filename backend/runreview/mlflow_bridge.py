"""Record training output and publish a completed RunReview bundle from MLflow."""

from __future__ import annotations

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from .contracts import MAX_MANIFEST_BYTES, MAX_PREDICTION_BYTES, read_package


def publish_artifacts(destination: Path, manifest: bytes, predictions: bytes | None) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    inputs = [("predictions.jsonl", predictions)] if predictions is not None else []
    for name, content in [*inputs, ("run.json", manifest)]:
        output = destination / name
        temp = destination / f".{name}.{uuid4().hex}.tmp"
        try:
            temp.write_bytes(content)
            os.replace(temp, output)
        finally:
            temp.unlink(missing_ok=True)


def record_package(manifest: bytes, predictions: bytes | None) -> str:
    import mlflow

    run = read_package(manifest, predictions)
    active = mlflow.active_run()
    if active is None:
        raise ValueError("需要一个活跃的 MLflow run")
    mlflow.log_metrics({key: float(value) for key, value in run.metrics.items()})
    mlflow.set_tags({
        "runreview.run_id": run.run_id,
        "runreview.eval_protocol": run.eval_protocol_version or "",
        "runreview.dataset_snapshot": run.dataset_snapshot_id or "",
        "runreview.split_fingerprint": run.split_fingerprint.digest if run.split_fingerprint else "",
    })
    with TemporaryDirectory() as directory:
        path = Path(directory)
        publish_artifacts(path, manifest, predictions)
        mlflow.log_artifacts(str(path), artifact_path="runreview")
    return active.info.run_id


def export_completed(tracking_uri: str, mlflow_run_id: str, experiments: Path) -> Path:
    from mlflow import MlflowClient

    client = MlflowClient(tracking_uri)
    run = client.get_run(mlflow_run_id)
    if run.info.status != "FINISHED":
        raise ValueError("只同步已完成的 MLflow run")
    with TemporaryDirectory() as directory:
        files = {entry.path for entry in client.list_artifacts(mlflow_run_id, "runreview")}
        manifest_path = Path(client.download_artifacts(mlflow_run_id, "runreview/run.json", directory))
        with manifest_path.open("rb") as handle:
            manifest = handle.read(MAX_MANIFEST_BYTES + 1)
        predictions = None
        if "runreview/predictions.jsonl" in files:
            attachment = Path(client.download_artifacts(mlflow_run_id, "runreview/predictions.jsonl", directory))
            with attachment.open("rb") as handle:
                predictions = handle.read(MAX_PREDICTION_BYTES + 1)
        bundle = read_package(manifest, predictions)
        path = experiments / bundle.run_id
        publish_artifacts(path, manifest, predictions)
        return path
