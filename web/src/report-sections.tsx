import { useState } from "react";
import type { MetricDigest, ModelProfile, ModelView, ReviewTarget } from "./api";
import { ModelFlow } from "./model-flow";

export function ArchitectureSection({ architecture, targets }: {
  architecture?: { baseline: ModelView; candidate: ModelView } | null; targets: ReviewTarget[];
}) {
  const [side, setSide] = useState<"candidate" | "baseline">("candidate");
  const view = architecture?.[side];
  const flagged = new Set(side === "candidate" ? targets.flatMap(target => target.node_id ? [target.node_id] : []) : []);

  return <section className="model-structure" aria-label="模型结构预览">
    {view && <div className="model-toolbar">
      <div className="model-label" aria-live="polite"><h3>{view.model}</h3><code>{view.run_id}</code></div>
      <div className="model-switch" role="group" aria-label="选择运行结构">
        <button type="button" aria-pressed={side === "baseline"} onClick={() => setSide("baseline")}>基线</button>
        <button type="button" aria-pressed={side === "candidate"} onClick={() => setSide("candidate")}>候选</button>
      </div>
    </div>}
    {view?.graph ? <ModelFlow graph={view.graph} flagged={flagged} /> : <div className="model-empty">
      <strong>这次运行未记录模型结构</strong>
      <p>在运行清单中提供 <code>architecture</code> 后，这里会显示组件和数据流向。</p>
    </div>}
  </section>;
}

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
