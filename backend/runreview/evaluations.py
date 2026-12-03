import json
from pathlib import Path


def catalog(cases_path: Path, results_dir: Path) -> dict:
    dataset = json.loads(cases_path.read_bytes())
    cases = [
        {"id": case["id"], "split": case["split"], "status": case["status"],
         "required": case["required"], "forbidden": case.get("forbidden", []),
         "useful": case.get("useful", []), "investigate": case["investigate"]}
        for case in dataset["cases"]
    ]
    results = []
    for filename in ("eval-real.json", "eval-real-v2.json", "eval-fake.json", "eval-holdout-fake.json"):
        try:
            document = json.loads((results_dir / filename).read_bytes())
            if document["dataset_version"] == dataset["version"]:
                result = {key: document[key] for key in ("model", "provider", "partition", "summary", "rows")}
                result["prompt_version"] = document.get("prompt_version")
                results.append(result)
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return {"version": dataset["version"], "cases": cases, "results": results}


def research_catalog(spec_path: Path, results_dir: Path) -> dict:
    from .contracts import digest

    spec = json.loads(spec_path.read_bytes())
    version, key = spec["version"], digest(spec)
    results = []
    for path in sorted(results_dir.glob("research-eval-*.json"), reverse=True)[:30]:
        try:
            data = json.loads(path.read_bytes())
            if data.get("dataset_version") == version and data.get("dataset_hash") == key:
                results.append(data)
        except (OSError, ValueError):
            continue
    return {"version": version, "cases": spec["cases"], "results": results}
