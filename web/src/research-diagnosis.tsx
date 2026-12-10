import { useRef, useState } from "react";
import { reviewHref, type Check, type Diagnosis, type FeedbackTarget } from "./api";
import { ReportFeedback } from "./report-feedback";
import { SaveToWiki } from "./research-context";
import { LiteratureSearch } from "./literature-search";
import { ReviewTrace } from "./review-trace";
import { ValidationPlans, type PlanOrigin, type SourcePair } from "./validation-plans";

const statuses: Record<string, string> = {
  recommended: "有论文依据", insufficient_evidence: "先看实验线索", model_unavailable: "模型核验未完成",
  scope_unverified: "评估口径待核实", local_review: "先复核已有结果", literature_trial: "适用性待确认",
};
const pdf = (base: string, paper: { path: string; page: number; file_hash: string }) =>
  "/api/v1" + base + "/paper?path=" + encodeURIComponent(paper.path) + "&sha256=" + paper.file_hash + "#page=" + paper.page;

export function ResearchDiagnosis({ report, base, reviewId, openEvidence, showSampleSummary, pair, checks, trainingPlanBlocked,
  traceOpen, setTraceOpen }: {
  report: Diagnosis; base: string; reviewId: string; openEvidence: (id: string) => void; showSampleSummary: (label: number | null) => void;
  pair: SourcePair; checks: Check[]; trainingPlanBlocked?: boolean;
  traceOpen: boolean; setTraceOpen: (open: boolean) => void;
}) {
  const [target, setTarget] = useState<FeedbackTarget | null>(null);
  const feedbackPanel = useRef<HTMLDetailsElement>(null);
  const canRevisit = report.status !== "scope_unverified";
  const allowTraining = !trainingPlanBlocked && report.status !== "local_review";
  const config = report.facts.find(item => item.id === "local-config")?.data;
  const changedKeys = config && typeof config === "object" ? Object.keys(config) : [];
  const parameter = changedKeys.length === 1 ? changedKeys[0] : undefined;
  const knownConfig = config as Record<string, { candidate?: unknown }> | undefined;
  const reviewPath = base + "/reviews/" + reviewId;
  const suggestion = report.suggestions[0] ?? report.method_trial;
  const isMethodTrial = suggestion === report.method_trial && !!suggestion;
  const questions = report.pending_questions || [];
  const issue = questions[0];
  const issueCheck = issue && checks.find(check => check.evidence_id === issue.evidence_ids[0]);
  const initialQuery = checks.some(check => check.slice_label?.startsWith("VPN-")) ? "encrypted traffic classification class imbalance" : "";
  const draft: PlanOrigin | null = suggestion ? {
    kind: isMethodTrial ? "method_trial" : "suggestion", index: 0, evidence: suggestion.evidence_ids, controls: suggestion.control,
    hypothesis: suggestion.hypothesis, procedure: suggestion.procedure, targetMetric: suggestion.target_metric,
    targetSlice: suggestion.target_slice_key, guardMetric: suggestion.guard_metric, parameter: suggestion.parameter || parameter,
    candidateChanges: suggestion.candidate_changes || undefined,
    direction: "improve", referenceNeedsRun: suggestion.reference_needs_run,
    reference: `${suggestion.citation.title} · PDF 第 ${suggestion.citation.page} 页`, applicability: suggestion.transferable_if,
  } : report.status !== "local_review" && issue && (issue.repeat_parameter || parameter) ? {
    kind: "question", index: 0, evidence: issue.evidence_ids, controls: issue.controls || "",
    hypothesis: "在相同条件下复跑，这次观察到的指标变化仍会出现。",
    procedure: issue.variable || "", parameter: issue.repeat_parameter || parameter,
    candidateChanges: parameter && knownConfig?.[parameter] && "candidate" in knownConfig[parameter] ?
      { [parameter]: knownConfig[parameter].candidate } : undefined,
    direction: issue.direction || (Number(issueCheck?.improvement) < 0 ? "decline" : "different"),
  } : null;
  function selectTarget(next: FeedbackTarget) {
    setTarget(next);
    if (feedbackPanel.current) {
      feedbackPanel.current.open = true;
      feedbackPanel.current.scrollIntoView({block: "nearest"});
      feedbackPanel.current.querySelector("textarea")?.focus();
    }
  }
  const evidence = (id: string, label: number | null = null) => {
    const fact = report.facts.find(item => item.id === id);
    if (!fact) return <button className="quiet" key={id} onClick={() => openEvidence(id)}>查看指标证据</button>;
    if (fact.kind === "metric") return <button className="quiet" key={id} onClick={() => openEvidence(id)}>查看指标证据</button>;
    if (id === "local-errors" && fact.data && typeof fact.data === "object" && "sample_count" in fact.data) {
      return <button className="quiet" key={id} onClick={() => showSampleSummary(label)}>查看错分摘要</button>;
    }
    return <details key={id}><summary>{id === "local-errors" ? "查看陈述统计" : "查看参数对照"}</summary>
      <pre>{JSON.stringify(fact.data, null, 2)}</pre>
    </details>;
  };
  const showQuestion = (item: typeof issue, index: number) => <li className="research-proposal" key={index}>
    <p>{item.question}</p>
    {item.first_check && <p>{item.first_check}</p>}
    {report.status === "local_review" && <p>{item.variable}</p>}
    <div className="inline">
      {item.evidence_ids.map(id => evidence(id, item.sample_label))}
      {canRevisit && <button className="quiet" onClick={() => selectTarget({ kind: "question", index })}>反馈这条问题</button>}
    </div>
  </li>;
  return <section id="next-verification" tabIndex={-1} className="panel research-section research-diagnosis" aria-label="研究诊断">
    <div className="panel-title"><h2>下一步验证</h2><span className="badge">{statuses[report.status] || report.status}</span></div>
    {report.reason && <p>{report.reason.startsWith("原文可定位") ?
      `检索到 ${report.excerpts.length} 段论文片段，草案未通过引文或实验方案核验。` : report.reason}</p>}
    {trainingPlanBlocked && report.policy_source !== "project" && <p className="muted">当前项目仅复核已有结果，已暂停创建新训练计划和导出 Goal。</p>}
    {suggestion && <article className="research-proposal">
      <h3>{suggestion.variable}</h3>
      <dl>
        <div><dt>本轮建议优先复核</dt><dd>{suggestion.observation}</dd></div>
        <div>
          <dt>{suggestion.paper_method ? "参考论文采用的方法" : "参考论文原文"}</dt>
          <dd>
            {suggestion.paper_method && <p>{suggestion.paper_method}</p>}
            {suggestion.citation.source?.provider === "OpenAlex" &&
              <small className="literature-source">联网检索 · <a href={suggestion.citation.source.url} target="_blank" rel="noreferrer">论文来源页</a></small>}
            <a href={pdf(base, suggestion.citation)} target="_blank" rel="noreferrer">
              {suggestion.citation.title} · 第 {suggestion.citation.page} 页
            </a>
            <details><summary>查看引用原文</summary><blockquote>{suggestion.quote}</blockquote></details>
          </dd>
        </div>
        <div><dt>本项目的适用条件</dt><dd>{suggestion.transferable_if}</dd></div>
      </dl>
      <div className="inline">{suggestion.evidence_ids.map(id => evidence(id))}
        {canRevisit && !isMethodTrial && <button className="quiet" onClick={() => selectTarget({ kind: "suggestion", index: 0 })}>反馈这条建议</button>}
        {!isMethodTrial && <SaveToWiki review={reviewPath} index={0} />}
      </div>
    </article>}
    {!suggestion && issue && <section aria-label="优先复核">
      <h3>优先复核</h3>
      <ul className="findings">{showQuestion(issue, 0)}</ul>
    </section>}
    {canRevisit && <LiteratureSearch key={`literature-${reviewId}`} base={base} pair={pair} initialQuery={initialQuery} />}
    {canRevisit && <ValidationPlans key={reviewId} path={reviewPath + "/validation-plans"} base={base}
      pair={pair} checks={checks} draft={allowTraining ? draft : null} allowTraining={allowTraining} />}
    {(suggestion ? questions.length > 0 : questions.length > 1) && <details>
      <summary>{suggestion ? "查看现有结果的复核线索" : "查看其他复核线索"}</summary>
      <ul className="findings">{questions.map((item, i) => (suggestion || i > 0) && showQuestion(item, i))}</ul>
    </details>}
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
    {canRevisit && <ReportFeedback path={reviewPath} base={base} panel={feedbackPanel} target={target}
      clearTarget={() => setTarget(null)} />}
    {report.excerpts.length > 0 && <details>
      <summary>调查读取的论文片段</summary>
      <ul className="research-papers">{report.excerpts.map(excerpt => <li key={excerpt.id}>
        <a href={pdf(base, excerpt)} target="_blank" rel="noreferrer">{excerpt.title} · 第 {excerpt.page} 页</a>
        {excerpt.source?.provider === "OpenAlex" && <small> · 联网检索</small>}
      </li>)}</ul>
    </details>}
    {(report.constraints.length > 0 || report.preferences.length > 0) && <details>
      <summary>本次采用的项目约束和个人偏好</summary>
      <p>{report.constraints.join(" · ")}</p>
      <p>{report.preferences.join(" · ")}</p>
    </details>}
    <ReviewTrace key={`trace-${reviewId}`} report={report} open={traceOpen} setOpen={setTraceOpen} evidence={id => evidence(id)} paper={id => {
      const item = report.excerpts.find(excerpt => excerpt.id === id);
      return item && <a href={pdf(base, item)} target="_blank" rel="noreferrer">{item.title} · 第 {item.page} 页</a>;
    }} />
  </section>;
}
