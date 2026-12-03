"""Generate repeatable experiment bundles using public scikit-learn digits data."""

from argparse import ArgumentParser
from contextlib import nullcontext
from hashlib import sha256
from pathlib import Path

import numpy as np
import sklearn
from sklearn.datasets import load_digits
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, f1_score
from sklearn.model_selection import train_test_split
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from runreview.contracts import (
    DIGITS_PROTOCOL, Prediction, Run, canonical_json, prediction_metrics, read_package, split_fingerprint,
)


def forest(depth: int | None, min_leaf: int = 1, *, estimators=64):
    return RandomForestClassifier(n_estimators=estimators, max_depth=depth, min_samples_leaf=min_leaf,
                                  max_features="sqrt", random_state=42, n_jobs=1)


def logistic(regularization: float):
    return make_pipeline(StandardScaler(), LogisticRegression(C=regularization, max_iter=600, random_state=42))


def make_bundle(dataset, snapshot, run_id, model_name, model, params, split_seed, project_id, architecture=None, reproduces=None):
    train, test = train_test_split(
        np.arange(len(dataset.target)), test_size=0.25, stratify=dataset.target, random_state=split_seed,
    )
    model.fit(dataset.data[train], dataset.target[train])
    estimated = model.predict(dataset.data[test])
    rows = [
        Prediction(sample_id=f"digits-{index:04}", y_true=int(label), y_pred=int(guess))
        for index, label, guess in sorted(zip(test, dataset.target[test], estimated))
    ]
    payload = b"".join(canonical_json(row.model_dump(mode="json")) + b"\n" for row in rows)
    metrics, slices = prediction_metrics(rows)
    assert abs(float(metrics["accuracy"]) - accuracy_score(dataset.target[test], estimated)) < 1e-10
    assert abs(float(metrics["macro_f1"]) - f1_score(dataset.target[test], estimated, average="macro")) < 1e-10
    run = Run.model_validate({
        "schema_version": 1, "project_id": project_id, "run_id": run_id, "model": model_name,
        "code_version": f"digits-demo-v1.sklearn-{sklearn.__version__}",
        "dataset_snapshot_id": snapshot,
        "split_fingerprint": split_fingerprint(row.sample_id for row in rows),
        "eval_protocol_version": DIGITS_PROTOCOL, "metric_registry_version": "metrics-v1",
        "test_n": len(rows), "train_seed": 42, "params": params, "metrics": metrics, "slice_metrics": slices,
        "artifacts": {"predictions": {"name": "predictions.jsonl", "sha256": sha256(payload).hexdigest()}},
        "architecture": architecture,
        "reproduces": reproduces,
    })
    manifest = canonical_json(run.model_dump(mode="json", exclude={"reproduces"} if reproduces is None else set())) + b"\n"
    read_package(manifest, payload)
    print(f"{run_id}: accuracy={metrics['accuracy']:.4%}, n={len(rows)}, split={run.split_fingerprint.digest[:12]}")
    return manifest, payload


def export(out, dataset, snapshot, run_id, model_name, model, params, split_seed, project_id, architecture=None, *, tracking_uri=None, reproduces=None):
    from runreview.mlflow_bridge import export_completed, publish_artifacts, record_package

    if tracking_uri:
        import mlflow

        mlflow.set_tracking_uri(tracking_uri)
        mlflow.sklearn.autolog(log_models=False, log_datasets=False, silent=True)
        scope = mlflow.start_run(run_name=run_id)
    else:
        scope = nullcontext()
    with scope:
        manifest, predictions = make_bundle(dataset, snapshot, run_id, model_name, model, params, split_seed,
                                            project_id, architecture, reproduces)
        tracked_id = record_package(manifest, predictions) if tracking_uri else None
    if tracked_id:
        export_completed(tracking_uri, tracked_id, out)
    else:
        publish_artifacts(out / run_id, manifest, predictions)


def main():
    parser = ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path("artifacts/digits"))
    parser.add_argument("--project", default="digits")
    parser.add_argument("--tracking-uri", help="MLflow URI. Record each fit and sync completed runs to --output.")
    parser.add_argument("--only", action="append", help="Export only the named run, repeat for multiple runs.")
    args = parser.parse_args()
    dataset = load_digits()
    snapshot = "digits-" + sha256(
        dataset.data.astype("uint8").tobytes() + dataset.target.astype("uint8").tobytes()
    ).hexdigest()
    for run_id, model_name, model, params, split_seed in (
        ("forest-shallow", "random_forest", forest(5), {"max_depth": 5, "min_samples_leaf": 1}, 42),
        ("forest-full", "random_forest", forest(None), {"max_depth": None, "min_samples_leaf": 1}, 42),
        ("forest-leaf5", "random_forest", forest(None, 5), {"max_depth": None, "min_samples_leaf": 5}, 42),
        ("logistic-c01", "scaled_logistic", logistic(0.1), {"C": 0.1}, 42),
        ("logistic-c1", "scaled_logistic", logistic(1), {"C": 1}, 42),
        ("forest-other-split", "random_forest", forest(None), {"max_depth": None, "min_samples_leaf": 1}, 314),
    ):
        if not args.only or run_id in args.only:
            export(args.output, dataset, snapshot, run_id, model_name, model, params, split_seed, args.project,
                   tracking_uri=args.tracking_uri)
    if args.only and "forest-paper-rf" in args.only:
        export(args.output, dataset, snapshot, "forest-paper-rf", "random_forest", forest(None, estimators=300),
               {"n_estimators": 300, "max_depth": None, "max_features": "sqrt", "min_samples_leaf": 1}, 42,
               args.project, tracking_uri=args.tracking_uri, reproduces="syed-rf-clean")


if __name__ == "__main__":
    main()
