import { useEffect, useState } from 'react';
import { api } from '../api';
import type { Blueprint, ExecPlan, Prd, Project, VersionMeta } from '../types';
import type { Versions } from '../useSession';
import FlowGraph from './FlowGraph';
import DocView from './DocView';
import StackPanel from './StackPanel';
import ArchitecturePanel from './ArchitecturePanel';

const TABS = [
  ['blueprint', '工作流'],
  ['stack', '选型'],
  ['prd', 'PRD'],
  ['exec', '落地包'],
  ['files', '文件'],
  ['arch', '架构'],
] as const;

interface Props {
  pid: string | null;
  project: Project | null;
  versions: Versions;
  tab: string;
  onTab: (t: string) => void;
  onStackSaved: (p: Project) => void;
  /** 窄屏时面板是覆盖层，需要显式控制开合 */
  open?: boolean;
  onClose?: () => void;
}

export default function SidePanels(p: Props) {
  // 架构面板有独立的子标签，放在这里以便切换主 tab 后保持选择
  const [archTab, setArchTab] = useState<'flow' | 'loops' | 'stack' | 'rules'>('flow');

  return (
    <section className={`panel ${p.open ? 'open' : ''}`}>
      <div className="tabs">
        {TABS.map(([k, label]) => (
          <button
            key={k}
            className={`tab ${p.tab === k ? 'active' : ''}`}
            onClick={() => p.onTab(k)}
          >
            {label}
          </button>
        ))}
        {p.onClose && (
          <button className="panel-close" title="收起面板" onClick={p.onClose}>
            ×
          </button>
        )}
      </div>
      <div className="tab-bodies">
        <div className={`tab-body ${p.tab === 'blueprint' ? 'active' : ''}`}>
          {p.tab === 'blueprint' && <BlueprintPane {...p} />}
        </div>
        <div className={`tab-body ${p.tab === 'stack' ? 'active' : ''}`}>
          {p.tab === 'stack' && <StackPanel {...p} />}
        </div>
        <div className={`tab-body ${p.tab === 'prd' ? 'active' : ''}`}>
          {p.tab === 'prd' && <PrdPane {...p} />}
        </div>
        <div className={`tab-body ${p.tab === 'exec' ? 'active' : ''}`}>
          {p.tab === 'exec' && <ExecPane {...p} />}
        </div>
        <div className={`tab-body ${p.tab === 'files' ? 'active' : ''}`}>
          {p.tab === 'files' && <FilesPane pid={p.pid} />}
        </div>
        <div className={`tab-body ${p.tab === 'arch' ? 'active' : ''}`}>
          {p.tab === 'arch' && (
            <ArchitecturePanel
              tab={archTab}
              onTab={(t) => { setArchTab(t); }}
            />
          )}
        </div>
      </div>
    </section>
  );
}

/** 读取指定版本（默认最新），失败则退回项目当前内容 */
function useVersion<T>(
  pid: string | null,
  kind: 'prd' | 'blueprint' | 'exec',
  version: number | null,
  fallback: T,
) {
  const [data, setData] = useState<T>(fallback);
  useEffect(() => {
    if (!pid || version === null) {
      setData(fallback);
      return;
    }
    let alive = true;
    api.version(pid, kind, version)
      .then((r) => { if (alive) setData(r.version.payload as T); })
      .catch(() => { if (alive) setData(fallback); });
    return () => { alive = false; };
    // fallback 变化时需要重新取（换项目/新版本）
  }, [pid, kind, version, JSON.stringify(fallback ?? null)]);
  return data;
}

function VersionSelect({
  list,
  value,
  onChange,
}: {
  list: VersionMeta[];
  value: number | null;
  onChange: (v: number) => void;
}) {
  if (list.length <= 1) return null;
  return (
    <select
      className="sel"
      value={value ?? ''}
      onChange={(e) => onChange(Number(e.target.value))}
    >
      {list.map((v) => (
        <option key={v.version} value={v.version}>
          v{v.version}
          {v.note ? ` · ${v.note.slice(0, 12)}` : ''}
        </option>
      ))}
    </select>
  );
}

