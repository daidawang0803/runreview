import { useEffect, useId, useState } from "react";
import { api, json, reviewHref, type ExperimentHistory, type Run } from "./api";
import { HistoryNotice } from "./run-history";

type RunChoice = Pick<Run, "id" | "run_id">;
type Side = "baseline" | "candidate";
type Readiness = {
  status: "comparable" | "unverified" | "incompatible";
  task: string | null;
  reasons: string[];
  sides: Record<Side, { run_id: string; test_n: number; has_predictions: boolean }>;
  primary_metric: string;
  primary_check: { reason: string | null; missing_sides: Side[] } | null;
  sample_diff: { baseline_only: number; candidate_only: number; baseline_examples: string[]; candidate_examples: string[] } | null;
  candidate_history?: ExperimentHistory;
};
type ProjectOptions = {
  pinned: RunChoice | null;
  missingPin?: string | null;
  profileVersion?: string;
  modelStatus: string;
  saveBaseline?: (id: string) => Promise<void>;
};
const explanations: Record<string, string> = {
  dataset_snapshot_id_mismatch: "两次运行的数据版本不同。请用同一份数据重新评估。",
  dataset_snapshot_id_missing: "某次运行缺少数据版本。请核实并在结果中记录数据快照。",
  eval_protocol_version_mismatch: "评估协议不同。请用相同的指标定义和评估方法重新评估。",
  eval_protocol_version_missing: "某次运行缺少评估协议。请在结果中补上评估协议版本。",
  split_fingerprint_mismatch: "测试划分不同。请用同一批测试样本重新评估。",
  split_fingerprint_missing: "测试划分缺少记录。请导出逐样本预测，或补上能核实的划分指纹。",
  split_algorithm_mismatch: "两次划分指纹的计算方式不同。请用相同方式重新导出。",
  test_labels_mismatch: "同一测试样本的真实标签或问题文本发生了变化。请用同一份标注重新评估。",
  class_labels_mismatch: "类别编号与名称对不上。请统一两次运行的标签映射。",
  task_mismatch: "两次运行的任务类型不同。请选择同一任务的两次运行。",
  task_missing: "某次运行缺少任务类型。请补上任务类型后重新同步。",
  test_n_mismatch: "两次运行记录的测试样本数不同。请核对评估脚本读取的测试数据。",
};
const sideTitle = { baseline: "参照运行", candidate: "本次运行" };
const explain = (failure: unknown) => failure instanceof Error ? failure.message : "操作未完成，请重试。";

