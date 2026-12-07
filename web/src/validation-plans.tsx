import { useEffect, useState, type FormEvent } from "react";
import { api, json, reviewHref, type Check, type Run } from "./api";

export type PlanOrigin = {
  kind: "suggestion" | "question"; index: number; hypothesis: string; controls: string;
  evidence: string[]; targetMetric?: string; guardMetric?: string; parameter?: string;
};
type MetricRef = { metric: string; slice_key: string | null };
type Attempt = {
  candidate_id: string; candidate_run: string; review_id: string; status: string; summary: string | null;
  comparison_status: string | null; metrics: (MetricRef & { check: Check | null })[]; can_decide: boolean;
  verdict: string | null; notes: string | null;
  changes: { parameter_changed: boolean; parameters: { key: string; before: unknown; after: unknown;
    before_present: boolean; after_present: boolean }[]; fixed_fields_changed: string[]; imported_after_plan: boolean };
};
type Plan = { id: string; baseline_run: string; spec: { source_text: string; hypothesis: string; parameter: string;
  controls: string; criterion: string; target: MetricRef; guards: MetricRef[] }; attempts: Attempt[] };
export type SourcePair = { id: string; name: string }[];
const message = (error: unknown) => error instanceof Error ? error.message : "操作未完成，请重试。";
const metricKey = (row: MetricRef) => row.metric + (row.slice_key ? ":" + row.slice_key : "");
const metricName = (row: Check) => row.slice_key ? (row.slice_label || row.slice_key) + " 召回率" : row.metric;
const outcomes: Record<string, string> = { supported: "支持假设", unsupported: "未支持假设", inconclusive: "证据不足" };
const scopes: Record<string, string> = { comparable: "评估口径可比", incompatible: "评估口径冲突", unverified: "评估口径待核实" };

