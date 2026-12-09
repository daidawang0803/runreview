"""Build the public projection of a research review's observed execution."""

from time import perf_counter

STAGES = {
    "scope": "检查设定与实验口径",
    "choose": "确定复核重点",
    "collect": "读取实验依据",
    "literature": "检索论文原文",
    "draft": "核验下一步方案",
}


def _references(items: list[dict]) -> list[str]:
    return [item["id"] for item in items]


class ResearchTrace:
    def __init__(self, policy: str):
        self.started = perf_counter()
        self.policy = policy
        self.models = []
        self.steps = []

    def offset(self, start: float) -> int:
        return round((start - self.started) * 1000)

    def stage(self, key, run):
        def record(state):
            started = perf_counter()
            first_call = len(self.models)
            result = run(state)
            references = _references(result.get("facts", []))
            papers = _references(result.get("excerpts", []))
            status = "done"
            inputs = []
            if key == "scope":
                mode = {"project": "项目限制 · 仅复核已有结果", "feedback": "本次反馈 · 仅复核已有结果",
                        "preference": "个人偏好 · 仅复核已有结果", "default": "允许形成实验草案"}
                inputs = [mode[self.policy], "比对测试样本、标签和评估协议"]
                status = "blocked" if result.get("status") == "scope_unverified" else "done"
            elif key == "choose":
                inputs = ["使用当前项目设定和指标差异选取调查项"]
                status = "fallback" if result.get("planning_issue") else "done"
            elif key == "collect":
                references = [item for item in references if item not in _references(state.get("facts", []))]
                inputs = [{"errors": "已有预测", "config": "训练配置", "papers": "项目论文"}[item]
                          for item in state.get("choices", [])]
            elif key == "literature":
                if self.policy != "default":
                    status = "skipped"
                else:
                    inputs = ["本次复盘锁定的项目论文语料"]
                    status = "done" if papers else "empty"
            else:
                proposals = result.get("reports", []) or ([result["method_trial"]] if result.get("method_trial") else [])
                references = list(dict.fromkeys(key for item in proposals for key in item["evidence_ids"]))
                papers = list(dict.fromkeys(item["paper_id"] for item in proposals))
                inputs = [f"可核对的论文片段 {len(state.get('excerpts', []))} 段"]
                status = {"recommended": "done", "local_review": "done", "literature_trial": "fallback",
                          "model_unavailable": "fallback", "insufficient_evidence": "blocked"}.get(result.get("status"), "done")
            trace = result.get("trace", [])[len(state.get("trace", [])):]
            outputs = [result["reason"]] if result.get("reason") else []
            outputs.extend(trace)
            if key == "literature":
                outputs.append(f"找到 {len(papers)} 段可查片段" if status != "skipped" else "沿用已有预测的复核流程")
            self.steps.append({
                "id": key, "title": STAGES[key], "status": status, "start_ms": self.offset(started),
                "duration_ms": round((perf_counter() - started) * 1000), "inputs": inputs, "outputs": outputs,
                "evidence_ids": references, "paper_ids": papers, "model_calls": self.models[first_call:],
            })
            return result
        return record
