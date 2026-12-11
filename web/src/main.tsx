import { createRoot } from "react-dom/client";
import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { api, exampleReportHref, json, reviewHref, runHref, type Check, type Evidence, type Project, type Review, type Row, type Rules, type Run, type Schedule } from "./api";
import { EvaluationPage } from "./evaluation-page";
import { MetricSummary } from "./report-sections";
import { ArchitectureSection } from "./model-comparison";
import { SampleReviewSection } from "./sample-review";
import { ResearchWorkspace } from "./research-workspace";
import { RunComparison } from "./run-comparison";
import { MetricDefinitions, PaperComparisons } from "./research-metrics";
import { ResearchDiagnosis } from "./research-diagnosis";
import { RunHistoryPage } from "./run-history";
import { CommandPalette, WorkbenchDialog, type WorkbenchCommand } from "./workbench-navigation";
import "./styles.css";

const states: Record<string, string> = {
  queued: "等待执行", running: "执行中", retry_wait: "等待重试", finished: "报告已生成", failed: "执行失败",
  comparable: "同划分可比较", incompatible: "不可直接比较", unverified: "待核实",
  rules_only: "规则报告", agent_enriched: "含 Agent 调查", rules_fallback: "已降级为规则报告",
  research_enriched: "含论文诊断", research_diagnosis: "研究诊断",
  pending_review: "待审核", approved: "已审核",
  compare: "指标比较", investigate: "证据调查", publish: "报告发布",
  triggered: "达到阈值", clear: "阈值内", unavailable: "缺失或不可用", observed: "已记录",
};
const eventNames: Record<string, string> = {
  queued: "加入队列", claimed: "Worker 领取任务", lease_reclaimed: "新 Worker 接管",
  checkpoint_committed: "检查点已提交", investigation_trace: "调查记录",
  rules_fallback: "切换到规则报告", report_published: "报告已发布", approval_changed: "审核状态更新",
};
const terminal = new Set(["finished", "failed"]);
const human = (value: unknown) => value == null ? "—" : states[String(value)] || String(value);
const message = (error: unknown) => error instanceof Error ? error.message : String(error);
const date = (value: string | null) => value ? new Date(value).toLocaleString("zh-CN", { hour12: false }) : "—";
const metricTitle = (value: string) => ({ accuracy: "准确率", macro_f1: "Macro-F1", weighted_f1: "Weighted F1",
  recall: "召回率", precision: "宏平均精确率", rmse: "RMSE", faithfulness: "忠实度",
  hallucination_rate: "无依据断言率" })[value] || value;
const pct = (value: string) => `${(Number(value) * 100).toFixed(2)}%`;
type Page = "workspace" | "connect" | "runs" | "run" | "history" | "settings" | "review" | "evaluations";
type Route =
  { page: Exclude<Page, "review" | "run">; projectId?: string } |
  { page: "run"; projectId: string; runId: string } |
  { page: "review"; projectId?: string; reviewId: string };

function readRoute(): Route {
  const hash = window.location.hash.slice(1);
  const scoped = /^\/projects\/([\w.-]+)\/reviews\/([\w-]+)$/.exec(hash);
  if (scoped) return { page: "review", projectId: scoped[1], reviewId: scoped[2] };
  const run = /^\/projects\/([\w.-]+)\/runs\/([\w-]+)$/.exec(hash);
  if (run) return { page: "run", projectId: run[1], runId: run[2] };
  const projectPage = /^\/projects\/([\w.-]+)\/(workspace|history)$/.exec(hash);
  if (projectPage) return { page: projectPage[2] === "history" ? "history" : "workspace", projectId: projectPage[1] };
  const legacy = /^review\/([\w-]+)$/.exec(hash);
  if (legacy) return { page: "review", reviewId: legacy[1] };
  return { page: hash === "history" || hash === "settings" || hash === "evaluations" || hash === "runs" || hash === "connect" ? hash : "workspace" };
}

function Badge({ value, children }: { value: string; children?: ReactNode }) {
  return <span className={`badge ${value}`}>{children ?? human(value)}</span>;
}

