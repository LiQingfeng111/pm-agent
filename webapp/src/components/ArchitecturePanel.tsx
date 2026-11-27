import { useEffect, useMemo, useRef, useState } from 'react';
import { api } from '../api';

interface ArchData {
  ok: boolean;
  markdown: string;
  mermaid: string[];
  runtime: Record<string, any>;
  rule_count: number;
  rule_codes: string[];
}

type Tab = 'flow' | 'loops' | 'stack' | 'rules';

/**
 * 架构面板。
 *
 * 为什么不用 mermaid 渲染：
 * mermaid 全量引入会让前端产物从 200KB 涨到 3.5MB（flowchart-elk 一个就 1.4MB，
 * 还有 gantt/pie/mindmap/katex 等等用不到的东西）。
 * 而这里只需要展示 2 张固定的图，用原生 SVG 画更划算 ——
 * 零依赖、体积可忽略、还能精确控制样式。
 *
 * Mermaid 源码仍保留在 docs/ARCHITECTURE.md，供 GitHub / VS Code 直接预览。
 */
export default function ArchitecturePanel({ tab, onTab }: { tab: Tab; onTab: (t: Tab) => void }) {
  const [data, setData] = useState<ArchData | null>(null);
  const [error, setError] = useState('');

  useEffect(() => {
    api.architecture()
      .then(setData)
      .catch((e) => setError(e.message));
  }, []);

  if (error) return <div className="err-box">架构文档加载失败：{error}</div>;
  if (!data) return <div className="empty">正在加载架构文档…</div>;
  if (!data.ok) {
    return (
      <div className="empty">
        未找到 docs/ARCHITECTURE.md
        <br />
        运行 <code>python scripts/gen_flowchart.py</code> 生成
      </div>
    );
  }

  return (
    <div className="arch">
      <div className="arch-tabs">
        {(
          [
            ['flow', '主流程'],
            ['loops', '循环'],
            ['stack', '技术栈'],
            ['rules', '自检规则'],
          ] as [Tab, string][]
        ).map(([k, label]) => (
          <button
            key={k}
            className={`arch-tab ${tab === k ? 'active' : ''}`}
            onClick={() => onTab(k)}
          >
            {label}
          </button>
        ))}
        <span className="arch-badge">
          {data.rule_count} 条规则
        </span>
      </div>

      {tab === 'flow' && (
        <>
          <AgentLoopDiagram />
          <div className="arch-legend">
            <span><i className="lg-shape" />用户交互</span>
            <span><i className="lg-service" />模型调用</span>
            <span><i className="lg-branch" />判定分支</span>
            <span><i className="lg-step" />内部处理</span>
            <span><i className="lg-loop" />自动重试</span>
          </div>
          <RuntimeStats runtime={data.runtime} />
        </>
      )}

      {tab === 'loops' && <MarkdownSection md={data.markdown} section="循环与重试点" />}
      {tab === 'stack' && <MarkdownSection md={data.markdown} section="各环节技术选型" />}
      {tab === 'rules' && <RulesView md={data.markdown} codes={data.rule_codes} />}
    </div>
  );
}

// ---------------------------------------------------------------------------
// 主流程图（手绘 SVG）
// ---------------------------------------------------------------------------

interface NodeDef {
  id: string;
  label: string;
  sub?: string;
  kind: 'user' | 'service' | 'branch' | 'step' | 'loop' | 'state';
  x: number;
  y: number;
  w?: number;
  h?: number;
}

interface EdgeDef {
  from: string;
  to: string;
  label?: string;
  dashed?: boolean;
  /** 手工指定走向，避免自动路由挡住节点 */
  curve?: 'straight' | 'left' | 'right';
}

const ROW = 66;          // 行高
const COL = 268;         // 列宽
const NW = 176;          // 默认节点宽
const NH = 40;           // 默认节点高

