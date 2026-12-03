import { useEffect, useState } from "react";
import { api } from "./api";
import { ResearchEvaluation } from "./research-evaluation";

type Arm = "rules" | "fixed_checklist" | "agent";
const arms: { id: Arm; title: string }[] = [
  { id: "rules", title: "纯规则" }, { id: "fixed_checklist", title: "固定清单调查" }, { id: "agent", title: "Agent 按需调查" },
];
type EvalCase = { id: string; status: string; split: string; required: string[]; forbidden: string[]; useful: string[]; investigate: boolean };
type EvalRow = { arm: Arm; case: string; pass: boolean; useful_target_families_found: number; fallback_reason: string | null;
  model_calls: number; elapsed_ms: number };
type EvalResult = { provider: string; model: string; partition: string; prompt_version?: string; rows: EvalRow[]; summary: Record<Arm, {
  passed: number; total: number; useful_target_families_found: number; valid_references: number; references: number;
  tool_calls: number; invalid_queries: number; median_elapsed_ms: number; tokens: number | null; fallbacks: number;
}> };
type Catalog = { version: string; cases: EvalCase[]; results: EvalResult[] };

const titles: Record<string, string> = {
  "dev-improve": "整体指标改善", "dev-split": "测试划分变化", "dev-missing": "切片缺失", "dev-low-slice": "低样本切片下降",
  "dev-config": "可核对的配置变更", "dev-missing-config": "配置记录不完整", "dev-stable": "指标稳定", "dev-global-missing": "整体指标缺失",
  "hold-snapshot": "数据快照不一致", "hold-protocol": "评估协议不一致", "hold-unknown-protocol": "评估协议未记录",
  "hold-unknown-fingerprint": "缺失划分指纹", "hold-old-fingerprint": "划分指纹算法不一致", "hold-metric-version": "指标定义版本变化",
  "hold-threshold-equal": "差值恰好达到提醒阈值", "hold-subthreshold": "差值低于提醒阈值", "hold-zero-is-data": "值为零的有效指标",
  "hold-unknown-support": "样本数未记录", "hold-zero-support": "切片无样本", "hold-tradeoff-with-seed": "指标分化且种子变化",
  "hold-unmonitored-slice": "调查未监控切片", "hold-incomparable-config": "模型类型不同的配置", "hold-fully-supported": "样本量充分的下降", "hold-unconfirmed-slice": "切片下降需核实",
};
const status: Record<string, string> = { comparable: "可比较", incompatible: "不可直接比较", unverified: "待核实" };
const names: Record<string, string> = { config_change: "配置差异", slice_detail: "额外切片下降", low_support: "样本量偏低",
  threshold_exceeded: "达到提醒阈值", primary_change: "整体指标变化", unknown_support: "样本量未知" };
const display = (values: string[]) => values.map(value => names[value] || value).join("、") || "无";
const partition = (value: string) => value === "holdout" ? "保留集" : value === "development" ? "开发集" : "全部场景";
const calledMedian = (rows: EvalRow[]) => {
  const called = rows.filter(row => row.arm === "agent" && row.model_calls > 0).map(row => row.elapsed_ms).sort((a, b) => a - b);
  const middle = Math.floor(called.length / 2);
  return !called.length ? null : (called[middle] + called[Math.floor((called.length - 1) / 2)]) / 2;
};

export function EvaluationPage() {
  const [view, setView] = useState<"research" | "legacy">("research");
  return <>
    <h1>Agent 评测</h1>
    <div className="inline">
      <button aria-pressed={view === "research"} onClick={() => setView("research")}>科研诊断</button>
      <button aria-pressed={view === "legacy"} onClick={() => setView("legacy")}>原版复盘评测</button>
    </div>
    {view === "research" ? <ResearchEvaluation /> : <LegacyEvaluation />}
  </>;
}

function LegacyEvaluation() {
  const [data, setData] = useState<Catalog | null>(null);
  const [active, setActive] = useState(0);
  const [filter, setFilter] = useState("all");
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    api<Catalog>("/evaluations", { signal: controller.signal }).then(response => {
      setData(response);
      setActive(Math.max(0, response.results.findIndex(item => item.provider === "openai")));
    }).catch(failure => { if (!controller.signal.aborted) setError(failure.message); });
    return () => controller.abort();
  }, []);
  const result = data?.results[active];
  return <>
    {error && <p className="notice error" role="alert">{error}</p>}
    {data && <>
      <section className="panel eval-intro">
        <div><h2>同一组场景，三种调查方式</h2><p className="muted">{data.cases.length} 个合成评测场景 · {data.cases.filter(item => item.split === "holdout").length} 个保留场景</p></div>
        {data.results.length > 0 && <label>查看对照结果<select value={active} onChange={event => setActive(Number(event.target.value))}>
          {data.results.map((item, i) => <option key={i} value={i}>{item.provider === "openai" ? "真实模型" : "模拟模型"} · {item.model} · {partition(item.partition)}{item.prompt_version ? ` · ${item.prompt_version}` : ""}</option>)}
        </select></label>}
      </section>
      {result && <div className="eval-grid">{arms.map(({ id, title }) => {
        const stat = result.summary[id];
        const modelTime = id === "agent" ? calledMedian(result.rows) : null;
        return <section key={id} className="panel eval-card"><h2>{title}</h2>
          <div className="eval-number"><strong>{stat.useful_target_families_found}</strong><span>命中的有效补充</span></div>
          <dl><div><dt>规则与引用检查</dt><dd>{stat.passed}/{stat.total}</dd></div><div><dt>有效引用</dt><dd>{stat.valid_references}/{stat.references}</dd></div>
            <div><dt>查询 / 无效查询</dt><dd>{stat.tool_calls} / {stat.invalid_queries}</dd></div>
            <div><dt>全部场景中位耗时</dt><dd>{stat.median_elapsed_ms.toFixed(2)} ms</dd></div>
            {modelTime !== null && <div><dt>有模型调用的中位耗时</dt><dd>{(modelTime / 1_000).toFixed(2)} s</dd></div>}
            <div><dt>Token</dt><dd>{stat.tokens?.toLocaleString() ?? "未提供"}</dd></div><div><dt>规则降级</dt><dd>{stat.fallbacks}</dd></div></dl>
        </section>;
      })}</div>}
      <section className="panel listing eval-cases">
        <div className="panel-title"><h2>场景明细</h2><select aria-label="筛选场景" value={filter} onChange={event => setFilter(event.target.value)}>
          <option value="all">全部场景</option><option value="development">开发集</option><option value="holdout">保留集</option>
        </select></div>
        {data.cases.filter(item => filter === "all" || filter === item.split).map(item => {
          const rows = result?.rows.filter(row => row.case === item.id) || [];
          return <details key={item.id} className="eval-case"><summary><strong>{titles[item.id] || item.id}</strong><small>{partition(item.split)}</small><span>{status[item.status]}</span></summary>
            <div className="case-body"><code>{item.id}</code><p>必报 {display(item.required)}</p><p>禁止输出 {display(item.forbidden)}</p><p>调查目标 {display(item.useful)}</p>
              {rows.length > 0 ? <ul>{rows.map(row => <li key={row.arm}>{arms.find(arm => arm.id === row.arm)?.title} · {row.pass ? "通过" : "未通过"} · 有效补充 {row.useful_target_families_found}{row.fallback_reason && ` · 降级 ${row.fallback_reason}`}</li>)}</ul>
                : <p className="muted">当前对照结果未覆盖这条场景。</p>}</div>
          </details>;
        })}
      </section>
    </>}
  </>;
}