function App() {
  const [route, setRoute] = useState(readRoute);
  const [projects, setProjects] = useState<Project[]>([]);
  const [selectedProject, setSelectedProject] = useState(localStorage.getItem("runreview-project") || "");
  const [runs, setRuns] = useState<Run[]>([]);
  const [history, setHistory] = useState<Row[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(true);
  const [refresh, setRefresh] = useState(0);
  const [newProject, setNewProject] = useState(false);
  const [linkError, setLinkError] = useState("");
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [recordsProject, setRecordsProject] = useState("");
  const linkedProject = route.projectId;
  const legacyReview = route.page === "review" && !route.projectId ? route.reviewId : undefined;
  const workspacePage = route.page === "workspace" || route.page === "connect";
  const current = linkedProject ?? (selectedProject || (workspacePage ? "" : "digits"));
  const base = `/projects/${encodeURIComponent(current)}`;
  const workspaceHref = current ? "#" + base + "/workspace" : "#workspace";
  const historyHref = current ? "#" + base + "/history" : "#history";
  const refreshData = () => setRefresh(value => value + 1);

  useEffect(() => {
    const update = () => { setRoute(readRoute()); setPaletteOpen(false); };
    const shortcut = (event: KeyboardEvent) => {
      if (event.repeat || event.isComposing || event.altKey || !(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== "k") return;
      if (document.querySelector("dialog[open]")) return;
      event.preventDefault();
      setPaletteOpen(true);
    };
    window.addEventListener("hashchange", update);
    window.addEventListener("keydown", shortcut);
    return () => {
      window.removeEventListener("hashchange", update);
      window.removeEventListener("keydown", shortcut);
    };
  }, []);

  useEffect(() => {
    if (!linkedProject) return;
    setSelectedProject(linkedProject);
    localStorage.setItem("runreview-project", linkedProject);
  }, [linkedProject]);

  useEffect(() => {
    if (!legacyReview) return;
    const controller = new AbortController();
    setLinkError("");
    api<{ project_id: string }>(`/reviews/${legacyReview}/location`, { signal: controller.signal })
      .then(({ project_id }) => {
        if (controller.signal.aborted) return;
        window.history.replaceState(null, "", reviewHref(`/projects/${encodeURIComponent(project_id)}`, legacyReview));
        setRoute(readRoute());
      })
      .catch(failure => { if (!controller.signal.aborted) setLinkError(message(failure)); });
    return () => controller.abort();
  }, [legacyReview]);

  useEffect(() => { window.scrollTo(0, 0); }, [route]);

  useEffect(() => {
    let mounted = true;
    async function load() {
      setBusy(true);
      setError("");
      try {
        const list = await api<Project[]>("/projects");
        if (!mounted) return;
        setProjects(list);
        if (!list.some(item => item.id === current)) {
          setRuns([]);
          setHistory([]);
          if (!linkedProject && !legacyReview) {
            if (workspacePage && current) setSelectedProject("");
            if (!workspacePage && list.length) setSelectedProject(list[0].id);
          }
          return;
        }
        const [available, recent] = await Promise.all([api<Run[]>(base + "/runs"), api<Row[]>(base + "/reviews")]);
        if (mounted) { setRuns(available); setHistory(recent); setRecordsProject(current); }
      } catch (failure) {
        if (mounted) setError(message(failure));
      } finally {
        if (mounted) setBusy(false);
      }
    }
    void load();
    return () => { mounted = false; };
  }, [base, current, refresh, route.page, workspacePage, linkedProject, legacyReview]);

  function chooseProject(id: string, page: "workspace" | "runs" = "workspace") {
    setSelectedProject(id);
    localStorage.setItem("runreview-project", id);
    setRuns([]);
    setHistory([]);
    window.location.hash = page;
    refreshData();
  }

  async function createProject(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const payload = new FormData(event.currentTarget);
    try {
      const project = await api<{ project_id: string }>("/projects", json("POST", Object.fromEntries(payload)));
      setNewProject(false);
      chooseProject(project.project_id, "runs");
    } catch (failure) { setError(message(failure)); }
  }

  const navigate = (hash: string, focus = "workbench") => {
    if (window.location.hash === hash) goToReportSection(focus);
    else {
      window.location.hash = hash;
      window.requestAnimationFrame(() => goToReportSection(document.getElementById(focus) ? focus : "workbench"));
    }
  };
  const runNames = new Map(recordsProject === current ? runs.map(run => [run.id, run.run_id]) : []);
  const commands: WorkbenchCommand[] = [
    { id: "compare", title: "比较两次运行", terms: "实验 基线 候选 对照 生成",
      run: () => workspacePage ? focusComparison() : navigate(workspaceHref) },
    { id: "history", title: "查找复盘记录", terms: "历史 查找 旧结果 报告",
      run: () => navigate(historyHref, "history-query") },
    { id: "connect", title: "连接项目目录", terms: "导入 新项目 本地文件",
      run: () => workspacePage ? document.getElementById("connect-project")?.click() : navigate("#connect") },
    { id: "eval", title: "打开 Agent 评测", terms: "评测 成本 证据 测试", run: () => navigate("#evaluations") },
  ];
  if (route.page === "review" && paletteOpen) {
    const sections = [
      ["sample-review", "定位错分摘要", "样本 分类 召回"],
      ["next-verification", "定位下一步验证", "计划 建议 Goal"],
      ["metric-evidence", "展开指标与证据", "分子 分母 复算"],
      ["review-trace", "展开复盘轨迹", "过程 模型 调查"],
      ["execution-timeline", "展开执行时间线", "状态 Worker 失败"],
    ];
    commands.unshift(...sections.filter(([id]) => document.getElementById(id)).map(([id, title, terms]) =>
      ({ id, title, terms, run: () => goToReportSection(id) })));
  }
  if (recordsProject === current) {
    commands.push(...history.slice(0, 12).filter(item => runNames.has(item.baseline_id) && runNames.has(item.candidate_id))
      .map(item => ({
        id: "review-" + item.id, title: `${runNames.get(item.baseline_id)} → ${runNames.get(item.candidate_id)}`,
        detail: `${date(item.created_at)} · 规则 v${item.rule_version} · ${human(item.status)}`,
        terms: "复盘 报告 " + item.id,
        run: () => navigate(reviewHref(base, item.id)),
      })));
    commands.push(...runs.slice(0, 16).map(run => ({
      id: "run-" + run.id, title: run.run_id, detail: "运行记录 · " + run.model, terms: "实验 配置 旧基线",
      run: () => navigate(runHref(base, run.id)),
    })));
  }
  commands.push(...projects.filter(project => project.id !== current).map(project => ({
    id: "project-" + project.id, title: "切换到 " + project.name, detail: project.id, terms: "项目",
    run: () => chooseProject(project.id),
  })));

  return <div className="frame">
    <a className="skip-link" href="#workbench" onClick={event => { event.preventDefault(); goToReportSection("workbench"); }}>跳到工作区</a>
    <aside className="rail">
      <a className="brand" href={workspaceHref}><span className="brand-icon" aria-hidden="true">R</span>RunReview</a>
      <div className="project-control">
        <label htmlFor="project-picker">当前项目</label>
        <select id="project-picker" value={current} onChange={event => chooseProject(event.target.value)}>
          {!current && <option value="" disabled>选择已连接的项目</option>}
          {projects.map(project => <option value={project.id} key={project.id}>{project.name}</option>)}
        </select>
        <button className="quiet" onClick={() => setNewProject(value => !value)}>{newProject ? "取消新建" : "新建项目"}</button>
        {newProject && <form onSubmit={createProject} className="project-form">
          <label>项目 ID<input name="project_id" required pattern="[A-Za-z0-9][A-Za-z0-9_.\-]{0,95}" /></label>
          <label>项目名称<input name="name" required maxLength={150} /></label>
          <button className="primary">创建项目</button>
        </form>}
      </div>
      <nav aria-label="工作台">
        <a href={workspaceHref} aria-current={workspacePage || route.page === "run" ? "page" : undefined}>科研工作台</a>
        <a href={historyHref} aria-current={["history", "review"].includes(route.page) ? "page" : undefined}>复盘记录</a>
        <a href="#evaluations" aria-current={route.page === "evaluations" ? "page" : undefined}>Agent 评测</a>
        <details open={route.page === "runs" || route.page === "settings"}>
          <summary>高级设置</summary>
          <a href="#runs" aria-current={route.page === "runs" ? "page" : undefined}>实验与导入</a>
          <a href="#settings" aria-current={route.page === "settings" ? "page" : undefined}>规则与调度</a>
        </details>
      </nav>
    </aside>
    <main className="workspace" id="workbench" tabIndex={-1}>
      <header className="mast"><span>{projects.find(project => project.id === current)?.name || current || "RunReview"}</span>
        <div className="mast-actions">
          <button type="button" className="command-launch" aria-haspopup="dialog" aria-keyshortcuts="Control+K Meta+K"
            onClick={() => setPaletteOpen(true)}>搜索指令 <kbd aria-hidden="true">{/Mac|iPhone|iPad/.test(navigator.platform) ? "⌘ K" : "Ctrl K"}</kbd></button>
          <button className="quiet" onClick={refreshData} disabled={busy}>刷新</button>
        </div>
      </header>
      {error && <div className="notice error" role="alert">{error} <button className="quiet" onClick={refreshData}>重试读取</button></div>}
      {workspacePage &&
        <ResearchWorkspace key={route.page} current={current} onConnect={chooseProject}
          openPicker={route.page === "connect"} refreshToken={refresh} />}
      {route.page === "runs" && <ExperimentPage key={current} base={base} runs={runs} onImported={refreshData} />}
      {route.page === "run" && <RunHistoryPage key={current + "/" + route.runId} base={base} id={route.runId} />}
      {route.page === "history" && <History key={base} base={base} rows={recordsProject === current ? history : []}
        runs={recordsProject === current ? runs : []} loading={busy} error={error} />}
      {route.page === "review" && (route.projectId
        ? <ReviewPage key={`${current}/${route.reviewId}`} base={base} id={route.reviewId} />
        : linkError
          ? <p className="notice error" role="alert">{linkError} <a href="#history">返回复盘记录</a></p>
          : <p className="empty muted" role="status">正在查找报告所属项目…</p>)}
      {route.page === "settings" && <SettingsPage key={current} base={base} runs={runs} />}
      {route.page === "evaluations" && <EvaluationPage key={refresh} />}
    </main>
    {paletteOpen && <CommandPalette commands={commands} close={() => setPaletteOpen(false)} />}
  </div>;
}

function focusComparison() {
  if (document.getElementById("compare-runs")) goToReportSection("compare-runs");
  else document.getElementById("connect-project")?.click();
}

function ExperimentPage({ base, runs, onImported }: { base: string; runs: Run[]; onImported: () => void }) {
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");
  const [action, setAction] = useState("");

  async function upload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    const predictions = data.get("predictions");
    if (predictions instanceof File && !predictions.size) data.delete("predictions");
    setAction("upload");
    setError("");
    try {
      const result = await api<{ run_id: string }>(base + "/runs", { method: "POST", body: data });
      setStatus(`已导入 ${result.run_id}`);
      form.reset();
      onImported();
    } catch (failure) { setError(message(failure)); }
    finally { setAction(""); }
  }

  return <>
    <h1>实验工作台</h1>
    {(error || status) && <div className={`notice ${error ? "error" : ""}`} role={error ? "alert" : "status"}>{error || status}</div>}
    <div className="split">
      <form className="panel flow" onSubmit={upload}>
        <h2>导入实验</h2>
        <label>运行清单 <small>run.json</small><input type="file" name="run" accept=".json" required /></label>
        <label>逐样本预测 <small>清单声明时随包上传</small><input type="file" name="predictions" accept=".jsonl" /></label>
        <button className="primary" disabled={!!action}>{action === "upload" ? "导入中…" : "导入运行"}</button>
      </form>
      <RunComparison base={base} runs={runs} />
    </div>
    <section className="panel listing">
      <div className="panel-title"><h2>已导入运行</h2><span className="count">{runs.length}</span></div>
      {runs.length === 0 ? <p className="muted empty">导入两次实验后可以发起比较。</p> : <div className="scroll"><table>
        <thead><tr><th>运行</th><th>模型</th><th>测试样本</th><th>划分指纹</th><th>整体指标</th></tr></thead>
        <tbody>{runs.map(run => <tr key={run.id}><td><code>{run.run_id}</code></td><td>{run.model}</td><td>{run.test_n}</td>
          <td><code>{run.split_fingerprint?.digest.slice(0, 12) || "—"}</code></td>
          <td className="numeric">{run.metrics.accuracy != null ? `准确率 ${pct(run.metrics.accuracy)}` : run.metrics.rmse != null ? `RMSE ${Number(run.metrics.rmse).toFixed(2)}` : "—"}</td></tr>)}</tbody>
      </table></div>}
    </section>
  </>;
}

function RunSelect({ label, value, onChange, runs }: {
  label: string; value: string; onChange: (id: string) => void; runs: Run[];
}) {
  return <label>{label}<select value={value} required onChange={event => onChange(event.target.value)}>
    <option value="">请选择运行</option>
    {runs.map(run => <option key={run.id} value={run.id}>{run.run_id}</option>)}
  </select></label>;
}

function History({ base, rows, runs, loading, error }: { base: string; rows: Row[]; runs: Run[]; loading: boolean; error: string }) {
  const [query, setQuery] = useState(() => sessionStorage.getItem("runreview-history-query:" + base) || "");
  const anchor = useRef(sessionStorage.getItem("runreview-history-anchor:" + base));
  const search = useRef<HTMLInputElement>(null);
  useEffect(() => { sessionStorage.setItem("runreview-history-query:" + base, query); }, [base, query]);
  const names = new Map(runs.map(run => [run.id, run.run_id]));
  const matches = rows.filter(row => [names.get(row.baseline_id), names.get(row.candidate_id), human(row.status), row.id]
    .join(" ").toLocaleLowerCase().includes(query.trim().toLocaleLowerCase()));
  useEffect(() => {
    if (loading || !anchor.current) return;
    const element = document.getElementById("history-" + anchor.current);
    if (element) {
      const frame = window.requestAnimationFrame(() => {
        sessionStorage.removeItem("runreview-history-anchor:" + base);
        anchor.current = null;
        element.focus({ preventScroll: true });
        element.scrollIntoView({ block: "nearest" });
      });
      return () => window.cancelAnimationFrame(frame);
    }
  }, [base, loading, rows]);
  return <><div className="history-heading"><h1>复盘记录</h1>
    {runs.length >= 2 && <a className="button" href={`#${base}/workspace`}>比较两次运行</a>}
  </div><section className="panel listing" aria-label="项目复盘记录">
    {!!rows.length && <div className="history-tools">
      <label>搜索复盘<input id="history-query" ref={search} type="search" value={query} placeholder="运行名或状态"
        onChange={event => setQuery(event.target.value)} /></label>
      <span className="muted" role="status">{query ? `${matches.length} 条匹配 · ` : ""}{rows.length} 条记录</span>
    </div>}
    {rows.length === 0 ? loading ? <p className="empty muted" role="status">正在读取复盘记录…</p> : error ? null :
      <div className="empty flow"><p>当前项目还没有复盘记录。</p>
        <div className="inline">
          <a className="button" href="#connect">连接我的项目</a>
          <a className="button" href={exampleReportHref} target="_blank" rel="noreferrer">打开示例报告</a>
        </div>
      </div> :
      matches.length === 0 ? <div className="empty flow"><p>没有匹配的复盘。可换一个运行名或状态。</p>
        <div><button className="quiet" onClick={() => { setQuery(""); search.current?.focus(); }}>清除搜索</button></div>
      </div> :
      <div className="scroll"><table><thead><tr><th>实验对</th><th>规则</th><th>状态</th><th>提交时间</th></tr></thead>
        <tbody>{matches.map(row => <tr key={row.id}><td><a id={"history-" + row.id} href={reviewHref(base, row.id)}
          onClick={() => sessionStorage.setItem("runreview-history-anchor:" + base, row.id)}>
          {names.get(row.baseline_id) || row.baseline_id} → {names.get(row.candidate_id) || row.candidate_id}</a></td>
          <td>v{row.rule_version}</td><td><Badge value={row.status} /></td><td>{date(row.created_at)}</td></tr>)}</tbody>
      </table></div>}
  </section></>;
}

function hasDelta(check: Check): check is Check & { baseline: string; candidate: string; delta_display: string } {
  return check.baseline != null && check.candidate != null && check.delta_display != null;
}

function metricChangeTitle(check: Check & { baseline: string; candidate: string }) {
  const format = (value: string) => check.delta_unit === "pp" ? pct(value) : Number(value).toFixed(3);
  const before = format(check.baseline);
  const after = format(check.candidate);
  const delta = Number(check.delta_display);
  if (delta === 0) return `${metricTitle(check.metric)} 保持在 ${after}`;
  return before === after ? `${metricTitle(check.metric)} 小幅${delta > 0 ? "上升" : "下降"}，约为 ${after}` :
    `${metricTitle(check.metric)} 从 ${before} ${delta > 0 ? "升至" : "降至"} ${after}`;
}

function recallChange(check: Check & { baseline: string; candidate: string }) {
  const before = check.baseline_count != null && check.baseline_support != null ?
    `${check.baseline_count}/${check.baseline_support}` : pct(check.baseline);
  const after = check.candidate_count != null && check.candidate_support != null ?
    `${check.candidate_count}/${check.candidate_support}` : pct(check.candidate);
  return `${check.slice_label || check.slice_key} ${before} → ${after}`;
}

function goToReportSection(id: string) {
  const section = document.getElementById(id);
  if (!section) return;
  if (section instanceof HTMLDetailsElement) section.open = true;
  const disclosure = section.querySelector<HTMLButtonElement>("[data-section-disclosure]");
  if (disclosure?.getAttribute("aria-expanded") === "false") disclosure.click();
  const target = (id === "compare-runs" ? section.querySelector<HTMLElement>("[data-intent-focus]") :
    section.querySelector<HTMLElement>(":scope > summary")) || section;
  target.focus({ preventScroll: true });
  section?.scrollIntoView({ block: "start" });
}

function ReviewPage({ base, id }: { base: string; id: string }) {
  const [review, setReview] = useState<Review | null>(null);
  const [error, setError] = useState("");
  const [evidenceId, setEvidenceId] = useState<string | null>(null);
  const [evidenceState, setEvidenceState] = useState<{ id: string; data?: Evidence; error?: string } | null>(null);
  const [evidenceRetry, setEvidenceRetry] = useState(0);
  const [sampleLabel, setSampleLabel] = useState<number | null>();
  const [revision, setRevision] = useState(0);
  const [approving, setApproving] = useState(false);
  const [approvalMessage, setApprovalMessage] = useState("");
  const [approvalError, setApprovalError] = useState("");
  const pendingApproval = useRef<string | null>(null);
  const [ruleVersion, setRuleVersion] = useState<Rules | null>(null);
  const [traceOpen, setTraceOpen] = useState(false);
  const [structureVisited, setStructureVisited] = useState(false);
  const path = `${base}/reviews/${id}`;

  useEffect(() => {
    const controller = new AbortController();
    let timer: number | undefined;
    const reload = async () => {
      try {
        const result = await api<Review>(path, { signal: controller.signal });
        if (controller.signal.aborted) return;
        setReview(pendingApproval.current ? { ...result, approval_status: pendingApproval.current } : result);
        setError("");
        if (!terminal.has(result.execution_status)) timer = window.setTimeout(reload, 1600);
      } catch (failure) {
        if (!controller.signal.aborted) {
          setError(message(failure));
          timer = window.setTimeout(reload, 4000);
        }
      }
    };
    void reload();
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [path, revision]);

  useEffect(() => {
    if (!evidenceId) return;
    const controller = new AbortController();
    api<Evidence>(`${path}/evidence/${evidenceId}`, { signal: controller.signal })
      .then(data => { if (!controller.signal.aborted) setEvidenceState({ id: evidenceId, data }); })
      .catch(failure => { if (!controller.signal.aborted) setEvidenceState({ id: evidenceId, error: message(failure) }); });
    return () => controller.abort();
  }, [path, evidenceId, evidenceRetry]);

  function openEvidence(id: string) {
    setEvidenceState(null);
    setEvidenceId(id);
  }

  async function showRules(version: string) {
    try { setRuleVersion(await api<Rules>(`${base}/rules?version=${version.slice(1)}`)); }
    catch (failure) { setError(message(failure)); }
  }

  async function approve() {
    if (!review?.report || pendingApproval.current) return;
    const previous = review.approval_status;
    const status = previous === "approved" ? "pending_review" : "approved";
    pendingApproval.current = status;
    setReview(current => current && { ...current, approval_status: status });
    setApprovalMessage("");
    setApprovalError("");
    setApproving(true);
    try {
      const saved = await api<{ approval_status: string }>(path + "/approval", json("PUT", { status }));
      setReview(current => current && { ...current, approval_status: saved.approval_status });
      setApprovalMessage(status === "approved" ? "审核状态已保存。" : "已撤销审核。");
      setRevision(value => value + 1);
    } catch (failure) {
      setReview(current => current && { ...current, approval_status: previous });
      setApprovalError("审核状态已恢复。保存失败，可重试。" + message(failure));
    } finally {
      pendingApproval.current = null;
      setApproving(false);
    }
  }

  function showSampleSummary(label: number | null) {
    setSampleLabel(label);
    goToReportSection("sample-review");
  }

  const report = review?.report;
  const comparable = review?.comparison_status === "comparable";
  const primaryId = report?.findings.find(item => item.finding_code === "primary_change")?.evidence_ids[0];
  const primary = comparable ? report?.checks.filter(hasDelta).find(check => check.evidence_id === primaryId) : undefined;
  const recallChanges = comparable ? (report?.checks || []).filter(hasDelta).filter(check => check.metric === "recall" &&
    /^label_\d+$/.test(check.slice_key || "") && Number(check.delta_display) !== 0)
    .sort((a, b) => Number(a.delta_display) - Number(b.delta_display)) : [];
  const worst = recallChanges.find(check => Number(check.delta_display) < 0);
  const best = recallChanges.filter(check => Number(check.delta_display) > 0).at(-1);
  const sampleCheck = worst || best;
  const summaryLabel = sampleCheck?.slice_key ? Number(sampleCheck.slice_key.slice(6)) : null;
  const showSampleSection = report && (!comparable || report.checks.some(check =>
    ["accuracy", "macro_f1", "recall", "faithfulness", "hallucination_rate"].includes(check.metric)));
  const currentEvidence = evidenceState?.id === evidenceId ? evidenceState : null;
  const selected = currentEvidence?.data;
  return <>
    <a className="back" href={`#${base}/history`}>← 返回复盘记录</a>
    <h1>实验复盘</h1>
    {error && <div className="notice error" role="alert">{error} <button className="quiet" onClick={() => {
      setError(""); setRevision(value => value + 1);
    }}>重试读取</button></div>}
    {!review ? !error && <p role="status">正在读取复盘…</p> : <>
      <section className="result-intro panel" aria-label="复盘摘要">
        <div className="result-text">
          <div>{report && review.comparison_status ?
            <Badge value={review.comparison_status} /> : <Badge value={review.execution_status} />}</div>
          <h2>{primary ? metricChangeTitle(primary) : report?.summary ||
            (review.execution_status === "failed" ? "这次复盘未能生成报告" : "正在准备复盘报告")}</h2>
          {!report && <div className="pending-review">
            <p className="muted" role="status">{review.execution_status === "failed"
              ? "可在执行时间线查看失败原因，再回工作台检查实验。"
              : `当前步骤 · ${human(review.step)}。可以先处理其他实验，后台会继续运行。`}</p>
            {review.failure_code && <small>失败记录 <code>{review.failure_code}</code></small>}
            <div className="inline">
              <button type="button" onClick={() => goToReportSection("execution-timeline")}>查看执行时间线</button>
              <a href={`#${base}/workspace`}>比较其他运行</a>
            </div>
          </div>}
          {(worst || best) && <p className="result-recall">
            {worst && <span><strong>召回降幅最大</strong> {recallChange(worst)}</span>}
            {best && <span><strong>召回升幅最大</strong> {recallChange(best)}</span>}
          </p>}
          {(sampleCheck || report?.research_diagnosis || primary || (report && !comparable)) && <div className="inline">
            {sampleCheck && <button className="primary" onClick={() => showSampleSummary(summaryLabel)}>
              查看 {sampleCheck.slice_label || sampleCheck.slice_key} 错分摘要
            </button>}
            {report && !comparable && <button className="primary" onClick={() => goToReportSection("comparison-findings")}>查看比较条件</button>}
            {report?.research_diagnosis && comparable && <button onClick={() => goToReportSection("next-verification")}>查看下一步验证</button>}
            {primary && !sampleCheck && <button onClick={() => openEvidence(primary.evidence_id)}>查看主指标证据</button>}
          </div>}
          {report && <p><a href={runHref(base, review.baseline_id)}><code>{report.baseline_run}</code></a> → {
            <a href={runHref(base, review.candidate_id)}><code>{report.candidate_run}</code></a>
          }</p>}
          <p className="muted">模型调用 <strong>{review.model_calls}</strong>{report && !review.model_calls ? " · 本地复核" : ""}</p>
          {report?.reproduced_method && <p className="muted">基线是按本项目协议记录的论文复现 · {report.reproduced_method}</p>}
          {review.fallback_reason && <p className="warning">降级原因 · {review.fallback_reason}</p>}
        </div>
        <div className="result-actions">
          {report?.research_diagnosis && <button type="button" onClick={() => goToReportSection("review-trace")}>查看复盘轨迹</button>}
          <button onClick={() => showRules(review.rules_version)}>规则 {review.rules_version}</button>
          {report && <a className="button" href={"/api/v1" + path + "/markdown"} download>导出 Markdown</a>}
          {report && <div className="inline approval-controls">
            {review.approval_status === "approved" && <Badge value="approved" />}
            <button type="button" onClick={() => void approve()} aria-disabled={approving}>
              {review.approval_status === "approved" ? "撤销审核" : "标记已审核"}
            </button>
            <span className="muted" role="status">{approving ? "正在保存审核状态…" : approvalMessage}</span>
          </div>}
        </div>
        {approvalError && <p className="notice error" role="alert">{approvalError}</p>}
      </section>
      <div className="flow">
          {showSampleSection && <div className="panel">
            <SampleReviewSection path={path} label={sampleLabel === undefined ? summaryLabel : sampleLabel}
              selectLabel={setSampleLabel} />
          </div>}
          {report?.research_diagnosis && <ResearchDiagnosis report={report.research_diagnosis} base={base} reviewId={review.review_id} openEvidence={openEvidence}
            pair={[{id: review.baseline_id, name: report.baseline_run}, {id: review.candidate_id, name: report.candidate_run}]} checks={report.checks}
            showSampleSummary={showSampleSummary} trainingPlanBlocked={review.training_plan_blocked}
            traceOpen={traceOpen} setTraceOpen={setTraceOpen} />}
          {report && <details className="panel report-details listing" id="metric-evidence">
            <summary>指标与证据</summary>
            {report.checks.length === 0 ? <p className="empty muted">请先核实测试范围，详情见「规则检查与调查记录」。</p> :
              <div className="scroll"><table><thead><tr><th>指标</th><th>基线</th><th>候选</th><th>差值</th><th>判定</th></tr></thead>
                <tbody>{report.checks.map(check => <CheckRow key={check.evidence_id} check={check} view={openEvidence} />)}</tbody>
              </table></div>}
            {report.metric_digest && <MetricSummary digest={report.metric_digest} profile={review.model_profile}
              view={report.architecture?.candidate} openEvidence={openEvidence} />}
            {!!report.metric_definitions?.length && <MetricDefinitions specs={report.metric_definitions} />}
          </details>}
          {!!report?.paper_comparisons?.length && <PaperComparisons rows={report.paper_comparisons} base={base} />}
          {report && <details className="panel report-details listing" id="comparison-findings">
            <summary>规则检查与调查记录</summary>
            <ul className="findings">{report.findings.filter(item => !primary || item.finding_code !== "primary_change").map((item, index) => <li key={index}>
              <span className="muted">{item.origin === "rule" ? "规则" : "调查"}</span>
              <p>{item.message}</p>
              <div className="inline">{item.evidence_ids.map((evidenceId, i) =>
                <button className="quiet" key={evidenceId} onClick={() => openEvidence(evidenceId)}>查看证据 {i + 1}</button>)}</div>
            </li>)}</ul>
            {report.next_actions.length > 0 && <ol className="actions">{report.next_actions.map(action => <li key={action}>{action}</li>)}</ol>}
          </details>}
          {report && review && <details className="panel report-details" onToggle={event => {
            if (event.currentTarget.open) setStructureVisited(true);
          }}>
            <summary>模型结构图</summary>
            {structureVisited && <ArchitectureSection base={base} baselineId={review.baseline_id} candidateId={review.candidate_id}
              architecture={report.architecture} targets={report.metric_digest?.targets || []} />}
          </details>}
        <details className="panel report-details timeline" id="execution-timeline">
          <summary>执行时间线</summary>
          {review.model_profile && <p className="muted model-meta">
            {review.model_profile.provider === "off" ? "仅规则" : <>{review.model_profile.provider === "fake" ? "本地模拟" : "真实模型"} · <code>{review.model_profile.model}</code></>}
            {!!report?.investigation?.usage_reported_calls && <span>用量 {report.investigation.input_tokens.toLocaleString()} 输入 / {report.investigation.output_tokens.toLocaleString()} 输出 Token</span>}
          </p>}
          <ol>{review.events.map(item => <li key={item.id}>
            <strong>{eventNames[item.type] || human(item.type)}</strong>
            {Object.keys(item.details).length > 0 && <span>{Object.entries(item.details).map(([, value]) => human(value)).join(" · ")}</span>}
            <time dateTime={item.created_at}>{date(item.created_at)}</time>
          </li>)}</ol>
        </details>
      </div>
    </>}
    {evidenceId && <WorkbenchDialog title="查看证据" className="evidence-sheet" onClose={() => setEvidenceId(null)}>
      {!currentEvidence && <p className="evidence-message muted" role="status">正在读取这条证据…</p>}
      {currentEvidence?.error && <div className="notice error" role="alert">{currentEvidence.error} <button className="quiet"
        onClick={event => {
          event.currentTarget.closest("dialog")?.querySelector<HTMLButtonElement>("header button")?.focus();
          setEvidenceState(null); setEvidenceRetry(value => value + 1);
        }}>重试读取证据</button></div>}
      {selected && <>
        {selected.kind === "metric_delta" && <div className="evidence-calculations inline">
          {(["baseline", "candidate"] as const).map(side => {
            const calculation = selected.data[side + "_measurement"] as Check["baseline_measurement"];
            return calculation && <div key={side}>
              <strong>{side === "baseline" ? "基线" : "候选"}计算</strong>
              <p>{Number(calculation.numerator).toLocaleString("zh-CN", { maximumFractionDigits: 5 })} ÷ {calculation.denominator} · 样本 {calculation.support}</p>
            </div>;
          })}
        </div>}
        <ul className="sources">{selected.sources.map((source, i) => <li key={i}>
          <strong>{source.side === "baseline" ? "基线" : "候选"} · {source.run_id}</strong>
          <code>{source.path}</code><span className="muted">{source.provenance === "predictions" ? "逐样本预测已复算" : "来自运行清单"}</span>
        </li>)}</ul>
        <details className="evidence-raw"><summary>查看原始数据</summary><pre>{JSON.stringify(selected, null, 2)}</pre></details>
      </>}
    </WorkbenchDialog>}
    {ruleVersion && <WorkbenchDialog title={`规则 ${ruleVersion.config.version}`} onClose={() => setRuleVersion(null)}>
      <p>主指标 · {metricTitle(ruleVersion.config.primary_metric)}</p>
      <pre>{JSON.stringify(ruleVersion.config.rules, null, 2)}</pre>
    </WorkbenchDialog>}
  </>;
}

function CheckRow({ check, view }: { check: Check; view: (id: string) => void }) {
  const format = (value: string | null, count: number | null, support: number | null) =>
    value == null ? "—" : check.delta_unit === "pp"
      ? `${pct(value)}${count != null && support != null ? ` (${count}/${support})` : ""}`
      : Number(value).toFixed(3);
  return <tr><td><button className="text-link" onClick={() => view(check.evidence_id)}>
    {metricTitle(check.metric)}{check.slice_key && <small>{check.slice_label || check.slice_key}</small>}
  </button></td><td className="numeric">{format(check.baseline, check.baseline_count, check.baseline_support)}</td>
    <td className="numeric">{format(check.candidate, check.candidate_count, check.candidate_support)}</td>
    <td className="numeric">{check.delta_display != null ? `${Number(check.delta_display) > 0 ? "+" : ""}${Number(check.delta_display).toFixed(2)}${check.delta_unit === "pp" ? " pp" : ""}` : "—"}</td>
    <td><Badge value={check.status} />{check.support_status && <small className="substatus">{check.support_status === "low_support" ? "低样本" : "样本量未知"}</small>}</td>
  </tr>;
}

function SettingsPage({ base, runs }: { base: string; runs: Run[] }) {
  const [rules, setRules] = useState<Rules | null>(null);
  const [schedule, setSchedule] = useState<Schedule>(null);
  const [baseline, setBaseline] = useState("");
  const [interval, setInterval] = useState(60);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    let mounted = true;
    Promise.all([api<Rules>(base + "/rules"), api<Schedule>(base + "/schedule")])
      .then(([ruleData, scheduleData]) => {
        if (!mounted) return;
        setRules(ruleData); setSchedule(scheduleData);
        if (scheduleData) { setBaseline(scheduleData.baseline_id); setInterval(scheduleData.interval_seconds); }
      }).catch(failure => { if (mounted) setError(message(failure)); });
    return () => { mounted = false; };
  }, [base]);

  async function saveRules(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!rules) return;
    setError("");
    try {
      const saved = await api<Rules>(base + "/rules", json("PUT", { expected_version: rules.active_version, config: rules.config }));
      setRules(saved);
      setNotice(`规则 v${saved.active_version} 已启用`);
    } catch (failure) { setError(message(failure)); }
  }

  async function scheduleReview(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    try {
      const saved = await api<Schedule>(base + "/schedule", json("PUT", { baseline_id: baseline, interval_seconds: interval }));
      setSchedule(saved);
      setNotice("复盘周期已保存");
    } catch (failure) { setError(message(failure)); }
  }

  return <><h1>规则与调度</h1>
    {(error || notice) && <div className={`notice ${error ? "error" : ""}`} role={error ? "alert" : "status"}>{error || notice}</div>}
    <div className="split settings">
      <form className="panel flow" onSubmit={saveRules}>
        <div className="panel-title"><h2>复盘规则</h2>{rules && <Badge value="rules_only">v{rules.active_version}</Badge>}</div>
        {rules && rules.config.rules.map((rule, index) => <label key={rule.rule_id}>
          {metricTitle(rule.metric_key)} {rule.slice_key || ""}<small>回归阈值（率以小数输入，0.02 表示 2 pp）</small>
          <input type="number" min="0.0001" step="any" value={rule.regression_threshold}
            onChange={event => setRules({
              ...rules, config: { ...rules.config, rules: rules.config.rules.map((item, i) =>
                i === index ? { ...item, regression_threshold: event.target.value } : item) },
            })} required />
        </label>)}
        <button className="primary" disabled={!rules}>保存为新版本</button>
      </form>
      <form className="panel flow" onSubmit={scheduleReview}>
        <h2>定时复盘</h2>
        <RunSelect label="定时基线" value={baseline} onChange={setBaseline} runs={runs} />
        <label>检查间隔（秒）<input type="number" min="5" max="86400" value={interval} required
          onChange={event => setInterval(Number(event.target.value))} /></label>
        {schedule && <p className="muted">最后检查 · {date(schedule.last_checked_at)}<br />上次创建 · {schedule.last_created_count ?? "—"}</p>}
        <button className="primary" disabled={!baseline}>保存调度</button>
      </form>
    </div>
  </>;
}

createRoot(document.getElementById("root")!).render(<App />);
