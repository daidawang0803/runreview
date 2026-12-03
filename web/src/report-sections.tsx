import { useState } from "react";
import type { MetricDigest, ModelGraph, ModelProfile, ModelView, ReviewTarget } from "./api";

const kinds = { input: "输入", preprocessing: "预处理", model: "模型组件", aggregation: "汇总", output: "输出" };

function layout(graph: ModelGraph) {
  const columns: string[][] = [];
  const unplaced = new Set(graph.nodes.map(node => node.id));
  while (unplaced.size) {
    const ready = [...unplaced].filter(id => !graph.edges.some(edge => edge.target === id && unplaced.has(edge.source)));
    if (!ready.length) break;
    ready.forEach(id => unplaced.delete(id));
    columns.push(ready);
  }
  const rows = Math.max(1, ...columns.map(column => column.length));
  const positions = new Map<string, { x: number; y: number }>();
  columns.forEach((column, i) => column.forEach((id, j) => {
    positions.set(id, { x: 164 * i, y: 82 * j + 41 * (rows - column.length) });
  }));
  return { positions, width: 164 * columns.length - 24, height: 82 * rows - 12 };
}

export function ArchitectureSection({ architecture, targets }: {
  architecture?: { baseline: ModelView; candidate: ModelView } | null; targets: ReviewTarget[];
}) {
  const [side, setSide] = useState<"candidate" | "baseline">("candidate");
  const view = architecture?.[side];
  const graph = view?.graph;
  const geometry = graph && layout(graph);
  const flagged = new Set(side === "candidate" ? targets.map(target => target.node_id) : []);

  return <section className="panel listing model-structure" aria-label="模型结构图">
    <div className="panel-title"><h2>模型结构图</h2>{architecture && <div className="inline" aria-label="切换模型">
      <button aria-pressed={side === "baseline"} onClick={() => setSide("baseline")}>基线</button>
      <button aria-pressed={side === "candidate"} onClick={() => setSide("candidate")}>候选</button>
    </div>}</div>
    {view && <p className="model-label"><strong>{view.model}</strong> <code>{view.run_id}</code></p>}
    {graph && geometry ? <div className="graph-scroll">
      <div className="model-graph" style={{ width: geometry.width, height: geometry.height }} role="list" aria-label="模型数据流">
        <div aria-hidden="true">{graph.edges.map(({ source, target }) => {
          const a = geometry.positions.get(source)!;
          const b = geometry.positions.get(target)!;
          const rise = b.y - a.y;
          const run = b.x - a.x - 140;
          return <span className="graph-edge" key={`${source}-${target}`} style={{
            left: a.x + 140, top: a.y + 35, width: Math.hypot(run, rise), transform: `rotate(${Math.atan2(rise, run)}rad)`,
          }} />;
        })}</div>
        {graph.nodes.map(node => {
          const position = geometry.positions.get(node.id)!;
          const outgoing = graph.edges.filter(edge => edge.source === node.id).map(edge => graph.nodes.find(item => item.id === edge.target)?.label);
          return <div role="listitem" id={`model-node-${node.id}`} key={node.id}
            className={`graph-node ${flagged.has(node.id) ? "flagged" : ""}`}
            title={outgoing.length ? `流向 ${outgoing.join("、")}` : undefined}
            style={{ left: position.x, top: position.y }}>
            <small>{kinds[node.kind]}{flagged.has(node.id) && <span> · 待复核</span>}</small>
            <strong>{node.label}</strong>
          </div>;
        })}
      </div>
    </div> : <p className="empty muted">这次实验未提供组件结构。导入带有 <code>architecture</code> 的运行清单后即可查看。</p>}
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
