import { useLayoutEffect, useRef } from "react";
import type { ModelGraph, ModelNode } from "./api";

export const modelNodeKinds = { input: "输入", preprocessing: "预处理", model: "模型组件", aggregation: "汇总", output: "输出" };
export type ModelMark = "新增组件" | "候选移除" | "组件变化" | "连接变化" | "参数变化";

function graphLayers(graph: ModelGraph) {
  const layers: ModelNode[][] = [];
  let remaining = graph.nodes;
  while (remaining.length) {
    const ids = new Set(remaining.map(node => node.id));
    const blocked = new Set(graph.edges.filter(edge => ids.has(edge.source)).map(edge => edge.target));
    const layer = remaining.filter(node => !blocked.has(node.id));
    if (!layer.length) break;
    layers.push(layer);
    remaining = remaining.filter(node => blocked.has(node.id));
  }
  return layers;
}

export function ModelFlow({ graph, flagged, marks }: { graph: ModelGraph; flagged: Set<string>; marks: Map<string, Set<ModelMark>> }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const flow = useRef<HTMLOListElement>(null);
  const layers = graphLayers(graph);
  const names = new Map(graph.nodes.map(node => [node.id, node.label]));
  const chained = layers.every(layer => layer.length === 1) && graph.edges.length === graph.nodes.length - 1;

  useLayoutEffect(() => {
    const drawing = canvas.current;
    const list = flow.current;
    const context = drawing?.getContext("2d");
    if (!drawing || !list || !context) return;
    const nodes = Array.from(list.querySelectorAll<HTMLElement>("[data-model-node]"));
    function draw() {
      if (!drawing || !list || !context) return;
      const bounds = list.getBoundingClientRect();
      if (!bounds.width || !bounds.height) return;
      const ratio = window.devicePixelRatio || 1;
      drawing.width = Math.ceil(bounds.width * ratio);
      drawing.height = Math.ceil(bounds.height * ratio);
      context.scale(ratio, ratio);
      const horizontal = getComputedStyle(list).flexDirection === "row";
      // Draw the same routes along either the horizontal or the vertical axis.
      if (!horizontal) context.transform(0, 1, 1, 0, 0, 0);
      context.strokeStyle = context.fillStyle = getComputedStyle(drawing).color;
      context.lineWidth = 1.5;
      context.lineJoin = "round";
      const positions = new Map(nodes.map(node => {
        const rect = node.getBoundingClientRect();
        return [node.dataset.modelNode, {
          start: horizontal ? rect.left - bounds.left : rect.top - bounds.top,
          end: horizontal ? rect.right - bounds.left : rect.bottom - bounds.top,
          center: horizontal ? rect.top - bounds.top + rect.height / 2 : rect.left - bounds.left + rect.width / 2,
          layer: Number(node.dataset.layer),
        }];
      }));
      for (const edge of graph.edges) {
        const from = positions.get(edge.source);
        const to = positions.get(edge.target);
        if (!from || !to) continue;
        const tip = to.start - 3;
        context.beginPath();
        context.moveTo(from.end, from.center);
        if (to.layer - from.layer > 1) {
          // A skip connection uses the outer gutter so it stays clear of intervening nodes.
          context.lineTo(from.end + 8, from.center);
          context.lineTo(from.end + 8, 9);
          context.lineTo(tip - 8, 9);
          context.lineTo(tip - 8, to.center);
          context.lineTo(tip, to.center);
        } else {
          const middle = (from.end + tip) / 2;
          context.bezierCurveTo(middle, from.center, middle, to.center, tip, to.center);
        }
        context.stroke();
        context.beginPath();
        context.moveTo(tip, to.center);
        context.lineTo(tip - 6, to.center - 3.5);
        context.lineTo(tip - 6, to.center + 3.5);
        context.fill();
      }
    }
    const observer = new ResizeObserver(draw);
    observer.observe(list);
    nodes.forEach(node => observer.observe(node));
    draw();
    return () => observer.disconnect();
  }, [graph]);

  return <>
    <div className="model-map">
      <canvas className="model-connections" aria-hidden="true" ref={canvas} />
      <ol className="model-flow" role="list" aria-label="模型数据流" data-horizontal={layers.length <= 6} ref={flow}>
        {layers.map((layer, rank) => <li className="model-stage" key={layer[0].id}>
          {layer.map(node => <div className="model-node" key={node.id} id={`model-node-${node.id}`}
            data-model-node={node.id} data-layer={rank} data-kind={node.kind} data-flagged={flagged.has(node.id)}
            data-changed={marks.has(node.id)}>
            <div className="model-node-meta"><small>{modelNodeKinds[node.kind]}</small>
              {flagged.has(node.id) && <small className="model-node-flag">待复核</small>}</div>
            <strong>{node.label}</strong>
            {marks.has(node.id) && <div className="model-node-marks">{[...marks.get(node.id)!].map(mark =>
              <small key={mark}>{mark}</small>)}</div>}
          </div>)}
        </li>)}
      </ol>
    </div>
    {!chained && graph.edges.length > 0 && <details className="model-links">
      <summary>查看组件连接</summary>
      <ul>{graph.edges.map(edge => <li key={JSON.stringify([edge.source, edge.target])}>
        {names.get(edge.source)} → {names.get(edge.target)}
      </li>)}</ul>
    </details>}
  </>;
}
