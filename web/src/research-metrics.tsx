import type { MetricSpec, PaperBaseline } from "./api";

function value(raw: string | null, unit: string | null) {
  if (raw === null) return "待核实";
  return unit === "ratio" ? (100 * Number(raw)).toFixed(2) + "%" : Number(raw).toLocaleString("zh-CN", { maximumFractionDigits: 4 });
}

export function MetricDefinitions({ specs }: { specs: MetricSpec[] }) {
  return <details className="research-section metric-definitions">
    <summary>指标定义与计算口径</summary>
    <dl>{specs.map(spec => <div key={spec.key}>
      <dt>{spec.name || spec.key} <small>{spec.definition_version}</small></dt>
      <dd>{[spec.formula, spec.aggregation, spec.observation_unit, spec.range_description, spec.direction === "higher" ? "越高越好" : "越低越好"].filter(Boolean).join(" · ")}</dd>
      {spec.source && <dd className="muted">数据来源 · {spec.source}</dd>}
    </div>)}</dl>
  </details>;
}

export function PaperComparisons({ rows, base }: { rows: PaperBaseline[]; base: string }) {
  return <section className="panel research-section" aria-label="论文报告值">
    <h2>与论文报告值对照</h2>
    {rows.map(row => <article className="paper-comparison" key={row.id}>
      <header><strong>{row.method}</strong> <small>{row.metric} · {row.definition_version}</small></header>
      <p>本实验 {value(row.candidate_value, row.candidate_unit)} · 论文 {value(row.value, row.unit)}
        {row.reference_delta !== null && <strong> · 参考差值 {Number(row.reference_delta) >= 0 ? "+" : ""}{Number(row.reference_delta).toFixed(2)}{row.delta_unit === "pp" ? " pp" : ""}</strong>}
      </p>
      <p className="muted">{row.reason} · 论文数据 {row.dataset} / {row.split}{row.protocol && " / " + row.protocol}</p>
      {row.notes && <p className="muted">{row.notes}</p>}
      <a href={"/api/v1" + base + "/paper?path=" + encodeURIComponent("papers/" + row.paper) +
        (row.file_hash ? "&sha256=" + row.file_hash : "") + "#page=" + row.page}
        target="_blank" rel="noreferrer">{row.title} · 第 {row.page} 页 {row.table}</a>
    </article>)}
  </section>;
}
