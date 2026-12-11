import { useEffect, useState } from "react";
import { api, runHref, type CandidateChanges, type ModelGraph, type ModelView, type ReviewTarget, type Run } from "./api";
import { ModelFlow, modelNodeKinds, type ModelMark } from "./model-flow";

type Pair<T> = { baseline: T; candidate: T };
type RunRecord = Pick<Run, "model" | "run_id"> & {
  architecture?: ModelGraph; params?: CandidateChanges; code_version?: string; train_seed?: number;
};
type Change = { key: string; before: unknown; after: unknown; componentId?: string };
type Marks = Map<string, Set<ModelMark>>;

function recordKey(value: unknown): string | undefined {
  return JSON.stringify(value, (_key, item) => item && typeof item === "object" && !Array.isArray(item)
    ? Object.fromEntries(Object.keys(item).sort().map(key => [key, item[key]]))
    : item);
}

function configurationChanges(records: Pair<RunRecord>, graphs: Pair<ModelGraph | null>): Change[] {
  const { baseline, candidate } = records;
  const before = baseline.params ?? {};
  const after = candidate.params ?? {};
  const changes: Change[] = [];
  const components = [...(graphs.baseline?.nodes ?? []), ...(graphs.candidate?.nodes ?? [])];
  for (const key of [...new Set([...Object.keys(before), ...Object.keys(after)])].sort()) {
    const oldValue = Object.hasOwn(before, key) ? before[key] : undefined;
    const newValue = Object.hasOwn(after, key) ? after[key] : undefined;
    if (recordKey(oldValue) === recordKey(newValue)) continue;
    const locations = new Set(components.filter(node => node.parameter_keys.includes(key)).map(node => node.id));
    changes.push({ key, before: oldValue, after: newValue, componentId: locations.size === 1 ? [...locations][0] : undefined });
  }
  for (const [field, label] of [["model", "模型标识"], ["code_version", "代码版本"], ["train_seed", "训练种子"]] as const) {
    if (baseline[field] !== candidate[field]) changes.push({ key: label, before: baseline[field], after: candidate[field] });
  }
  return changes;
}

function mark(marks: Marks, id: string, label: ModelMark) {
  const values = marks.get(id) ?? new Set<ModelMark>();
  values.add(label);
  marks.set(id, values);
}

function structureChanges(baseline: ModelGraph | null, candidate: ModelGraph | null, marks: Marks) {
  if (!baseline || !candidate) return null;
  const left = new Map(baseline.nodes.map(node => [node.id, node]));
  const right = new Map(candidate.nodes.map(node => [node.id, node]));
  const nodes: string[] = [];
  for (const [id, node] of left) {
    const other = right.get(id);
    if (!other) {
      nodes.push(`移除组件 · ${node.label}`);
      mark(marks, id, "候选移除");
    } else if (node.label !== other.label || node.kind !== other.kind) {
      nodes.push(`修改组件 · ${node.label}（${modelNodeKinds[node.kind]}）→ ${other.label}（${modelNodeKinds[other.kind]}）`);
      mark(marks, id, "组件变化");
    }
  }
  for (const [id, node] of right) {
    if (left.has(id)) continue;
    nodes.push(`新增组件 · ${node.label}`);
    mark(marks, id, "新增组件");
  }
  const edgeKey = ({ source, target }: ModelGraph["edges"][number]) => JSON.stringify([source, target]);
  const added = new Set(candidate.edges.map(edgeKey));
  const removed = new Set(baseline.edges.map(edgeKey));
  const links: string[] = [];
  for (const [label, graph, unchanged, names] of [
    ["移除连接", baseline, added, left], ["新增连接", candidate, removed, right],
  ] as const) {
    for (const edge of graph.edges) {
      if (unchanged.has(edgeKey(edge))) continue;
      links.push(`${label} · ${names.get(edge.source)?.label} → ${names.get(edge.target)?.label}`);
      mark(marks, edge.source, "连接变化");
      mark(marks, edge.target, "连接变化");
    }
  }
  return { nodes, links };
}

