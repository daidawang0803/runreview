export type Project = { id: string; name: string; active_rule_version: number };
export type Run = {
  id: string; run_id: string; model: string; test_n: number; created_at: string;
  dataset_snapshot_id: string | null; split_fingerprint: { digest: string } | null;
  metrics: Record<string, string>;
};
export type CandidateChanges = Record<string, unknown>;
export type ExperimentHistory = {
  status: "clear" | "already_run" | "unverified";
  matches: { id: string; run_id: string; created_at: string; train_seed: number; same_seed: boolean; metrics: Run["metrics"] }[];
};
export type Row = {
  id: string; baseline_id: string; candidate_id: string; status: string;
  rule_version: number; created_at: string;
};
export type Check = {
  evidence_id: string; metric: string; slice_key: string | null; status: string;
  slice_label?: string | null;
  baseline: string | null; candidate: string | null; delta_display: string | null; delta_unit: string;
  improvement?: string | null;
  baseline_count: number | null; candidate_count: number | null;
  baseline_support: number | null; candidate_support: number | null;
  support_status: string | null; threshold: string | null;
  baseline_measurement?: Measurement | null; candidate_measurement?: Measurement | null;
};
export type Measurement = { numerator: string; denominator: number; support: number };
export type MetricSpec = { key: string; name: string; formula: string; aggregation: string; observation_unit: string;
  range_description: string; source: string; definition_version: string; direction: string };
export type PaperBaseline = { id: string; title: string; method: string; paper: string; page: number; table: string;
  dataset: string; split: string; protocol: string | null; metric: string; definition_version: string; unit: string;
  value: string; candidate_value: string | null; candidate_unit: string | null; candidate_definition: string | null;
  reference_delta: string | null; delta_unit: string | null; status: string; reason: string; notes: string; file_hash?: string };
export type PaperSource = { provider: string; id: string; title: string; url: string; pdf_url: string };
type PaperCitation = { title: string; path: string; page: number; section: string; file_hash: string; source?: PaperSource };
export type FeedbackTarget = { kind: "suggestion" | "question"; index: number };
export type TraceStep = {
  id: string; title: string; status: string; start_ms: number; duration_ms: number;
  inputs: string[]; outputs: string[]; evidence_ids: string[]; paper_ids: string[];
  model_calls: { title: string; model: string; status: string; start_ms: number; duration_ms: number;
    input_tokens?: number; output_tokens?: number; reason_code?: string }[];
};
type ResearchSuggestion = { evidence_ids: string[]; quote: string; observation: string; transferable_if: string;
  hypothesis: string; variable: string; control: string; procedure: string; target_metric: string; guard_metric: string;
  paper_method?: string; parameter?: string; target_slice_key?: string | null; reference_needs_run?: boolean;
  candidate_changes?: CandidateChanges | null;
  citation: PaperCitation; paper_support_checked?: boolean };
export type Diagnosis = {
  status: string; reason: string; trace: string[]; model: string | null; prompt_version: string;
  prompt_hash?: string; reason_code?: string;
  trace_steps?: TraceStep[]; policy_source?: "project" | "feedback" | "preference" | "default";
  index_version: string; corpus_version: string; embedding_model: string; search_method: string;
  embedding_requests: number; embedding_tokens: number; notes: string[]; constraints: string[]; preferences: string[];
  profile_version?: string; notes_version?: string;
  preference_usage?: { supplied_to: string[]; applied?: string };
  feedback?: { text: string; source_review_id: string; target?: FeedbackTarget & { label?: string };
    supplied_to: string[]; applied_to_saved_outputs: boolean };
  facts: { id: string; kind: string; data: unknown }[];
  excerpts: (PaperCitation & { id: string; body: string })[];
  pending_questions?: { question: string; first_check?: string; variable?: string; controls?: string; measure?: string;
    repeat_parameter?: string | null; direction?: "improve" | "decline" | "different";
    sample_label?: number | null; sample_category?: "new" | "fixed" | null; evidence_ids: string[] }[];
  suggestions: ResearchSuggestion[];
  method_trial?: ResearchSuggestion;
};
export type Finding = { finding_code: string; origin: string; message: string; evidence_ids: string[] };
export type ModelNode = {
  id: string; label: string; kind: "input" | "preprocessing" | "model" | "aggregation" | "output";
  parameter_keys: string[];
};
export type ModelGraph = { nodes: ModelNode[]; edges: { source: string; target: string }[] };
export type ModelView = { run_id: string; model: string; graph: ModelGraph | null };
export type ReviewTarget = { node_id: string | null; message: string; evidence_ids: string[]; action: string | null };
export type MetricDigest = { origin: "agent" | "rules"; points: Finding[]; targets: ReviewTarget[] };
export type ModelProfile = { provider: string; model: string };
export type Event = { id: number; type: string; created_at: string; details: Record<string, string | number> };
export type Review = {
  review_id: string; baseline_id: string; candidate_id: string; execution_status: string; comparison_status: string | null;
  step: string; rules_version: string; approval_status: string; model_calls: number;
  failure_code: string | null; fallback_reason: string | null; events: Event[];
  model_profile?: ModelProfile;
  training_plan_blocked?: boolean;
  report: {
    summary: string; report_mode: string; checks: Check[]; findings: Finding[]; next_actions: string[];
    baseline_run: string; candidate_run: string;
    architecture?: { baseline: ModelView; candidate: ModelView } | null;
    metric_digest?: MetricDigest | null;
    metric_definitions?: MetricSpec[];
    paper_comparisons?: PaperBaseline[];
    reproduced_method?: string | null;
    research_diagnosis?: Diagnosis | null;
    investigation?: { input_tokens: number; output_tokens: number; usage_reported_calls: number; model_calls: number };
  } | null;
};
export type Evidence = {
  evidence_id: string; kind: string; data: Record<string, unknown>;
  sources: { side: string; run_id: string; path: string; provenance: string; artifact_sha256: string | null }[];
};
export type Rule = {
  rule_id: string; metric_key: string; slice_key: string | null;
  regression_threshold: string; min_support: number | null;
};
export type Rules = { active_version: number; config: { version: string; primary_metric: string; rules: Rule[] } };
export type Schedule = {
  baseline_id: string; interval_seconds: number; next_check_at: string;
  last_checked_at: string | null; last_created_count: number | null;
} | null;

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch("/api/v1" + path, init);
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.message || `请求失败（${response.status}）`);
  }
  return response.json() as Promise<T>;
}

export const json = (method: string, body: unknown): RequestInit => ({
  method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
});

export const reviewHref = (projectBase: string, reviewId: string) =>
  `#${projectBase}/reviews/${encodeURIComponent(reviewId)}`;
export const runHref = (projectBase: string, runId: string) =>
  `#${projectBase}/runs/${encodeURIComponent(runId)}`;

export const exampleReportHref = "https://github.com/daidawang0803/runreview/blob/main/examples/public-traffic-class-weight/example-report.md";
