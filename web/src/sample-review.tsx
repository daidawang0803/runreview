import { useEffect, useState } from "react";
import { api, type Check } from "./api";

type Category = "new" | "fixed";
export type SampleFocus = { label: number; category: Category };
type Change = { actual: number; baseline: number; candidate: number; delta: number };
type Sample = { sample_id: string; actual: number; baseline: number; candidate: number; priority: boolean; pixels: number[] | null };
type Claim = { text: string; context_supported: boolean | null; adjudication: "supported" | "unsupported" | "contradicted" | null; context_ref: string };
type Result = {
  status: "ready"; sample_count: number; new_errors: number; fixed_errors: number; focus_labels: number[]; focus_new_errors: number;
  confusions: ({ predicted: number; sources: Change[]; source_count: number } & Omit<Change, "actual">)[];
  confusion_count: number; total: number; items: Sample[]; sources: { run_id: string; sha256: string }[];
} | { status: "report_pending" | "not_comparable" | "missing_predictions" | "invalid_predictions" }
  | { status: "qa_ready"; total: number; questions: { id: string; question: string; baseline: Claim[]; candidate: Claim[] }[] };
const pageSize = 12;
const unavailable = {
  report_pending: "报告生成后可以查看逐样本变化。",
  not_comparable: "这两次实验的测试范围需要核实，暂时无法按样本对齐。",
  missing_predictions: "这次复盘缺少一侧或两侧的逐样本预测。两侧都提供 predictions.jsonl 后才能列出错分样本。",
  invalid_predictions: "逐样本预测的校验失败，或两侧的样本 ID 和真实标签无法对齐。",
};