export function ValidationPlans({ path, base, pair, checks, origin, clearOrigin }: {
  path: string; base: string; pair: SourcePair; checks: Check[]; origin: PlanOrigin | null; clearOrigin: () => void;
}) {
  const [plans, setPlans] = useState<Plan[]>([]);
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  const [runs, setRuns] = useState<Run[]>([]);
  const [more, setMore] = useState(false);
  const [busy, setBusy] = useState(false);
  const label = (item: MetricRef) => {
    const check = checks.find(candidate => metricKey(candidate) === metricKey(item));
    return check ? metricName(check) : metricKey(item);
  };
  const update = () => setRevision(value => value + 1);
  useEffect(() => {
    const controller = new AbortController();
    let timer: number | undefined;
    async function fetchPlans() {
      try {
        const rows = await api<Plan[]>(path, {signal: controller.signal});
        if (controller.signal.aborted) return;
        setPlans(rows);
        if (rows.some(plan => plan.attempts.some(item => !["finished", "failed"].includes(item.status)))) {
          timer = window.setTimeout(fetchPlans, 1500);
        }
      } catch (error) {
        if (!controller.signal.aborted) setError(message(error));
      }
    }
    void fetchPlans();
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [path, revision]);

  async function loadRuns(append = false) {
    setBusy(true); setError("");
    try {
      const rows = await api<Run[]>(base + "/runs?limit=100&offset=" + (append ? runs.length : 0));
      setRuns(previous => append ? [...previous, ...rows] : rows);
      setMore(rows.length === 100);
    } catch (error) { setError(message(error)); }
    finally { setBusy(false); }
  }

  return <section id="validation-plans" className="validation-plans" aria-label="验证计划">
    <h3>验证计划</h3>
    {error && <p className="notice error" role="alert">{error}</p>}
    {origin && <PlanEditor key={origin.kind + origin.index} {...{path, pair, checks, origin}}
      done={() => { clearOrigin(); update(); }} cancel={clearOrigin} />}
    {!origin && plans.length === 0 && <p className="muted">从一条建议或待验证问题创建计划，随后关联你跑出的新实验。</p>}
    {plans.map(plan => <article className="validation-card" key={plan.id}>
      <h4>{plan.spec.hypothesis}</h4>
      <dl>
        <div><dt>来源</dt><dd>{plan.spec.source_text}</dd></div>
        <div><dt>验证基线</dt><dd><code>{plan.baseline_run}</code></dd></div>
        <div><dt>唯一变量</dt><dd><code>{plan.spec.parameter}</code></dd></div>
        <div><dt>目标与守护</dt><dd>{label(plan.spec.target)} · 同时检查 {plan.spec.guards.map(label).join("、")}</dd></div>
        <div><dt>固定条件</dt><dd>{plan.spec.controls}</dd></div>
        <div><dt>判读条件</dt><dd>{plan.spec.criterion}</dd></div>
      </dl>
      <details onToggle={event => { if (event.currentTarget.open && runs.length === 0) void loadRuns(); }}>
        <summary>关联新实验</summary>
        <div className="inline"><button className="quiet" onClick={() => void loadRuns()} disabled={busy}>刷新实验列表</button>
          {more && <button className="quiet" onClick={() => void loadRuns(true)} disabled={busy}>加载更早的实验</button>}</div>
        <AttachRun path={path + "/" + plan.id} available={runs.filter(run =>
          !pair.some(item => item.id === run.id) && !plan.attempts.some(attempt => attempt.candidate_id === run.id))}
          done={update} />
      </details>
      {plan.attempts.map(attempt => <AttemptResult key={attempt.candidate_id} attempt={attempt} refresh={update} base={base}
        path={path + "/" + plan.id + "/attempts/" + attempt.candidate_id + "/verdict"} />)}
    </article>)}
  </section>;
}

function PlanEditor({ path, pair, checks, origin, done, cancel }: {
  path: string; pair: SourcePair; checks: Check[]; origin: PlanOrigin; done: () => void; cancel: () => void;
}) {
  const byKey = new Map(checks.filter(item => item.delta_display != null).map(item => [metricKey(item), item]));
  const options = [...byKey.values()];
  const selected = options.find(item => item.slice_key && origin.evidence.includes(item.evidence_id)) ||
    options.find(item => item.metric === origin.targetMetric && !item.slice_key) ||
    options.find(item => origin.evidence.includes(item.evidence_id)) || options[0];
  const primary = options.find(item => !item.slice_key && item.metric === (origin.guardMetric || "macro_f1") && item !== selected) ||
    options.find(item => !item.slice_key && item !== selected) || options.find(item => item !== selected);
  const [target, setTarget] = useState(selected ? metricKey(selected) : "");
  const [guard, setGuard] = useState(primary ? metricKey(primary) : "");
  const [otherGuard, setOtherGuard] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const unique = new Set([target, guard, otherGuard].filter(Boolean));
  const duplicate = unique.size !== (otherGuard ? 3 : 2);
  function selectMetric(key: string) {
    const entry = byKey.get(key)!;
    return {metric: entry.metric, slice_key: entry.slice_key};
  }
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || duplicate) return;
    const form = new FormData(event.currentTarget);
    setError(""); setBusy(true);
    try {
      await api(path, json("POST", {
        source_kind: origin.kind, source_index: origin.index, baseline_id: form.get("baseline"),
        hypothesis: form.get("hypothesis"), parameter: form.get("parameter"), controls: form.get("controls"),
        criterion: form.get("criterion"), target: selectMetric(target), guards: [guard, otherGuard].filter(Boolean).map(selectMetric),
      }));
      done();
    } catch (error) { setError(message(error)); }
    finally { setBusy(false); }
  }
  const metricOptions = options.map(item => <option value={metricKey(item)} key={metricKey(item)}>{metricName(item)}</option>);
  return <form className="research-editor validation-editor" onSubmit={save}>
    <p>来自第 {origin.index + 1} 条{origin.kind === "suggestion" ? "建议" : "待验证问题"}。保存后可关联复跑结果。</p>
    <label>要验证的假设<textarea name="hypothesis" rows={2} defaultValue={origin.hypothesis} required minLength={3} maxLength={800} /></label>
    <div className="validation-grid">
      <label>验证基线<select name="baseline" defaultValue={pair.at(-1)?.id}>{pair.map(run => <option value={run.id} key={run.id}>{run.name}</option>)}</select></label>
      <label>只改一个参数<input name="parameter" defaultValue={origin.parameter} required pattern="[A-Za-z0-9][A-Za-z0-9_.\x2d]{0,95}" placeholder="class_weight" /></label>
      <label>目标指标<select value={target} onChange={event => setTarget(event.target.value)}>{metricOptions}</select></label>
      <label>守护指标<select value={guard} onChange={event => setGuard(event.target.value)}>{metricOptions}</select></label>
      <label>额外守护指标<select value={otherGuard} onChange={event => setOtherGuard(event.target.value)}><option value="">无</option>{metricOptions}</select></label>
    </div>
    <label>固定哪些条件<textarea name="controls" rows={2} defaultValue={origin.controls} required minLength={3} maxLength={800} /></label>
    <label>怎么判断是否支持<textarea name="criterion" rows={2} required minLength={3} maxLength={800}
      placeholder="比如目标召回改善，两项守护指标均达到验证基线。" /></label>
    {duplicate && <p className="muted">请选择不同的目标指标和守护指标。</p>}
    {error && <p className="notice error" role="alert">{error}</p>}
    <div className="inline"><button type="submit" className="primary" disabled={busy || duplicate}>保存验证计划</button>
      <button type="button" className="quiet" onClick={cancel} disabled={busy}>取消</button></div>
  </form>;
}

