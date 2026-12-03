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

    specs = [json.loads(path.read_bytes()) for path in sorted(spec_path.parent.glob("research-cases-v*.json"))]
    versions = {item["version"]: item for item in specs}
    keys = {version: digest(spec) for version, spec in versions.items()}
    latest = specs[-1]
    results = []
    directories = (results_dir, spec_path.parent / "evidence")
    seen = set()
    for path in (path for directory in directories for path in sorted(directory.glob("research-eval-*.json"))[-30:]):
        try:
            data = json.loads(path.read_bytes())
            identity = tuple(data.get(key) for key in ("dataset_hash", "partition", "model", "prompt_version",
                                                       "recorded_at", "annotation_version"))
            if data.get("dataset_version") in keys and keys[data["dataset_version"]] == data.get("dataset_hash") and identity not in seen:
                results.append(data)
                seen.add(identity)
        except (OSError, ValueError, AttributeError, TypeError):
            continue
    results.sort(key=lambda item: (item["dataset_version"], item.get("recorded_at", "")), reverse=True)
    return {"version": latest["version"], "cases": latest["cases"],
            "case_sets": {version: spec["cases"] for version, spec in versions.items()}, "results": results}