export function SampleReviewSection({ path, checks, focus }: { path: string; checks: Check[]; focus?: SampleFocus }) {
  const [data, setData] = useState<Result | null>(null);
  const [category, setCategory] = useState<Category>("new");
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  const [label, setLabel] = useState("");
  const [opened, setOpened] = useState(false);
  const classes = new Map(checks.filter(check => check.metric === "recall" && /^label_\d+$/.test(check.slice_key || ""))
    .map(check => [check.slice_key!.slice(6), check]));
  const name = (value: number | string) => classes.get(String(value))?.slice_label || String(value);
  const changed = [...classes].filter(([, check]) => check.delta_display != null && Number(check.delta_display) !== 0);
  const improvements = changed.filter(([, check]) => Number(check.delta_display) > 0)
    .sort((a, b) => Number(b[1].delta_display) - Number(a[1].delta_display));
  const regressions = changed.filter(([, check]) => Number(check.delta_display) < 0)
    .sort((a, b) => Number(a[1].delta_display) - Number(b[1].delta_display));

  useEffect(() => {
    if (!focus) return;
    setLabel(String(focus.label));
    setCategory(focus.category);
    setOffset(0);
    setOpened(true);
  }, [focus]);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError("");
    const filter = label ? `&label=${encodeURIComponent(label)}` : "";
    api<Result>(`${path}/sample-review?category=${category}&offset=${offset}&limit=${pageSize}${filter}`, { signal: controller.signal })
      .then(result => { if (!controller.signal.aborted) setData(result); })
      .catch(failure => { if (!controller.signal.aborted) setError(failure.message); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [path, category, offset, retry, label]);

  function show(next: Category) {
    setCategory(next);
    setOffset(0);
  }

  const heading = data?.status === "qa_ready" ? "逐条核对问答陈述" : "逐样本错分复核";
  return <section id="sample-review" className="sample-review" aria-label={heading}>
    <div className="panel-title"><h3>{heading}</h3><span className="muted sample-source">{data?.status === "ready" ? `${label ? `类别 ${name(label)}` : "同一测试集"} · ${data.sample_count} 个样本` : ""}</span></div>
    {error && <div className="notice error" role="alert">{error} <button className="quiet" onClick={() => setRetry(value => value + 1)}>重试</button></div>}
    {!data && loading && <p className="muted" role="status">正在对齐两侧预测…</p>}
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
    {data?.status === "ready" && <>
      {!!changed.length && <section aria-label="类别召回变化" className="recall-changes">
        {([["召回下降", regressions, "new"], ["召回改善", improvements, "fixed"]] as const).map(([title, entries, kind]) =>
          <div key={title}><h4>{title}</h4>{entries.length ? <ul>{entries.slice(0, 4).map(([id, check]) => <li key={id}>
            <button onClick={() => { setLabel(id); show(kind); setOpened(true); }}>
              <span>类别 {name(id)}</span><small className="numeric">{Number(check.delta_display) > 0 ? "+" : ""}{Number(check.delta_display).toFixed(2)} pp</small>
            </button></li>)}</ul> : <small>无</small>}</div>)}
      </section>}
      <div className="sample-totals"><div><strong>{data.new_errors}</strong> 新增错分</div><div><strong>{data.fixed_errors}</strong> 已纠正</div></div>
      {!label && data.focus_new_errors > 0 && <p className="sample-priority">优先复核类别 {data.focus_labels.map(name).join("、")} 中的 {data.focus_new_errors} 个新增错分。</p>}
      <details className="sample-details" open={opened} onToggle={event => setOpened(event.currentTarget.open)}>
        <summary>查看错分清单</summary>
        {!!classes.size && <label>真实类别<select aria-label="真实类别" value={label} onChange={event => { setLabel(event.target.value); setOffset(0); }}>
          <option value="">全部类别</option>{[...classes].map(([id]) => <option key={id} value={id}>{name(id)}</option>)}
        </select></label>}
        <div className="sample-kinds inline" aria-label="样本类型">
          <button aria-pressed={category === "new"} onClick={() => show("new")}>新增错分 {data.new_errors}</button>
          <button aria-pressed={category === "fixed"} onClick={() => show("fixed")}>已纠正 {data.fixed_errors}</button>
        </div>
        {loading ? <p className="muted" role="status">正在读取样本…</p> : !error && (data.items.length ? <>
          <ul className="sample-list">{data.items.map(sample => <SampleRow key={sample.sample_id} sample={sample} name={name} />)}</ul>
          {data.total > pageSize && <div className="inline sample-pages">
            <button disabled={offset === 0} onClick={() => setOffset(value => Math.max(0, value - pageSize))}>上一页</button>
            <span>{offset + 1}–{offset + data.items.length} / {data.total}</span>
            <button disabled={offset + data.items.length >= data.total} onClick={() => setOffset(value => value + pageSize)}>下一页</button>
          </div>}
        </> : <p className="muted">这一组没有对应样本。</p>)}
      </details>
      <div className="sample-confusions">
        <h4>错判流向</h4>
        <p className="muted">{label ? "查看选中类别被误判到了哪些类别。" : "比较整份测试集中，有多少其他类别被误判成同一个类别。"}</p>
        {data.confusions.length ? <ul>{data.confusions.map(group => <li key={group.predicted}>
          <strong>误判为 {name(group.predicted)} · {group.baseline} → {group.candidate}（+{group.delta}）</strong>
          <p>{group.sources.map(source => `真实类别 ${name(source.actual)}：${source.baseline} → ${source.candidate}`).join("，")}
            {group.source_count > group.sources.length && `，另有 ${group.source_count - group.sources.length} 个类别变化`}</p>
        </li>)}</ul> : <p>各预测类别的错判数均未净增加。</p>}
        {data.confusion_count > data.confusions.length && <small>显示错判增加最多的 {data.confusions.length} 项，共 {data.confusion_count} 项。</small>}
      </div>
      <details className="sample-provenance"><summary>预测文件来源</summary><ul className="sources">{data.sources.map((source, index) => <li key={index}>
        <strong>{index === 0 ? "基线" : "候选"} · {source.run_id}</strong><code>predictions.jsonl · SHA-256 {source.sha256}</code>
      </li>)}</ul></details>
    </>}
  </section>;
}

function SampleRow({ sample, name }: { sample: Sample; name: (value: number) => string }) {
  return <li className="sample-row">
    {sample.pixels ? <div className="sample-image" role="img" aria-label={`样本 ${sample.sample_id} 的 8 × 8 原始灰度图`}>
      {sample.pixels.map((value, index) => <span key={index} style={{ opacity: value / 16 }} />)}
    </div> : <small className="sample-no-image">无原图</small>}
    <div className="sample-predictions">
      <div className="inline"><code>{sample.sample_id}</code>{sample.priority && <span className="badge triggered">触发提醒类别</span>}</div>
      <dl><div><dt>真实标签</dt><dd>{name(sample.actual)}</dd></div><div><dt>基线预测</dt><dd>{name(sample.baseline)}</dd></div>
        <div><dt>候选预测</dt><dd className={sample.candidate === sample.actual ? "prediction-correct" : "warning"}>{name(sample.candidate)}</dd></div></dl>
    </div>
  </li>;
}
