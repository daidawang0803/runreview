from __future__ import annotations

from typing import Literal

from pydantic import Field

from .comparison import Check, ComparisonResult, ComparisonStatus, Evidence
from .contracts import Architecture, Contract, MetricSpec, Registry, Run
from .paper_baselines import reference_gaps

ReportMode = Literal["rules_only", "agent_enriched", "rules_fallback", "research_enriched", "research_diagnosis"]
MetricTopic = Literal["overall", "thresholds", "sample_size", "coverage", "investigation"]
TOPIC_FINDINGS = {
    "overall": {"primary_change"},
    "thresholds": {"threshold_exceeded"},
    "sample_size": {"low_support", "unknown_support"},
    "coverage": {"metric_missing", "metric_definition_mismatch"},
    "investigation": {"config_change", "slice_detail"},
}


class Finding(Contract):
    finding_code: str
    origin: Literal["rule", "investigation"]
    message: str
    evidence_ids: list[str]
    action: str | None = None
    subject: str | None = None


class ReviewTarget(Contract):
    node_id: str | None = None
    message: str
    evidence_ids: list[str]
    action: str | None = None


class ModelView(Contract):
    run_id: str
    model: str
    graph: Architecture | None = None


class MetricDigest(Contract):
    origin: Literal["agent", "rules"]
    points: list[Finding]
    targets: list[ReviewTarget]


class Report(Contract):
    template_version: Literal["report-v1", "report-v2"] = "report-v2"
    comparison_status: ComparisonStatus
    report_mode: ReportMode
    summary: str
    checks: list[Check]
    findings: list[Finding]
    next_actions: list[str]
    evidence_ids: list[str]
    rules_version: str
    metric_registry_version: str
    baseline_run: str
    candidate_run: str
    fallback_reason: str | None = None
    investigation: dict[str, int] = Field(default_factory=dict)
    architecture: dict[Literal["baseline", "candidate"], ModelView] | None = None
    metric_digest: MetricDigest | None = None
    metric_definitions: list[MetricSpec] = Field(default_factory=list)
    paper_comparisons: list[dict] = Field(default_factory=list)
    reproduced_method: str | None = None
    research_diagnosis: dict | None = None


def metric_digest(
    comparison: ComparisonResult, findings: list[Finding], graph: Architecture | None, focus: list[MetricTopic],
) -> MetricDigest:
    groups: dict[str, list[Finding]] = {topic: [] for topic in TOPIC_FINDINGS}
    for finding in findings:
        for topic, codes in TOPIC_FINDINGS.items():
            if finding.finding_code in codes:
                groups[topic].append(finding)
    chosen = list(dict.fromkeys(topic for topic in focus if groups[topic]))
    ordered = list(dict.fromkeys(chosen + list(groups)))
    points = []
    for topic in ordered:
        group = groups[topic]
        if topic == "thresholds" and group:
            by_id = {check.evidence_id: check for check in comparison.checks}
            labels = []
            for finding in group[:4]:
                check = by_id[finding.evidence_ids[0]]
                metric = {"accuracy": "准确率", "macro_f1": "Macro F1", "recall": "召回率", "rmse": "RMSE"}.get(check.metric, check.metric)
                labels.append(f"{check.slice_label or check.slice_key} 的{metric}" if check.slice_key else metric)
            suffix = "等检查项" if len(group) > 4 else ""
            points.append(Finding(finding_code="threshold_exceeded", origin="rule",
                message=f"{'、'.join(labels)}{suffix}达到提醒阈值，优先复核这些结果。",
                evidence_ids=[key for finding in group[:4] for key in finding.evidence_ids]))
        else:
            points.extend(group[:2])
    points = points[:6]
    if comparison.status != "comparable" or not points:
        points = findings[:4]

    targets = []
    for finding in groups["investigation"]:
        linked = [node.id for node in graph.nodes if finding.subject in node.parameter_keys] if graph else []
        targets.append(ReviewTarget(
            node_id=linked[0] if len(linked) == 1 else None, message=finding.message,
            evidence_ids=finding.evidence_ids, action=finding.action,
        ))
    if not targets and groups["thresholds"]:
        targets.append(ReviewTarget(
            message="异常出现在评估指标上，现有证据无法定位到具体模型组件。",
            evidence_ids=[key for finding in groups["thresholds"] for key in finding.evidence_ids],
            action="优先复核触发提醒的切片和样本。",
        ))
    return MetricDigest(origin="agent" if chosen else "rules", points=points, targets=targets)