/** 五阶段主流程，纵向排布，右侧是每阶段的内部步骤 */
const NODES: NodeDef[] = [
  // === 主链（左列）===
  { id: 'in', label: '用户输入', sub: '一句话想法', kind: 'user', x: 0, y: 0, w: 130 },

  { id: 's1', label: '① 澄清', sub: '8 维槽位', kind: 'state', x: 0, y: 1 },
  { id: 's2', label: '② PRD', sub: '15 字段文档', kind: 'state', x: 0, y: 2 },
  { id: 's3', label: '③ 方案', sub: '流程图+选型', kind: 'state', x: 0, y: 3 },
  { id: 's4', label: '④ 对齐', sub: '确认或改', kind: 'state', x: 0, y: 4 },
  { id: 's5', label: '⑤ 落地包', sub: '任务+接口+代码', kind: 'state', x: 0, y: 5 },
  { id: 'out', label: '交付', sub: '落盘 Markdown', kind: 'user', x: 0, y: 6, w: 130 },

  // === 各阶段内部（右列）===
  { id: 's1a', label: 'LLM 分析需求', sub: '读槽位+全量历史', kind: 'service', x: 1, y: 1 },
  { id: 's1b', label: '生成追问', sub: '最多3题·带选项', kind: 'step', x: 2, y: 1 },

  { id: 's2a', label: '检索行业基准', sub: '向量+网页', kind: 'service', x: 1, y: 2 },
  { id: 's2b', label: '生成 PRD', sub: '标注数字来源', kind: 'service', x: 2, y: 2 },

  { id: 's3a', label: '多源检索', sub: '向量复用+GitHub+网页', kind: 'service', x: 1, y: 3 },
  { id: 's3b', label: 'LLM-1 画工作流', sub: '10-13 节点', kind: 'service', x: 2, y: 3 },
  { id: 's3c', label: 'LLM-2 技术选型', sub: '每层3候选+贴合度', kind: 'service', x: 3, y: 3 },

  { id: 's4a', label: '判断意图', sub: '认可/要改/点名技术', kind: 'branch', x: 1, y: 4 },

  { id: 's5a', label: 'LLM-1 任务拆解', sub: '里程碑+任务', kind: 'service', x: 1, y: 5 },
  { id: 's5b', label: 'LLM-2 接口+代码', sub: 'api_spec + 骨架', kind: 'service', x: 2, y: 5 },
  { id: 's5c', label: '规则自检', sub: '19 条·确定性', kind: 'branch', x: 3, y: 5 },
  { id: 's5d', label: '带问题重生成', sub: '最多 2 轮', kind: 'loop', x: 4, y: 5 },
  { id: 's5e', label: '交叉评审', sub: '查语义矛盾', kind: 'service', x: 3, y: 6 },
];

const EDGES: EdgeDef[] = [
  { from: 'in', to: 's1' },
  { from: 's1', to: 's2', label: 'ready' },
  { from: 's2', to: 's3', label: '认可' },
  { from: 's3', to: 's4' },
  { from: 's4', to: 's5', label: 'aligned' },
  { from: 's5', to: 'out' },

  { from: 's1', to: 's1a' },
  { from: 's1a', to: 's1b' },
  { from: 's1b', to: 's2', dashed: true, label: '循环追问', curve: 'left' },

  { from: 's2', to: 's2a' },
  { from: 's2a', to: 's2b' },

  { from: 's3', to: 's3a' },
  { from: 's3a', to: 's3b' },
  { from: 's3b', to: 's3c' },

  { from: 's4', to: 's4a' },
  { from: 's4a', to: 's3', dashed: true, label: '要改', curve: 'left' },

  { from: 's5', to: 's5a' },
  { from: 's5a', to: 's5b' },
  { from: 's5b', to: 's5c' },
  { from: 's5c', to: 's5d', label: '有阻塞' },
  { from: 's5d', to: 's5c', dashed: true, label: '重检', curve: 'right' },
  { from: 's5c', to: 's5e', label: '通过' },
];