export function RunComparison({ base, runs, loading = false, loadingError, retryLoading, project, loadMore, loadingMore = false }: {
  base: string; runs: Run[]; loading?: boolean; project?: ProjectOptions;
  loadingError?: string; retryLoading?: () => void;
  loadMore?: () => void; loadingMore?: boolean;
}) {
  const [baselineChoice, setBaselineChoice] = useState<string | null>(null);
  const [candidate, setCandidate] = useState("");
  const [mode, setMode] = useState<"default" | "rules">("default");
  const [check, setCheck] = useState<{ key: string; data?: Readiness; error?: string } | null>(null);
  const [retry, setRetry] = useState(0);
  const [action, setAction] = useState<"running" | "saving" | null>(null);
  const [error, setError] = useState("");
  const checkId = useId();
  const pinned = project?.pinned;
  const baseline = baselineChoice ?? pinned?.id ?? "";
  const choices = pinned && !runs.some(run => run.id === pinned.id) ? [pinned, ...runs] : runs;
  const pair = baseline && candidate && baseline !== candidate
    ? base + "/comparison-readiness?" + new URLSearchParams({ baseline_id: baseline, candidate_id: candidate })
    : "";
  const checkKey = pair + "|" + (project?.profileVersion || "");
  const current = check?.key === checkKey ? check : null;
  const active = !!pair && !!current?.data && !action;

  useEffect(() => {
    if (!pair) return;
    const controller = new AbortController();
    api<Readiness>(pair, { signal: controller.signal })
      .then(data => { if (!controller.signal.aborted) setCheck({ key: checkKey, data }); })
      .catch(failure => { if (!controller.signal.aborted) setCheck({ key: checkKey, error: explain(failure) }); });
    return () => controller.abort();
  }, [pair, checkKey, retry]);

  async function submit(selectedMode: "research" | "rules" | "default") {
    if (!active) return;
    setError("");
    setAction("running");
    try {
      const result = await api<{ review_id: string }>(base + "/reviews", json("POST", {
        baseline_id: baseline, candidate_id: candidate, mode: selectedMode,
      }));
      window.location.hash = reviewHref(base, result.review_id);
    } catch (failure) { setError(explain(failure)); }
    finally { setAction(null); }
  }

  async function saveBaseline() {
    if (!project?.saveBaseline || !baseline) return;
    setAction("saving");
    setError("");
    try {
      await project.saveBaseline(baseline);
      setBaselineChoice(null);
    } catch (failure) { setError(explain(failure)); }
    finally { setAction(null); }
  }

  const cta = !project ? "生成复盘" : current?.data && current.data.status !== "comparable"
    ? "生成核对记录" : "生成实验复盘";
  return <form id="compare-runs" tabIndex={-1} className="panel run-comparison" onSubmit={event => {
    event.preventDefault(); void submit(project ? "research" : mode);
  }} aria-label="比较两次运行">
    <header className="comparison-header">
      <h2>比较两次运行</h2>
      {loading ? <p className="muted" role="status">正在读取实验结果…</p> : loadingError && !choices.length ? null :
        <p className="muted">{loadMore ? "已显示" : "已识别"} {choices.length} 次运行</p>}
    </header>
    {loadingError && <div className="notice error" role="alert">
      <p>{choices.length ? "最近一次同步失败，仍可使用已显示的运行。" : "暂时无法读取运行记录。"} {loadingError}</p>
      {retryLoading && <button type="button" className="quiet" onClick={retryLoading}>重试读取运行</button>}
    </div>}
    {!!choices.length && <div className="comparison-pair">
      <div><label>{project ? "参照运行" : "基线实验"}
        <select data-intent-focus value={baseline} disabled={!!action} aria-describedby={checkId + "-baseline"} onChange={event => {
          const next = event.target.value; setBaselineChoice(next); setError("");
          if (next === candidate) setCandidate("");
        }}>
          <option value="">选择参照运行</option>
          {choices.map(run => <option key={run.id} value={run.id}>{run.run_id}</option>)}
        </select>
      </label><small id={checkId + "-baseline"}>选作比较起点，例如当前认可的基线。</small></div>
      <div><label>{project ? "本次运行" : "候选实验"}
        <select value={candidate} disabled={!!action} aria-describedby={checkId + "-candidate"} onChange={event => {
          setCandidate(event.target.value); setError("");
        }}>
          <option value="">选择本次运行</option>
          {choices.filter(run => run.id !== baseline).map(run => <option key={run.id} value={run.id}>{run.run_id}</option>)}
        </select>
      </label><small id={checkId + "-candidate"}>选择这次想检查变化的运行。</small></div>
    </div>}
    {loadMore && <button className="quiet" type="button" disabled={loadingMore} onClick={loadMore}>
      {loadingMore ? "正在读取…" : "加载更早的运行"}
    </button>}
    <div className="comparison-status" id={checkId} aria-live="polite">
      {pair ? !current ? <p>正在核对测试样本和评估口径…</p> : current.error ? <p>
        {current.error} <button className="quiet" type="button" onClick={() => {
          setCheck(null); setRetry(value => value + 1);
        }}>重新检查</button>
      </p> : current.data && <PairReadiness check={current.data} /> : loading || (loadingError && !choices.length) ? null :
        choices.length >= 2 ? <p>{!baseline ? "先选参照运行，工作台会用它核对本次运行。" :
          "选好本次运行后，工作台会核对两侧的测试样本和指标口径。"}</p> : <p>
          {project ? <>{choices.length === 1 ? "还差一次运行。" : "比较至少需要两次运行。"}把已完成的结果放进 <code>experiments/</code>，工作台会自动读取。</> :
            "导入两次实验后即可比较。"}
        </p>}
    </div>
    {current?.data?.candidate_history?.status === "already_run" &&
      <HistoryNotice base={base} result={current.data.candidate_history} comparison />}
    {error && <p className="notice error" role="alert">{error}</p>}
    {!project && <label>调查方式<select value={mode} onChange={event => setMode(event.target.value === "rules" ? "rules" : "default")}>
      <option value="default">按需调查</option><option value="rules">仅规则</option>
    </select></label>}
    <div className="comparison-actions">
      <button className="primary" disabled={!active}>{action === "running" ? "正在提交…" : cta}</button>
      {project && <small>{project.modelStatus}</small>}
    </div>
    {project && <details className="comparison-options">
      <summary>比较选项</summary>
      {pinned && <p className="muted">默认参照 <strong>{pinned.run_id}</strong></p>}
      {!!project.missingPin && <p className="muted">默认参照 {project.missingPin} 尚未同步，请检查该运行目录。</p>}
      <div className="inline">
        <button type="button" disabled={!project.saveBaseline || !!action || !baseline || baseline === pinned?.id}
          onClick={() => void saveBaseline()}>保存为默认参照</button>
        <button type="button" disabled={!active} onClick={() => void submit("rules")}>仅对比指标</button>
      </div>
    </details>}
  </form>;
}

