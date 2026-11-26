import { useEffect, useRef, useState } from 'react';
import type { Action } from '../types';

interface Props {
  disabled: boolean;
  busy: boolean;
  /** 无项目时不需要快捷动作，全部可选 */
  quickActions?: { label: string; action: Action; primary?: boolean }[];
  placeholder?: string;
  onSend: (text: string) => void;
  onAction?: (action: Action, label: string) => void;
  onResearch?: () => void;
  onRedirect?: () => void;
  statusLine?: string;
  model: string;
  dbLabel: string;
  onStop?: () => void;
}

export default function Composer(p: Props) {
  const [text, setText] = useState('');
  const ref = useRef<HTMLTextAreaElement>(null);

  // 自适应高度：先归零再取 scrollHeight，否则只会越撑越大
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.max(42, Math.min(180, el.scrollHeight))}px`;
  }, [text]);

  const send = () => {
    const v = text.trim();
    if (!v || p.busy || p.disabled) return;
    setText('');
    p.onSend(v);
  };

  return (
    <div className="composer">
      {(p.quickActions?.length || p.onResearch || p.onRedirect) && (
        <div className="quick">
          {(p.quickActions ?? []).map((q) => (
            <button
              key={q.label}
              className={`btn ${q.primary ? 'primary' : ''} tiny`}
              disabled={p.busy}
              onClick={() => p.onAction?.(q.action, q.label)}
            >
              {q.label}
            </button>
          ))}
          {p.onResearch && (
            <button className="btn ghost tiny" disabled={p.busy} onClick={p.onResearch}>
              联网查同类做法
            </button>
          )}
          {p.onRedirect && (
            <button className="btn ghost tiny" disabled={p.disabled} onClick={p.onRedirect}>
              换方向
            </button>
          )}
        </div>
      )}

      <div className="input-row">
        <textarea
          ref={ref}
          rows={1}
          value={text}
          disabled={p.disabled}
          placeholder={
            p.placeholder ??
            (p.disabled ? '先新建一个项目…' : '说说你的产品和想法…（Enter 发送，Shift+Enter 换行）')
          }
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault();
              send();
            }
          }}
        />
        {p.busy && p.onStop ? (
          <button className="btn" onClick={p.onStop}>停止</button>
        ) : (
          <button className="btn primary" disabled={p.disabled} onClick={send}>
            发送
          </button>
        )}
      </div>

      <div className="composer-foot">
        <span className={`status-line ${p.busy ? 'busy' : ''}`}>{p.statusLine ?? ''}</span>
        <span className="model-tag">
          {p.model}
          {p.dbLabel ? ` · ${p.dbLabel}` : ''}
        </span>
      </div>
    </div>
  );
}
