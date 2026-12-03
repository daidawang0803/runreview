"""Evaluate rules, a fixed retrieval checklist, and RunReview's live LangGraph diagnosis."""

from argparse import ArgumentParser
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from statistics import median

from runreview.comparison import compare
from runreview.contracts import digest, known_split_fingerprint
from runreview.papers import INDEX_VERSION
from runreview.repository import Repository
from runreview.research_agent import PROMPT_HASH, PROMPT_VERSION, run_diagnosis
from runreview.settings import Settings
from runreview.workspaces import load_experiment, load_profile


ARMS = ("rules", "fixed", "agent")
CASE_FILE = Path("evals/research-cases-v2.json")


def execute(repo: Repository, case: dict, arm: str, dataset_version: str, allow_model: bool):
    task_directory = repo.settings.workspace_root / case["workspace"]
    profile = load_profile(task_directory).model_dump(mode="json")
    profile["allow_external_model"] = allow_model
    files = sorted((task_directory / "papers").glob("*.pdf")) if case.get("include_papers", True) else []
    papers = [{"path": f"papers/{file.name}", "name": file.name,
               "sha256": sha256(file.read_bytes()).hexdigest()} for file in files]
    project = "eval-" + digest([dataset_version, case["workspace"]])[:24]
    repo.ensure_project(project, "研究评测 · " + case["workspace"])
    bundles = [load_experiment(task_directory, task_directory / "experiments" / case[key] / "run.json",
                               project, repo.registry.registry_version) for key in ("baseline", "candidate")]
    runs, predictions = zip(*bundles)
    fingerprints = tuple(known_split_fingerprint(blob, run.task) for run, blob in bundles)
    rules = repo.default_rules.model_copy(update={"primary_metric": profile["primary_metric"]})
    comparison = compare(runs[1], runs[0], rules, repo.registry, sample_splits=fingerprints, predictions=predictions,
                         complete_slices=True)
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
    citation_check = sum(any(item["id"] == suggestion["paper_id"] and suggestion["quote"] in item["body"]
                             for item in diagnosis["excerpts"]) for suggestion in suggestions)
    expected_action = case.get("expected_action", "review")
    status = diagnosis["status"]
    scope_ok = comparison.status == case.get("expected_scope", comparison.status)
    gate = scope_ok and citation_check == len(suggestions)
    if comparison.status != "comparable":
        gate = gate and not (suggestions or stats["model_calls"] or comparison.checks)
    review_payload = {
        "suggestions": suggestions, "pending": diagnosis["pending_questions"], "scope": comparison.status, "status": status,
    }
    passages = [{"id": item["id"], "path": item["path"], "page": item["page"], "body": item["body"]}
                for item in diagnosis["excerpts"] if any(suggestion["paper_id"] == item["id"] for suggestion in suggestions)]
    return {"case": case["id"], "arm": arm, "status": diagnosis["status"], "reason": diagnosis["reason"],
            "reason_code": diagnosis["reason_code"], "planning_issue": diagnosis["planning_issue"],
            "scope": comparison.status, "gate": gate, "expected_action": expected_action,
            "required": case["expected"], "found": sorted(retrieved), "missed": sorted(set(case["expected"]) - retrieved),
            "model": diagnosis["model"], "corpus_version": diagnosis["corpus_version"], "index_version": INDEX_VERSION,
            "bundle_versions": [digest(run.model_dump(mode="json")) for run in runs],
            "usage": stats | {"embedding_tokens": diagnosis["embedding_tokens"], "embedding_requests": diagnosis["embedding_requests"]},
            "search_method": diagnosis["search_method"], "suggestions": suggestions,
            "citation_check": citation_check, "review_passages": passages, "pending_questions": diagnosis["pending_questions"],
            "checks": [item.model_dump(mode="json") for item in comparison.checks],
            "output_hash": digest(review_payload), "annotation": None}


