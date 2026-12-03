from pathlib import Path

from runreview.comparison import compare
from runreview.contracts import Registry, RuleSet, known_split_fingerprint, read_package
from runreview.followup import pending_questions
from runreview.report_markdown import render_markdown
from runreview.reporting import build_report


def test_public_review_markdown_preserves_measurements_and_omits_private_fields():
    base = Path(__file__).resolve().parent.parent
    config = base / "config"
    folders = [base / "examples/public-traffic-class-weight/experiments" / name
               for name in ("cnn-lstm-unweighted", "cnn-lstm-balanced")]
    predictions = tuple((folder / "predictions.jsonl").read_bytes() for folder in folders)
    runs = tuple(read_package((folder / "run.json").read_bytes(), blob) for folder, blob in zip(folders, predictions))
    rules = RuleSet.model_validate_json((config / "default-rules.json").read_bytes()).model_copy(update={"primary_metric": "macro_f1"})
    registry = Registry.model_validate_json((config / "metrics-v1.json").read_bytes())
    fingerprints = tuple(known_split_fingerprint(blob, "classification") for blob in predictions)
    comparison = compare(runs[1], runs[0], rules, registry, sample_splits=fingerprints,
                         predictions=predictions, complete_slices=True)
    diagnosis = {"status": "insufficient_evidence", "reason": "原文依据不足。", "pending_questions": pending_questions(comparison),
                 "preferences": ["private preference"], "notes": ["private note"]}
    report = build_report(comparison, inputs=runs, registry=registry, research_diagnosis=diagnosis)
    markdown = render_markdown("example", "example-review", report.model_dump(mode="json"),
                               [item.model_dump(mode="json") for item in comparison.evidence])
    assert "| macro\\_f1 | 35.80% | 34.19% | -1.61 pp |" in markdown
    assert "538/565" in markdown and "452/565" in markdown
    assert "private preference" not in markdown
    assert "private note" not in markdown
    assert "experiments/cnn-lstm-unweighted/predictions.jsonl" in markdown
