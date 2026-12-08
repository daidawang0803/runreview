"""Render a portable handoff from the published report and its saved evidence."""

from decimal import Decimal
from html import escape
from pathlib import PurePosixPath
import re
from urllib.parse import quote


def plain(value) -> str:
    return re.sub(r"([\\`*_\[\]()#|!])", r"\\\1", escape(" ".join(str(value).split()), quote=False))


def metric(value, unit: str, *, delta=False) -> str:
    if value is None:
        return "—"
    number = Decimal(value)
    if unit == "pp":
        return f"{number:+.2f} pp" if delta else f"{number:.2%}"
    return f"{number:+.4g}" if delta else f"{number:.4g}"


def pdf_location(citation: dict) -> str:
    title = plain(citation["title"])
    page = citation["page"]
    path = PurePosixPath(citation["path"])
    info = f"{title} · PDF 第 {page} 页"
    if citation.get("source", {}).get("provider") == "OpenAlex":
        info += " · 联网检索（OpenAlex）"
    if path.parts[0:1] == ("papers",) and ".." not in path.parts:
        return f"[{info}]({quote(path.as_posix(), safe='/')}#page={page})"
    return info


def render_markdown(project_id: str, review_id: str, report: dict, evidence: list[dict]) -> str:
    status = {"comparable": "可比", "incompatible": "不可直接比较", "unverified": "口径待核实"}
    lines = [
        "# 实验复盘", "", plain(report["summary"]), "",
        f"- 项目 · {plain(project_id)}", f"- 复盘 ID · {plain(review_id)}",
        f"- 基线 · {plain(report['baseline_run'])}", f"- 候选 · {plain(report['candidate_run'])}",
        f"- 可比性 · {status.get(report['comparison_status'], '待核实')}", "",
    ]
    facts = {item["id"]: item for item in (report.get("research_diagnosis") or {}).get("facts", [])}
    stored = {item["evidence_id"]: item for item in evidence}

    def references(ids) -> str:
        return "、".join(f"[{plain(key)}](#evidence-{quote(key, safe='-')})" for key in ids if key in stored or key in facts)

    if report["checks"]:
        lines += ["## 指标变化", "", "| 指标 | 基线 | 候选 | 差值 | 证据 |", "| --- | ---: | ---: | ---: | --- |"]
        for check in report["checks"]:
            unit = check["delta_unit"]
            label = check.get("slice_label") or check.get("slice_key")
            title = f"{label} · {check['metric']}" if label else check["metric"]
            old, new = metric(check["baseline"], unit), metric(check["candidate"], unit)
            if check.get("baseline_count") is not None and check.get("candidate_count") is not None:
                old += f" ({check['baseline_count']}/{check['baseline_support']})"
                new += f" ({check['candidate_count']}/{check['candidate_support']})"
            lines.append(f"| {plain(title)} | {old} | {new} | {metric(check['delta_display'], unit, delta=True)} | {references([check['evidence_id']])} |")
        lines.append("")

    if report.get("findings"):
        lines += ["## 发现", ""]
        for finding in report["findings"]:
            links = references(finding["evidence_ids"])
            lines.append("- " + plain(finding["message"]) + (f"（{links}）" if links else ""))
        lines.append("")

    diagnosis = report.get("research_diagnosis") or {}
    lines += ["## 下一步验证", ""]
    if diagnosis.get("reason"):
        lines += [plain(diagnosis["reason"]), ""]
    trial = diagnosis.get("method_trial")
    for item in [*diagnosis.get("suggestions", []), *([trial] if trial else [])]:
        lines += [f"### {plain(item['variable'])}", "", f"- 观察 · {plain(item['observation'])}"]
        if item is trial:
            lines.append("- 状态 · 论文方法草案，适用性待确认。")
        if item.get("paper_method"):
            lines.append(f"- 论文做法 · {plain(item['paper_method'])}")
        lines += [f"- 待验证假设 · {plain(item['hypothesis'])}", f"- 迁移条件 · {plain(item['transferable_if'])}",
                  f"- 实验 · {plain(item['control'])} {plain(item['procedure'])}",
                  f"- 指标 · {plain(item['target_metric'])}，同时复核 {plain(item['guard_metric'])}",
                  f"- 论文 · {pdf_location(item['citation'])}", f"- 证据 · {references(item['evidence_ids'])}", ""]
    for item in diagnosis.get("pending_questions", []):
        lines += [f"### {plain(item['question'])}", ""]
        for field, label in (("first_check", "优先检查"), ("variable", "实验"), ("controls", "控制条件"), ("measure", "结果判读")):
            if item.get(field):
                lines.append(f"- {label} · {plain(item[field])}")
        lines += [f"- 证据 · {references(item['evidence_ids'])}", ""]
    for action in report.get("next_actions", []):
        lines.append(f"- {plain(action)}")

    if stored or facts:
        lines += ["", "## 证据索引", "", "将本文放在科研项目根目录，方便打开同目录下的实验产物和 PDF。", ""]
        for key, item in stored.items():
            lines += [f'<a id="evidence-{quote(key, safe="-")}"></a>', "", f"### {plain(key)}", ""]
            for source in item["sources"]:
                run = source["run_id"]
                prediction = source.get("provenance") == "predictions"
                filename = "predictions.jsonl" if prediction else "run.json"
                target = f"experiments/{quote(run, safe='')}/{filename}"
                lines.append(f"- [{plain(run)} · {filename}]({target}) · {plain(source['path'])}")
                if source.get("artifact_sha256"):
                    lines.append(f"  - SHA-256 · {source['artifact_sha256']}")
            lines.append("")
        for key in ("local-errors", "local-config"):
            if key not in facts or key in stored:
                continue
            filename = "predictions.jsonl" if key == "local-errors" else "run.json"
            lines += [f'<a id="evidence-{key}"></a>', "", f"### {key}", ""]
            for run in (report["baseline_run"], report["candidate_run"]):
                lines.append(f"- [{plain(run)} · {filename}](experiments/{quote(run, safe='')}/{filename})")
            if key == "local-config":
                for parameter, change in facts[key]["data"].items():
                    lines.append(f"- {plain(parameter)} · {plain(change['baseline'])} → {plain(change['candidate'])}")
    return "\n".join(lines).rstrip() + "\n"
