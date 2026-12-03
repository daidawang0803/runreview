"""Train small public examples and import them into a running RunReview database."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import sklearn
from sklearn.datasets import load_diabetes, load_digits, load_wine
from sklearn.ensemble import RandomForestRegressor
from sklearn.metrics import accuracy_score, f1_score, root_mean_squared_error
from sklearn.model_selection import train_test_split

from generate_digits import export, forest
from runreview.contracts import Architecture, RuleSet, Run, read_package, split_fingerprint
from runreview.repository import Repository
from runreview.settings import Settings


def forest_graph(features: str, output: str, *, regression: bool = False) -> Architecture:
    nodes = [
        {"id": "features", "label": features, "kind": "input"},
        {"id": "trees", "label": "回归树集成" if regression else "分类树集成", "kind": "model",
         "parameter_keys": ["max_depth", "min_samples_leaf", "n_estimators", "train_seed"]},
        {"id": "ensemble", "label": "平均树预测" if regression else "平均各树的类别概率", "kind": "aggregation"},
        {"id": "prediction", "label": output, "kind": "output"},
    ]
    edges = [{"source": left["id"], "target": right["id"]} for left, right in zip(nodes, nodes[1:])]
    return Architecture.model_validate({"nodes": nodes, "edges": edges})


def digits(repo: Repository, live_report: bool):
    repo.ensure_project("digits", "Digits 分类复盘")
    data = load_digits()
    snapshot = "digits-" + sha256(data.data.astype("uint8").tobytes() + data.target.astype("uint8").tobytes()).hexdigest()
    graph = forest_graph("8 × 8 灰度像素", "输出数字类别")
    ids = []
    with TemporaryDirectory() as directory:
        for kind, leaf in (("leaf5", 5), ("full", 1)):
            run_id = f"forest-{kind}-arch"
            export(Path(directory), data, snapshot, run_id, "random_forest", forest(None, leaf),
                   {"max_depth": None, "min_samples_leaf": leaf}, 42, "digits", graph)
            path = Path(directory) / run_id
            predictions = (path / "predictions.jsonl").read_bytes()
            run = read_package((path / "run.json").read_bytes(), predictions)
            ids.append(repo.store_run("digits", run, predictions)[0])
    review_id, _ = repo.create_review("digits", *ids, provider_override=None if live_report else "off")
    return review_id


def small_project(repo: Repository, project: str, *, regression: bool):
    metric = "rmse" if regression else "accuracy"
    name = "Diabetes 回归复盘" if regression else "Wine 分类复盘"
    config = [{"rule_id": f"{metric}-drop", "metric_key": metric, "regression_threshold": 1 if regression else 0.02}]
    if not regression:
        config.append({"rule_id": "macro-f1-drop", "metric_key": "macro_f1", "regression_threshold": 0.02})
        config.extend({"rule_id": f"class-{k}", "metric_key": "recall", "slice_key": f"label_{k}",
                       "regression_threshold": 0.05, "min_support": 20} for k in range(3))
    repo.ensure_project(project, name, RuleSet.model_validate({"version": "v1", "primary_metric": metric, "rules": config}))
    data = load_diabetes() if regression else load_wine()
    train, test = train_test_split(np.arange(len(data.target)), test_size=0.3, random_state=42,
                                   stratify=None if regression else data.target)
    snapshot = sha256(data.data.tobytes() + data.target.tobytes()).hexdigest()
    split = split_fingerprint(f"{project}-{i:04}" for i in test)
    graph = forest_graph("10 项标准化特征" if regression else "13 项理化特征",
                         "输出疾病进展评分" if regression else "输出葡萄酒类别", regression=regression)
    ids = []
    for leaf in (1, 8):
        model = RandomForestRegressor(n_estimators=64, min_samples_leaf=leaf, random_state=42, n_jobs=1) if regression else forest(None, leaf)
        model.fit(data.data[train], data.target[train])
        expected = data.target[test]
        predicted = model.predict(data.data[test])
        slices = {}
        if regression:
            metrics = {"rmse": root_mean_squared_error(expected, predicted)}
        else:
            metrics = {"accuracy": accuracy_score(expected, predicted), "macro_f1": f1_score(expected, predicted, average="macro")}
            for label in map(int, np.unique(expected)):
                support = int(np.count_nonzero(expected == label))
                correct = int(np.count_nonzero((expected == label) & (predicted == label)))
                slices[f"label_{label}"] = {"recall": correct / support, "support": support, "true_positive": correct}
        run = Run.model_validate({
            "schema_version": 1, "project_id": project, "run_id": f"forest-leaf{leaf}",
            "model": "random_forest_regressor" if regression else "random_forest",
            "code_version": f"{project}-demo-v1.sklearn-{sklearn.__version__}", "dataset_snapshot_id": f"{project}-{snapshot}",
            "split_fingerprint": split, "eval_protocol_version": f"{project}-demo-v1", "metric_registry_version": "metrics-v1",
            "test_n": len(test), "train_seed": 42, "params": {"min_samples_leaf": leaf, "n_estimators": 64},
            "metrics": metrics, "slice_metrics": slices, "architecture": graph,
        })
        ids.append(repo.store_run(project, run, None)[0])
    review_id, _ = repo.create_review(project, *ids, provider_override="off")
    return review_id


def main():
    parser = ArgumentParser()
    parser.add_argument("--live-report", action="store_true", help="Allow the configured model for the public Digits report.")
    args = parser.parse_args()
    settings = Settings.from_env()
    if args.live_report and settings.model_provider != "openai":
        parser.error("configure a real model before requesting a live report")
    repo = Repository(settings)
    try:
        print("digits", digits(repo, args.live_report))
        print("wine", small_project(repo, "wine", regression=False))
        print("diabetes", small_project(repo, "diabetes", regression=True))
    finally:
        repo.engine.dispose()


if __name__ == "__main__":
    main()
