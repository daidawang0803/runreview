import { useEffect, useRef, useState, type FormEvent } from "react";
import { api, json, reviewHref, runHref, type CandidateChanges, type Check, type ExperimentHistory, type Run } from "./api";
import { AgentGoal } from "./agent-goal";
import { checkHistory, HistoryNotice, readCandidateValue } from "./run-history";

export type PlanOrigin = {
  kind: "suggestion" | "question" | "method_trial"; index: number; hypothesis: string; controls: string; procedure: string;
  evidence: string[]; targetMetric?: string; targetSlice?: string | null; guardMetric?: string; parameter?: string;
  direction: "improve" | "decline" | "different";
  referenceNeedsRun?: boolean;
  reference?: string; applicability?: string;
  candidateChanges?: CandidateChanges;
};
type MetricRef = { metric: string; slice_key: string | null };
type Attempt = {
  candidate_id: string; candidate_run: string; baseline_run: string; review_id: string; status: string; summary: string | null;
  comparison_status: string | null; metrics: (MetricRef & { check: Check | null })[]; can_decide: boolean;
  verdict: string | null; notes: string | null;
  changes: { parameter_changed: boolean; parameters: { key: string; before: unknown; after: unknown;
    before_present: boolean; after_present: boolean }[]; fixed_fields_changed: string[]; imported_after_plan: boolean;
    reference_preserves_evaluation?: boolean; matches_planned_value?: boolean; previous_runs?: { id: string; run_id: string }[] };
};
type Plan = { id: string; baseline_id: string; baseline_run: string; spec: { source_text: string; hypothesis: string; parameter: string;
  source_kind?: PlanOrigin["kind"]; source_index?: number; controls: string; procedure?: string; criterion: string;
  target: MetricRef; guards: MetricRef[]; candidate_changes?: CandidateChanges; repeat_reason?: string }; attempts: Attempt[] };
export type SourcePair = { id: string; name: string }[];
const message = (error: unknown) => error instanceof Error ? error.message : "操作未完成，请重试。";
const metricKey = (row: MetricRef) => row.metric + (row.slice_key ? ":" + row.slice_key : "");
const metricName = (row: Check) => row.slice_key ? (row.slice_label || row.slice_key) + " 召回率" : row.metric;
const outcomes: Record<string, string> = { supported: "支持假设", unsupported: "未支持假设", inconclusive: "证据不足" };
const scopes: Record<string, string> = { comparable: "评估口径可比", incompatible: "评估口径冲突", unverified: "评估口径待核实" };

function draftMetrics(options: Check[], draft: PlanOrigin) {
  const target = options.find(item => item.metric === draft.targetMetric && item.slice_key === (draft.targetSlice ?? null)) ||
    options.find(item => item.evidence_id === draft.evidence[0]) || options[0];
  const guard = options.find(item => !item.slice_key && item.metric === (draft.guardMetric || "macro_f1") && item !== target) ||
    options.find(item => !item.slice_key && item !== target) || options.find(item => item !== target);
  return {target, guard};
}

function judgeDraft(draft: PlanOrigin, target?: Check, guard?: Check, extra?: Check) {
  if (!target || !guard) return "";
  const outcome = {improve: "优于基线", decline: "比基线更差", different: "重现观察到的变化"}[draft.direction];
  const measure = `${metricName(target)}${outcome}`;
  const guards = [guard, extra].filter((item): item is Check => !!item).map(metricName).join("、");
  return draft.kind !== "question" ? `验证集上${measure}，同时${guards}至少维持基线水平。` :
    `验证集上检查${measure}这一现象能否复现，同时记录${guards}的变化。`;
}