function AgentLoopDiagram() {
  const [active, setActive] = useState<NodeDef | null>(null);
  const wrapRef = useRef<HTMLDivElement>(null);
  const [boxW, setBoxW] = useState(0);

  // 跟随容器宽度，只在轻微超出时缩放；缩太多会看不清字
  useEffect(() => {
    const el = wrapRef.current;
    if (!el) return;
    const ro = new ResizeObserver((es) => {
      const w = es[0]?.contentRect.width ?? 0;
      if (w > 0) setBoxW(w);
    });
    ro.observe(el);
    setBoxW(el.clientWidth);
    return () => ro.disconnect();
  }, []);

  const pos = useMemo(() => {
    const m: Record<string, { x: number; y: number; w: number; h: number }> = {};
    for (const n of NODES) {
      const w = n.w ?? NW;
      const h = n.h ?? NH;
      m[n.id] = {
        x: 20 + n.x * COL + (NW - w) / 2,
        y: 20 + n.y * ROW,
        w,
        h,
      };
    }
    return m;
  }, []);

  const width = 20 * 2 + 4 * COL + NW;
  const height = 20 * 2 + 6 * ROW + NH;

  // 最小 0.72：低于此文字就糊了，宁可横向滚动
  const MIN_SCALE = 0.72;
  const scale = boxW > 0 && width > boxW - 4
    ? Math.max(MIN_SCALE, (boxW - 4) / width)
    : 1;
  const needScroll = width * scale > boxW + 4;

  const fillOf = (k: NodeDef['kind']) =>
    ({
      user: ['#4f8cff', 'rgba(79,140,255,.16)'],
      service: ['#8b6bff', 'rgba(139,107,255,.14)'],
      branch: ['#ffb454', 'rgba(255,180,84,.14)'],
      step: ['#3a485c', 'rgba(58,72,92,.35)'],
      loop: ['#35d29a', 'rgba(53,210,154,.13)'],
      state: ['#5b8dff', 'rgba(91,141,255,.10)'],
    } as Record<string, [string, string]>)[k];

  return (
    <>
      <div className="arch-graph" ref={wrapRef}>
        <svg
          width={Math.round(width * scale)}
          height={Math.round(height * scale)}
          viewBox={`0 0 ${width} ${height}`}
        >
          <defs>
            <marker id="ar" viewBox="0 0 8 8" refX="7" refY="4"
              markerWidth="6" markerHeight="6" orient="auto">
              <path d="M0,0 L8,4 L0,8 z" fill="#3a4f6c" />
            </marker>
          </defs>

          {EDGES.map((e, i) => {
            const a = pos[e.from];
            const b = pos[e.to];
            if (!a || !b) return null;

            let d: string;
            let lx: number;
            let ly: number;

            if (e.curve === 'left') {
              // 回边：从底部绕回上方左侧
              const mx = a.x - 34;
              d = `M${a.x},${a.y + a.h / 2} C${mx},${a.y + a.h / 2} ${mx},${b.y + b.h / 2} ${b.x},${b.y + b.h / 2}`;
              lx = mx - 2;
              ly = (a.y + b.y) / 2 + 8;
            } else if (e.curve === 'right') {
              // 右侧小回环（重试）
              const mx = Math.max(a.x + a.w, b.x + b.w) + 30;
              d = `M${a.x + a.w},${a.y + a.h / 2} C${mx},${a.y + a.h / 2} ${mx},${b.y + b.h / 2} ${b.x + b.w},${b.y + b.h / 2}`;
              lx = mx + 4;
              ly = (a.y + b.y) / 2 + 6;
            } else if (Math.abs(a.y - b.y) < 4) {
              // 同一行：水平
              d = `M${a.x + a.w},${a.y + a.h / 2} L${b.x},${b.y + b.h / 2}`;
              lx = (a.x + a.w + b.x) / 2;
              ly = a.y + a.h / 2 - 6;
            } else {
              // 跨行：竖直
              d = `M${a.x + a.w / 2},${a.y + a.h} L${b.x + b.w / 2},${b.y}`;
              lx = a.x + a.w / 2 + 8;
              ly = (a.y + a.h + b.y) / 2 + 4;
            }

            return (
              <g key={i}>
                <path
                  d={d}
                  fill="none"
                  stroke="#3a4f6c"
                  strokeWidth={1.2}
                  strokeDasharray={e.dashed ? '4 3' : undefined}
                  markerEnd="url(#ar)"
                />
                {e.label && (
                  <text x={lx} y={ly} fill="#6c8099" fontSize={9.5} textAnchor="middle">
                    {e.label}
                  </text>
                )}
              </g>
            );
          })}

          {NODES.map((n) => {
            const p = pos[n.id];
            const [stroke, fill] = fillOf(n.kind);
            const isActive = active?.id === n.id;
            const isState = n.kind === 'state';
            return (
              <g
                key={n.id}
                onClick={() => setActive(n)}
                style={{ cursor: 'pointer' }}
              >
                <rect
                  x={p.x} y={p.y} width={p.w} height={p.h}
                  rx={isState ? 6 : 9}
                  fill={fill}
                  stroke={stroke}
                  strokeWidth={isActive ? 2.4 : 1.3}
                />
                <text
                  x={p.x + p.w / 2}
                  y={p.y + (n.sub ? 17 : p.h / 2 + 4)}
                  fill="#e8eef7" fontSize={11.5}
                  textAnchor="middle" fontWeight={560}
                >
                  {n.label}
                </text>
                {n.sub && (
                  <text
                    x={p.x + p.w / 2}
                    y={p.y + 30}
                    fill="#6c8099" fontSize={9}
                    textAnchor="middle"
                  >
                    {n.sub}
                  </text>
                )}
              </g>
            );
          })}
        </svg>
      </div>

      <div className="node-detail">
        {active ? (
          <>
            <b>{active.label}</b>
            {active.sub ? ` · ${active.sub}` : ''}
            <br />
            {
              {
                user: '用户在这里输入或查看结果，流程会停下来等他操作。',
                state: '状态机的一个阶段，经过它时读上一阶段的产出，写这一阶段的产出。',
                service: '调用大模型或外部服务。失败会重试，重试耗尽则报错给用户。',
                branch: '判定点。不同结果走不同分支，是流程里唯一需要人确认的地方之一。',
                step: '内部处理步骤，不调用外部服务，纯代码逻辑。',
                loop: '自动重试环节。有轮次上限，防止死循环。',
              }[active.kind]
            }
          </>
        ) : (
          <span style={{ color: '#6b7f99' }}>{needScroll ? '图较宽，可横向拖动 · 点击节点看说明 · 虚线表示循环/回退' : '点击任意节点查看它做什么 · 虚线表示循环/回退'}</span>
        )}
      </div>
    </>
  );
}

