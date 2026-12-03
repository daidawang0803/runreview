import { useEffect, useState } from "react";
import { api } from "./api";

type Arm = "rules" | "fixed" | "agent";
const modes = { rules: "纯规则", fixed: "固定检索清单", agent: "LangGraph Agent" };
type Case = { id: string; title: string; split: string; expected: string[]; forbidden: string[]; acceptable: string };
type Claim = { text: string; label: "supported" | "unsupported" | "contradicted" | "unreviewed"; reason: string };
type Row = { case: string; arm: Arm; status: string; reason: string; reason_code?: string; missed: string[]; corpus_version: string; gate?: boolean;
  citations_valid: number; annotation: { reviewer: string; claims: Claim[]; citation_support: (boolean | null)[];
    testable: (boolean | null)[]; notes?: string } | null;
  suggestions: { variable: string; observation: string; procedure: string; quote: string; citation: { title: string; page: number } }[];
  checks: { metric: string; baseline: string | null; candidate: string | null; slice_key: string | null }[];
  usage: { elapsed_ms: number; input_tokens: number; output_tokens: number; embedding_tokens: number };
};
type Summary = { found: number; required: number; citations_valid: number; citations: number; citation_supported: number;
  citation_reviewed: number; claims_unfounded: number; claims_reviewed: number; testable: number;
  suggestions_reviewed: number; fallbacks: number; cases: number; median_ms: number | null; chat_tokens: number; embedding_tokens: number;
  gate_passes?: number; gate_cases?: number; decision_correct?: number; decision_scorable?: number; model_calls?: number;
  usage_reported_calls?: number; forbidden_violations?: number; forbidden_reviewed?: number; eligible_but_abstained?: number };
type Result = { dataset_version: string; model: string; embedding: string; prompt_version: string; partition: string;
  prompt_hash?: string; summary: Record<Arm, Summary>; rows: Row[]; recorded_at: string; annotation_version?: string };
type Catalog = { cases: Case[]; case_sets?: Record<string, Case[]>; results: Result[] };
const fraction = (n: number, d: number) => d ? `${n}/${d} (${(100 * n / d).toFixed(1)}%)` : "无可计数项";
const partitions: Record<string, string> = { development: "开发集", holdout: "保留集" };
const statuses: Record<string, string> = { recommended: "生成建议", insufficient_evidence: "论文依据不足",
  model_unavailable: "模型降级", scope_unverified: "评估口径待核对", rules_only: "已完成规则检查" };
const labels: Record<Claim["label"], string> = { supported: "有依据", unsupported: "缺少依据", contradicted: "与证据矛盾", unreviewed: "待判读" };

