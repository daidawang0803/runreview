"""Populate a browser demo from public data and the original paper PDF."""

from argparse import ArgumentParser
import json
from hashlib import sha256
from pathlib import Path
from urllib.request import Request, urlopen

from runreview.contracts import AnswerSample, answer_measurements, canonical_json, split_fingerprint
from runreview.mlflow_bridge import publish_artifacts


PAPER = "learning-before-memorising.pdf"
UNRELATED = "pythagorean-theorem.pdf"
QA_PAPER = "ragas.pdf"
SOURCES = {
    PAPER: "https://hmjournals.com/journal/index.php/JAIMLNN/article/download/6671/4908/12697",
    UNRELATED: "https://arxiv.org/pdf/1702.03207",
    QA_PAPER: "https://arxiv.org/pdf/2309.15217",
}
BASELINE = "forest-leaf5"
CANDIDATE = "forest-full"


def local_paper(source: Path, destination: Path, name: str):
    pdf = destination / "papers" / name
    if pdf.exists():
        return
    path = source / name
    if path.is_file():
        raw = path.read_bytes()
    else:
        with urlopen(Request(SOURCES[name], headers={"User-Agent": "RunReview-Demo/1.0"}), timeout=30) as response:
            raw = response.read(10_000_001)
    if len(raw) > 10_000_000 or not raw.startswith(b"%PDF-"):
        raise ValueError(f"下载未返回有效大小的 PDF: {name}")
    pdf.write_bytes(raw)


QA_QUESTIONS = (
    ("faithfulness", "RAGAS 如何判断回答的忠实度？", "将回答拆成独立陈述，检查陈述是否能从检索到的上下文推出。"),
    ("context", "什么是上下文相关性？", "检查检索结果是否集中在回答问题所需的信息上。"),
    ("relevance", "回答相关性怎样与原问题联系？", "将根据回答生成的问题与原问题比较语义相似度。"),
)


def qa_demo(destination: Path, source: Path, phase: str):
    if phase == "setup":
        for directory in ("project", "papers", "experiments"):
            (destination / directory).mkdir(parents=True, exist_ok=True)
        local_paper(source, destination, QA_PAPER)
        profile = destination / "project/profile.toml"
        if not profile.exists():
            profile.write_text(
                'name = "论文问答 · 陈述级评估"\ntask = "qa"\n'
                'question = "检索上下文是如何影响回答忠实度和无依据断言率的？"\n'
                'instructions = "对陈述核对上下文和参考结论，优先复查证据不足的问题。"\n'
                'target_venue = "公开评测示例"\nconstraints = ["固定问题集合", "保留未标注的陈述"]\n'
                'primary_metric = "faithfulness"\nallow_external_model = true\n', encoding="utf-8",
            )
        return
    rows = []
    baseline = phase == "baseline"
    for key, question, expected in QA_QUESTIONS:
        evidence = {"text": expected, "context_supported": baseline or key != "relevance",
                    "adjudication": "supported", "context_ref": "RAGAS 方法部分；以检索窗口为上下文"}
        claims = [evidence]
        if baseline and key == "faithfulness":
            claims.append({"text": "忠实度必须先有完整的参考答案。", "context_supported": False, "adjudication": "contradicted"})
        if baseline and key == "context":
            claims.append({"text": "本文采用了专门微调的交叉编码器。", "context_supported": False, "adjudication": "unsupported"})
        if not baseline and key == "relevance":
            claims.append({"text": "示例配置可以作为后续复跑的参考。", "context_supported": None, "adjudication": None})
        rows.append(AnswerSample(sample_id=key, question=question, claims=claims))
    raw = b"".join(canonical_json(item.model_dump(mode="json")) + b"\n" for item in rows)
    metrics = {key: str(item.value) for (key, _), item in answer_measurements(rows).items()}
    run_id = "qa-baseline" if baseline else "qa-candidate"
    manifest = {"schema_version": 1, "project_id": "qa-demo", "run_id": run_id, "model": "controlled-qa-fixture",
                "code_version": "qa-example-v1", "task": "qa", "dataset_snapshot_id": "ragas-public-questions-v1",
                "split_fingerprint": split_fingerprint(row.sample_id for row in rows).model_dump(mode="json"),
                "eval_protocol_version": "qa-hand-label-v1", "metric_registry_version": "metrics-v1",
                "test_n": len(rows), "train_seed": 0, "params": {"top_k": 8 if baseline else 2}, "metrics": metrics,
                "artifacts": {"predictions": {"name": "predictions.jsonl", "sha256": sha256(raw).hexdigest()}}}
    publish_artifacts(destination / "experiments" / run_id, canonical_json(manifest), raw)


def public_datasets(root: Path, destination: Path, source: Path, phase: str, unrelated: bool) -> None:
    if phase == "setup":
        for directory in ("project", "papers", "experiments"):
            (destination / directory).mkdir(parents=True, exist_ok=True)
        files = (UNRELATED,) if unrelated else (PAPER, UNRELATED)
        for name in files:
            local_paper(source, destination, name)
        profile = destination / "project/profile.toml"
        if not profile.exists():
            title = "Digits · 无关论文验证" if unrelated else "Digits · 手写数字分类研究"
            profile.write_text(
                f'name = "{title}"\ntask = "classification"\n'
                'question = "判断整体准确率改善时，部分数字的新增错分来自哪里。"\n'
                'instructions = "结合随机森林方法、配置差异和逐样本错分，优先给出一组单变量对照。"\n'
                'target_venue = "公开科研工作台演示"\n'
                'constraints = ["验证集选参，固定测试划分", "一次只变更一个因素"]\n'
                'primary_metric = "accuracy"\nallow_external_model = true\n', encoding="utf-8",
            )
        return
    run_id = BASELINE if phase == "baseline" else CANDIDATE
    package = root / run_id
    raw = (package / "run.json").read_bytes()
    manifest = json.loads(raw)
    predictions = (package / "predictions.jsonl").read_bytes()
    publish_artifacts(destination / "experiments" / run_id, raw, predictions)
    if phase == "baseline" and not unrelated:
        baselines = {"baselines": [{
            "id": "syed-rf-clean", "title": "Learning before memorising: How far does early stopping protect multilayer perceptrons from label noise?",
            "method": "Random Forest · 0% label noise", "paper": PAPER, "page": 5, "table": "Table 2",
            "task": "classification", "dataset": manifest["dataset_snapshot_id"],
            "split": "70/30 分层，5 个随机种子，540 个测试样本", "protocol": "syed-2026-clean",
            "metric": "accuracy", "definition_version": "accuracy-v1", "unit": "ratio", "value": "0.973",
            "notes": "论文均值 ± 0.006，300 棵树。工作台实验使用 75/25 单次划分，450 个测试样本。",
        }]}
        baselines_file = destination / "papers/baselines.json"
        if not baselines_file.exists():
            baselines_file.write_bytes(canonical_json(baselines))


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("phase", choices=("setup", "baseline", "candidate"))
    parser.add_argument("--runs", type=Path, default=Path("artifacts/digits"))
    parser.add_argument("--papers", type=Path, default=Path("artifacts/research-public-papers"))
    parser.add_argument("--unrelated-only", action="store_true")
    parser.add_argument("--qa", action="store_true", help="Generate the labelled question answering example.")
    arguments = parser.parse_args()
    if arguments.qa:
        qa_demo(arguments.destination, arguments.papers, arguments.phase)
    else:
        public_datasets(arguments.runs, arguments.destination, arguments.papers, arguments.phase, arguments.unrelated_only)


if __name__ == "__main__":
    main()
