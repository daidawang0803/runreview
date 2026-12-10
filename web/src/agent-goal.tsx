import { useEffect, useState } from "react";
import type { CandidateChanges, ExperimentHistory } from "./api";
import { checkHistory, HistoryNotice, readCandidateValue } from "./run-history";

type GoalDetails = {
  baseline: string; hypothesis: string; parameter?: string; procedure?: string; controls: string;
  target: string; guards: string[]; criterion: string; reference?: string; applicability?: string; referenceNeedsRun?: boolean;
  candidateChanges?: CandidateChanges;
  repeatReason?: string;
};

export function AgentGoal({ base, baselineId, details }: { base: string; baselineId: string; details: GoalDetails }) {
  const [text, setText] = useState("");
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [repeatReason, setRepeatReason] = useState(details.repeatReason || "");
  const [history, setHistory] = useState<ExperimentHistory | null>(null);
  const parameter = details.parameter;
  const knownValue = parameter ? JSON.stringify(details.candidateChanges?.[parameter]) : undefined;
  const [rawValue, setRawValue] = useState("");

  useEffect(() => {
    if (knownValue === undefined) return;
    const controller = new AbortController();
    checkHistory(base, baselineId, readCandidateValue(parameter, knownValue), controller.signal)
      .then(result => { if (!controller.signal.aborted) setHistory(result); })
      .catch(failure => { if (!controller.signal.aborted) setError(failure.message); });
    return () => controller.abort();
  }, [base, baselineId, parameter, knownValue]);

  async function generate() {
    setStatus(""); setError(""); setBusy(true);
    try {
      const changes = readCandidateValue(parameter, knownValue ?? rawValue);
      const result = await checkHistory(base, baselineId, changes);
      setHistory(result);
      if (result.matches.length && repeatReason.trim().length < 3) return;
      renderGoal(changes, result);
    } catch (failure) { setError(failure instanceof Error ? failure.message : "历史核对失败"); }
    finally { setBusy(false); }
  }

  function renderGoal(changes: CandidateChanges, result: ExperimentHistory) {
    setText([
      `在当前科研代码仓库完成一次可复现的实验对照。研究假设：${details.hypothesis}`,
      `验证基线：${details.baseline}。${details.referenceNeedsRun ? "用原基线配置补跑记录了唯一变量的对照组。" : "核对并保留基线的实际配置。"}`,
      details.reference ? `参考论文：${details.reference}。` : "",
      `先核对训练入口、所需数据、评估划分和方法适用性。${details.applicability || ""}如果缺少必要条件，列明具体阻塞和复现所需内容。`,
      details.parameter ? `只改一个因素：${details.parameter}。两组都记录这个配置项。` : "先从原实验配置确定唯一改动，两组都记录这个配置项。",
      `候选实际取值以此记录为准：${JSON.stringify(changes)}。`,
      result.matches.length ? `这是有意复跑。已有运行：${result.matches.map(run => run.run_id).join("、")}。本次目的：${repeatReason.trim()}。先核对这些运行的证据，再按本次目的选择验证条件并记录区别。` : "",
      result.status === "unverified" ? "生成本 Goal 时历史条件待核实。训练前先检查已记录的配置、评估口径和运行结果。" : "",
      details.procedure ? `实验步骤：${details.procedure}` : "按照项目训练入口执行基线与候选，对照其他配置是否一致。",
      `固定条件：${details.controls}`,
      `目标指标：${details.target}。守护指标：${details.guards.join("、")}。判读条件：${details.criterion}`,
      "按项目约定将两组结果导出到 experiments/。给每组独立的运行 ID，保留 run.json 和逐样本 predictions.jsonl。训练成功后另用工具读取已落盘的产物，复算关键指标，并核对两组在每个集合的样本、标签和配置。条件允许时在隔离输出目录重放成功命令，核验产物是否一致。交付时逐组列出 run.json 和每个已生成的预测文件的完整路径、核验记录和仍未完成的核对项。",
      "交付时分开报告实际执行的验证集与冻结测试集结果。每个集合只列一行数据，写样本数、各自的完整划分指纹或标识、两组目标指标及守护指标、差值与方向。报告召回率时列正确数和总数。两个百分比相减的差值用百分点（pp）。方向只填写「上升」「下降」「持平」之一，未执行或缺失的项如实标注。两个评估集合的方向不一致时，判读固定为「方向不一致，稳定性待验证」。",
      "复现信息从成功的执行记录逐字提取。执行凭据包含「已运行命令」「工作目录」「退出状态」「工具调用」四项。整行复制实际命令。在工具调用项逐条附上执行和核验工具的原名与真实参数。任一项缺失时标明原因，保留已有产物。",
      "最终只输出四部分：执行凭据、分开列出的评估结果、实际产物及核验结果、判读。核验结果写明复算是否与记录一致、重放产物是否与原文件一致。判读限一句，套用「本次对照观察到……，稳定性待验证」，或采用上面的方向不一致判读。提交前逐项对照执行记录和产物，删掉额外的因果解释和统计结论。",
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

  if (!parameter) return <p className="muted">在验证草案中填写配置项和候选值后，即可生成提示词。</p>;
  return <div className="goal-handoff">
    {!text ? <>
      {knownValue === undefined && <label>候选参数值（JSON）<input value={rawValue} placeholder={'例如 "balanced" 或 0.2'}
        onChange={event => { setRawValue(event.target.value); setHistory(null); setRepeatReason(""); }} /></label>}
      <HistoryNotice base={base} result={history} />
      {history?.matches.length ? <label>这次为什么要复跑<textarea rows={2} maxLength={800} value={repeatReason}
        onChange={event => setRepeatReason(event.target.value)} placeholder="例如换一组预定种子，检查结果是否稳定" /></label> : null}
      {error && <p className="notice error" role="alert">{error}</p>}
      <button type="button" className="quiet" onClick={() => void generate()} disabled={busy ||
        (knownValue === undefined && !rawValue.trim()) || (!!history?.matches.length && repeatReason.trim().length < 3)}>
        {busy ? "正在核对实验历史…" : history?.matches.length ? "生成复跑提示词" : "生成 Agent 提示词"}
      </button>
    </> : <>
      <label>Agent Goal 提示词<textarea readOnly rows={9} value={text} onFocus={event => event.currentTarget.select()} /></label>
      <div className="inline">
        <button type="button" onClick={() => void copy()}>复制提示词</button>
        <button type="button" className="quiet" onClick={() => { setText(""); setStatus(""); }}>收起提示词</button>
        {status && <span className="muted" role="status">{status}</span>}
      </div>
    </>}
  </div>;
}
