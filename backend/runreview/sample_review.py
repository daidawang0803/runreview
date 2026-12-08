from collections import Counter, defaultdict
from functools import lru_cache
from hashlib import sha256
import re

from .contracts import DIGITS_PROTOCOL, Prediction


@lru_cache(maxsize=1)
def digits_reference():
    try:
        from sklearn.datasets import load_digits
    except ImportError:
        return None
    dataset = load_digits()
    digest = sha256(dataset.data.astype("uint8").tobytes() + dataset.target.astype("uint8").tobytes()).hexdigest()
    return f"digits-{digest}", dataset


def digits_pixels(reference, prediction: Prediction) -> list[int] | None:
    match = re.fullmatch(r"digits-(\d{4})", prediction.sample_id, re.ASCII)
    if reference is None or match is None:
        return None
    index = int(match[1])
    if index >= len(reference.target) or reference.target[index] != prediction.y_true:
        return None
    return reference.data[index].astype("uint8").tolist()


def _predictions(payload: bytes) -> dict[str, Prediction]:
    rows = [Prediction.model_validate_json(line) for line in payload.splitlines()]
    indexed = {row.sample_id: row for row in rows}
    if len(indexed) != len(rows):
        raise ValueError("sample IDs are duplicated")
    return indexed


def _increased_confusions(before: Counter, after: Counter) -> list[dict]:
    previous, current = Counter(), Counter()
    changes = defaultdict(list)
    for actual, predicted in before.keys() | after.keys():
        old, new = before[actual, predicted], after[actual, predicted]
        previous[predicted] += old
        current[predicted] += new
        if old != new:
            changes[predicted].append({"actual": actual, "baseline": old, "candidate": new, "delta": new - old})
    labels = [label for label in current if current[label] > previous[label]]
    labels.sort(key=lambda label: (previous[label] - current[label], label))
    return [
        {"predicted": label, "baseline": previous[label], "candidate": current[label], "delta": current[label] - previous[label],
         "sources": sorted(changes[label], key=lambda row: (-row["delta"], row["actual"]))[:12],
         "source_count": len(changes[label])}
        for label in labels
    ]


def analyze_samples(
    baseline: bytes, candidate: bytes, report: dict, baseline_run: dict, candidate_run: dict,
    *, category: str, offset: int, limit: int, label: int | None = None, spotlight: tuple[int, ...] = (),
    summary_only: bool = False,
) -> dict:
    old, new = _predictions(baseline), _predictions(candidate)
    if (not old or old.keys() != new.keys() or len(old) != baseline_run["test_n"] or len(new) != candidate_run["test_n"]
            or any(item.y_true != new[key].y_true for key, item in old.items())):
        raise ValueError("prediction samples cannot be aligned")

    before, after = Counter(), Counter()
    new_errors, fixed_errors = [], []
    sample_count = 0
    for key, previous in old.items():
        current = new[key]
        actual = previous.y_true
        if label is not None and actual != label:
            continue
        sample_count += 1
        old_wrong, new_wrong = previous.y_pred != actual, current.y_pred != actual
        if old_wrong:
            before[actual, previous.y_pred] += 1
        if new_wrong:
            after[actual, current.y_pred] += 1
        if new_wrong != old_wrong:
            (new_errors if new_wrong else fixed_errors).append((previous, current))

    if summary_only:
        names = (baseline_run.get("label_names") or {}) | (candidate_run.get("label_names") or {})

        def name(value):
            return names.get(f"label_{value}") or f"类别 {value}"

        targets = Counter(current.y_pred for _, current in new_errors)
        ordered = sorted(targets.items(), key=lambda item: (-item[1], item[0]))
        return {
            "status": "ready", "sample_count": sample_count,
            "baseline_correct": sample_count - before.total(), "candidate_correct": sample_count - after.total(),
            "new_errors": len(new_errors), "fixed_errors": len(fixed_errors),
            "classes": [{"id": value, "name": name(value)} for value in sorted({item.y_true for item in old.values()})],
            "destinations": [{"id": value, "label": name(value), "count": count} for value, count in ordered[:3]],
        }

    focus = {int(match[1]) for check in report["checks"]
             if check["metric"] == "recall" and check["status"] == "triggered"
             if (match := re.fullmatch(r"label_([0-9]{1,20})", check.get("slice_key") or ""))}
    selected = new_errors if category == "new" else fixed_errors
    selected.sort(key=lambda pair: (pair[0].y_true not in focus, pair[0].y_true, pair[0].sample_id))
    ref = None
    if baseline_run.get("eval_protocol_version") == candidate_run.get("eval_protocol_version") == DIGITS_PROTOCOL:
        reference = digits_reference()
        if reference and baseline_run.get("dataset_snapshot_id") == candidate_run.get("dataset_snapshot_id") == reference[0]:
            ref = reference[1]
    confusion = _increased_confusions(before, after)
    result = {
        "status": "ready", "sample_count": sample_count,
        "new_errors": len(new_errors), "fixed_errors": len(fixed_errors),
        "focus_labels": sorted(focus), "focus_new_errors": sum(item.y_true in focus for item, _ in new_errors),
        "confusions": confusion[:6], "confusion_count": len(confusion), "total": len(selected),
        "items": [
            {"sample_id": previous.sample_id, "actual": previous.y_true, "baseline": previous.y_pred,
             "candidate": current.y_pred, "priority": previous.y_true in focus, "pixels": digits_pixels(ref, previous)}
            for previous, current in selected[offset:offset + limit]
        ],
    }
    if spotlight:
        added = Counter((previous.y_true, current.y_pred) for previous, current in new_errors if previous.y_true in spotlight)
        fixed = Counter(previous.y_true for previous, _ in fixed_errors if previous.y_true in spotlight)
        result["class_breakdown"] = {}
        for value in spotlight:
            targets = sorted(((target, count) for (actual, target), count in added.items() if actual == value),
                             key=lambda item: (-item[1], item[0]))
            result["class_breakdown"][str(value)] = {
                "new": sum(count for _, count in targets), "fixed": fixed[value],
                "largest_new_target": list(targets[0]) if targets else None,
            }
    return result
