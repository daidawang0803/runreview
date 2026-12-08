import json

import pytest

from runreview.sample_review import analyze_samples, digits_pixels, digits_reference
from runreview.contracts import Prediction


def payload(*samples):
    return b"\n".join(json.dumps({"sample_id": sample_id, "y_true": actual, "y_pred": predicted}).encode()
                       for sample_id, actual, predicted in samples)


def test_paired_errors_split_change_of_correctness_from_increased_confusion():
    baseline = payload(("one", 1, 1), ("five", 5, 5), ("three", 3, 4), ("zero", 0, 2))
    candidate = payload(("zero", 0, 0), ("three", 3, 9), ("five", 5, 9), ("one", 1, 9))
    run = {"test_n": 4}
    report = {"checks": [{"slice_key": "label_5", "metric": "recall", "status": "triggered"}]}
    result = analyze_samples(baseline, candidate, report, run, run, category="new", offset=0, limit=1)
    assert (result["new_errors"], result["fixed_errors"], result["focus_new_errors"]) == (2, 1, 1)
    assert result["total"] == 2
    assert result["items"] == [{"sample_id": "five", "actual": 5, "baseline": 5, "candidate": 9, "priority": True, "pixels": None}]
    assert result["confusions"] == [{"predicted": 9, "baseline": 0, "candidate": 3, "delta": 3, "source_count": 3,
                                     "sources": [{"actual": label, "baseline": 0, "candidate": 1, "delta": 1} for label in (1, 3, 5)]}]
    fixed = analyze_samples(baseline, candidate, report, run, run, category="fixed", offset=0, limit=12)
    assert [item["sample_id"] for item in fixed["items"]] == ["zero"]

    named_run = run | {"label_names": {"label_5": "P2P", "label_9": "VPN-P2P"}}
    brief = analyze_samples(baseline, candidate, report, named_run, named_run,
                            category="new", offset=0, limit=1, summary_only=True)
    assert (brief["baseline_correct"], brief["candidate_correct"], brief["sample_count"]) == (2, 1, 4)
    assert brief["destinations"] == [{"id": 9, "label": "VPN-P2P", "count": 2}]
    assert "items" not in brief
    filtered = analyze_samples(baseline, candidate, report, named_run, named_run,
                                category="new", offset=0, limit=1, label=5, summary_only=True)
    assert (filtered["baseline_correct"], filtered["candidate_correct"], filtered["sample_count"]) == (1, 0, 1)
    assert filtered["destinations"] == [{"id": 9, "label": "VPN-P2P", "count": 1}]
    assert filtered["classes"] == brief["classes"]


def test_mismatched_labels_are_rejected_and_public_digits_pixels_are_exact():
    baseline, candidate = payload(("same", 1, 1)), payload(("same", 2, 1))
    with pytest.raises(ValueError, match="aligned"):
        analyze_samples(baseline, candidate, {"checks": []}, {"test_n": 1}, {"test_n": 1}, category="new", offset=0, limit=1)
    _, dataset = digits_reference()
    sample = Prediction(sample_id="digits-1522", y_true=1, y_pred=9)
    assert digits_pixels(dataset, sample) == dataset.data[1522].tolist()
    assert digits_pixels(dataset, sample.model_copy(update={"y_true": 9})) is None