export function ArchitectureSection({ base, baselineId, candidateId, architecture, targets }: {
  base: string; baselineId: string; candidateId: string; architecture?: Pair<ModelView> | null; targets: ReviewTarget[];
}) {
  const [side, setSide] = useState<keyof Pair<RunRecord>>("candidate");
  const [records, setRecords] = useState<Pair<RunRecord> | null>(null);
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    void Promise.all([baselineId, candidateId].map(id =>
      api<RunRecord>(`${base}/runs/${encodeURIComponent(id)}`, { signal: controller.signal })))
      .then(([baseline, candidate]) => { if (!controller.signal.aborted) setRecords({ baseline, candidate }); })
      .catch(failure => {
        if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : "读取失败");
      });
    return () => controller.abort();
  }, [base, baselineId, candidateId, retry]);

  const graphs = {
    baseline: architecture ? architecture.baseline.graph : records?.baseline.architecture ?? null,
    candidate: architecture ? architecture.candidate.graph : records?.candidate.architecture ?? null,
  };
  const view = architecture?.[side] ?? records?.[side];
  const marks: Marks = new Map();
  const topology = structureChanges(graphs.baseline, graphs.candidate, marks);
  const changes = records?.baseline.params && records.candidate.params ? configurationChanges(records, graphs) : null;
  const labeledNodes = new Map([...(graphs.baseline?.nodes ?? []), ...(graphs.candidate?.nodes ?? [])].map(node => [node.id, node.label]));
  for (const change of changes ?? []) if (change.componentId) mark(marks, change.componentId, "参数变化");
  const flagged = new Set(side === "candidate" ? targets.flatMap(target => target.node_id ? [target.node_id] : []) : []);

  return <section className="model-structure" aria-label="模型结构预览">
    <section className="model-diff" aria-label="两次运行的差异">
      <div className="model-diff-heading"><h3>两次运行的差异</h3>
        <p>{topology ? topology.nodes.length || topology.links.length
          ? `结构变化 · ${topology.nodes.length} 项组件变化，${topology.links.length} 项连接变化`
          : "已记录的组件和连接一致"
          : records || architecture || error ? "结构记录不完整，无法核对两侧组件和连接" : "正在读取结构记录…"}</p>
      </div>
      {changes ? changes.length ? <>
        <ChangeList changes={changes.slice(0, 3)} names={labeledNodes} />
        {changes.length > 3 && <details className="model-links"><summary>另有 {changes.length - 3} 项配置变化</summary>
          <ChangeList changes={changes.slice(3)} names={labeledNodes} />
        </details>}
      </> : <p className="muted">已记录的运行配置一致。</p> : error ?
        <p className="model-config-error" role="alert">训练配置读取失败。{error} <button type="button" className="quiet"
          onClick={() => { setError(""); setRetry(value => value + 1); }}>重试读取配置</button></p> : records ?
          <p className="muted">训练配置记录不完整，无法核对参数。</p> :
          <p className="muted" role="status">正在核对训练配置…</p>}
      {topology && (topology.nodes.length > 0 || topology.links.length > 0) && <details className="model-links">
        <summary>查看结构差异</summary>
        <ul>{[...topology.nodes, ...topology.links].map((description, index) =>
          <li key={index}>{description}</li>)}</ul>
      </details>}
    </section>
    {view && <div className="model-toolbar">
      <div className="model-label" aria-live="polite"><h3>{view.model}</h3><code>{view.run_id}</code></div>
      <div className="model-switch" role="group" aria-label="选择运行结构">
        <button type="button" aria-pressed={side === "baseline"} onClick={() => setSide("baseline")}>基线</button>
        <button type="button" aria-pressed={side === "candidate"} onClick={() => setSide("candidate")}>候选</button>
      </div>
    </div>}
    {graphs[side] ? <ModelFlow graph={graphs[side]} flagged={flagged} marks={marks} /> :
      (records || architecture) && <div className="model-empty">
        <strong>这次运行未记录模型结构</strong>
        <p>在运行清单中提供 <code>architecture</code> 后，这里会显示组件和数据流向。</p>
      </div>}
    {records && <nav className="model-record-links" aria-label="配置来源">
      <a href={runHref(base, baselineId)}>基线运行记录</a>
      <a href={runHref(base, candidateId)}>候选运行记录</a>
    </nav>}
  </section>;
}

function ChangeList({ changes, names }: { changes: Change[]; names: Map<string, string> }) {
  return <dl className="model-config">{changes.map(({ key, before, after, componentId }) => <div key={key}>
    <dt><code>{key}</code>{componentId && <small>{names.get(componentId)}</small>}</dt>
    <dd className="model-config-values">
      <div><small>基线</small><code>{before === undefined ? "未记录" : recordKey(before)}</code></div>
      <span aria-hidden="true">→</span>
      <div><small>候选</small><code>{after === undefined ? "未记录" : recordKey(after)}</code></div>
    </dd>
  </div>)}</dl>;
}
