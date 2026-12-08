import { useState } from "react";

type GoalDetails = {
  baseline: string; hypothesis: string; parameter?: string; procedure?: string; controls: string;
  target: string; guards: string[]; criterion: string; reference?: string; applicability?: string; referenceNeedsRun?: boolean;
};

export function AgentGoal({ details }: { details: GoalDetails }) {
  const [text, setText] = useState("");
  const [status, setStatus] = useState("");

  function generate() {
    setStatus("");
    setText([
      `在当前科研代码仓库完成一次可复现的实验对照。研究假设：${details.hypothesis}`,
      `验证基线：${details.baseline}。${details.referenceNeedsRun ? "用原基线配置补跑记录了唯一变量的对照组。" : "核对并保留基线的实际配置。"}`,
      details.reference ? `参考论文：${details.reference}。` : "",
      `先核对训练入口、所需数据、评估划分和方法适用性。${details.applicability || ""}如果缺少必要条件，列明具体阻塞和复现所需内容。`,
      details.parameter ? `只改一个因素：${details.parameter}。两组都记录这个配置项。` : "先从原实验配置确定唯一改动，两组都记录这个配置项。",
      details.procedure ? `实验步骤：${details.procedure}` : "按照项目训练入口执行基线与候选，对照其他配置是否一致。",
      `固定条件：${details.controls}`,
      `目标指标：${details.target}。守护指标：${details.guards.join("、")}。判读条件：${details.criterion}`,
      "按本项目已有约定导出两组的实验结果到 experiments/，使用不同的运行 ID，保留各自的 run.json 和可用的 predictions.jsonl。记录训练和评估命令、结果路径、指标差值与结论，供 RunReview 关联到这条计划。以完成可核验的对照为验收条件，如实记录改善、退步或证据不足。",
    ].filter(Boolean).join("\n\n"));
  }

  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setStatus("已复制 Goal 提示词");
    } catch {
      setStatus("剪贴板不可用，可选中提示词手动复制");
    }
  }

  return <div className="goal-handoff">
    {!text ? <button type="button" className="quiet" onClick={generate}>生成 Agent 提示词</button> : <>
      <label>Agent Goal 提示词<textarea readOnly rows={9} value={text} onFocus={event => event.currentTarget.select()} /></label>
      <div className="inline">
        <button type="button" onClick={() => void copy()}>复制提示词</button>
        <button type="button" className="quiet" onClick={() => { setText(""); setStatus(""); }}>收起提示词</button>
        {status && <span className="muted" role="status">{status}</span>}
      </div>
    </>}
  </div>;
}
