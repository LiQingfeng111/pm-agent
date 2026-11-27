import { useState } from 'react';
import type { Action, Message } from '../types';
import QuestionCard from './QuestionCard';

interface Props {
  msg: Message;
  onAction: (action: Action, label: string) => void;
  onTab: (tab: string) => void;
  onSend: (text: string) => void;
  onAnswer: (answers: { slot: string; values: string[] }[], preview: string) => void;
  onRedirect: () => void;
}

export default function MessageBubble({ msg, onAction, onTab, onSend, onAnswer, onRedirect }: Props) {
  const isUser = msg.role === 'user';
  const [selected, setSelected] = useState<Record<number, string[]>>({});
  // 每题的自由文本输入
  const [customs, setCustoms] = useState<Record<number, string>>({});

  if (isUser) {
    return (
      <div className="msg user">
        <div className="avatar">你</div>
        <div className="bubble">
          <p>{msg.payload.text ?? msg.plain}</p>
        </div>
      </div>
    );
  }

  return (
    <div className="msg assistant">
      <div className="avatar">PM</div>
      <div className="bubble">
        {msg.kind === 'questions' && (
          <QuestionCard
            payload={msg.payload}
            selected={selected}
            setSelected={setSelected}
            customs={customs}
            setCustoms={setCustoms}
            onSend={onSend}
            onAnswer={onAnswer}
            onAction={onAction}
            onRedirect={onRedirect}
          />
        )}
        {msg.kind === 'prd' && <PrdCard payload={msg.payload} onTab={onTab} onAction={onAction} />}
        {msg.kind === 'blueprint' && (
          <BlueprintCard payload={msg.payload} onTab={onTab} onSend={onSend} />
        )}
        {msg.kind === 'exec' && <ExecCard payload={msg.payload} onTab={onTab} />}
        {msg.kind === 'web' && <WebCard payload={msg.payload} />}
        {msg.kind === 'text' && <p>{msg.payload.text ?? msg.plain}</p>}
      </div>
    </div>
  );
}

function PrdCard({
  payload,
  onTab,
  onAction,
}: {
  payload: Record<string, any>;
  onTab: (t: string) => void;
  onAction: (a: Action, l: string) => void;
}) {
  const prd = payload.prd ?? {};
  const feats: any[] = (prd.mvp_features ?? []).slice(0, 6);
  return (
    <>
      <div className="tag">PRD v{payload.version ?? 1}</div>
      <p><b>{prd.title}</b></p>
      <p>{prd.one_liner}</p>
      <div className="mini-card">
        <div className="mc-head">
          <div className="mc-title">MVP 功能</div>
          <div className="mc-sub">{(prd.mvp_features ?? []).length} 条</div>
        </div>
        <ul className="mini-list">
          {feats.map((f, i) => (
            <li key={i}>
              <b>{f.priority}</b> {f.name} — {String(f.desc ?? '').slice(0, 60)}
            </li>
          ))}
        </ul>
      </div>
      <div className="action-row">
        <button className="btn tiny" onClick={() => onTab('prd')}>查看完整 PRD</button>
        <button className="btn tiny ghost" onClick={() => onAction('gen_blueprint', '出方案与选型')}>
          下一步：出方案与选型
        </button>
      </div>
    </>
  );
}

function BlueprintCard({
  payload,
  onTab,
  onSend,
}: {
  payload: Record<string, any>;
  onTab: (t: string) => void;
  onSend: (t: string) => void;
}) {
  const bp = payload.blueprint ?? {};
  const layers: any[] = bp.tech_options ?? [];
  return (
    <>
      <div className="tag">方案 v{payload.version ?? 1}</div>
      <p>{bp.summary}</p>
      <div className="mini-card">
        <div className="mc-head">
          <div className="mc-title">技术选型（推荐）</div>
          <div className="mc-sub">每层都可替换</div>
        </div>
        <ul className="mini-list">
          {layers.map((l, i) => (
            <li key={i}>
              {l.layer} → <code>{l.recommended}</code>
            </li>
          ))}
        </ul>
        <div className="mc-body">
          {(bp.nodes ?? []).length} 个节点 · {(bp.edges ?? []).length} 条数据流
        </div>
      </div>
      <div className="action-row">
        <button className="btn tiny" onClick={() => onTab('blueprint')}>看工作流图</button>
        <button className="btn tiny" onClick={() => onTab('stack')}>调整选型</button>
        <button className="btn tiny ghost" onClick={() => onSend('方案可以，按推荐选型开工')}>
          方案可以，开工
        </button>
      </div>
    </>
  );
}

function ExecCard({
  payload,
  onTab,
}: {
  payload: Record<string, any>;
  onTab: (t: string) => void;
}) {
  const ex = payload.exec ?? {};
  return (
    <>
      <div className="tag">落地包 v{payload.version ?? 1}</div>
      <p>{ex.handoff || '落地包已生成'}</p>
      <div className="mini-card">
        <div className="mc-head"><div className="mc-title">交付概览</div></div>
        <ul className="mini-list">
          <li>里程碑 {(ex.milestones ?? []).length} 个</li>
          <li>任务 {(ex.tasks ?? []).length} 条</li>
          <li>接口 {(ex.api_spec ?? []).length} 个</li>
          <li>验收标准 {(ex.acceptance ?? []).length} 条</li>
        </ul>
      </div>
      <div className="action-row">
        <button className="btn tiny" onClick={() => onTab('exec')}>查看落地包</button>
        <button className="btn tiny ghost" onClick={() => onTab('files')}>交付文件</button>
      </div>
    </>
  );
}

function WebCard({ payload }: { payload: Record<string, any> }) {
  const results: any[] = (payload.results ?? []).slice(0, 8);
  const repoCount = results.filter((r) => r.source === 'github').length;
  return (
    <>
      <div className="tag">
        联网检索
        {repoCount > 0 && <span className="tag-src">含 {repoCount} 个 GitHub 仓库</span>}
      </div>
      <p>{payload.summary}</p>
      <div className="mini-card">
        {results.length === 0 && <div className="mc-sub">未检索到结果</div>}
        {results.map((r, i) => (
          <div className="web-item" key={i}>
            <a href={r.url} target="_blank" rel="noopener noreferrer">
              {r.source === 'github' && <span className="gh-badge">GH</span>}
              {r.title || r.url}
            </a>
            <div className="snip">{String(r.snippet ?? '').slice(0, 150)}</div>
          </div>
        ))}
      </div>
    </>
  );
}
