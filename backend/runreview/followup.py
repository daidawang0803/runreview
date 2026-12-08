"""Generate conservative, traceable next steps from measurements and local facts."""

from collections.abc import Sequence

from .comparison import Check, ComparisonResult


def measured_sentence(check: Check) -> str:
    label = check.slice_label or check.slice_key
    metric = f"{label} 召回率" if label else check.metric
    if check.baseline_count is not None and check.candidate_count is not None:
        values = f"{check.baseline_count}/{check.baseline_support} → {check.candidate_count}/{check.candidate_support}"
    elif check.delta_unit == "pp":
        values = f"{check.baseline:.2%} → {check.candidate:.2%}"
    else:
        values = f"{check.baseline} → {check.candidate}"
    return f"{metric} {values}"


def priority_slices(comparison: ComparisonResult, focus: Sequence[str] = ()) -> list[Check]:
    slices = {check.slice_key: check for check in reversed(comparison.checks)
              if check.slice_key and check.improvement and check.reason is None}
    return sorted(slices.values(), key=lambda check: (
        check.evidence_id not in focus, check.improvement > 0, check.support_status == "low_support",
        -abs((check.candidate_count or 0) - (check.baseline_count or 0)), -abs(check.improvement), check.status != "triggered",
    ))[:2]


def pending_questions(comparison: ComparisonResult, facts: Sequence[dict] = (), *,
                      saved_outputs_only: bool = False, focus: Sequence[str] = ()) -> list[dict]:
    if comparison.status != "comparable":
        return []
    primary = next((check for check in comparison.checks if check.metric == comparison.primary_metric
                    and not check.slice_key and check.delta_display is not None), None)
    if primary is None:
        return []
    local = {item["id"]: item["data"] for item in facts}
    changes = local.get("local-config", {})
    examples = local.get("local-errors", {}).get("class_breakdown", {})
    labels = {check.slice_key: check.slice_label for check in comparison.checks if check.slice_label}
    controls = "固定数据版本、划分和指标口径，在验证集上做对照。确定方案后用冻结的测试集做最终确认。"
    if saved_outputs_only:
        variable = "用两次实验已保存的预测和评估记录完成本轮核对，无需重新训练。"
        controls = "沿用同一测试样本、真实标签和指标口径。"
    elif changes:
        key = next(iter(changes))
        variable = f"以同一实现跑两组，仅切换 {key} 的基线值和候选值，其他参数保持一致。"
    else:
        variable = "先按已有配置在相同的预定种子组复跑，记录实际变更。拿到单因素对照后再判断原因。"
    questions = []
    for check in priority_slices(comparison, focus) or [primary]:
        refs = list(dict.fromkeys([check.evidence_id, primary.evidence_id]))
        if changes:
            refs.append("local-config")
        support_note = "该类别样本较少，复跑后再判断变化是否稳定。" if check.support_status == "low_support" else ""
        note = f"{measured_sentence(check)}。"
        first_check = "核对两次运行的配置和评估记录，检查此次变化能否在验证集复现。"
        goal = f"按相同口径记录两组的 {comparison.primary_metric}，比较差值和各次复跑结果。"
        sample_label = None
        category = None
        if check.slice_key:
            label = check.slice_label or f"类别 {check.slice_key.removeprefix('label_')}"
            code = check.slice_key.removeprefix("label_")
            outcome = examples.get(code)
            falling = check.improvement < 0
            first_check = f"核对 {label} 的召回率及其样本量。"
            goal = f"对照 {label} 的召回率、分子和分母，同时记录总体 {comparison.primary_metric}。"
            if outcome is not None:
                refs.append("local-errors")
                sample_label = int(code)
                category = "new" if falling else "fixed"
                note += f"同批样本中新增错分 {outcome['new']} 个，已纠正 {outcome['fixed']} 个。"
                first_check = f"查看 {label} 的错分摘要，对照本轮新增和已纠正的数量。"
                if falling and outcome["largest_new_target"]:
                    target, count = outcome["largest_new_target"]
                    destination = labels.get(f"label_{target}") or f"类别 {target}"
                    first_check = f"先看新增错分中预测成 {destination} 的 {count} 个样本，核对它们的输入与标注。"
        elif comparison.primary_metric == "faithfulness":
            first_check = "逐条核对缺乏检索上下文支持的陈述，同时保留单独的事实判读。"
        elif comparison.primary_metric == "hallucination_rate":
            first_check = "复核被判为无依据或矛盾的陈述，另行记录待判读陈述。"
        if saved_outputs_only and not check.slice_key:
            if comparison.primary_metric not in {"faithfulness", "hallucination_rate"}:
                first_check = "从现有指标证据核对两次运行的数值和测量来源。"
            goal = f"核对已记录的 {comparison.primary_metric}、测量口径和两次实验的差值。"
        questions.append({
            "question": note + support_note, "first_check": first_check, "variable": variable,
            "controls": controls, "measure": goal, "sample_label": sample_label, "sample_category": category,
            "evidence_ids": refs,
            "repeat_parameter": next(iter(changes)) if len(changes) == 1 and not saved_outputs_only else None,
            "direction": "improve" if (check.improvement or 0) > 0 else "decline" if (check.improvement or 0) < 0 else "different",
        })
    return questions