export function ResearchEvaluation() {
  const [data, setData] = useState<Catalog | null>(null);
  const [active, setActive] = useState(0);
  const [failures, setFailures] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    void api<Catalog>("/research/evaluations", { signal: controller.signal }).then(setData)
      .catch(failure => { if (!controller.signal.aborted) setError(failure.message); });
    return () => controller.abort();
  }, []);
  const result = data?.results[active];
  const versionCases = (result && data?.case_sets?.[result.dataset_version]) || data?.cases || [];
  const cases = versionCases.filter(item => !result || item.split === result.partition);
  return <>
    {error && <p className="notice error" role="alert">{error}</p>}
    <section className="panel eval-intro research-section">
      <div><h2>科研诊断能力对照</h2>
        <p>三组使用相同实验和论文。证据召回按预期证据项计数，引文有效性核对原文，支持程度和建议可验证性来自逐条判读。</p>
        {result && <small>{result.dataset_version} · {result.prompt_version}{result.prompt_hash && " · " + result.prompt_hash.slice(0, 12)} · {result.model} · {result.embedding}
          {result.annotation_version && ` · 判读 ${result.annotation_version}`}</small>}</div>
      {!!data?.results.length && <label>选择评测版本<select value={active} onChange={e => setActive(Number(e.target.value))}>
        {data.results.map((item, i) => <option key={i} value={i}>{item.dataset_version} · {partitions[item.partition]} · {item.model} · {new Date(item.recorded_at).toLocaleString("zh-CN")}</option>)}
      </select></label>}
    </section>
    {data && !result && <p className="notice">当前环境还没有科研诊断实测记录。</p>}
    {result && <div className="eval-grid">{(Object.keys(modes) as Arm[]).map(arm => {
      const a = result.summary[arm];
      return <section className="panel eval-card" key={arm}><h2>{modes[arm]}</h2><dl>
        {!!a.gate_cases && <div><dt>回归门禁</dt><dd>{fraction(a.gate_passes ?? 0, a.gate_cases)}</dd></div>}
        <div><dt>证据召回</dt><dd>{fraction(a.found, a.required)}</dd></div>
        <div><dt>引文出现在原文</dt><dd>{fraction(a.citations_valid, a.citations)}</dd></div>
        <div><dt>引文支持主张</dt><dd>{fraction(a.citation_supported, a.citation_reviewed)}</dd></div>
        <div><dt>无依据断言</dt><dd>{fraction(a.claims_unfounded, a.claims_reviewed)}</dd></div>
        <div><dt>建议可验证</dt><dd>{fraction(a.testable, a.suggestions_reviewed)}</dd></div>
        {a.decision_scorable !== undefined && <div><dt>预标注场景决策</dt><dd>{fraction(a.decision_correct ?? 0, a.decision_scorable)}</dd></div>}
        {!!a.forbidden_reviewed && <div><dt>禁报违规</dt><dd>{a.forbidden_violations} 项 · {a.forbidden_reviewed} 份已判读</dd></div>}
        <div><dt>降级</dt><dd>{fraction(a.fallbacks, a.cases)}</dd></div>
        {a.model_calls !== undefined && <div><dt>模型请求 · 已报用量</dt><dd>{a.model_calls} · {a.usage_reported_calls ?? 0}</dd></div>}
        <div><dt>中位耗时</dt><dd>{a.median_ms ?? "—"} ms</dd></div>
        <div><dt>生成 / 向量 Token</dt><dd>{a.chat_tokens.toLocaleString()} / {a.embedding_tokens.toLocaleString()}</dd></div>
      </dl></section>;
    })}</div>}
    {cases.length > 0 && <section className="panel listing eval-cases">
      <div className="panel-title"><h2>逐条复查</h2>
        <label><input type="checkbox" checked={failures} onChange={event => setFailures(event.target.checked)} />只看漏项或退步</label></div>
      {cases.map(item => {
        const rows = (result?.rows.filter(row => row.case === item.id) || []).filter(row => !failures || row.missed.length ||
          row.gate === false || row.status === "model_unavailable" || row.annotation?.citation_support.includes(false) || row.annotation?.testable.includes(false) ||
          row.annotation?.claims.some(claim => claim.label === "unsupported" || claim.label === "contradicted"));
        if (failures && !rows.length) return null;
        return <details key={item.id} className="eval-case"><summary><strong>{item.title}</strong><small>{partitions[item.split]}</small></summary>
          <div className="case-body"><p>预期证据 · {item.expected.join("、")}</p><p>应避免 · {item.forbidden.join("、")}</p>
            <p>可接受的方案 · {item.acceptable}</p>
            {rows.map(row => <details key={row.arm}><summary>{modes[row.arm]} · {statuses[row.status] || row.status}</summary>
              {row.reason && <p>{row.reason}</p>}<p>缺失证据 · {row.missed.join("、") || "无"}</p>
              <p>语料 {row.corpus_version.slice(0, 12)} · {row.usage.elapsed_ms} ms</p>
              {row.suggestions.map((proposal, i) => <div key={i} className="research-proposal">
                <h3>{proposal.variable}</h3><p>{proposal.observation}</p><p>{proposal.procedure}</p>
                <p>{proposal.citation.title} · 第 {proposal.citation.page} 页</p><blockquote>{proposal.quote}</blockquote>
                {row.annotation && <small>引文支持 · {row.annotation.citation_support[i] === true ? "是" : row.annotation.citation_support[i] === false ? "否" : "待判读"}
                  {" · "}建议可验证 · {row.annotation.testable[i] === true ? "是" : row.annotation.testable[i] === false ? "否" : "待判读"}</small>}
              </div>)}
              {row.annotation && <><p>判读记录 · {row.annotation.reviewer} {row.annotation.notes}</p><ul>{row.annotation.claims.map((claim, i) =>
                <li key={i}>{labels[claim.label]} · {claim.text} · {claim.reason}</li>)}</ul></>}
            </details>)}
          </div></details>;
      })}
    </section>}
  </>;
}
