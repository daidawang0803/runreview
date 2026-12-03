import { useState } from "react";
import { api, json } from "./api";

type Revision = { version: string; text: string; history: { version: string; modified_at: number }[] };
type Preference = { id: string; text: string; prefer_saved_outputs?: boolean };
type Memory = { enabled: boolean; items: Preference[] };
type WikiPage = { id: string; title: string; status: Status; body: string; review_id: string;
  paper: string; paper_title: string; page: number; paper_hash: string };
type Status = "planned" | "tried" | "abandoned";
const statuses: Record<Status, string> = { planned: "计划验证", tried: "已验证", abandoned: "已放弃" };
const problem = (error: unknown) => error instanceof Error ? error.message : "操作暂时未完成";

export function ResearchContext({ base }: { base: string }) {
  const [section, setSection] = useState<"profile" | "notes" | "preferences" | "wiki" | null>(null);
  const [revision, setRevision] = useState<Revision | null>(null);
  const [memo, setMemo] = useState<Memory | null>(null);
  const [pages, setPages] = useState<WikiPage[]>([]);
  const [content, setContent] = useState("");
  const [editing, setEditing] = useState<string | null>(null);
  const [useSaved, setUseSaved] = useState(false);
  const [info, setInfo] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function open(next: typeof section) {
    setSection(next); setInfo(""); setError(""); setEditing(null); setContent(""); setUseSaved(false); setRevision(null); setBusy(true);
    try {
      if (next === "profile" || next === "notes") {
        const result = await api<Revision>(base + "/context/" + next);
        setRevision(result); setContent(result.text);
      } else if (next === "preferences") setMemo(await api<Memory>("/research/preferences"));
      else if (next === "wiki") setPages(await api<WikiPage[]>(base + "/wiki"));
    } catch (e) { setError(problem(e)); }
    finally { setBusy(false); }
  }

  async function save(remove = false, id = editing) {
    setBusy(true); setError(""); setInfo("");
    try {
      if (section === "preferences") {
        const uri = "/research/preferences" + (id ? "/" + id : "");
        const result = await api<{ items: Preference[] }>(uri,
          remove ? { method: "DELETE" } : json(id ? "PUT" : "POST", { text: content, prefer_saved_outputs: useSaved }));
        setMemo({ enabled: true, items: result.items }); setEditing(null); setContent(""); setUseSaved(false);
      } else if (revision && section) {
        setRevision(await api<Revision>(base + "/context/" + section, json("PUT", { expected: revision.version, text: content })));
      }
      setInfo(remove ? "已删除偏好" : "已保存");
    } catch (e) { setError(problem(e)); }
    finally { setBusy(false); }
  }

  return <section className="panel research-section">
    <h2>研究资料和偏好</h2>
    <div className="inline">
      {([ ["profile", "编辑项目设定"], ["notes", "编辑研究笔记"], ["preferences", "个人偏好"], ["wiki", "项目 Wiki"] ] as const)
        .map(([key, label]) => <button key={key} disabled={busy} aria-pressed={section === key}
          onClick={() => void open(section === key ? null : key)}>{label}</button>)}
    </div>
    {info && <p role="status">{info}</p>}
    {error && <p className="notice error" role="alert">{error}</p>}
    {(section === "profile" || section === "notes") && revision && <div className="research-editor">
      <label>{section === "profile" ? "项目设定（TOML）" : "研究笔记（Markdown）"}
        <textarea value={content} rows={8} onChange={event => setContent(event.target.value)} />
      </label>
      <button onClick={() => void save()} disabled={busy || content === revision.text}>保存版本</button>
      <p className="muted">当前版本 <code>{revision.version.slice(0, 12)}</code></p>
      <details><summary>版本记录</summary><ul>{revision.history.map(item => <li key={item.version}>
        <code>{item.version.slice(0, 12)}</code> · {new Date(item.modified_at * 1000).toLocaleString("zh-CN")}
      </li>)}</ul></details>
    </div>}
    {section === "preferences" && memo && <div className="research-editor">
      <p>偏好随当前浏览器档案跨项目使用。保存时，工作台会将填入的文字送至已配置的向量服务。</p>
      {!memo.enabled ? <p className="muted">向量服务尚未配置。</p> : <>
        <ul className="research-runs">{memo.items.map(item => <li key={item.id}>
          <span>{item.text}{item.prefer_saved_outputs && <small> · 先复核已有结果</small>}</span><div className="inline">
            <button disabled={busy} onClick={() => { setEditing(item.id); setContent(item.text); setUseSaved(!!item.prefer_saved_outputs); }}>编辑</button>
            <button disabled={busy} onClick={() => void save(true, item.id)}>删除</button></div>
        </li>)}</ul>
        <label>{editing ? "编辑已确认的偏好" : "希望在不同项目中沿用的偏好"}
          <textarea value={content} rows={2} maxLength={500} onChange={event => setContent(event.target.value)} />
        </label>
        <label className="inline"><input type="checkbox" checked={useSaved} onChange={event => setUseSaved(event.target.checked)} />优先用已有结果检查</label>
        <div className="inline"><button disabled={busy || content.trim().length < 3} onClick={() => void save()}>确认保存偏好</button>
          {editing && <button onClick={() => { setEditing(null); setContent(""); setUseSaved(false); }}>取消编辑</button>}</div>
      </>}
    </div>}
    {section === "wiki" && <div className="research-editor">
      {pages.length === 0 && <p className="muted">在报告中把一项待验证的方法记入 Wiki。</p>}
      {pages.map(page => <details key={page.id}>
        <summary>{page.title} · {statuses[page.status]}</summary>
        <pre className="research-wiki-body">{page.body}</pre>
        <div className="inline"><a href={"#review/" + encodeURIComponent(page.review_id)}>查看实验报告</a>
          <a href={"/api/v1" + base + "/paper?path=" + encodeURIComponent(page.paper) + "&sha256=" + page.paper_hash + "#page=" + page.page}
            target="_blank" rel="noreferrer">{page.paper_title} · 第 {page.page} 页</a></div>
      </details>)}
    </div>}
  </section>;
}

export function SaveToWiki({ review, index }: { review: string; index: number }) {
  const [status, setStatus] = useState<Status>("planned");
  const [notes, setNotes] = useState("");
  const [result, setResult] = useState("");
  const [busy, setBusy] = useState(false);
  async function save() {
    setBusy(true);
    try { await api(review + "/wiki", json("PUT", { suggestion: index, status, notes })); setResult("Wiki 已保存"); }
    catch (error) { setResult(problem(error)); }
    finally { setBusy(false); }
  }
  return <details className="research-editor"><summary>记录到项目 Wiki</summary>
    <label>实验状态<select value={status} onChange={event => setStatus(event.target.value as Status)}>
      {Object.entries(statuses).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
    </select></label>
    <label>实验记录<textarea value={notes} rows={2} maxLength={3000} onChange={event => setNotes(event.target.value)} /></label>
    <button disabled={busy} onClick={() => void save()}>保存方法卡</button>
    <span role="status">{result}</span>
  </details>;
}
