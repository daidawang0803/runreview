"""Score the same cases and evidence under rules, a checklist, and an agent."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
from statistics import median
from time import perf_counter_ns

from runreview.agent import FakeProvider, Investigation, MAX_CALLS, OpenAIProvider, Toolbox, fixed_checklist, investigate
from runreview.comparison import compare
from runreview.contracts import Registry, RuleSet, Run
from runreview.reporting import build_report
from runreview.settings import Settings

ROOT = Path(__file__).resolve().parents[1]


def trial(fixture, case, rules, registry, arm, provider, reserve):
    started = perf_counter_ns()
    baseline = Run.model_validate(fixture | case.get("baseline", {}) | {"run_id": case["id"] + "-base"})
    candidate = Run.model_validate(fixture | case.get("candidate", {}) | {"run_id": case["id"] + "-candidate"})
    comparison = compare(candidate, baseline, rules, registry)
    box = Toolbox(comparison, baseline, candidate)
    result = Investigation()
    if arm == "fixed_checklist":
        result = fixed_checklist(box)
    elif arm == "agent":
        result = investigate(box, provider, reserve)
    report = build_report(
        comparison, result.findings, result.evidence,
        fallback_reason=result.fallback_reason, investigation=result.stats, focus=result.summary_focus,
    )
    elapsed_ms = (perf_counter_ns() - started) / 1_000_000
    codes = {item.finding_code for item in report.findings}
    required = set(case["required"])
    forbidden = set(case.get("forbidden", []))
    refs = [ref for item in report.findings for ref in item.evidence_ids]
    evidence = {item.evidence_id for item in comparison.evidence + result.evidence}
    model_calls = result.stats["model_calls"]
    usage_known = model_calls == result.stats["usage_reported_calls"]
    targets = set(case.get("useful", []))
    return {
        "case": case["id"], "split": case["split"], "arm": arm,
        "pass": (
            report.comparison_status == case["status"]
            and not (required - codes or forbidden & codes)
            and all(ref in evidence for ref in refs)
            and (case["investigate"] or model_calls == 0)
        ),
        "rule_findings_required": len(required), "rule_findings_found": len(required & codes),
        "valid_references": sum(ref in evidence for ref in refs), "reference_count": len(refs),
        "new_verified_findings": len(result.findings), "useful_target_families": len(targets),
        "useful_target_families_found": len(targets & {item.finding_code for item in result.findings}),
        "elapsed_ms": round(elapsed_ms, 3), "invalid_queries": result.stats["invalid_queries"],
        "tool_calls": result.stats["tool_calls"], "model_calls": model_calls,
        "token_usage_reported_calls": result.stats["usage_reported_calls"],
        "tokens": result.stats["input_tokens"] + result.stats["output_tokens"] if usage_known else None,
        "fallback_reason": result.fallback_reason,
        "summary_origin": report.metric_digest.origin if report.metric_digest else "rules",
    }


def evaluate(dataset, registry, provider, partition):
    rules = RuleSet.model_validate(dataset["rules"])
    cases = [case for case in dataset["cases"] if partition == "all" or case["split"] == partition]
    rows = []
    for case in cases:
        for arm in ("rules", "fixed_checklist", "agent"):
            rows.append(run_trial(dataset["base"], case, rules, registry, arm, provider))
    return rows


def run_trial(fixture, case, rules, registry, arm, provider):
    budget = defaultdict(int)

    def reserve(kind):
        if budget[kind] >= MAX_CALLS:
            return False
        budget[kind] += 1
        return True

    return trial(fixture, case, rules, registry, arm, provider, reserve)


def summarize(rows):
    summaries = {}
    for arm in ("rules", "fixed_checklist", "agent"):
        selected = [row for row in rows if row["arm"] == arm]
        total = lambda field: sum(row[field] for row in selected)
        summaries[arm] = {
            "passed": total("pass"), "total": len(selected),
            "valid_references": total("valid_references"), "references": total("reference_count"),
            "new_verified_findings": total("new_verified_findings"),
            "useful_target_families_found": total("useful_target_families_found"),
            "useful_target_families": total("useful_target_families"),
            "invalid_queries": total("invalid_queries"), "tool_calls": total("tool_calls"),
            "model_calls": total("model_calls"), "fallbacks": sum(bool(row["fallback_reason"]) for row in selected),
            "median_elapsed_ms": round(median(row["elapsed_ms"] for row in selected), 3),
            "tokens": None if any(row["tokens"] is None for row in selected) else total("tokens"),
        }
    return summaries


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--provider", choices=["fake", "openai"], default="fake")
    parser.add_argument("--split", choices=["all", "development", "holdout"], default="all")
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts/eval.json")
    args = parser.parse_args()
    settings = Settings.from_env()
    provider = FakeProvider()
    model = "fake-v1"
    if args.provider == "openai":
        model = settings.model_name
        if model.startswith("fake"):
            parser.error("configure RUNREVIEW_MODEL and an authorized RUNREVIEW_MODEL_API_KEY first")
        provider = OpenAIProvider(model, settings.model_base_url, settings.model_timeout)
    dataset = json.loads((ROOT / "evals/cases-v1.json").read_bytes())
    registry = Registry.model_validate_json((ROOT / "config/metrics-v1.json").read_bytes())
    rows = evaluate(dataset, registry, provider, args.split)
    summary = summarize(rows)
    output = {
        "dataset_version": dataset["version"], "provider": args.provider, "model": model,
        "prompt_version": settings.profile()["prompt_version"],
        "partition": args.split, "summary": summary, "rows": rows,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(output, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    if not all(row["pass"] for row in rows):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
