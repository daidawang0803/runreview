import { useRef, useState, type FormEvent } from "react";
import { api, json, reviewHref } from "./api";
import type { SourcePair } from "./validation-plans";

type Note = { text: string; excerpt?: string; extractive?: boolean };
const briefFields = [
  ["problem", "研究问题"], ["method", "使用方法"], ["contribution", "主要贡献"],
] as const;
type Candidate = {
  id: string; title: string; authors: string[]; year: number | null; url: string; pdf_url: string | null;
  brief?: Partial<Record<typeof briefFields[number][0], Note>> | null; abstract_preview?: string;
};
type LiteratureResults = { items: Candidate[]; source: string };

function AbstractBrief({ paper }: { paper: Candidate }) {
  if (!paper.brief) return paper.abstract_preview ?
    <p className="literature-abstract muted"><strong>公开摘要节选</strong> {paper.abstract_preview}</p> :
    <p className="literature-abstract muted">公开索引暂无摘要，可打开论文来源页核对方法和贡献。</p>;
  return <div className="literature-brief">
    <dl>{briefFields.map(([key, label]) => {
      const note = paper.brief?.[key];
      return <div key={key}><dt>{label}</dt><dd>{note?.extractive && <small className="muted">原文节选 · </small>}
        {note?.text || "公开摘要未明确说明"}</dd></div>;
    })}</dl>
    {Object.values(paper.brief).some(note => note.excerpt) && <details><summary>查看公开摘要依据</summary>
      <ul>{briefFields.map(([key, label]) => {
        const note = paper.brief?.[key];
        return note?.excerpt && <li key={key}><strong>{label}</strong> {note.excerpt}</li>;
      })}</ul>
    </details>}
  </div>;
}

export function LiteratureSearch({ base, pair, initialQuery }: { base: string; pair: SourcePair; initialQuery: string }) {
  const field = useRef<HTMLInputElement>(null);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState(initialQuery);
  const [results, setResults] = useState<LiteratureResults | null>(null);
  const [imported, setImported] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  async function search(event: FormEvent) {
    event.preventDefault();
    setBusy("search"); setError(""); setNotice(""); setResults(null);
    try {
      setResults(await api<LiteratureResults>(base + "/literature/search", json("POST", {query: query.trim()})));
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "检索暂时不可用");
    } finally { setBusy(""); }
  }

  async function addPaper(id: string) {
    setBusy(id); setError(""); setNotice("");
    try {
      const paper = await api<{path: string; title: string}>(base + "/literature/import", json("POST", {work_id: id}));
      setImported(previous => ({...previous, [id]: paper.path}));
      setNotice(`已添加 ${paper.title}，可用这篇论文重新复盘。`);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "公开 PDF 暂时无法读取");
    } finally { setBusy(""); }
  }

  async function reviewPaper(path: string) {
    setBusy("review"); setError("");
    try {
      const next = await api<{review_id: string}>(base + "/reviews", json("POST", {
        baseline_id: pair[0].id, candidate_id: pair[1].id, mode: "research", paper_path: path,
      }));
      window.location.hash = reviewHref(base, next.review_id);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "暂时无法生成复盘");
    } finally { setBusy(""); }
  }

  return <section className="literature-search" aria-label="公开论文检索">
    <button type="button" className="quiet" aria-expanded={open} onClick={() => {
      setOpen(!open);
      if (!open) requestAnimationFrame(() => field.current?.focus());
    }}>搜索公开论文</button>
    {open && <>
      <form className="research-editor" onSubmit={search}>
        <label>公开论文检索词<input ref={field} value={query} onChange={event => setQuery(event.target.value)}
          required minLength={3} maxLength={240} placeholder="例如 encrypted traffic classification class imbalance" /></label>
        <small>检索词发送给 OpenAlex。启用模型分析时，速览根据公开摘要整理。</small>
        <div><button type="submit" disabled={!!busy || query.trim().length < 3}>
          {busy === "search" ? "正在检索和整理摘要…" : "开始检索"}
        </button></div>
      </form>
      {error && <p className="notice error" role="alert">{error}</p>}
      {notice && <p className="muted" role="status">{notice}</p>}
      {results?.items.length === 0 && <p className="muted" role="status">没有找到候选论文。可调整任务或方法关键词后重试。</p>}
      {!!results?.items.length && <ul className="findings literature-results">{results.items.map(paper => <li key={paper.id}>
        <span className="badge">联网检索 · {results.source}</span>
        <div><a href={paper.url} target="_blank" rel="noreferrer">{paper.title}</a></div>
        <small>{[paper.authors.join("、"), paper.year].filter(Boolean).join(" · ")}</small>
        <AbstractBrief paper={paper} />
        <div className="inline">
          {imported[paper.id] ? <button type="button" disabled={!!busy} onClick={() => void reviewPaper(imported[paper.id])}>
            {busy === "review" ? "正在提交…" : "用这篇论文重新复盘"}
          </button> : paper.pdf_url ? <button type="button" disabled={!!busy} onClick={() => void addPaper(paper.id)}>
            {busy === paper.id ? "正在读取 PDF…" : "添加公开 PDF 到项目"}
          </button> : <small>候选论文 · 可在来源页核对并补充原文</small>}
        </div>
      </li>)}</ul>}
    </>}
  </section>;
}
