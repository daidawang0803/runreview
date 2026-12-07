import { useCallback, useEffect, useState, type FormEvent } from "react";
import { api, exampleReportHref, json, reviewHref, type Run } from "./api";
import { ResearchContext } from "./research-context";

type Folder = { directory: string; name: string };
type Folders = { directory: string; folders: Folder[] };
type Metric = { key: string; name: string; task: string | null };
export type Workspace = {
  project_id: string; directory: string; baseline_id: string | null;
  profile: { name: string; task: string; question: string; target_venue: string; primary_metric: string; constraints: string[];
    profile_version?: string; baseline_run_id?: string | null; allow_external_model?: boolean };
  papers: { name: string; path: string }[];
  issues: { path: string; message: string }[];
  synced_at: string | null;
};
type Workspaces = { enabled: boolean; workspaces: Workspace[]; metrics: Metric[] };
const explain = (error: unknown) => error instanceof Error ? error.message : "操作暂时未完成";

export function ResearchWorkspace({ current, onConnect, openPicker }: { current: string; onConnect: (id: string) => void; openPicker: boolean }) {
  const [data, setData] = useState<Workspaces | null>(null);
  const [browse, setBrowse] = useState<Folders | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const chosen = data?.workspaces.find(workspace => workspace.project_id === current);

  const load = useCallback(async (signal?: AbortSignal) => {
    try {
      const result = await api<Workspaces>("/research/workspaces", { signal });
      if (!signal?.aborted) setData(result);
    } catch (failure) {
      if (!signal?.aborted) setError(explain(failure));
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    const timer = window.setInterval(() => void load(controller.signal), 2500);
    return () => { controller.abort(); window.clearInterval(timer); };
  }, [load]);

  const folders = useCallback(async (directory = ".") => {
    setError("");
    setBusy(true);
    try { setBrowse(await api<Folders>("/research/folders?directory=" + encodeURIComponent(directory))); }
    catch (failure) { setError(explain(failure)); }
    finally { setBusy(false); }
  }, []);

  const canBrowse = data?.enabled === true;
  useEffect(() => { if (openPicker && canBrowse) void folders(); }, [openPicker, canBrowse, folders]);

  async function link(directory: string) {
    setError("");
    setBusy(true);
    try {
      const result = await api<{ project_id: string }>("/research/workspaces", json("POST", { directory }));
      setBrowse(null);
      onConnect(result.project_id);
      await load();
    } catch (failure) { setError(explain(failure)); }
    finally { setBusy(false); }
  }

  return <>
    <div className="research-heading"><div><h1>{chosen?.profile.name || "科研工作台"}</h1>
      <p className="muted">{chosen ? "工作区目录 " + chosen.directory : "连接项目目录，自动读取研究资料和实验结果。"}</p></div>
      <div className="inline">
        {!chosen && <a className="button" href={exampleReportHref} target="_blank" rel="noreferrer">打开示例报告</a>}
        <button className={chosen ? "" : "primary"} onClick={() => void folders()} disabled={busy || !canBrowse}>连接项目目录</button>
      </div>
    </div>
    {error && <p className="notice error" role="alert">{error}</p>}
    {data && !data.enabled && <p className="notice">本机目录尚未配置。请在启动配置中指定可以读取的项目父目录。</p>}
    {browse && <section className="panel research-section" aria-label="选择项目目录">
      <div className="panel-title"><h2>选择项目目录</h2><button className="quiet" onClick={() => setBrowse(null)}>关闭</button></div>
      <p className="muted">已授权目录 <code>{browse.directory}</code></p>
      {browse.directory !== "." && <button className="quiet" onClick={() => void folders(browse.directory.split("/").slice(0, -1).join("/") || ".")}>上一级</button>}
      <ul className="research-folders">{browse.folders.map(folder => <li key={folder.directory}>
        <button className="quiet" disabled={busy} onClick={() => void folders(folder.directory)}>{folder.name} →</button>
        <button disabled={busy} onClick={() => void link(folder.directory)}>连接 {folder.name}</button>
      </li>)}</ul>
      <button className="primary" disabled={busy} onClick={() => void link(browse.directory)}>连接当前目录</button>
      <p className="muted">首次连接会创建缺失的 project/、papers/ 和 experiments/。</p>
    </section>}
    {!chosen && !!data?.workspaces.length && <section className="panel research-section">
      <h2>已连接的项目</h2>
      <ul className="research-folders">{data.workspaces.map(workspace => <li key={workspace.project_id}>
        <button className="quiet" onClick={() => onConnect(workspace.project_id)}>{workspace.profile.name}</button>
        <small>{workspace.directory}</small>
      </li>)}</ul>
    </section>}
    {chosen && <WorkspaceOverview key={chosen.project_id} workspace={chosen} metrics={data?.metrics || []} refresh={load} />}
  </>;
}

function WorkspaceOverview({ workspace, metrics, refresh }: { workspace: Workspace; metrics: Metric[]; refresh: () => Promise<void> }) {
  const [runs, setRuns] = useState<Run[]>([]);
  const [olderRuns, setOlderRuns] = useState<Run[]>([]);
  const [olderOffset, setOlderOffset] = useState(50);
  const [olderDone, setOlderDone] = useState(false);
  const [baselineChoice, setBaselineChoice] = useState<string | null>(null);
  const [candidate, setCandidate] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const base = "/projects/" + encodeURIComponent(workspace.project_id);

  useEffect(() => {
    const controller = new AbortController();
    const fetchRuns = async () => {
      try {
        const result = await api<Run[]>(base + "/runs", { signal: controller.signal });
        if (controller.signal.aborted) return;
        setRuns(result);
      } catch (failure) {
        if (!controller.signal.aborted) setError(explain(failure));
      }
    };
    void fetchRuns();
    const timer = window.setInterval(() => void fetchRuns(), 2000);
    return () => { controller.abort(); window.clearInterval(timer); };
  }, [base]);

  const profile = workspace.profile;
  const old = workspace.baseline_id || "";
  const choice = baselineChoice ?? old;
  const available = [...runs, ...olderRuns.filter(run => !runs.some(latest => latest.id === run.id))];
  const canReview = !!old && choice === old && !!candidate && candidate !== old;

  async function saveBaseline() {
    setBusy(true);
    setError("");
    try {
      await api(base + "/research-baseline", json("PUT", { expected: profile.profile_version, run_id: choice }));
      await refresh();
      setBaselineChoice(null);
      if (candidate === choice) setCandidate("");
    } catch (failure) { setError(explain(failure)); await refresh(); }
    finally { setBusy(false); }
  }

  async function loadOlder() {
    setBusy(true);
    setError("");
    try {
      const page = await api<Run[]>(base + "/runs?offset=" + olderOffset);
      setOlderRuns(current => [...current, ...page.filter(run => !current.some(item => item.id === run.id))]);
      setOlderOffset(olderOffset + page.length);
      setOlderDone(page.length < 50);
    } catch (failure) { setError(explain(failure)); }
    finally { setBusy(false); }
  }

  async function submit(diagnose: boolean) {
    setBusy(true);
    setError("");
    try {
      const result = await api<{ review_id: string }>(base + "/reviews", json("POST", {
        baseline_id: old, candidate_id: candidate, mode: diagnose ? "research" : "rules", use_project_baseline: true,
      }));
      window.location.hash = reviewHref(base, result.review_id);
    } catch (failure) { setError(explain(failure)); await refresh(); }
    finally { setBusy(false); }
  }

  return <>
    {error && <p className="notice error" role="alert">{error}</p>}
    <div className="research-intro">
      <ProjectSetup base={base} profile={profile} metrics={metrics} refresh={refresh} />
      <section className="panel research-section"><h2>项目资料</h2>
        <p><strong>{workspace.papers.length}</strong> 篇论文</p>
        {workspace.papers.length ? <ul className="research-papers">{workspace.papers.map(paper => <li key={paper.path}>
          <a href={"/api/v1" + base + "/paper?path=" + encodeURIComponent(paper.path)} target="_blank" rel="noreferrer">{paper.name}</a>
        </li>)}</ul> :
          <p className="muted">把 PDF 放进 papers/ 即可发现。</p>}
        <p className="muted">训练脚本接入一次 <code>write_classification_run</code>，后续将结果写入 <code>experiments/</code> 即可自动同步。</p>
        <details><summary>查看导出示例</summary><pre className="research-wiki-body">{`from runreview.export import write_classification_run\n\nwrite_classification_run(\n    project_root, run_id,\n    sample_ids=test_ids, y_true=y_test, y_pred=y_pred,\n    model=model_name, code_version=git_commit,\n    dataset_snapshot_id=dataset_version,\n    eval_protocol_version="fixed-holdout-v1", train_seed=42,\n)`}</pre></details>
        <small>{workspace.synced_at ? "上次扫描 " + new Date(workspace.synced_at).toLocaleTimeString("zh-CN") : "等待首次扫描"}</small>
      </section>
    </div>
    <section className="panel research-section" aria-label="建立实验对照">
      <h2>建立实验对照</h2>
      <p>{old ? <>当前基线 <strong>{profile.baseline_run_id}</strong> <span className="muted">· 新实验同步后仍沿用</span></> :
        profile.baseline_run_id ? "已保存的基线尚未同步，请检查其运行目录。" : "选择一次可信的运行，并保存为项目基线。"}</p>
      {!available.length ? <p className="muted">实验结果写入 experiments/ 后，这里会自动显示。</p> : <div className="research-pair">
        <label>项目基线<select value={choice} disabled={busy} onChange={event => setBaselineChoice(event.target.value)}>
          <option value="">选择基线运行</option>
          {old && !available.some(run => run.id === old) && <option value={old}>{profile.baseline_run_id}</option>}
          {available.map(run => <option value={run.id} key={run.id}>{run.run_id}</option>)}
        </select></label>
        <button disabled={busy || !choice || choice === old || !profile.profile_version} onClick={() => void saveBaseline()}>保存为项目基线</button>
        <label>本次候选<select value={candidate} disabled={busy || !old} onChange={event => setCandidate(event.target.value)}>
          <option value="">选择候选运行</option>
          {available.filter(run => run.id !== old).map(run => <option value={run.id} key={run.id}>{run.run_id}</option>)}
        </select></label>
      </div>}
      <div className="inline">
        <button className="primary" disabled={busy || !canReview} onClick={() => void submit(true)}>生成实验复盘</button>
        <button disabled={busy || !canReview} onClick={() => void submit(false)}>仅对比指标</button>
      </div>
      {choice !== old && <small>保存选中的基线后可以发起复盘。</small>}
      {old && !profile.allow_external_model && <small>允许模型分析可以在研究设定中开启。当前仍可复算指标和查看论文片段。</small>}
      {!!available.length && <ul className="research-runs" aria-label="已同步实验">
        {available.map(run => <li key={run.id}><strong>{run.run_id}</strong><small>{run.id === old ? "项目基线 · " : ""}{run.model}</small>
          <span>{Object.entries(run.metrics).slice(0, 3).map(([key, value]) =>
            key + " " + Number(value).toLocaleString("zh-CN", { maximumFractionDigits: 4 })).join(" · ")}</span>
        </li>)}
      </ul>}
      {runs.length >= 50 && !olderDone && <button disabled={busy} onClick={() => void loadOlder()}>加载更早的实验</button>}
    </section>
    <ResearchContext base={base} />
    {!!workspace.issues.length && <details className="panel research-section">
      <summary>同步时发现 {workspace.issues.length} 项需要处理</summary>
      <ul>{workspace.issues.map((issue, index) => <li key={index}><code>{issue.path}</code> · {issue.message}</li>)}</ul>
    </details>}
  </>;
}

function ProjectSetup({ base, profile, metrics, refresh }: { base: string; profile: Workspace["profile"]; metrics: Metric[]; refresh: () => Promise<void> }) {
  const [editing, setEditing] = useState(false);
  const [version, setVersion] = useState("");
  const [question, setQuestion] = useState("");
  const [metric, setMetric] = useState("");
  const [external, setExternal] = useState(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const options = metrics.filter(item => !item.task || item.task === profile.task);

  function edit() {
    setVersion(profile.profile_version || "");
    setQuestion(profile.question);
    setMetric(options.some(item => item.key === profile.primary_metric) ? profile.primary_metric : "");
    setExternal(!!profile.allow_external_model);
    setNotice("");
    setError("");
    setEditing(true);
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      await api(base + "/research-profile", json("PUT", { expected: version, question, primary_metric: metric, allow_external_model: external }));
      await refresh();
      setEditing(false);
      setNotice("研究设定已保存");
    } catch (failure) { setError(explain(failure)); await refresh(); }
    finally { setBusy(false); }
  }

  return <section className="panel research-section" aria-label="研究设定"><div className="panel-title">
    <h2>研究设定</h2><button className="quiet" disabled={busy || !profile.profile_version} onClick={() => editing ? setEditing(false) : edit()}>
      {editing ? "取消编辑" : "编辑研究设定"}</button></div>
    {notice && <small role="status">{notice}</small>}
    {error && <p className="notice error" role="alert">{error}</p>}
    {editing ? <form className="research-editor" onSubmit={save}>
      <label>研究问题<textarea rows={3} required maxLength={8000} value={question} onChange={event => setQuestion(event.target.value)} /></label>
      <label>主要指标<select required value={metric} onChange={event => setMetric(event.target.value)}>
        <option value="">选择主要指标</option>{options.map(item => <option key={item.key} value={item.key}>{item.name || item.key}</option>)}
      </select></label>
      <label className="research-check"><input type="checkbox" checked={external} onChange={event => setExternal(event.target.checked)} />允许模型分析实验和论文片段</label>
      <button className="primary" disabled={busy || !metric || !question.trim()}>保存研究设定</button>
    </form> : <>
      <p className="research-question">{profile.question || "填写这项研究要回答的问题。"}</p>
      <dl className="research-meta"><div><dt>主要指标</dt><dd>{options.find(item => item.key === profile.primary_metric)?.name || profile.primary_metric}</dd></div>
        {profile.target_venue && <div><dt>投稿目标</dt><dd>{profile.target_venue}</dd></div>}</dl>
    </>}
    {!!profile.constraints.length && <ul>{profile.constraints.map(constraint => <li key={constraint}>{constraint}</li>)}</ul>}
  </section>;
}
