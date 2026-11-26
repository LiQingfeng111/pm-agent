import { useEffect, useState } from 'react';
import { api } from '../api';
import type { Project, TechLayer } from '../types';

interface Props {
  pid: string | null;
  project: Project | null;
  onStackSaved: (p: Project) => void;
}

/** 选型面板：每层单选，改完保存并把选择发回对话让 PM 知道 */
export default function StackPanel({ pid, project, onStackSaved }: Props) {
  const layers: TechLayer[] = project?.blueprint?.tech_options ?? [];
  const [choice, setChoice] = useState<Record<string, string>>({});
  const [saved, setSaved] = useState('');

  useEffect(() => {
    setChoice({ ...(project?.stack ?? {}) });
    setSaved('');
  }, [project?.id, project?.stack]);

  if (!layers.length) return <div className="empty">还没有选型</div>;

  const save = async () => {
    if (!pid) return;
    const { project: p } = await api.setStack(pid, choice);
    onStackSaved(p);
    setSaved('已保存');
    setTimeout(() => setSaved(''), 2000);
  };

  return (
    <>
      <div className="pane-head">
        <div>
          <div className="pane-title">技术选型</div>
          <div className="pane-sub">每层点选一个，保存后会同步到对话</div>
        </div>
        <button className="btn primary tiny" onClick={() => { void save(); }}>
          {saved || '保存选型'}
        </button>
      </div>

      {layers.map((l) => {
        const cur = choice[l.layer] ?? l.recommended;
        return (
          <div className="stack-layer" key={l.layer}>
            <h4>
              {l.layer}
              <span>已选：{cur}</span>
            </h4>
            {l.options.map((o) => (
              <div
                key={o.name}
                className={`opt-card ${o.name === cur ? 'sel' : ''}`}
                onClick={() => setChoice((prev) => ({ ...prev, [l.layer]: o.name }))}
              >
                <div className="oc-head">
                  <div className="oc-name">
                    {o.name}
                    {o.name === l.recommended && <span className="badge-rec">推荐</span>}
                  </div>
                  <div className="oc-fit">贴合 {o.fit}</div>
                </div>
                <div className="oc-why">{o.why}</div>
                <div className="oc-trade">代价：{o.tradeoff}</div>
              </div>
            ))}
          </div>
        );
      })}
    </>
  );
}
