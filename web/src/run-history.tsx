import { useEffect, useState } from "react";
import { api, json, reviewHref, runHref, type CandidateChanges, type ExperimentHistory, type Run } from "./api";

export function readCandidateValue(parameter: string | undefined, raw: string): CandidateChanges {
  if (!parameter || !/^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}$/.test(parameter) || !raw.trim()) {
    throw Error("请填写要检查的参数名和候选值。");
  }
  try { return { [parameter]: JSON.parse(raw) }; }
  catch { throw Error('候选值需要是 JSON。例如字符串 "balanced"、数字 0.2 或 null。'); }
}

export const checkHistory = (base: string, baselineId: string, changes: CandidateChanges, signal?: AbortSignal) =>
  api<ExperimentHistory>(base + "/experiment-history/check", {
    ...json("POST", { baseline_id: baselineId, candidate_changes: changes }), signal,
  });

const ratios = new Set(["accuracy", "macro_f1", "weighted_f1", "recall", "precision", "faithfulness", "hallucination_rate"]);
const formatMetric = (key: string, value: string) => ratios.has(key)
  ? (Number(value) * 100).toFixed(2) + "%" : value;
const metricLabels: Record<string, string> = { macro_f1: "Macro-F1", accuracy: "准确率", weighted_f1: "Weighted F1" };

export function HistoryNotice({ base, result, comparison = false }: {
  base: string; result: ExperimentHistory | null; comparison?: boolean;
}) {
  if (!result || result.status === "clear") return null;
  if (result.status === "unverified") return <p className="muted">
    缺少数据版本、测试划分或评估协议，无法确认同配置是否已跑过。
  </p>;
  return <section className="experiment-history" aria-label="已有运行">
    <strong>{comparison ? "本次运行回到了历史配置" : "该配置已有运行结果"}</strong>
    <ul>{result.matches.map(run => {
      const keys = ["macro_f1", "accuracy", ...Object.keys(run.metrics)]
        .filter((key, index, all) => key in run.metrics && all.indexOf(key) === index).slice(0, 2);
      return <li key={run.id}><a href={runHref(base, run.id)}>{run.run_id}</a>
        <small>种子 {run.train_seed}{run.same_seed ? "（相同）" : "（不同）"} · {
          keys.map(key => (metricLabels[key] || key) + " " + formatMetric(key, run.metrics[key])).join(" · ")
        }</small></li>;
    })}</ul>
  </section>;
}

type RunRecord = Run & { profile_version: string | null; default_run: string | null; code_version: string;
  checkpoint_ref?: string | null;
  train_seed: number; params: CandidateChanges; eval_protocol_version: string | null;
  reviews: { id: string; created_at: string; baseline_id: string }[] };

export function RunHistoryPage({ base, id }: { base: string; id: string }) {
  const [run, setRun] = useState<RunRecord | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const path = base + "/runs/" + encodeURIComponent(id);
  useEffect(() => {
    const controller = new AbortController();
    api<RunRecord>(path, { signal: controller.signal })
      .then(data => { if (!controller.signal.aborted) setRun(data); })
      .catch(failure => { if (!controller.signal.aborted) setError(failure.message); });
    return () => controller.abort();
  }, [path]);

  async function useAsBaseline() {
    if (!run?.profile_version || busy) return;
    setBusy(true); setError(""); setNotice("");
    try {
      const saved = await api<{ version: string }>(base + "/research-baseline",
        json("PUT", { expected: run.profile_version, run_id: id }));
      setRun({ ...run, default_run: run.run_id, profile_version: saved.version });
      setNotice("已设为项目默认参照，可回工作台选择下一次运行。");
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "保存默认参照失败");
      try { setRun(await api<RunRecord>(path)); } catch { /* Keep the saved run visible. */ }
    } finally { setBusy(false); }
  }

  const workspace = `#${base}/workspace`;
  return <>
    <a className="back" href={workspace}>← 科研工作台</a>
    <h1>{run?.run_id || "运行记录"}</h1>
    {error && <p className="notice error" role="alert">{error}</p>}
    {run ? <section className="panel research-section" aria-label="运行记录">
      <div className="inline">
        {run.default_run === run.run_id ? <span className="badge">当前默认参照</span> :
          run.profile_version && <button className="primary" disabled={busy} onClick={() => void useAsBaseline()}>
            {busy ? "正在设置参照…" : "回到这次实验继续"}
          </button>}
        <a className="button" href={workspace}>打开科研工作台</a>
      </div>
      {notice && <p role="status">{notice}</p>}
      <dl className="research-meta">
        <div><dt>模型</dt><dd>{run.model}</dd></div>
        <div><dt>代码版本</dt><dd><code>{run.code_version}</code></dd></div>
        <div><dt>训练种子</dt><dd>{run.train_seed}</dd></div>
        <div><dt>数据版本</dt><dd>{run.dataset_snapshot_id || "缺少记录"}</dd></div>
        <div><dt>评估协议</dt><dd>{run.eval_protocol_version || "缺少记录"}</dd></div>
      </dl>
      {run.checkpoint_ref && <p>检查点 <code>{run.checkpoint_ref}</code></p>}
      <p>{Object.entries(run.metrics).map(([key, value]) =>
        `${metricLabels[key] || key} ${formatMetric(key, value)}`).join(" · ")}</p>
      <details><summary>查看运行配置</summary>
        <pre className="research-wiki-body">{JSON.stringify(run.params, null, 2)}</pre>
      </details>
      <h2>相关复盘</h2>
      {run.reviews.length ? <ul className="research-papers">{run.reviews.map(review => <li key={review.id}>
        <a href={reviewHref(base, review.id)}>{new Date(review.created_at).toLocaleString("zh-CN")} · {
          review.baseline_id === id ? "用作参照" : "用作本次运行"
        }</a>
      </li>)}</ul> : <p className="muted">这次运行还没有已发布的复盘。</p>}
    </section> : !error && <p role="status">正在读取运行记录…</p>}
  </>;
}
