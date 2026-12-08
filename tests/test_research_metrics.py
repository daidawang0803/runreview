from decimal import Decimal
from hashlib import sha256

import pytest

from runreview.comparison import compare
from runreview.contracts import AnswerSample, Prediction, answer_measurements, classification_measurements, read_package, split_fingerprint
from runreview.export import write_classification_run
from runreview.reporting import build_report
from runreview.research_agent import (
    ClaimReview, Draft, numbered_passages, pending_questions, sampling_trial, validate_proposals, verified_suggestions,
)
from runreview.sample_review import analyze_samples
from runreview.workspaces import init_workspace
from test_comparison import REGISTRY, make_run, rule_set


def test_report_distinguishes_macro_weighted_and_exposes_confusion_counts():
    truth = (0, 0, 0, 1)
    guesses = (0, 0, 0, 0)
    rows = [Prediction(sample_id=str(i), y_true=y, y_pred=p) for i, (y, p) in enumerate(zip(truth, guesses))]
    stats = classification_measurements(rows)
    assert stats["accuracy", None].value == Decimal("0.75")
    assert abs(stats["weighted_f1", None].value - Decimal(9) / 14) < Decimal("1e-20")
    assert stats["macro_f1", None].value == Decimal(3) / 7
    assert stats["recall", "label_1"].support == 1
    payload = b"\n".join(row.model_dump_json().encode() for row in rows)
    reference = make_run("old", task="classification", test_n=4, eval_protocol_version="classification-v1", slice_metrics={})
    candidate = reference.model_copy(update={"run_id": "new"})
    comparison = compare(candidate, reference, rule_set("accuracy", "recall", "label_1"), REGISTRY,
                         predictions=(payload, payload))
    output = build_report(comparison, inputs=(reference, candidate), registry=REGISTRY)
    definitions = {definition.key for definition in output.metric_definitions}
    assert {"accuracy", "macro_f1", "weighted_f1", "precision", "recall"} <= definitions
    assert output.checks[0].candidate_measurement is not None


def test_metric_version_and_paper_gaps_do_not_claim_equivalence():
    reference = make_run("old")
    candidate = make_run("new", metrics={"accuracy": "0.91"},
                         metric_definition_versions={"accuracy": "different-v1"})
    comparison = compare(candidate, reference, rule_set("accuracy", "accuracy", None), REGISTRY)
    assert comparison.checks[0].reason == "metric_definition_mismatch"
    assert comparison.checks[0].raw_delta is None
    paper = {
        "id": "baseline-study", "title": "Evaluation study", "method": "Reference", "paper": "reference.pdf",
        "page": 3, "table": "Table 1", "task": "classification", "dataset": "sample",
        "split": "author split", "protocol": "other-v1", "metric": "accuracy", "definition_version": "accuracy-v1",
        "unit": "ratio", "value": "0.89",
    }
    output = build_report(comparison, inputs=(reference, candidate), registry=REGISTRY, paper_baselines=[paper])
    assert output.paper_comparisons[0]["status"] == "side_by_side"
    assert output.paper_comparisons[0]["reference_delta"] is None
    current = candidate.model_copy(update={"metric_definition_versions": None})
    comparison = compare(current, reference, rule_set("accuracy", "accuracy", None), REGISTRY)
    papers = [paper, paper | {"id": "other-data", "dataset": "different"}]
    output = build_report(comparison, inputs=(reference, current), registry=REGISTRY, paper_baselines=papers)
    assert output.paper_comparisons[0]["status"] == "reference_gap"
    assert Decimal(output.paper_comparisons[0]["reference_delta"]) == 2
    assert output.paper_comparisons[1]["reference_delta"] is None


def test_qa_distinguishes_context_support_from_factual_adjudication():
    question = AnswerSample.model_validate({"sample_id": "q1", "question": "What is supported?", "claims": [
        {"text": "A true statement missing from the retrieved context", "context_supported": False, "adjudication": "supported"},
        {"text": "A passage contradicts the known reference", "context_supported": True, "adjudication": "contradicted"},
        {"text": "No context label", "context_supported": None, "adjudication": "supported"},
        {"text": "Waiting for both labels", "context_supported": None, "adjudication": None},
    ]})
    payload = question.model_dump_json().encode() + b"\n"
    outcomes = answer_measurements([question])
    assert outcomes["faithfulness", None].denominator == 2
    assert outcomes["hallucination_rate", None].denominator == 3
    assert outcomes["faithfulness", None].value == Decimal("0.5")
    assert outcomes["hallucination_rate", None].numerator == 1
    run = make_run("qa-old", test_n=1, task="qa", eval_protocol_version="qa-hand-label-v1", slice_metrics={},
                   split_fingerprint=split_fingerprint(["q1"]), metrics={"faithfulness": "0.5"},
                   artifacts={"predictions": {"name": "predictions.jsonl", "sha256": sha256(payload).hexdigest()}})
    assert read_package(run.model_dump_json().encode(), payload) == run
    candidate = run.model_copy(update={"run_id": "qa-next"})
    comparison = compare(candidate, run, rule_set("accuracy", "accuracy", None), REGISTRY, predictions=(payload, payload))
    assert comparison.primary_metric == "faithfulness"
    assert {check.metric for check in comparison.checks} == {"faithfulness", "hallucination_rate"}


