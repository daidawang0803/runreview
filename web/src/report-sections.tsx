import type { MetricDigest, ModelProfile, ModelView } from "./api";

export function MetricSummary({ digest, profile, view, openEvidence }: {
  digest: MetricDigest; profile?: ModelProfile; view?: ModelView; openEvidence: (id: string) => void;
}) {
  return <section className="metric-digest" aria-label="指标总结">
    <div className="panel-title"><h3>指标总结</h3><span className="badge">{digest.origin === "agent" ? `${profile?.model || "Agent"} 编排` : "规则总结"}</span></div>
    {digest.points.length ? <ul className="digest-points">{digest.points.map((point, i) =>
      <li key={i}><p>{point.message}</p><EvidenceLinks ids={point.evidence_ids} openEvidence={openEvidence} /></li>,
    )}</ul> : <p className="muted">当前没有可总结的指标。</p>}
    <h3>优先复核的组件与线索</h3>
    {digest.targets.length ? <ul className="digest-targets">{digest.targets.map((target, i) => {
      const component = view?.graph?.nodes.find(node => node.id === target.node_id);
      return <li key={i}>
        <strong>{component ? `${component.label} · 待验证` : "证据尚未定位到组件"}</strong>
        <p>{target.message}</p>{target.action && <small>{target.action}</small>}
        <EvidenceLinks ids={target.evidence_ids} openEvidence={openEvidence} />
      </li>;
    })}</ul> : <p className="muted">当前没有证据支持定位异常组件。</p>}
  </section>;
}

function EvidenceLinks({ ids, openEvidence }: { ids: string[]; openEvidence: (id: string) => void }) {
  return <div className="inline">{[...new Set(ids)].map((id, i) =>
    <button key={id} className="quiet" onClick={() => openEvidence(id)}>查看证据{i + 1}</button>,
  )}</div>;
}
