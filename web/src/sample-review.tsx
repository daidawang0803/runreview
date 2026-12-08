import { useEffect, useState } from "react";
import { api } from "./api";

type ClassificationSummary = {
  status: "ready";
  sample_count: number;
  baseline_correct: number;
  candidate_correct: number;
  new_errors: number;
  fixed_errors: number;
  classes: { id: number; name: string }[];
  destinations: { id: number; label: string; count: number }[];
};
type Claim = { text: string; context_supported: boolean | null; adjudication: "supported" | "unsupported" | "contradicted" | null; context_ref: string };
type Result = ClassificationSummary
  | { status: "report_pending" | "not_comparable" | "missing_predictions" | "invalid_predictions" }
  | { status: "qa_ready"; total: number; questions: { id: string; question: string; baseline: Claim[]; candidate: Claim[] }[] };
type Response = { query: string; data?: Result; error?: string };
const pageSize = 12;
const unavailable = {
  report_pending: "报告生成后可以查看错分摘要。",
  not_comparable: "两次实验的测试范围待核实，暂时无法按样本汇总。",
  missing_predictions: "生成错分摘要需要两次实验的逐样本预测文件（predictions.jsonl）。",
  invalid_predictions: "预测文件校验失败，或两次实验的样本 ID 和真实标签无法对齐。",
};

export function SampleReviewSection({ path, label, selectLabel }: {
  path: string; label: number | null; selectLabel: (label: number | null) => void;
}) {
  const [response, setResponse] = useState<Response | null>(null);
  const [offset, setOffset] = useState(0);
  const [retry, setRetry] = useState(0);
  const filter = label == null ? "" : `&label=${label}`;
  const query = `${path}/sample-review?summary_only=true&offset=${offset}&limit=${pageSize}${filter}`;
  const current = response?.query === query ? response : null;
  const data = current?.data;
  const classes = response?.data?.status === "ready" ? response.data.classes : [];

  useEffect(() => {
    const controller = new AbortController();
    api<Result>(query, { signal: controller.signal })
      .then(result => { if (!controller.signal.aborted) setResponse({ query, data: result }); })
      .catch(failure => { if (!controller.signal.aborted) setResponse({ query, error: failure.message }); });
    return () => controller.abort();
  }, [query, retry]);

  const heading = data?.status === "qa_ready" ? "逐条核对问答陈述" : "错分摘要";
  const className = label == null ? undefined : classes.find(item => item.id === label)?.name ?? `类别 ${label}`;
  return <section id="sample-review" tabIndex={-1} className="sample-review" aria-label={heading}>
    <div className="panel-title">
      <h3>{heading}</h3>
      {!!classes.length && <label className="sample-filter">真实类别
        <select value={label ?? ""} onChange={event => selectLabel(event.target.value === "" ? null : Number(event.target.value))}>
          <option value="">全部类别</option>{classes.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
        </select>
      </label>}
    </div>
    {current?.error && <div className="notice error" role="alert">{current.error} <button className="quiet"
      onClick={() => { setResponse(null); setRetry(value => value + 1); }}>重试</button></div>}
    {!current && <p className="muted" role="status">正在对齐两侧预测…</p>}
    {data?.status === "ready" && <ClassificationText data={data} label={className} />}
    {data && data.status !== "ready" && data.status !== "qa_ready" && <p className="muted">{unavailable[data.status]}</p>}
    {data?.status === "qa_ready" && <>
      {data.questions.map(question => <details key={question.id} className="sample-details">
        <summary>{question.question}</summary>
        {(["baseline", "candidate"] as const).map((side, index) => <div key={side}>
          <h4>{index ? "候选实验" : "基线实验"}</h4>
          <ul>{question[side].map((claim, i) => <li key={i}>
            <div>{claim.text}</div><small>上下文 {claim.context_supported === null ? "待判读" : claim.context_supported ? "支持" : "未支持"}
              {" · 参考事实 "}{claim.adjudication ? { supported: "支持", unsupported: "无依据", contradicted: "矛盾" }[claim.adjudication] : "待判读"}
              {claim.context_ref && " · " + claim.context_ref}</small>
          </li>)}</ul>
        </div>)}
      </details>)}
      {data.total > pageSize && <div className="inline sample-pages">
        <button disabled={offset === 0} onClick={() => setOffset(value => value - pageSize)}>上一页</button>
        <span>{offset + 1}–{offset + data.questions.length} / {data.total}</span>
        <button disabled={offset + data.questions.length >= data.total} onClick={() => setOffset(value => value + pageSize)}>下一页</button>
      </div>}
    </>}
  </section>;
}

function ClassificationText({ data, label }: { data: ClassificationSummary; label?: string }) {
  if (data.sample_count === 0) return <p className="muted">两次实验的测试集中没有该类别的样本。</p>;

  const { baseline_correct: baseline, candidate_correct: candidate, sample_count: total, destinations } = data;
  const other = data.new_errors - destinations.reduce((sum, group) => sum + group.count, 0);
  const first = destinations[0];
  const metric = label ? `${label} 召回` : "整体正确预测占比";
  return <p className="classification-summary">
    {metric}{baseline === candidate ? <>维持在 <strong>{candidate}/{total}</strong>。</> :
      <>从 <strong>{baseline}/{total}</strong> {candidate < baseline ? "降到" : "升到"} <strong>{candidate}/{total}</strong>。</>}
    {data.new_errors > 0 ? <>本轮有 <strong>{data.new_errors} 条新增错分</strong>，其中
      {destinations.map((group, index) => <span key={group.id}>
        {index > 0 ? "、" : " "}<strong>{group.count} 条被判为 {group.label}</strong>
      </span>)}{other > 0 && `，其余 ${other} 条被判为其他类别`}。
      {first && <>复核时可以先看 <strong>{label ? `${label} 被判为 ${first.label}` : `被错判为 ${first.label}`}</strong> 的这组。</>}
    </> : data.fixed_errors > 0 ? <>本轮纠正了 <strong>{data.fixed_errors} 条原有错分</strong>。</> : "本轮没有新增错分。"}
  </p>;
}