export function ValidationPlans({ path, base, pair, checks, draft, allowTraining }: {
  path: string; base: string; pair: SourcePair; checks: Check[]; draft: PlanOrigin | null; allowTraining: boolean;
}) {
  const [plans, setPlans] = useState<Plan[] | null>(null);
  const [editing, setEditing] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  const [runs, setRuns] = useState<Run[]>([]);
  const [more, setMore] = useState(false);
  const [busy, setBusy] = useState(false);
  const options = [...new Map(checks.filter(item => item.delta_display != null).map(item => [metricKey(item), item])).values()];
  const defaults = draft ? draftMetrics(options, draft) : null;
  const draftVisible = draft && plans?.length === 0 && defaults?.target && defaults.guard;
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

  if (!error && !notice && !draftVisible && !plans?.length) return null;

  return <section id="validation-plans" className="validation-plans" aria-label="验证计划">
    <h3>{draftVisible ? "验证草案" : "已保存的验证计划"}</h3>
    {error && <p className="notice error" role="alert">{error}</p>}
    {notice && <p className="muted" role="status">{notice}</p>}
    {draftVisible && editing && <PlanEditor {...{path, base, pair, options}} origin={draft} runs={runs} busyLoading={busy}
      loadRuns={() => loadRuns(runs.length > 0)} more={more}
      done={() => { setPlans(null); setEditing(false); setNotice("已保存验证计划。实验跑完后可在这里关联结果。"); update(); }}
      cancel={() => setEditing(false)} />}
    {draftVisible && defaults.guard && !editing && <article className="validation-card validation-draft">
      <dl>
        <div><dt>要验证的假设</dt><dd>{draft.hypothesis}</dd></div>
        <div><dt>怎么跑</dt><dd>{draft.referenceNeedsRun ?
          <>参照 <code>{pair[0]?.name}</code> 的原配置，补跑并记录 <code>{draft.parameter}</code> 的对照组。</> :
          <>以 <code>{pair[0]?.name}</code> 为参照。</>} {draft.procedure}</dd></div>
        <div><dt>固定条件</dt><dd>{draft.controls}</dd></div>
        <div><dt>怎么判读</dt><dd>{judgeDraft(draft, defaults.target, defaults.guard)}</dd></div>
      </dl>
      <button type="button" className="primary" onClick={() => setEditing(true)}>查看并保存草案</button>
      <AgentGoal base={base} baselineId={pair[0].id} details={{...draft, baseline: pair[0].name, target: metricName(defaults.target),
        guards: [metricName(defaults.guard)], criterion: judgeDraft(draft, defaults.target, defaults.guard)}} />
    </article>}
    {plans?.map(plan => <article className="validation-card" key={plan.id}>
      <h4>{plan.spec.hypothesis}</h4>
      <dl>
        <div><dt>来源</dt><dd>{plan.spec.source_text}</dd></div>
        <div><dt>验证基线</dt><dd><code>{plan.baseline_run}</code></dd></div>
        <div><dt>唯一变量</dt><dd><code>{plan.spec.parameter}</code></dd></div>
        {plan.spec.candidate_changes && <div><dt>候选取值</dt><dd><code>{JSON.stringify(plan.spec.candidate_changes[plan.spec.parameter])}</code></dd></div>}
        {plan.spec.repeat_reason && <div><dt>复跑目的</dt><dd>{plan.spec.repeat_reason}</dd></div>}
        {plan.spec.procedure && <div><dt>怎么跑</dt><dd>{plan.spec.procedure}</dd></div>}
        <div><dt>目标与守护</dt><dd>{label(plan.spec.target)} · 同时检查 {plan.spec.guards.map(label).join("、")}</dd></div>
        <div><dt>固定条件</dt><dd>{plan.spec.controls}</dd></div>
        <div><dt>判读条件</dt><dd>{plan.spec.criterion}</dd></div>
      </dl>
      {allowTraining && <AgentGoal base={base} baselineId={plan.baseline_id} details={{...plan.spec,
        baseline: plan.baseline_run, target: label(plan.spec.target), guards: plan.spec.guards.map(label),
        candidateChanges: plan.spec.candidate_changes ?? (plan.baseline_id === pair[0]?.id && plan.spec.parameter === draft?.parameter &&
          plan.spec.source_kind === draft?.kind && plan.spec.source_index === draft?.index ? draft?.candidateChanges : undefined),
        repeatReason: plan.spec.repeat_reason,
        reference: plan.spec.source_kind === draft?.kind && plan.spec.source_index === draft?.index ? draft?.reference : undefined,
        applicability: plan.spec.source_kind === draft?.kind && plan.spec.source_index === draft?.index ? draft?.applicability : undefined}} />}
      <details onToggle={event => { if (event.currentTarget.open && runs.length === 0) void loadRuns(); }}>
        <summary>关联新实验</summary>
        <div className="inline"><button className="quiet" onClick={() => void loadRuns()} disabled={busy}>刷新实验列表</button>
          {more && <button className="quiet" onClick={() => void loadRuns(true)} disabled={busy}>加载更早的实验</button>}</div>
        <AttachRun path={path + "/" + plan.id} references={runs.filter(run => run.id !== plan.baseline_id)}
          referenceName={plan.baseline_run} available={runs.filter(run => run.id !== plan.baseline_id &&
          !pair.some(item => item.id === run.id) && !plan.attempts.some(attempt => attempt.candidate_id === run.id))}
          done={update} />
      </details>
      {plan.attempts.map(attempt => <AttemptResult key={attempt.candidate_id} attempt={attempt} refresh={update} base={base}
        path={path + "/" + plan.id + "/attempts/" + attempt.candidate_id + "/verdict"} />)}
    </article>)}
  </section>;
}

