import { useEffect, useMemo, useRef, useState } from 'react';
import type { Blueprint, GraphNode } from '../types';

const NODE_COLORS: Record<string, [string, string]> = {
  entry: ['#4f8cff', 'rgba(79,140,255,.14)'],
  agent: ['#7c5cff', 'rgba(124,92,255,.14)'],
  llm: ['#38d39f', 'rgba(56,211,159,.14)'],
  tool: ['#ffb454', 'rgba(255,180,84,.14)'],
  data: ['#5ac8fa', 'rgba(90,200,250,.14)'],
  human: ['#ff8fa3', 'rgba(255,143,163,.14)'],
  output: ['#e6edf7', 'rgba(230,237,247,.1)'],
};

const LANE_ORDER = ['入口', '编排', '能力', '数据', '产出'];
const NW = 128;
const NH = 46;
const GX = 34;
const GY = 22;
const PADX = 18;
const PADY = 20;
const LANE_LABEL = 46;
const ROW_STEP = NH + 10;

interface Layout {
  width: number;
  height: number;
  pos: Record<string, { x: number; y: number }>;
  lanes: { name: string; y: number; h: number }[];
}

/** 按泳道分组 + 最长路径定列，减少连线交叉 */
function computeLayout(nodes: GraphNode[], edges: { from: string; to: string }[]): Layout {
  const lanes: string[] = [];
  nodes.forEach((n) => {
    const l = n.lane || '其他';
    if (!lanes.includes(l)) lanes.push(l);
  });
  lanes.sort((a, b) => {
    const ia = LANE_ORDER.findIndex((x) => a.includes(x));
    const ib = LANE_ORDER.findIndex((x) => b.includes(x));
    return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib);
  });

  const inEdges: Record<string, string[]> = {};
  edges.forEach((e) => {
    (inEdges[e.to] ??= []).push(e.from);
  });

  const col: Record<string, number> = {};
  const resolve = (id: string, seen: Set<string>): number => {
    if (col[id] !== undefined) return col[id];
    if (seen.has(id)) return 0;
    seen.add(id);
    const parents = inEdges[id] ?? [];
    col[id] = parents.length ? Math.max(...parents.map((p) => resolve(p, seen))) + 1 : 0;
    return col[id];
  };
  nodes.forEach((n) => resolve(n.id, new Set()));

  // 同一泳道内：按列推进，遇到该列已被占用的行就换到下一行，
  // 避免两个节点落在同一坐标上叠在一起。
  const laneNodes: Record<string, GraphNode[]> = {};
  lanes.forEach((lane) => {
    laneNodes[lane] = nodes
      .filter((n) => (n.lane || '其他') === lane)
      .sort((a, b) => (col[a.id] ?? 0) - (col[b.id] ?? 0));
  });

  // 每个泳道维护「列 → 已占行集合」，按需向下让位
  const occupancy: Record<string, Record<number, Set<number>>> = {};
  const assign: Record<string, { c: number; r: number }> = {};
  let maxCol = 0;

  lanes.forEach((lane) => {
    occupancy[lane] = {};
    laneNodes[lane].forEach((n) => {
      const wanted = col[n.id] ?? 0;
      const laneOcc = occupancy[lane];
      let r = 0;
      // 从 0 行开始找第一个空格
      while (laneOcc[wanted]?.has(r)) r += 1;
      (laneOcc[wanted] ??= new Set()).add(r);
      assign[n.id] = { c: wanted, r };
      maxCol = Math.max(maxCol, wanted);
    });
  });

  const laneRows: Record<string, number> = {};
  lanes.forEach((lane) => {
    let max = 0;
    Object.values(occupancy[lane]).forEach((set) => set.forEach((r) => { max = Math.max(max, r + 1); }));
    laneRows[lane] = Math.max(1, max);
  });

  const laneH: Record<string, number> = {};
  lanes.forEach((lane) => {
    laneH[lane] = laneRows[lane] * ROW_STEP + GY;
  });

  const laneMeta: { name: string; y: number; h: number }[] = [];
  let acc = PADY;
  lanes.forEach((lane) => {
    laneMeta.push({ name: lane, y: acc, h: laneH[lane] });
    acc += laneH[lane];
  });

  const pos: Record<string, { x: number; y: number }> = {};
  laneMeta.forEach(({ name, y }) => {
    laneNodes[name].forEach((n) => {
      const { c, r } = assign[n.id];
      pos[n.id] = { x: PADX + LANE_LABEL + c * (NW + GX), y: y + r * ROW_STEP };
    });
  });

  return {
    width: PADX * 2 + LANE_LABEL + (maxCol + 1) * (NW + GX) - GX,
    height: acc + PADY,
    pos,
    lanes: laneMeta,
  };
}