def test_export_and_paired_review_cover_unmonitored_labels(tmp_path):
    init_workspace(tmp_path)
    options = dict(sample_ids=["a", "b", "c", "d"], y_true=[1, 1, 2, 2], model="rf", code_version="abc",
                   dataset_snapshot_id="dataset-v2", eval_protocol_version="classification-v2", train_seed=42,
                   label_names={1: "Mail", 2: "VoIP"})
    before = write_classification_run(tmp_path, "baseline", y_pred=[1, 1, 1, 2], **options)
    assert write_classification_run(tmp_path, "baseline", y_pred=[1, 1, 1, 2], **options) == before
    with pytest.raises(FileExistsError):
        write_classification_run(tmp_path, "baseline", y_pred=[1, 2, 1, 2], **options)
    after = write_classification_run(tmp_path, "candidate", y_pred=[1, 2, 2, 2], **options)
    blobs = tuple((item / "predictions.jsonl").read_bytes() for item in (before, after))
    baseline, candidate = (read_package((item / "run.json").read_bytes(), data) for item, data in zip((before, after), blobs))
    configured = rule_set("accuracy", "accuracy", None)
    summary = compare(candidate, baseline, configured, REGISTRY, predictions=blobs, complete_slices=True)
    classes = {item.slice_label: item for item in summary.checks if item.slice_label}
    assert summary.status == "comparable"
    assert classes["Mail"].delta_display == -50
    assert classes["VoIP"].delta_display == 50
    detail = analyze_samples(*blobs, summary.model_dump(mode="json"), baseline.model_dump(mode="json"), candidate.model_dump(mode="json"),
                             category="new", offset=0, limit=10, label=1)
    assert detail["sample_count"] == 2
    assert [item["sample_id"] for item in detail["items"]] == ["b"]
    assert compare(candidate, baseline, configured, REGISTRY, complete_slices=True).status == "unverified"
    changed_labels = candidate.model_copy(update={"label_names": {"label_1": "Web", "label_2": "VoIP"}})
    assert "class_labels_mismatch" in compare(changed_labels, baseline, configured, REGISTRY, predictions=blobs).reasons
    proposal = {"evidence_ids": [classes["Mail"].evidence_id], "observation": "invented value"}
    reject = ClaimReview.model_validate({"verdicts": [{"supports_explanation": False, "conforms_to_protocol": True}]})
    assert verified_suggestions([proposal], reject, summary) == []
    spotlight = analyze_samples(*blobs, summary.model_dump(mode="json"), baseline.model_dump(mode="json"),
                                candidate.model_dump(mode="json"), category="new", offset=0, limit=1, spotlight=(1,))
    actions = pending_questions(summary, [
        {"id": "local-errors", "data": spotlight},
        {"id": "local-config", "data": {"class_weight": {"baseline": None, "candidate": "balanced"}}},
    ])
    assert "Mail 召回率 2/2 → 1/2" in actions[0]["question"]
    assert "预测成 VoIP 的 1 个样本" in actions[0]["first_check"]
    assert actions[0]["sample_label"] == 1 and actions[0]["sample_category"] == "new"
    assert {"local-config", "local-errors", classes["Mail"].evidence_id} <= set(actions[0]["evidence_ids"])
    assert "class_weight" in actions[0]["variable"] and "验证集" in actions[0]["controls"]
    assert actions[0]["repeat_parameter"] == "class_weight" and actions[0]["direction"] == "decline"
    allow = ClaimReview.model_validate({"verdicts": [{"supports_explanation": True, "conforms_to_protocol": True}]})
    assert verified_suggestions([proposal], allow, summary)[0]["observation"] == "Mail 召回率 2/2 → 1/2。"

    method = "SMOTE-ENN was applied to improve class balance in the training dataset."
    papers = numbered_passages([{"id": "excerpt", "title": "Example", "path": "papers/example.pdf", "page": 7,
                                "section": "Methods", "file_hash": "hash", "body": "The dataset has uneven class sizes. " + method}])
    draft = Draft.model_validate({"suggestions": [{
        "paper_number": 1, "sentence_number": 2, "paper_method": "训练集使用重采样。",
        "transferable_if": "特征表示允许插值和邻域比较。", "hypothesis": "训练集重采样能否改善 Mail 的召回。",
        "parameter": "sampling_strategy", "variable": "单独对照训练集重采样",
        "procedure": "采样策略从默认改为 SMOTE-ENN，只在训练集应用。",
    }]})
    overall = next(check for check in summary.checks if not check.slice_key)
    trial = sampling_trial(papers, classes["Mail"], (baseline, candidate))
    assert trial.suggestions[0].parameter == "sampling_strategy"
    assert trial.suggestions[0].sentence_number == 2
    assert sampling_trial(papers, classes["VoIP"], (baseline, candidate)) is None
    grounded, = validate_proposals(draft, papers, classes["Mail"], overall)
    assert grounded["quote"] == method and grounded["citation"]["page"] == 7
    assert grounded["evidence_ids"] == [classes["Mail"].evidence_id] and grounded["target_slice_key"] == "label_1"
    draft.suggestions[0].sentence_number = 3
    with pytest.raises(ValueError, match="原文句子编号不存在"):
        validate_proposals(draft, papers, classes["Mail"], overall)