function PairReadiness({ check }: { check: Readiness }) {
  const pending = check.status !== "comparable";
  const missing = (["baseline", "candidate"] as const).filter(side => !check.sides[side].has_predictions);
  const needsPredictions = check.task === "classification" || check.task === "qa";
  const diff = check.sample_diff;
  return <div className={pending ? "check-attention" : "check-ready"}>
    <strong>{check.status === "incompatible" ? "不可直接比较" : pending ? "比较条件待核实" :
      check.primary_check ? "测试范围一致，主指标待核实" :
      needsPredictions && missing.length ? "可以比较汇总指标" : "可以比较"}</strong>
    {pending ? <>
      <ul>{check.reasons.map(reason => <li key={reason}>{explanations[reason] || "请核对两次运行的评估记录。"}</li>)}</ul>
      {diff && <p>
        对齐两份 <code>predictions.jsonl</code> 后，只在参照运行中的样本 <strong>{diff.baseline_only}</strong> 条
        {!!diff.baseline_examples.length && <>（如 <code>{diff.baseline_examples.join("、")}</code>）</>}，
        只在本次运行中的样本 <strong>{diff.candidate_only}</strong> 条
        {!!diff.candidate_examples.length && <>（如 <code>{diff.candidate_examples.join("、")}</code>）</>}。
      </p>}
      <p>可以换一组运行，或生成一份记录说明比较条件哪里不一致。</p>
    </> : <p>测试样本 {check.sides.baseline.test_n.toLocaleString("zh-CN")} 条，数据版本、测试划分和评估协议一致。</p>}
    {needsPredictions && !!missing.length && <p>
      {missing.map(side => `${sideTitle[side]}「${check.sides[side].run_id}」`).join("、")}缺少逐样本预测。
      请用新的运行名重新导出 <code>run.json</code> 和 <code>predictions.jsonl</code>，再核对{check.task === "qa" ? "回答陈述" : "错分去向"}。
    </p>}
    {check.primary_check && <p>
      请核对 <code>{check.primary_metric}</code> 的指标定义和结果
      {!!check.primary_check.missing_sides.length && <>，缺失侧为{check.primary_check.missing_sides.map(side => sideTitle[side]).join("、")}</>}。
    </p>}
  </div>;
}
