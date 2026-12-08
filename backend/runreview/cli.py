from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from .comparison import compare
from .contracts import Registry, RuleSet, known_split_fingerprint, read_package
from .readiness import inspect_pair
from .reporting import build_report


def load_package(directory: Path):
    attachment = directory / "predictions.jsonl"
    predictions = attachment.read_bytes() if attachment.is_file() else None
    run = read_package((directory / "run.json").read_bytes(), predictions)
    return run, known_split_fingerprint(predictions, run.task), predictions


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="runreview")
    commands = parser.add_subparsers(dest="command", required=True)
    review = commands.add_parser("compare")
    validate = commands.add_parser("validate", help="Check whether two exported runs can be compared.")
    workspace = commands.add_parser("workspace-init", help="Initialize the three research folders.")
    workspace.add_argument("directory", type=Path)
    sync = commands.add_parser("mlflow-export", help="Publish a completed MLflow run to a workspace.")
    sync.add_argument("tracking_uri")
    sync.add_argument("run_id")
    sync.add_argument("experiments", type=Path)
    for pair in (review, validate):
        pair.add_argument("baseline", type=Path)
        pair.add_argument("candidate", type=Path)
        pair.add_argument("--rules", type=Path, default=Path("config/default-rules.json"))
        pair.add_argument("--registry", type=Path, default=Path("config/metrics-v1.json"))
    review.add_argument("--format", choices=["json", "text"], default="json")
    args = parser.parse_args(argv)
    try:
        if args.command == "workspace-init":
            from .workspaces import init_workspace

            profile = init_workspace(args.directory)
            print(f"{profile.name}: {args.directory.resolve()}")
            return 0
        if args.command == "mlflow-export":
            from .mlflow_bridge import export_completed

            print(export_completed(args.tracking_uri, args.run_id, args.experiments))
            return 0
        baseline, baseline_split, baseline_preds = load_package(args.baseline)
        candidate, candidate_split, candidate_preds = load_package(args.candidate)
        rules = RuleSet.model_validate_json(args.rules.read_bytes())
        registry = Registry.model_validate_json(args.registry.read_bytes())
        if args.command == "validate":
            check = inspect_pair(baseline, candidate, rules, registry,
                                 splits=(baseline_split, candidate_split), predictions=(baseline_preds, candidate_preds))
            print(json.dumps(check, ensure_ascii=False, indent=2))
            return 0 if check["status"] == "comparable" else 1
        result = compare(candidate, baseline, rules, registry, sample_splits=(baseline_split, candidate_split),
                         predictions=(baseline_preds, candidate_preds))
        report = build_report(result, inputs=(baseline, candidate), registry=registry)
    except (OSError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 2

    if args.format == "json":
        print(json.dumps(
            {"report": report.model_dump(mode="json"), "evidence": [fact.model_dump(mode="json") for fact in result.evidence]},
            ensure_ascii=False, indent=2,
        ))
    else:
        print(f"{report.baseline_run} → {report.candidate_run} · {report.summary}")
        for item in report.findings:
            print(f"- {item.message} [{', '.join(item.evidence_ids)}]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
