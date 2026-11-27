import { useEffect, useRef } from 'react';
import type { Action, Message } from '../types';
import MessageBubble from './MessageBubble';

interface Props {
  messages: Message[];
  busy: boolean;
  status: string;
  error: string;
  onAction: (action: Action, label: string) => void;
  onTab: (tab: string) => void;
  onSend: (text: string) => void;
  onAnswer: (answers: { slot: string; values: string[] }[], preview: string) => void;
  onRedirect: () => void;
}

export default function MessageList(p: Props) {
  const boxRef = useRef<HTMLDivElement>(null);
  const endRef = useRef<HTMLDivElement>(null);

  // 新消息到达时滚到底（用户手动上翻查看时不打断）
  useEffect(() => {
    const box = boxRef.current;
    if (!box) return;
    const nearBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 200;
    if (nearBottom) endRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' });
  }, [p.messages.length, p.busy, p.status]);

  return (
    <div className="stream" ref={boxRef}>
      {p.messages.map((m) => (
        <MessageBubble
          key={m.seq}
          msg={m}
          onAction={p.onAction}
          onTab={p.onTab}
          onSend={p.onSend}
          onAnswer={p.onAnswer}
          onRedirect={p.onRedirect}
        />
      ))}

      {p.busy && (
        <div className="note">
          <span className="pulse-dot" />
          {p.status || '正在思考…'}
        </div>
      )}
      {p.error && <div className="err-box">{p.error}</div>}
      <div ref={endRef} />
    </div>
  );
}