// ---------------------------------------------------------------------------
// 轻量 Markdown 分段渲染
// ---------------------------------------------------------------------------

function extractSection(md: string, title: string): string {
  const lines = md.split('\n');
  const start = lines.findIndex((l) => l.startsWith(`## ${title}`));
  if (start < 0) return '';
  let end = lines.length;
  for (let i = start + 1; i < lines.length; i++) {
    if (lines[i].startsWith('## ')) {
      end = i;
      break;
    }
  }
  return lines.slice(start + 1, end).join('\n');
}

function MarkdownSection({ md, section }: { md: string; section: string }) {
  const body = extractSection(md, section);
  if (!body) return <div className="empty">文档里没有「{section}」这一节</div>;
  return <div className="arch-doc">{renderMarkdown(body)}</div>;
}

function RulesView({ md, codes }: { md: string; codes: string[] }) {
  const parts = ['PRD 完整性（6 条）', 'PRD ↔ 落地包一致性（6 条）', '落地包内部（4 条）'];
  const sections = parts.map((p) => extractSection(md, p)).filter(Boolean);
  const body = sections.length ? sections.join('\n\n') : extractSection(md, '自检规则清单');

  return (
    <>
      <div className="arch-rule-codes">
        {codes.map((c) => (
          <span key={c} className="rule-chip" data-kind={c.split('-')[0]}>
            {c}
          </span>
        ))}
      </div>
      <div className="arch-doc">{renderMarkdown(body)}</div>
    </>
  );
}