function PlanEditor({ path, base, pair, options, origin, runs, busyLoading, loadRuns, more, done, cancel }: {
  path: string; base: string; pair: SourcePair; options: Check[]; origin: PlanOrigin; runs: Run[];
  busyLoading: boolean; loadRuns: () => void; more: boolean; done: () => void; cancel: () => void;
}) {
  const byKey = new Map(options.map(item => [metricKey(item), item]));
  const defaults = draftMetrics(options, origin);
  const [target, setTarget] = useState(defaults.target ? metricKey(defaults.target) : "");
  const [guard, setGuard] = useState(defaults.guard ? metricKey(defaults.guard) : "");
  const [otherGuard, setOtherGuard] = useState("");
  const [criterion, setCriterion] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [history, setHistory] = useState<ExperimentHistory | null>(null);
  const [repeatReason, setRepeatReason] = useState("");
  const hypothesis = useRef<HTMLTextAreaElement>(null);
  useEffect(() => { hypothesis.current?.focus(); }, []);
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
      const baselineId = String(form.get("baseline"));
      const parameter = String(form.get("parameter"));
      const changes = readCandidateValue(parameter, String(form.get("candidateValue") || ""));
      const previous = await checkHistory(base, baselineId, changes);
      setHistory(previous);
      if (previous.matches.length && repeatReason.trim().length < 3) return;
      await api(path, json("POST", {
        source_kind: origin.kind, source_index: origin.index, baseline_id: baselineId,
        hypothesis: form.get("hypothesis"), parameter, candidate_changes: changes, repeat_reason: repeatReason.trim() || null,
        controls: form.get("controls"), procedure: form.get("procedure") || null,
        criterion: form.get("criterion"), target: selectMetric(target), guards: [guard, otherGuard].filter(Boolean).map(selectMetric),
      }));
      done();
    } catch (error) { setError(message(error)); }
    finally { setBusy(false); }
  }
  const metricOptions = options.map(item => <option value={metricKey(item)} key={metricKey(item)}>{metricName(item)}</option>);
  const referenceOptions = [...pair, ...runs.filter(run => !pair.some(item => item.id === run.id))
    .map(run => ({id: run.id, name: run.run_id}))];
  const resetHistory = () => { setHistory(null); setRepeatReason(""); };
  return <form className="research-editor validation-editor" onSubmit={save}>
    {origin.referenceNeedsRun && <p className="muted">原始基线没有记录 <code>{origin.parameter}</code>。可以先保存草案，跑完两组后在「关联新实验」里选择补跑的对照组。</p>}
    <label>要验证的假设<textarea ref={hypothesis} name="hypothesis" rows={2} defaultValue={origin.hypothesis} required minLength={3} maxLength={800} /></label>
    <div className="validation-grid">
      <div><label>验证基线<select name="baseline" required defaultValue={pair[0]?.id} onChange={resetHistory}>
        {referenceOptions.map(run => <option value={run.id} key={run.id}>{run.name}</option>)}</select></label>
        {(runs.length === 0 || more) && <button type="button" className="quiet" disabled={busyLoading} onClick={loadRuns}>
          {busyLoading ? "正在加载实验…" : "加载更多参考实验"}</button>}</div>
      <label>只改一个参数<input name="parameter" defaultValue={origin.parameter} onChange={resetHistory} required pattern="[A-Za-z0-9][A-Za-z0-9_.\x2d]{0,95}" placeholder="class_weight" /></label>
      <label>候选参数值（JSON）<input name="candidateValue" onChange={resetHistory} required placeholder={'例如 "balanced" 或 0.2'}
        defaultValue={origin.parameter ? JSON.stringify(origin.candidateChanges?.[origin.parameter]) : undefined} /></label>
      <label>目标指标<select value={target} onChange={event => setTarget(event.target.value)}>{metricOptions}</select></label>
      <label>守护指标<select value={guard} onChange={event => setGuard(event.target.value)}>{metricOptions}</select></label>
      <label>额外守护指标<select value={otherGuard} onChange={event => setOtherGuard(event.target.value)}><option value="">无</option>{metricOptions}</select></label>
    </div>
    <label>怎么跑<textarea name="procedure" rows={3} defaultValue={origin.procedure} minLength={3} maxLength={800} /></label>
    <label>固定哪些条件<textarea name="controls" rows={2} defaultValue={origin.controls} required minLength={3} maxLength={800} /></label>
    <label>怎么判断是否支持<textarea name="criterion" rows={2} required minLength={3} maxLength={800}
      value={criterion ?? judgeDraft(origin, byKey.get(target), byKey.get(guard), byKey.get(otherGuard))}
      onChange={event => setCriterion(event.target.value)} /></label>
    {duplicate && <p className="muted">请选择不同的目标指标和守护指标。</p>}
    <HistoryNotice base={base} result={history} />
    {history?.matches.length ? <label>这次为什么要复跑<textarea value={repeatReason} rows={2} maxLength={800} required
      onChange={event => setRepeatReason(event.target.value)} /></label> : null}
    {error && <p className="notice error" role="alert">{error}</p>}
    <div className="inline"><button type="submit" className="primary" disabled={busy || duplicate ||
      (!!history?.matches.length && repeatReason.trim().length < 3)}>
      {busy ? "正在检查并保存…" : history?.matches.length ? "保存复跑计划" : "保存验证计划"}</button>
      <button type="button" className="quiet" onClick={cancel} disabled={busy}>取消</button></div>
  </form>;
}