def build_report(
    comparison: ComparisonResult,
    additions: list[Finding] | None = None,
    extra_evidence: list[Evidence] | None = None,
    *,
    fallback_reason: str | None = None,
    investigation: dict[str, int] | None = None,
    inputs: tuple[Run, Run] | None = None,
    focus: list[MetricTopic] | None = None,
    registry: Registry | None = None,
    paper_baselines: list[dict] | None = None,
    research_diagnosis: dict | None = None,
) -> Report:
    facts = {item.evidence_id: item for item in comparison.evidence + (extra_evidence or [])}
    findings: list[Finding] = []

    def note(code, message, ids, action=None):
        findings.append(Finding(finding_code=code, origin="rule", message=message, evidence_ids=ids, action=action))

    if comparison.status != "comparable":
        summary = "实验不可直接比较。" if comparison.status == "incompatible" else "评估信息待核实。"
        for issue in comparison.reasons:
            field = "split_fingerprint" if issue.startswith("split_") else issue.rsplit("_", 1)[0]
            action = "用统一数据划分和评估协议重新评估" if issue.endswith("mismatch") and comparison.status == "incompatible" else "补齐或核实数据快照、样本划分和评估协议"
            description = {"prediction_artifacts": "有实验缺少逐样本预测，测试样本待核实。",
                           "test_n": "两次运行的测试样本数不同。",
                           "class_labels": "两次运行的类别编号对应了不同名称。"}.get(field, f"比较范围待处理：{field}。")
            if field == "prediction_artifacts":
                action = "在两次评估结束后导出预测文件和稳定的样本 ID"
            note(issue, description, [f"scope-{field}"], action)
    else:
        primary = next((c for c in comparison.checks if c.metric == comparison.primary_metric and c.slice_key is None), None)
        if primary is None or primary.delta_display is None:
            summary = "测试范围一致，主指标待核实。"
        else:
            direction = "改善" if primary.improvement > 0 else "下降" if primary.improvement < 0 else "持平"
            unit = " 个百分点" if primary.delta_unit == "pp" else ""
            summary = f"主指标 {primary.metric} {direction}（差值 {primary.delta_display:+.2f}{unit}）。"
            note("primary_change", summary, [primary.evidence_id])
        if any(check.status == "triggered" for check in comparison.checks):
            summary += " 有检查项达到项目提醒阈值。"
        if any(check.status == "unavailable" for check in comparison.checks):
            summary += " 部分指标或切片待补充。"
        if comparison.checks and all(check.status in {"clear", "observed"} for check in comparison.checks):
            summary += " 已完整核对本次设定的监控项，阈值项均未触发。"
        low_support = []
        for check in comparison.checks:
            label = check.metric + (f" / {check.slice_label or check.slice_key}" if check.slice_key else "")
            if check.status == "unavailable":
                note(
                    check.reason, f"{label} 无法核对。缺失侧：{', '.join(check.missing_sides) or '无，需核实指标版本'}。",
                    [check.evidence_id], "补齐缺失结果或统一指标定义",
                )
            if check.status == "triggered":
                note("threshold_exceeded", f"{label} 达到项目提醒阈值。", [check.evidence_id], "复核触发的检查项")
            if check.support_status == "low_support":
                low_support.append(check.evidence_id)
            if check.support_status == "unknown_support":
                note("unknown_support", f"{label} 缺少样本量。", [check.evidence_id], "补充切片样本量")
        if low_support:
            note("low_support", "这些检查项样本量较小，变化的稳定性待复核。", low_support, "复核样本或使用多个训练 seed 复跑")

    additions = additions or []
    for finding in findings + additions:
        if not finding.evidence_ids or any(key not in facts for key in finding.evidence_ids):
            raise ValueError("report contains unresolved evidence")
    findings.extend(additions)
    mode = "rules_fallback" if fallback_reason else "agent_enriched" if additions else "rules_only"
    if research_diagnosis:
        mode = "research_enriched" if research_diagnosis["status"] == "recommended" else "research_diagnosis"
    architecture = {side: ModelView(run_id=run.run_id, model=run.model, graph=run.architecture)
                    for side, run in zip(("baseline", "candidate"), inputs)} if inputs else None
    return Report(
        comparison_status=comparison.status, report_mode=mode, summary=summary, checks=comparison.checks,
        findings=findings, next_actions=list(dict.fromkeys(item.action for item in findings if item.action)),
        evidence_ids=list(dict.fromkeys(
            [check.evidence_id for check in comparison.checks]
            + [ref for item in findings for ref in item.evidence_ids]
        )), rules_version=comparison.rule_version, metric_registry_version=comparison.metric_registry_version,
        baseline_run=comparison.baseline_run, candidate_run=comparison.candidate_run,
        fallback_reason=fallback_reason, investigation=investigation or {},
        architecture=architecture,
        metric_digest=metric_digest(comparison, findings, inputs[1].architecture if inputs else None, focus or []),
        metric_definitions=[spec for spec in registry.metrics if spec.key in {check.metric for check in comparison.checks}]
        if registry else [],
        paper_comparisons=reference_gaps(inputs[1], paper_baselines or [], registry, comparison.checks)
        if inputs and registry else [],
        reproduced_method=inputs[0].reproduces if inputs else None,
        research_diagnosis=research_diagnosis,
    )
