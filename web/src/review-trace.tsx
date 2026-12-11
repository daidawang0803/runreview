import { useState, type ReactNode } from "react";
import type { Diagnosis } from "./api";

const statusLabels: Record<string, string> = {
  done: "完成", blocked: "未通过", skipped: "跳过", empty: "未找到匹配", fallback: "保留替代方案", failed: "失败",
};
const elapsed = (ms: number) => ms === 0 ? "<1 ms" : ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(2)} 秒`;

export function ReviewTrace({ report, open, setOpen, evidence, paper }: {
  report: Diagnosis; evidence: (id: string) => ReactNode; paper: (id: string) => ReactNode;
  open: boolean; setOpen: (open: boolean) => void;
}) {
  const steps = report.trace_steps || [];
  const [selection, setSelection] = useState(steps[0]?.id || "");
  const step = steps.find(item => item.id === selection) || steps[0];
  return <section id="review-trace" className="review-trace" tabIndex={-1} aria-label="复盘轨迹">
    <button type="button" className="trace-toggle" data-section-disclosure aria-expanded={open} aria-controls="review-trace-content"
      onClick={() => setOpen(!open)}>
      <span>复盘轨迹</span><span aria-hidden="true">{open ? "收起" : "展开"}</span>
    </button>
    <div id="review-trace-content" hidden={!open}>
      {step ? <div className="trace-workbench">
        <ol aria-label="复盘阶段" className="trace-stages">{steps.map(item => <li key={item.id}>
          <button type="button" className="quiet trace-stage" aria-pressed={item.id === step.id}
            onClick={() => setSelection(item.id)}>
            <span>{item.title}</span><small>{statusLabels[item.status] || item.status} · {elapsed(item.duration_ms)}</small>
          </button>
        </li>)}</ol>
        <section className="trace-inspector" aria-label="阶段详情">
          <h4>{step.title}</h4>
          <p className="muted">{statusLabels[step.status] || step.status} · 起于 +{step.start_ms} ms · 用时 {elapsed(step.duration_ms)}</p>
          <dl>
            {!!step.inputs.length && <div><dt>输入与依据</dt><dd>{step.inputs.join(" · ")}</dd></div>}
            {!!step.outputs.length && <div><dt>处理结果</dt><dd><ul>{step.outputs.map((line, i) => <li key={i}>{line}</li>)}</ul></dd></div>}
            {!!step.model_calls.length && <div><dt>模型调用</dt><dd><ul>{step.model_calls.map((call, i) => <li key={i}>
              {call.title} · {call.model} · {statusLabels[call.status] || call.status} · {elapsed(call.duration_ms)}
              {call.input_tokens !== undefined && <> · {call.input_tokens} 输入 / {call.output_tokens} 输出 Token</>}
              {call.reason_code && <> · <code>{call.reason_code}</code></>}
            </li>)}</ul></dd></div>}
          </dl>
          {!!step.evidence_ids.length && <div className="inline">{step.evidence_ids.map(evidence)}</div>}
          {!!step.paper_ids.length && <ul className="research-papers">{step.paper_ids.map(id => <li key={id}>{paper(id)}</li>)}</ul>}
        </section>
      </div> : <>
        <p className="muted">这份报告保存了调查步骤。重新生成复盘即可查看每一步的证据和用量。</p>
        {report.trace?.length ? <ol>{report.trace.map((item, i) => <li key={i}>{item}</li>)}</ol> :
          <p className="muted">本次调查无步骤记录。</p>}
      </>}
      <details className="trace-versions"><summary>运行版本</summary>
        <p>{report.model || "本地规则"} · {report.search_method === "hybrid" ? "混合检索" : "全文检索"}</p>
        <p>{report.prompt_version}{report.prompt_hash && " · " + report.prompt_hash.slice(0, 12)} · {report.index_version} · 语料 {report.corpus_version?.slice(0, 12)}</p>
        {report.profile_version && <p>项目设定 {report.profile_version.slice(0, 12)} · 研究笔记 {report.notes_version?.slice(0, 12)}</p>}
        <p>向量请求 {report.embedding_requests} 次 · {report.embedding_tokens} Token</p>
        {report.notes?.map((note, i) => <p key={i}>{note}</p>)}
      </details>
    </div>
  </section>;
}