function AttachRun({ path, available, references, referenceName, done }: {
  path: string; available: Run[]; references: Run[]; referenceName: string; done: () => void;
}) {
  const [candidate, setCandidate] = useState("");
  const [reference, setReference] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function attach(event: FormEvent) {
    event.preventDefault();
    if (!candidate || candidate === reference || busy) return;
    setError(""); setBusy(true);
    try {
      await api(path + "/attempts", json("POST", {candidate_id: candidate, baseline_id: reference || null}));
      setCandidate(""); setReference(""); done();
    } catch (error) { setError(message(error)); }
    finally { setBusy(false); }
  }
  return <form className="research-editor" onSubmit={attach}>
    <label>新实验<select value={candidate} onChange={event => setCandidate(event.target.value)} required>
      <option value="">{available.length ? "选择一次已同步运行" : "暂无可关联的运行"}</option>
      {available.filter(run => run.id !== reference).map(run => <option value={run.id} key={run.id}>{run.run_id}</option>)}
    </select></label>
    {!!references.length && <label>实际对照组<select value={reference} onChange={event => setReference(event.target.value)}>
      <option value="">沿用计划基线 · {referenceName}</option>
      {references.filter(run => run.id !== candidate).map(run => <option value={run.id} key={run.id}>{run.run_id}</option>)}
    </select></label>}
    {error && <p className="notice error" role="alert">{error}</p>}
    <button disabled={!candidate || candidate === reference || busy}>关联并核对</button>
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
    <p>实际对照组 · {attempt.baseline_run}</p>
    <p>{attempt.comparison_status ? scopes[attempt.comparison_status] : attempt.status === "failed" ? "核对失败" : "正在核对实验…"}</p>
    {attempt.changes.imported_after_plan === false && <p className="muted">这次运行在计划创建前已导入，按回顾性结果看待。</p>}
    {attempt.summary && <p>{attempt.summary}</p>}
    <ul>{attempt.metrics.map((row, index) => <li key={metricKey(row)}>
      {index ? "守护" : "目标"} · {row.check ? metricName(row.check) : metricKey(row)} · {formatCheck(row.check)}
    </li>)}</ul>
    {attempt.changes.parameters.map(change => <p key={change.key}>参数 {change.key} · {show(change.before, change.before_present)} → {show(change.after, change.after_present)}</p>)}
    {!!attempt.changes.fixed_fields_changed.length && <p>其余变更 · {attempt.changes.fixed_fields_changed.join("、")}</p>}
    {attempt.changes.reference_preserves_evaluation === false && <p className="muted">新对照组与原报告的数据版本、测试划分或评估协议不同。</p>}
    {attempt.changes.matches_planned_value === false && <p className="muted">实际候选配置与计划记录的值不同。</p>}
    {!!attempt.changes.previous_runs?.length && <p>已有同配置运行 · {attempt.changes.previous_runs.map(run =>
      <a key={run.id} className="history-run-link" href={runHref(base, run.id)}>{run.run_id}</a>)}</p>}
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
