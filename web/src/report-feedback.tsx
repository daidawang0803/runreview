import { useState, type FormEvent, type RefObject } from "react";
import { api, json, reviewHref, type FeedbackTarget } from "./api";

export function ReportFeedback({ path, base, target, clearTarget, panel }: {
  path: string; base: string; target: FeedbackTarget | null; clearTarget: () => void; panel: RefObject<HTMLDetailsElement | null>;
}) {
  const [text, setText] = useState("");
  const [useSaved, setUseSaved] = useState(true);
  const [busy, setBusy] = useState<"review" | "save" | null>(null);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState("");
  const valid = text.trim().length >= 3;

  function changeText(value: string) {
    setText(value);
    setSaved(false);
  }

  async function revisit(event: FormEvent) {
    event.preventDefault();
    if (!valid || busy) return;
    setError(""); setBusy("review");
    try {
      const result = await api<{ review_id: string }>(path + "/feedback",
        json("POST", { text, target, prefer_saved_outputs: useSaved }));
      window.location.hash = reviewHref(base, result.review_id);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "复查未提交，请重试。");
    } finally { setBusy(null); }
  }

  async function savePreference() {
    if (!valid || busy || saved) return;
    setError(""); setBusy("save");
    try {
      await api("/research/preferences", json("POST", { text, prefer_saved_outputs: useSaved }));
      setSaved(true);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "偏好未保存，请重试。");
    } finally { setBusy(null); }
  }

  return <details ref={panel} className="research-feedback">
    <summary>反馈并复查</summary>
    <form className="research-editor" onSubmit={revisit}>
      {target && <div className="inline"><span>反馈对象 · 第 {target.index + 1} 条{target.kind === "suggestion" ? "建议" : "待验证问题"}</span>
        <button type="button" className="quiet" onClick={clearTarget}>改为反馈整份报告</button></div>}
      <label>本次复查要求<textarea rows={3} maxLength={500} required value={text}
        placeholder="例如：这周算力有限，先用已有预测核对这些错分。"
        onChange={event => changeText(event.target.value)} /></label>
      <label className="inline"><input type="checkbox" checked={useSaved}
        onChange={event => { setUseSaved(event.target.checked); setSaved(false); }} />先用已有结果检查</label>
      <p className="muted">复查沿用同一对实验并另存报告。跨项目保存需要单独确认，保存时会使用已配置的向量服务。</p>
      {error && <p className="notice error" role="alert">{error}</p>}
      {saved && <p role="status">已保存为跨项目偏好。</p>}
      <div className="inline">
        <button className="primary" type="submit" disabled={!valid || !!busy}>{busy === "review" ? "正在提交…" : "按反馈复查"}</button>
        <button type="button" disabled={!valid || !!busy || saved} onClick={() => void savePreference()}>
          {busy === "save" ? "正在保存…" : "保存为跨项目偏好"}</button>
      </div>
    </form>
  </details>;
}