export default function FlowGraph({ bp }: { bp: Blueprint }) {
  const [active, setActive] = useState<GraphNode | null>(null);
  const wrapRef = useRef<HTMLDivElement>(null);
  const [boxW, setBoxW] = useState(0);
  const nodes = bp.nodes ?? [];
  const edges = bp.edges ?? [];

  // 跟随容器宽度：图整体缩放到刚好放下，避免横向滚动把右侧节点切掉
  useEffect(() => {
    const el = wrapRef.current;
    if (!el) return;
    const ro = new ResizeObserver((entries) => {
      const w = entries[0]?.contentRect.width ?? 0;
      if (w > 0) setBoxW(w);
    });
    ro.observe(el);
    setBoxW(el.clientWidth);
    return () => ro.disconnect();
  }, [nodes.length]);

  const layout = useMemo(() => computeLayout(nodes, edges), [nodes, edges]);

  if (!nodes.length) {
    return <div className="empty">方案生成后，这里会画出示意图</div>;
  }

  const { width, height, pos, lanes } = layout;

  // 自适应：优先完整塞进容器。宁可整体缩小（图是概览用的），
  // 也不要只露出左边三分之一 —— 用户会以为"点了没反应"。
  // 0.34 是 11px 字号缩到约 3.7px 的极限，此时仍能靠点击节点读详情兜住。
  const MIN_SCALE = 0.34;
  const scale =
    boxW > 0 && width > boxW - 2
      ? Math.max(MIN_SCALE, (boxW - 2) / width)
      : 1;
  const needScroll = width * scale > boxW + 2;

  return (
    <>
      <div className="graph-wrap" ref={wrapRef}>
        <svg
          width={Math.round(width * scale)}
          height={Math.round(height * scale)}
          viewBox={`0 0 ${width} ${height}`}
        >
          <defs>
            <marker
              id="arrow" viewBox="0 0 8 8" refX="7" refY="4"
              markerWidth="7" markerHeight="7" orient="auto"
            >
              <path d="M0,0 L8,4 L0,8 z" fill="#3a4f6c" />
            </marker>
          </defs>

          {lanes.map((l, i) => (
            <g key={l.name}>
              <rect
                x={5} y={l.y - 6} width={width - 10} height={l.h - 2} rx={9}
                fill={i % 2 ? 'rgba(255,255,255,.012)' : 'rgba(255,255,255,.026)'}
              />
              <text x={14} y={l.y + 20} fill="#6b7f99" fontSize={10.5} letterSpacing=".4">
                {l.name}
              </text>
            </g>
          ))}

          {edges.map((e, i) => {
            const a = pos[e.from];
            const b = pos[e.to];
            if (!a || !b) return null;
            const ax = a.x + NW;
            const ay = a.y + NH / 2;
            const bx = b.x;
            const by = b.y + NH / 2;
            let d: string;
            let lx: number;
            let ly: number;
            if (bx > ax + 6) {
              d = `M${ax},${ay} C${ax + 22},${ay} ${bx - 22},${by} ${bx},${by}`;
              lx = (ax + bx) / 2;
              ly = (ay + by) / 2 - 5;
            } else if (Math.abs(a.y - b.y) > 4) {
              const mx = Math.max(ax, b.x + NW) + 26;
              d = `M${ax},${ay} C${ax + 24},${ay} ${mx},${ay} ${mx},${(ay + by) / 2} S${bx - 24},${by} ${bx},${by}`;
              lx = mx - 16;
              ly = (ay + by) / 2 - 5;
            } else {
              d = `M${ax},${ay} L${bx},${by}`;
              lx = (ax + bx) / 2;
              ly = ay - 5;
            }
            return (
              <g key={i}>
                <path d={d} fill="none" stroke="#2c3d57" strokeWidth={1.3} markerEnd="url(#arrow)" />
                {e.label && Math.abs(bx - ax) > 26 && (
                  <text x={lx} y={ly} fill="#5e7590" fontSize={9} textAnchor="middle">
                    {e.label.slice(0, 8)}
                  </text>
                )}
              </g>
            );
          })}

          {nodes.map((n) => {
            const p = pos[n.id];
            const [stroke, fill] = NODE_COLORS[n.type] ?? NODE_COLORS.agent;
            const label = n.label.length > 9 ? `${n.label.slice(0, 9)}…` : n.label;
            return (
              <g key={n.id} onClick={() => setActive(n)} style={{ cursor: 'pointer' }}>
                <rect
                  x={p.x} y={p.y} width={NW} height={NH} rx={9}
                  fill={fill} stroke={stroke}
                  strokeWidth={active?.id === n.id ? 2.6 : 1.3}
                />
                <text
                  x={p.x + NW / 2} y={p.y + NH / 2 + 4}
                  fill="#e6edf7" fontSize={11} textAnchor="middle" fontWeight={560}
                >
                  {label}
                </text>
              </g>
            );
          })}
        </svg>
      </div>

      <div className="node-detail">
        {active ? (
          <>
            <b>{active.label}</b> · {active.lane} / {active.type}
            <br />
            {active.desc || '暂无说明'}
          </>
        ) : (
          <span style={{ color: '#6b7f99' }}>
            {needScroll ? '图较宽，可横向拖动查看完整流程 · 点击节点看说明' : '点击任意节点看它具体做什么'}
          </span>
        )}
      </div>
    </>
  );
}