function renderMarkdown(md: string): React.ReactNode {
  const lines = md.split('\n');
  const out: React.ReactNode[] = [];
  let i = 0;
  let key = 0;

  const inline = (s: string): React.ReactNode => {
    const parts: React.ReactNode[] = [];
    const re = /(\*\*[^*]+\*\*|`[^`]+`)/g;
    let last = 0;
    let m: RegExpExecArray | null;
    while ((m = re.exec(s))) {
      if (m.index > last) parts.push(s.slice(last, m.index));
      const tok = m[0];
      if (tok.startsWith('**')) {
        parts.push(<b key={key++}>{tok.slice(2, -2)}</b>);
      } else {
        parts.push(<code key={key++}>{tok.slice(1, -1)}</code>);
      }
      last = m.index + tok.length;
    }
    if (last < s.length) parts.push(s.slice(last));
    return parts.length ? parts : s;
  };

  while (i < lines.length) {
    const line = lines[i];

    if (/^```/.test(line)) {
      const buf: string[] = [];
      i++;
      while (i < lines.length && !/^```/.test(lines[i])) buf.push(lines[i++]);
      i++;
      out.push(<pre key={key++}>{buf.join('\n')}</pre>);
      continue;
    }

    if (/^\|/.test(line) && /^\|[\s:|-]+\|?$/.test(lines[i + 1] || '')) {
      const head = line.split('|').slice(1, -1).map((c) => c.trim());
      let j = i + 2;
      const rows: string[][] = [];
      while (j < lines.length && /^\|/.test(lines[j])) {
        rows.push(lines[j].split('|').slice(1, -1).map((c) => c.trim()));
        j++;
      }
      out.push(
        <table key={key++}>
          <thead>
            <tr>{head.map((h, hi) => <th key={hi}>{inline(h)}</th>)}</tr>
          </thead>
          <tbody>
            {rows.map((r, ri) => (
              <tr key={ri}>{r.map((c, ci) => <td key={ci}>{inline(c)}</td>)}</tr>
            ))}
          </tbody>
        </table>,
      );
      i = j;
      continue;
    }

    let m: RegExpMatchArray | null;
    if ((m = line.match(/^(#{3,4})\s+(.*)$/))) {
      const lv = m[1].length;
      out.push(lv === 3 ? <h3 key={key++}>{inline(m[2])}</h3> : <h4 key={key++}>{inline(m[2])}</h4>);
      i++;
      continue;
    }
    if (/^\s*[-*]\s+/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*[-*]\s+/, ''));
        i++;
      }
      out.push(<ul key={key++}>{items.map((it, ii) => <li key={ii}>{inline(it)}</li>)}</ul>);
      continue;
    }
    if (/^\s*\d+\.\s+/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*\d+\.\s+/, ''));
        i++;
      }
      out.push(<ol key={key++}>{items.map((it, ii) => <li key={ii}>{inline(it)}</li>)}</ol>);
      continue;
    }
    if (!line.trim()) {
      i++;
      continue;
    }
    out.push(<p key={key++}>{inline(line)}</p>);
    i++;
  }
  return out;
}

function RuntimeStats({ runtime }: { runtime: Record<string, any> }) {
  const v = runtime.vector || {};
  const items: [string, number][] = [
    ['项目', runtime.projects ?? 0],
    ['消息', runtime.messages ?? 0],
    ['长期记忆', runtime.memories ?? 0],
    ['向量维度', v.dim ?? 0],
    ['记忆向量', v.memories ?? 0],
    ['资料向量', v.hits ?? 0],
  ];
  return (
    <div className="arch-runtime">
      <div className="arch-runtime-title">实时状态</div>
      <div className="arch-runtime-grid">
        {items.map(([k, val]) => (
          <div key={k} className="arch-stat">
            <div className="arch-stat-v">{val}</div>
            <div className="arch-stat-l">{k}</div>
          </div>
        ))}
      </div>
    </div>
  );
}