function AttachRun({ path, available, done }: { path: string; available: Run[]; done: () => void }) {
  const [candidate, setCandidate] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function attach(event: FormEvent) {
    event.preventDefault();
    if (!candidate || busy) return;
    setError(""); setBusy(true);
    try {
      await api(path + "/attempts", json("POST", {candidate_id: candidate}));
      setCandidate(""); done();
    } catch (error) { setError(message(error)); }
    finally { setBusy(false); }
  }
  return <form className="research-editor" onSubmit={attach}>
    <label>新实验<select value={candidate} onChange={event => setCandidate(event.target.value)} required>
      <option value="">{available.length ? "选择一次已同步运行" : "暂无可关联的运行"}</option>
      {available.map(run => <option value={run.id} key={run.id}>{run.run_id}</option>)}
    </select></label>
    {error && <p className="notice error" role="alert">{error}</p>}
    <button disabled={!candidate || busy}>关联并核对</button>
  </form>;
}

function AttemptResult({ path, base, attempt, refresh }: { path: string; base: string; attempt: Attempt; refresh: () => void }) {
  const [verdict, setVerdict] = useState(attempt.verdict || "inconclusive");
  const [notes, setNotes] = useState(attempt.notes || "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const show = (value: unknown, present: boolean) => present ? JSON.stringify(value) : "缺失";
  async function assess(event: FormEvent) {
    event.preventDefault();
    setError(""); setBusy(true);
    try {
      const response = await fetch("/api/v1" + path, json("PUT", {verdict, notes}));
      if (!response.ok) throw Error((await response.json()).message || "判读未保存。");
      refresh();
    } catch (error) { setError(message(error)); }
    finally { setBusy(false); }
  }
  return <div className="validation-result">
    <h4>{attempt.candidate_run}</h4>
    <p>{attempt.comparison_status ? scopes[attempt.comparison_status] : attempt.status === "failed" ? "核对失败" : "正在核对实验…"}</p>
    {attempt.changes.imported_after_plan === false && <p className="muted">这次运行在计划创建前已导入，按回顾性结果看待。</p>}
    {attempt.summary && <p>{attempt.summary}</p>}
    <ul>{attempt.metrics.map((row, index) => <li key={metricKey(row)}>
      {index ? "守护" : "目标"} · {row.check ? metricName(row.check) : metricKey(row)} · {formatCheck(row.check)}
    </li>)}</ul>
    {attempt.changes.parameters.map(change => <p key={change.key}>参数 {change.key} · {show(change.before, change.before_present)} → {show(change.after, change.after_present)}</p>)}
    {!!attempt.changes.fixed_fields_changed.length && <p>其余变更 · {attempt.changes.fixed_fields_changed.join("、")}</p>}
    {attempt.comparison_status && !attempt.can_decide && <p className="muted">口径、指标或单变量条件尚未核实，当前只能记录证据不足。</p>}
    {attempt.comparison_status && <a href={reviewHref(base, attempt.review_id)}>打开验证证据报告</a>}
    {attempt.verdict && <p role="status">已判读 · {outcomes[attempt.verdict]}。{attempt.notes}</p>}
    {attempt.comparison_status && <form className="research-editor" onSubmit={assess}>
      <label>判读<select value={verdict} onChange={event => setVerdict(event.target.value)}>
        {Object.entries(outcomes).filter(([key]) => attempt.can_decide || key === "inconclusive")
          .map(([key, label]) => <option key={key} value={key}>{label}</option>)}
      </select></label>
      <label>判读说明<textarea rows={2} value={notes} onChange={event => setNotes(event.target.value)} required minLength={3} maxLength={800} /></label>
      {error && <p className="notice error" role="alert">{error}</p>}
      <button disabled={busy || notes.trim().length < 3}>保存判读</button>
    </form>}
  </div>;
}

function formatCheck(check: Check | null) {
  if (!check || check.delta_display == null) return "暂不可核对";
  const percent = check.delta_unit === "pp";
  const number = (value: string | null) => value == null ? "—" : percent ? (100 * Number(value)).toFixed(2) + "%" : value;
  const delta = Number(check.delta_display);
  return `${number(check.baseline)} → ${number(check.candidate)}（${delta > 0 ? "+" : ""}${delta.toFixed(2)}${percent ? " pp" : ""}）`;
}