function BlueprintPane({ pid, project, versions }: Props) {
  const list = versions.blueprint;
  const latest = list.length ? list[list.length - 1].version : null;
  const [ver, setVer] = useState<number | null>(latest);

  useEffect(() => { setVer(latest); }, [latest]);

  const bp = useVersion<Blueprint>(pid, 'blueprint', ver, project?.blueprint ?? {});

  const exportMd = async () => {
    if (!pid) return;
    const { content, filename } = await api.exportDoc(pid, 'blueprint');
    download(filename, content);
  };

  return (
    <>
      <div className="pane-head">
        <div>
          <div className="pane-title">工作流与架构</div>
          <div className="pane-sub">{bp.summary || '还没有方案'}</div>
        </div>
        <div className="pane-actions">
          <VersionSelect list={list} value={ver} onChange={setVer} />
          <button className="btn ghost tiny" onClick={() => { void exportMd(); }}>导出 MD</button>
        </div>
      </div>

      <FlowGraph bp={bp} />

      <div className="phases">
        {(bp.phases ?? []).map((ph, i) => (
          <div className="phase" key={i}>
            <span className="pn">{ph.name}</span>
            <span className="pd">{String(ph.days ?? '')}天</span>
            <span className="po">{ph.output}</span>
          </div>
        ))}
      </div>

      <div className="refs">
        {(bp._web ?? []).map((w, i) => (
          <a key={i} href={w.url} target="_blank" rel="noopener noreferrer">
            ↗ {w.title || w.url}
          </a>
        ))}
      </div>
    </>
  );
}

function PrdPane({ pid, project, versions }: Props) {
  const list = versions.prd;
  const latest = list.length ? list[list.length - 1].version : null;
  const [ver, setVer] = useState<number | null>(latest);
  useEffect(() => { setVer(latest); }, [latest]);

  const prd = useVersion<Prd>(pid, 'prd', ver, project?.prd ?? {});

  const exportMd = async () => {
    if (!pid) return;
    const { content, filename } = await api.exportDoc(pid, 'prd');
    download(filename, content);
  };

  return (
    <>
      <div className="pane-head">
        <div>
          <div className="pane-title">PRD</div>
          <div className="pane-sub">{prd.one_liner || '还没有 PRD'}</div>
        </div>
        <div className="pane-actions">
          <VersionSelect list={list} value={ver} onChange={setVer} />
          <button className="btn ghost tiny" onClick={() => { void exportMd(); }}>导出 MD</button>
        </div>
      </div>
      <DocView kind="prd" data={prd} />
    </>
  );
}

function ExecPane({ pid, project, versions }: Props) {
  const list = versions.exec;
  const latest = list.length ? list[list.length - 1].version : null;
  const [ver, setVer] = useState<number | null>(latest);
  useEffect(() => { setVer(latest); }, [latest]);

  const ex = useVersion<ExecPlan>(pid, 'exec', ver, project?.exec ?? {});

  const exportMd = async () => {
    if (!pid) return;
    const { content, filename } = await api.exportDoc(pid, 'exec');
    download(filename, content);
  };

  return (
    <>
      <div className="pane-head">
        <div>
          <div className="pane-title">落地包</div>
          <div className="pane-sub">{ex.handoff || '方案对齐后生成'}</div>
        </div>
        <div className="pane-actions">
          <VersionSelect list={list} value={ver} onChange={setVer} />
          <button className="btn ghost tiny" onClick={() => { void exportMd(); }}>导出 MD</button>
        </div>
      </div>
      <DocView kind="exec" data={ex} />
    </>
  );
}

function FilesPane({ pid }: { pid: string | null }) {
  const [files, setFiles] = useState<{ name: string; size: number }[]>([]);
  const [preview, setPreview] = useState<{ name: string; content: string } | null>(null);

  useEffect(() => {
    if (!pid) { setFiles([]); return; }
    api.files(pid).then((r) => setFiles(r.files)).catch(() => setFiles([]));
  }, [pid]);

  if (!files.length) {
    return <div className="empty">还没有生成文件（落地包生成后自动落盘）</div>;
  }

  return (
    <>
      <div className="pane-head">
        <div>
          <div className="pane-title">交付文件</div>
          <div className="pane-sub">已落盘在 data/projects/项目ID/</div>
        </div>
      </div>
      {files.map((f) => (
        <div
          key={f.name}
          className="file-row"
          onClick={async () => {
            if (!pid) return;
            const d = await api.readFile(pid, f.name);
            setPreview(d);
          }}
        >
          <span>📄 {f.name}</span>
          <span className="fs">{(f.size / 1024).toFixed(1)} KB</span>
        </div>
      ))}

      {preview && (
        <div className="drawer show">
          <div className="drawer-head">
            <span>{preview.name}</span>
            <div>
              <button className="btn ghost tiny" onClick={() => download(preview.name, preview.content)}>
                下载
              </button>
              <button className="btn ghost tiny" onClick={() => setPreview(null)}>关闭</button>
            </div>
          </div>
          <pre>{preview.content}</pre>
        </div>
      )}
    </>
  );
}

function download(name: string, content: string) {
  const blob = new Blob([content], { type: 'text/markdown;charset=utf-8' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = name;
  a.click();
  URL.revokeObjectURL(a.href);
}
