"""Evaluate rules, a fixed retrieval checklist, and RunReview's live LangGraph diagnosis."""

from argparse import ArgumentParser
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from statistics import median

from runreview.cli import load_package
from runreview.comparison import compare
from runreview.contracts import digest
from runreview.papers import INDEX_VERSION
from runreview.repository import Repository
from runreview.research_agent import PROMPT_VERSION, run_diagnosis
from runreview.settings import Settings
from runreview.workspaces import load_profile


ARMS = ("rules", "fixed", "agent")
CASE_FILE = Path("evals/research-cases-v1.json")


def execute(repo: Repository, case: dict, arm: str, dataset_version: str):
    task_directory = repo.settings.workspace_root / case["workspace"]
    profile = load_profile(task_directory).model_dump(mode="json")
    files = sorted((task_directory / "papers").glob("*.pdf"))
    papers = [{"path": f"papers/{file.name}", "name": file.name,
               "sha256": sha256(file.read_bytes()).hexdigest()} for file in files]
    project = "eval-" + digest([dataset_version, case["workspace"]])[:24]
    repo.ensure_project(project, "研究评测 · " + case["workspace"])
    bundles = [load_package(task_directory / "experiments" / case[key]) for key in ("baseline", "candidate")]
    runs, fingerprints, predictions = zip(*bundles)
    runs = tuple(run.model_copy(update={"project_id": project}) for run in runs)
    rules = repo.default_rules.model_copy(update={"primary_metric": profile["primary_metric"]})
    comparison = compare(runs[1], runs[0], rules, repo.registry, sample_splits=fingerprints, predictions=predictions)
    snapshot = {"profile": repo.settings.profile(), "workspace": profile, "research": {
        "directory": case["workspace"], "papers": papers, "embedding_model": repo.settings.embedding_model,
    }}
    calls = {"tool": 0, "model": 0}

    def reserve(kind):
        calls[kind] += 1
        return calls[kind] <= 4

    diagnosis, stats = run_diagnosis(repo, comparison, runs, predictions, snapshot, reserve, project_id=project, strategy=arm)
    retrieved = {item["id"] for item in diagnosis["facts"]}
    retrieved.update(item.evidence_id for item in comparison.evidence if item.kind == "comparability")
    retrieved.update(item["metric"] + (":" + item["slice_key"] if item["slice_key"] else "")
                     for fact in diagnosis["facts"] if fact["kind"] == "metric" for item in [fact["data"]])
    retrieved.update("paper:" + Path(item["path"]).name for item in diagnosis["excerpts"])
    suggestions = diagnosis["suggestions"]
    return {"case": case["id"], "arm": arm, "status": diagnosis["status"], "reason": diagnosis["reason"],
            "required": case["expected"], "found": sorted(retrieved), "missed": sorted(set(case["expected"]) - retrieved),
            "model": diagnosis["model"], "corpus_version": diagnosis["corpus_version"], "index_version": INDEX_VERSION,
            "bundle_versions": [digest(run.model_dump(mode="json")) for run in runs],
            "usage": stats | {"embedding_tokens": diagnosis["embedding_tokens"]},
            "search_method": diagnosis["search_method"], "suggestions": suggestions,
            "citation_check": sum(any(item["id"] == suggestion["paper_id"] and suggestion["quote"] in item["body"]
                                      for item in diagnosis["excerpts"]) for suggestion in suggestions),
            "checks": [item.model_dump(mode="json") for item in comparison.checks],
            "output_hash": digest(suggestions), "annotation": None}


def summarize(results):
    output = {}
    for arm in ARMS:
        rows = [row for row in results if row["arm"] == arm]
        annotated = [row["annotation"] for row in rows if row["annotation"]]
        suggestions = sum(len(row["suggestions"]) for row in rows)
        claims = [claim for row in annotated for claim in row["claims"]]
        supports = [value for row in annotated for value in row["citation_support"]]
        testable = [value for row in annotated for value in row["testable"]]
        output[arm] = {
            "cases": len(rows), "required": sum(len(row["required"]) for row in rows),
            "found": sum(len(row["required"]) - len(row["missed"]) for row in rows),
            "citations_valid": sum(row["citation_check"] for row in rows), "citations": suggestions,
            "citation_supported": sum(value is True for value in supports), "citation_reviewed": sum(value is not None for value in supports),
            "claims_unfounded": sum(claim["label"] in {"unsupported", "contradicted"} for claim in claims),
            "claims_reviewed": sum(claim["label"] != "unreviewed" for claim in claims),
            "testable": sum(value is True for value in testable), "suggestions_reviewed": sum(value is not None for value in testable),
            "fallbacks": sum(row["status"] == "model_unavailable" for row in rows),
            "median_ms": median(row["usage"]["elapsed_ms"] for row in rows) if rows else None,
            "chat_tokens": sum(row["usage"]["input_tokens"] + row["usage"]["output_tokens"] for row in rows),
            "embedding_tokens": sum(row["usage"]["embedding_tokens"] for row in rows),
        }
    return output


def attach_annotations(result: dict, annotations: dict):
    expected = {(row["case"], row["arm"], row["output_hash"]): row for row in result["rows"]}
    for record in annotations["records"]:
        key = record["case"], record["arm"], record["output_hash"]
        if key not in expected:
            raise ValueError(f"判读记录与模型实际输出不匹配: {key[:2]}")
        row = expected[key]
        if any(len(record[field]) != len(row["suggestions"]) for field in ("citation_support", "testable")):
            raise ValueError("引文支持和可验证性需和建议逐条对应")
        row["annotation"] = record
    result["annotation_version"] = annotations["version"]
    result["summary"] = summarize(result["rows"])


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=("development", "holdout"), default="development")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--result", type=Path, help="Read an existing run without sending new API requests.")
    parser.add_argument("--annotations", type=Path)
    args = parser.parse_args()
    if args.result:
        result = json.loads(args.result.read_bytes())
    else:
        spec = json.loads(CASE_FILE.read_bytes())
        settings = Settings.from_env()
        if settings.workspace_root is None:
            parser.error("RUNREVIEW_WORKSPACE_ROOT is required")
        repo = Repository(settings)
        cases = [case for case in spec["cases"] if case["split"] == args.split]
        # Use independent paper storage per arm for equal cold starts or consistently warm reruns.
        rows = [execute(repo, case, arm, spec["version"] + "-" + arm) for case in cases for arm in ARMS]
        result = {"dataset_version": spec["version"], "dataset_hash": digest(spec), "partition": args.split,
                  "prompt_version": PROMPT_VERSION, "model": settings.model_name, "embedding": settings.embedding_model,
                  "recorded_at": datetime.now(timezone.utc).isoformat(), "rows": rows, "summary": summarize(rows)}
    if args.annotations:
        attach_annotations(result, json.loads(args.annotations.read_bytes()))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result["summary"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
