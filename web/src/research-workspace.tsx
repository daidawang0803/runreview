import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { api, exampleReportHref, json, runHref, type PaperSource, type Run } from "./api";
import { ResearchContext } from "./research-context";
import { RunComparison } from "./run-comparison";

type Folder = { directory: string; name: string };
type Folders = { directory: string; folders: Folder[] };
type Metric = { key: string; name: string; task: string | null };
export type Workspace = {
  project_id: string; directory: string; baseline_id: string | null;
  profile: { name: string; task: string; question: string; target_venue: string; primary_metric: string; constraints: string[];
    profile_version?: string; baseline_run_id?: string | null; allow_external_model?: boolean; review_saved_outputs_only?: boolean };
  papers: { name: string; path: string; source?: PaperSource }[];
  issues: { path: string; message: string }[];
  synced_at: string | null;
};
type Workspaces = { enabled: boolean; model_available: boolean; workspaces: Workspace[]; metrics: Metric[] };
const explain = (error: unknown) => error instanceof Error ? error.message : "操作暂时未完成";

export function ResearchWorkspace({ current, onConnect, openPicker, refreshToken }: {
  current: string; onConnect: (id: string) => void; openPicker: boolean; refreshToken: number;
}) {
  const [data, setData] = useState<Workspaces | null>(null);
  const [browse, setBrowse] = useState<Folders | null>(null);
  const [error, setError] = useState("");
  const [loadError, setLoadError] = useState("");
  const [busy, setBusy] = useState(false);
  const pickerHeading = useRef<HTMLHeadingElement>(null);
  const chosen = data?.workspaces.find(workspace => workspace.project_id === current);

  const load = useCallback(async (signal?: AbortSignal) => {
    try {
      const result = await api<Workspaces>("/research/workspaces", { signal });
      if (!signal?.aborted) { setData(result); setLoadError(""); }
    } catch (failure) {
      if (!signal?.aborted) setLoadError(explain(failure));
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    const timer = window.setInterval(() => void load(controller.signal), 2500);
    return () => { controller.abort(); window.clearInterval(timer); };
  }, [load, refreshToken]);

  const folders = useCallback(async (directory = ".") => {
    setError("");
    setBusy(true);
    try { setBrowse(await api<Folders>("/research/folders?directory=" + encodeURIComponent(directory))); }
    catch (failure) { setError(explain(failure)); }
    finally { setBusy(false); }
  }, []);

  const canBrowse = data?.enabled === true;
  useEffect(() => { if (openPicker && canBrowse) void folders(); }, [openPicker, canBrowse, folders]);
  useEffect(() => { if (browse) pickerHeading.current?.focus(); }, [browse]);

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
      <p className="muted">{chosen ? "项目目录 " + chosen.directory : "连接已有的科研目录，选两次运行就能开始比较。"}</p></div>
      <div className="inline">
        <button id="connect-project" className={chosen ? "" : "primary"} onClick={() => void folders()} disabled={busy || !canBrowse}
          aria-expanded={!!browse} aria-controls={browse ? "folder-picker" : undefined}>连接项目目录</button>
        {!chosen && <a className="button" href={exampleReportHref} target="_blank" rel="noreferrer">打开示例报告</a>}
      </div>
    </div>
    {!data && !loadError && <p role="status" className="muted">正在读取项目目录…</p>}
    {loadError && <p className="notice error" role="alert">{loadError} <button className="quiet" onClick={() => void load()}>重试读取目录</button></p>}
    {error && <p className="notice error" role="alert">{error}</p>}
    {data && !data.enabled && <p className="notice">本机目录尚未配置。请在启动配置中指定可以读取的项目父目录。</p>}
    {browse && <section id="folder-picker" className="panel research-section" aria-label="选择项目目录">
      <div className="panel-title"><h2 ref={pickerHeading} tabIndex={-1}>选择项目目录</h2><button className="quiet" onClick={() => {
        setBrowse(null);
        window.requestAnimationFrame(() => document.getElementById("connect-project")?.focus());
      }}>关闭</button></div>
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
    {chosen && <WorkspaceOverview key={chosen.project_id} workspace={chosen} metrics={data?.metrics || []}
      modelAvailable={data?.model_available === true} refresh={load} refreshToken={refreshToken} />}
  </>;
}

function WorkspaceOverview({ workspace, metrics, modelAvailable, refresh, refreshToken }: {
  workspace: Workspace; metrics: Metric[]; modelAvailable: boolean; refresh: () => Promise<void>; refreshToken: number;
}) {
  const [runs, setRuns] = useState<Run[]>([]);
  const [olderRuns, setOlderRuns] = useState<Run[]>([]);
  const [olderOffset, setOlderOffset] = useState(50);
  const [olderDone, setOlderDone] = useState(false);
  const [loadingRuns, setLoadingRuns] = useState(true);
  const [runsError, setRunsError] = useState("");
  const [runsRetry, setRunsRetry] = useState(0);
  const [error, setError] = useState("");
  const [loadingMore, setLoadingMore] = useState(false);
  const base = "/projects/" + encodeURIComponent(workspace.project_id);

  useEffect(() => {
    const controller = new AbortController();
    const fetchRuns = async () => {
      try {
        const result = await api<Run[]>(base + "/runs", { signal: controller.signal });
        if (controller.signal.aborted) return;
        setRuns(result);
        setRunsError("");
      } catch (failure) {
        if (!controller.signal.aborted) setRunsError(explain(failure));
      } finally { if (!controller.signal.aborted) setLoadingRuns(false); }
    };
    void fetchRuns();
    const timer = window.setInterval(() => void fetchRuns(), 2000);
    return () => { controller.abort(); window.clearInterval(timer); };
  }, [base, refreshToken, runsRetry]);

  const profile = workspace.profile;
  const available = [...runs, ...olderRuns.filter(run => !runs.some(latest => latest.id === run.id))];
  const pinned = workspace.baseline_id && profile.baseline_run_id
    ? { id: workspace.baseline_id, run_id: profile.baseline_run_id } : null;
  const modelStatus = profile.review_saved_outputs_only ? "项目仅复核已有结果" : !modelAvailable ? "本地复盘 · 模型服务待配置" :
    profile.allow_external_model ? "项目已允许模型分析" : "本地复盘 · 项目未开启模型分析";

  async function saveBaseline(id: string) {
    try {
      await api(base + "/research-baseline", json("PUT", { expected: profile.profile_version, run_id: id }));
    } finally {
      await refresh();
    }
  }

  async function loadOlder() {
    setLoadingMore(true);
    setError("");
    try {
      const page = await api<Run[]>(base + "/runs?offset=" + olderOffset);
      setOlderRuns(current => [...current, ...page.filter(run => !current.some(item => item.id === run.id))]);
      setOlderOffset(olderOffset + page.length);
      setOlderDone(page.length < 50);
    } catch (failure) { setError(explain(failure)); }
    finally { setLoadingMore(false); }
  }

  return <>
    {error && <p className="notice error" role="alert">{error}</p>}
    <RunComparison base={base} runs={available} loading={loadingRuns} loadingError={runsError}
      retryLoading={() => { setLoadingRuns(!available.length); setRunsRetry(value => value + 1); }}
      project={{ pinned, missingPin: pinned ? null : profile.baseline_run_id, modelStatus,
        profileVersion: profile.profile_version, saveBaseline: profile.profile_version ? saveBaseline : undefined }}
      loadMore={runs.length >= 50 && !olderDone ? () => void loadOlder() : undefined} loadingMore={loadingMore} />
    {!!workspace.issues.length && <details className="panel workspace-details">
      <summary>{workspace.issues.length} 个项目文件需要处理</summary>
      <ul>{workspace.issues.map((issue, index) => <li key={index}><code>{issue.path}</code> · {issue.message}</li>)}</ul>
    </details>}
    {available.length < 2 && !loadingRuns && !runsError && <section className="panel research-section">
      <h2>让实验出现在这里</h2>
      <p>每次运行用一个单独目录，例如 <code>experiments/baseline/</code>。目录里放 <code>run.json</code>、<code>result.json</code> 或 <code>result.csv</code>。</p>
      <p className="muted">有逐样本预测时，把 <code>predictions.jsonl</code> 放在同一目录，就能查看错分去向。</p>
      <ExportExample />
    </section>}
    <details className="panel workspace-details">
      <summary>项目资料与设置</summary>
      <div className="workspace-detail-content">
        <div className="research-intro">
          <ProjectSetup base={base} profile={profile} metrics={metrics} refresh={refresh} />
          <section className="panel research-section"><h2>项目资料</h2>
            <p><strong>{workspace.papers.length}</strong> 篇论文</p>
            {workspace.papers.length ? <ul className="research-papers">{workspace.papers.map(paper => <li key={paper.path}>
              <a href={"/api/v1" + base + "/paper?path=" + encodeURIComponent(paper.path)} target="_blank" rel="noreferrer">{paper.name}</a>
              {paper.source?.provider === "OpenAlex" && <small> · 联网检索</small>}
            </li>)}</ul> : <p className="muted">把 PDF 放进 papers/ 即可发现。</p>}
            {available.length >= 2 && <ExportExample />}
            <small>{workspace.synced_at ? "上次扫描 " + new Date(workspace.synced_at).toLocaleTimeString("zh-CN") : "等待首次扫描"}</small>
          </section>
        </div>
        <ResearchContext base={base} />
      </div>
    </details>
    {!!available.length && <details className="panel workspace-details">
      <summary>已同步运行</summary>
      <ul className="research-runs" aria-label="已同步实验">
        {available.map(run => <li key={run.id}><a href={runHref(base, run.id)}><strong>{run.run_id}</strong></a><small>{run.id === pinned?.id ? "默认参照 · " : ""}{run.model}</small>
          <span>{Object.entries(run.metrics).slice(0, 3).map(([key, value]) =>
            key + " " + Number(value).toLocaleString("zh-CN", { maximumFractionDigits: 4 })).join(" · ")}</span>
        </li>)}
      </ul>
    </details>}
  </>;
}

function ExportExample() {
  return <details><summary>查看导出示例</summary>
    <pre className="research-wiki-body">{`from runreview.export import write_classification_run\n\nwrite_classification_run(\n    project_root, run_id,\n    sample_ids=test_ids, y_true=y_test, y_pred=y_pred,\n    model=model_name, code_version=git_commit,\n    dataset_snapshot_id=dataset_version,\n    eval_protocol_version="fixed-holdout-v1", train_seed=42,\n)`}</pre>
  </details>;
}

function ProjectSetup({ base, profile, metrics, refresh }: { base: string; profile: Workspace["profile"]; metrics: Metric[]; refresh: () => Promise<void> }) {
  const [editing, setEditing] = useState(false);
  const [version, setVersion] = useState("");
  const [question, setQuestion] = useState("");
  const [metric, setMetric] = useState("");
  const [external, setExternal] = useState(false);
  const [reviewOnly, setReviewOnly] = useState(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const options = metrics.filter(item => !item.task || item.task === profile.task);

  function edit() {
    setVersion(profile.profile_version || "");
    setQuestion(profile.question);
    setMetric(options.some(item => item.key === profile.primary_metric) ? profile.primary_metric : "");
    setExternal(!!profile.allow_external_model);
    setReviewOnly(!!profile.review_saved_outputs_only);
    setNotice("");
    setError("");
    setEditing(true);
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      await api(base + "/research-profile", json("PUT", { expected: version, question, primary_metric: metric,
        allow_external_model: external, review_saved_outputs_only: reviewOnly }));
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
      <label className="research-check"><input type="checkbox" checked={reviewOnly} onChange={event => setReviewOnly(event.target.checked)} />仅复核已有结果</label>
      {reviewOnly && <small>后续复盘只检查已导入的指标和预测，暂停生成新训练草案和 Goal。</small>}
      <button className="primary" disabled={busy || !metric || !question.trim()}>保存研究设定</button>
    </form> : <>
      <p className="research-question">{profile.question || "填写这项研究要回答的问题。"}</p>
      <dl className="research-meta"><div><dt>主要指标</dt><dd>{options.find(item => item.key === profile.primary_metric)?.name || profile.primary_metric}</dd></div>
        {profile.review_saved_outputs_only && <div><dt>复盘范围</dt><dd>仅复核已有结果</dd></div>}
        {profile.target_venue && <div><dt>投稿目标</dt><dd>{profile.target_venue}</dd></div>}</dl>
    </>}
    {!!profile.constraints.length && <ul>{profile.constraints.map(constraint => <li key={constraint}>{constraint}</li>)}</ul>}
  </section>;
}