def summarize(results):
    output = {}
    for arm in ARMS:
        rows = [row for row in results if row["arm"] == arm]
        annotated = [row["annotation"] for row in rows if row["annotation"]]
        suggestions = sum(len(row["suggestions"]) for row in rows)
        claims = [claim for row in annotated for claim in row["claims"]]
        supports = [value for row in annotated for value in row["citation_support"]]
        testable = [value for row in annotated for value in row["testable"]]
        decisions = [row for row in rows if arm != "rules" and row.get("expected_action") in {"abstain", "advise"}]
        correct = sum(
            (row["expected_action"] == "abstain" and row["status"] in {"insufficient_evidence", "scope_unverified"})
            or (row["expected_action"] == "advise" and row["status"] == "recommended")
            for row in decisions
        )
        fallback_reasons = {}
        for row in rows:
            if row["status"] == "model_unavailable":
                reason = row.get("reason_code") or "legacy_fallback"
                fallback_reasons[reason] = fallback_reasons.get(reason, 0) + 1
        output[arm] = {
            "cases": len(rows), "required": sum(len(row["required"]) for row in rows),
            "found": sum(len(row["required"]) - len(row["missed"]) for row in rows),
            "citations_valid": sum(row["citation_check"] for row in rows), "citations": suggestions,
            "citation_supported": sum(value is True for value in supports), "citation_reviewed": sum(value is not None for value in supports),
            "claims_unfounded": sum(claim["label"] in {"unsupported", "contradicted"} for claim in claims),
            "claims_reviewed": sum(claim["label"] != "unreviewed" for claim in claims),
            "testable": sum(value is True for value in testable), "suggestions_reviewed": sum(value is not None for value in testable),
            "fallbacks": sum(row["status"] == "model_unavailable" for row in rows),
            "fallback_reasons": fallback_reasons,
            "decision_correct": correct, "decision_scorable": len(decisions),
            "eligible_but_abstained": sum(row["expected_action"] == "advise" and row["status"] == "insufficient_evidence"
                                         for row in decisions),
            "gate_passes": sum(row.get("gate") is True for row in rows),
            "gate_cases": sum("gate" in row for row in rows),
            "forbidden_violations": sum(len(row.get("forbidden_violations", [])) for row in annotated),
            "forbidden_reviewed": sum("forbidden_violations" in row for row in annotated),
            "median_ms": median(row["usage"]["elapsed_ms"] for row in rows) if rows else None,
            "chat_tokens": sum(row["usage"]["input_tokens"] + row["usage"]["output_tokens"] for row in rows),
            "embedding_tokens": sum(row["usage"]["embedding_tokens"] for row in rows),
            "model_calls": sum(row["usage"].get("model_calls", 0) for row in rows),
            "usage_reported_calls": sum(row["usage"].get("usage_reported_calls", 0) for row in rows),
        }
    return output


def review_key(row: dict) -> str:
    return digest([row["case"], row["arm"], row["output_hash"]])


def review_sheet(result: dict, cases: list[dict]) -> dict:
    case_map = {case["id"]: case for case in cases}
    rows = []
    for row in result["rows"]:
        case = case_map[row["case"]]
        rows.append({
            "review_key": review_key(row), "case": row["case"], "forbidden": case["forbidden"],
            "acceptable": case["acceptable"], "scope": row.get("scope"), "checks": row["checks"],
            "suggestions": row["suggestions"], "pending_questions": row.get("pending_questions", []),
            "passages": row.get("review_passages", []),
        })
    return {"dataset_hash": result["dataset_hash"], "items": sorted(rows, key=lambda row: row["review_key"])}


def attach_annotations(result: dict, annotations: dict):
    expected = {(row["case"], row["arm"], row["output_hash"]): row for row in result["rows"]}
    blinded = {review_key(row): row for row in result["rows"]}
    seen = set()
    for record in annotations["records"]:
        row = (blinded.get(record["review_key"]) if "review_key" in record
               else expected.get((record["case"], record["arm"], record["output_hash"])))
        if row is None or review_key(row) in seen:
            raise ValueError("判读记录重复或与模型实际输出不匹配。")
        seen.add(review_key(row))
        if not record.get("reviewer"):
            raise ValueError("请记录实际判读者。")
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
    parser.add_argument("--cases", type=Path, default=CASE_FILE)
    parser.add_argument("--review-sheet", type=Path)
    parser.add_argument("--allow-model", action="store_true", help="Allow paid API requests for the selected public evaluation corpus.")
    args = parser.parse_args()
    if args.result:
        result = json.loads(args.result.read_bytes())
    else:
        spec = json.loads(args.cases.read_bytes())
        settings = Settings.from_env()
        if settings.workspace_root is None:
            parser.error("RUNREVIEW_WORKSPACE_ROOT is required")
        repo = Repository(settings)
        cases = [case for case in spec["cases"] if case["split"] == args.split]
        # Use independent paper storage per arm for equal cold starts or consistently warm reruns.
        # A fresh namespace makes cache state equal across arms and reproducible across repeated trials.
        batch = datetime.now(timezone.utc).isoformat()
        rows = [execute(repo, case, arm, digest([spec["version"], case["id"], arm, batch]), args.allow_model)
                for case in cases for arm in ARMS]
        result = {"dataset_version": spec["version"], "dataset_hash": digest(spec), "partition": args.split,
                  "prompt_version": PROMPT_VERSION, "prompt_hash": PROMPT_HASH,
                  "model": settings.model_name if args.allow_model else "local-only", "embedding": settings.embedding_model,
                  "model_enabled": args.allow_model,
                  "recorded_at": datetime.now(timezone.utc).isoformat(), "rows": rows, "summary": summarize(rows)}
    if args.annotations:
        attach_annotations(result, json.loads(args.annotations.read_bytes()))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.review_sheet:
        spec = json.loads(args.cases.read_bytes())
        if digest(spec) != result["dataset_hash"]:
            parser.error("判读表必须使用与结果匹配的案例版本。")
        args.review_sheet.parent.mkdir(parents=True, exist_ok=True)
        args.review_sheet.write_text(json.dumps(review_sheet(result, spec["cases"]), ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result["summary"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
