import { useRef, useState } from "react";
import { reviewHref, type Check, type Diagnosis, type FeedbackTarget } from "./api";
import { ReportFeedback } from "./report-feedback";
import { SaveToWiki } from "./research-context";
import type { SampleFocus } from "./sample-review";
import { ValidationPlans, type PlanOrigin, type SourcePair } from "./validation-plans";

const statuses: Record<string, string> = {
  recommended: "原文支持待验证方法", insufficient_evidence: "证据不足", model_unavailable: "模型核验未完成",
  scope_unverified: "评估口径待核实", local_review: "先复核已有结果",
};
const pdf = (base: string, paper: { path: string; page: number; file_hash: string }) =>
  "/api/v1" + base + "/paper?path=" + encodeURIComponent(paper.path) + "&sha256=" + paper.file_hash + "#page=" + paper.page;

export function ResearchDiagnosis({ report, base, reviewId, openEvidence, showSamples, pair, checks }: {
  report: Diagnosis; base: string; reviewId: string; openEvidence: (id: string) => void; showSamples: (focus: SampleFocus) => void;
  pair: SourcePair; checks: Check[];
}) {
  const [target, setTarget] = useState<FeedbackTarget | null>(null);
  const [plan, setPlan] = useState<PlanOrigin | null>(null);
  const feedbackPanel = useRef<HTMLDetailsElement>(null);
  const canRevisit = report.status !== "scope_unverified";
  const config = report.facts.find(item => item.id === "local-config")?.data;
  const changedKeys = config && typeof config === "object" ? Object.keys(config) : [];
  const parameter = changedKeys.length === 1 ? changedKeys[0] : undefined;
  const reviewPath = base + "/reviews/" + reviewId;
  function startPlan(origin: PlanOrigin) {
    setPlan(origin);
    document.getElementById("validation-plans")?.scrollIntoView({block: "start"});
  }
  function selectTarget(next: FeedbackTarget) {
    setTarget(next);
    if (feedbackPanel.current) {
      feedbackPanel.current.open = true;
      feedbackPanel.current.scrollIntoView({block: "nearest"});
      feedbackPanel.current.querySelector("textarea")?.focus();
    }
  }
  const evidence = (id: string) => {
    const fact = report.facts.find(item => item.id === id);
    if (!fact) return <button className="quiet" key={id} onClick={() => openEvidence(id)}>查看指标证据</button>;
    if (fact.kind === "metric") return <button className="quiet" key={id} onClick={() => openEvidence(id)}>查看指标证据</button>;
    return <details key={id}><summary>{id === "local-errors" ? "查看错分统计" : "查看参数对照"}</summary>
      <pre>{JSON.stringify(fact.data, null, 2)}</pre>
    </details>;
  };
  return <section id="next-verification" tabIndex={-1} className="panel research-section research-diagnosis" aria-label="研究诊断">
    <div className="panel-title"><h2>下一步验证</h2><span className="badge">{statuses[report.status] || report.status}</span></div>
    {report.reason && <p>{report.reason}</p>}
    {(report.feedback || report.preference_usage) &&
      <section className="research-feedback" aria-label="反馈与偏好使用">
        <h3>反馈与偏好使用</h3>
        {report.feedback && <>
          <p>本次要求 · {report.feedback.text} <a href={reviewHref(base, report.feedback.source_review_id)}>查看来源报告</a></p>
          {report.feedback.target?.label && <p className="muted">对应原报告 · {report.feedback.target.label}</p>}
          <p>{report.feedback.applied_to_saved_outputs ? "影响了「下一步验证」：先核对已有结果。" :
            report.feedback.supplied_to.length > 0 ? "已供模型参考 · " + report.feedback.supplied_to.join("、") :
              "已记录本次要求，本次调查未将它送入模型。"}</p>
        </>}
        {report.preference_usage?.applied && <p>「{report.preference_usage.applied}」已应用到下一步验证，先核对已有结果。</p>}
        {!!report.preference_usage?.supplied_to.length && <p>跨项目偏好已供模型参考 · {report.preference_usage.supplied_to.join("、")}</p>}
        {report.preference_usage && !report.preference_usage.applied && !report.preference_usage.supplied_to.length &&
          <p>已读取跨项目偏好，本次使用本地复核流程。</p>}
      </section>}
    {!!report.pending_questions?.length && <section aria-label="待验证问题">
      <h3>待验证问题</h3>
      <ul className="findings">{report.pending_questions.map((item, i) => <li className="research-proposal" key={item.evidence_ids.join()}>
        <p>{item.question}</p>
        {item.first_check && <dl>
          <div><dt>优先检查</dt><dd>{item.first_check}</dd></div>
          <div><dt>{report.status === "local_review" ? "本轮怎么查" : "下一轮怎么跑"}</dt><dd>{item.variable} {item.controls}</dd></div>
          <div><dt>怎么判断结果</dt><dd>{item.measure}</dd></div>
        </dl>}
        <div className="inline">
          {item.sample_label != null && item.sample_category && <button
            onClick={() => showSamples({label: item.sample_label!, category: item.sample_category!})}>
            {item.sample_category === "new" ? "打开该类新增错分" : "打开该类已纠正样本"}
          </button>}
          {item.evidence_ids.map(evidence)}
          {canRevisit && <button className="quiet" onClick={() => startPlan({
            kind: "question", index: i, evidence: item.evidence_ids, controls: item.controls || "", hypothesis: "", parameter,
          })}>创建验证计划</button>}
          {canRevisit && <button className="quiet" onClick={() => selectTarget({ kind: "question", index: i })}>反馈这条问题</button>}
        </div>
      </li>)}</ul>
    </section>}
    {report.suggestions.map((suggestion, i) => <article className="research-proposal" key={i}>
      <h3>{suggestion.variable}</h3>
      <dl>
        <div><dt>当前实验发现</dt><dd>{suggestion.observation}</dd></div>
        <div><dt>迁移条件</dt><dd>{suggestion.transferable_if}</dd></div>
        <div><dt>待验证假设</dt><dd>{suggestion.hypothesis}</dd></div>
        <div><dt>对照和做法</dt><dd>{suggestion.control} {suggestion.procedure}</dd></div>
        <div><dt>评价指标</dt><dd>{suggestion.target_metric} · 同时核对 {suggestion.guard_metric}</dd></div>
      </dl>
      <div className="inline">{suggestion.evidence_ids.map(evidence)}
        {canRevisit && <button className="quiet" onClick={() => startPlan({
          kind: "suggestion", index: i, evidence: suggestion.evidence_ids, controls: suggestion.control,
          hypothesis: suggestion.hypothesis, targetMetric: suggestion.target_metric, guardMetric: suggestion.guard_metric, parameter,
        })}>创建验证计划</button>}
        {canRevisit && <button className="quiet" onClick={() => selectTarget({ kind: "suggestion", index: i })}>反馈这条建议</button>}
      </div>
      <blockquote>{suggestion.quote}</blockquote>
      {suggestion.paper_support_checked && <p className="muted">已复核原文能否支撑这条研究线索。对本项目的影响需要按对照实验验证。</p>}
      <a href={pdf(base, suggestion.citation)} target="_blank" rel="noreferrer">
        {suggestion.citation.title} · 第 {suggestion.citation.page} 页 {suggestion.citation.section}
      </a>
      <SaveToWiki review={base + "/reviews/" + reviewId} index={i} />
    </article>)}
    {canRevisit && <ValidationPlans path={reviewPath + "/validation-plans"} base={base} pair={pair} checks={checks} origin={plan}
      clearOrigin={() => setPlan(null)} />}
    {canRevisit && <ReportFeedback path={reviewPath} base={base} panel={feedbackPanel} target={target}
      clearTarget={() => setTarget(null)} />}
    {report.excerpts.length > 0 && <details>
      <summary>调查读取的论文片段</summary>
      <ul className="research-papers">{report.excerpts.map(excerpt => <li key={excerpt.id}>
        <a href={pdf(base, excerpt)} target="_blank" rel="noreferrer">{excerpt.title} · 第 {excerpt.page} 页</a>
      </li>)}</ul>
    </details>}
    {(report.constraints.length > 0 || report.preferences.length > 0) && <details>
      <summary>本次采用的项目约束和个人偏好</summary>
      <p>{report.constraints.join(" · ")}</p>
      <p>{report.preferences.join(" · ")}</p>
    </details>}
    <details><summary>调查过程和版本</summary>
      <ol>{report.trace.map((item, i) => <li key={i}>{item}</li>)}</ol>
      <p>{report.model || "本地规则"} · {report.search_method === "hybrid" ? "混合检索" : "全文检索"}</p>
      <p>{report.prompt_version}{report.prompt_hash && " · " + report.prompt_hash.slice(0, 12)} · {report.index_version} · 语料 {report.corpus_version.slice(0, 12)}</p>
      {report.profile_version && <p>项目设定 {report.profile_version.slice(0, 12)} · 研究笔记 {report.notes_version?.slice(0, 12)}</p>}
      <p>向量请求 {report.embedding_requests} 次 · {report.embedding_tokens} Token</p>
      {report.notes.map((note, i) => <p key={i}>{note}</p>)}
    </details>
  </section>;
}
