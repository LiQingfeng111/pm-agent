import { useEffect, useRef, useState } from 'react';

export default function Modal({
  open,
  mode,
  initialText = '',
  onClose,
  onSubmit,
}: {
  open: boolean;
  mode: 'create' | 'redirect';
  initialText?: string;
  onClose: () => void;
  onSubmit: (idea: string) => void;
}) {
  const [text, setText] = useState('');
  const ref = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    if (open) {
      setText(initialText);
      setTimeout(() => {
        ref.current?.focus();
        // 预填时把光标放到末尾，方便继续补
        const len = ref.current?.value.length ?? 0;
        ref.current?.setSelectionRange(len, len);
      }, 50);
    }
  }, [open, initialText]);

  if (!open) return null;

  const submit = () => {
    const v = text.trim();
    if (v) onSubmit(v);
  };

  return (
    <div
      className="modal show"
      onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}
    >
      <div className="modal-card">
        <h3>{mode === 'redirect' ? '换成新方向' : '描述你的产品构想'}</h3>
        <p className="modal-sub">
          {mode === 'redirect'
            ? '这会清空当前项目的澄清结论与产物，用新想法重新开始。'
            : '一句话也行，越具体我追问越少。不用写技术细节。'}
        </p>
        <textarea
          ref={ref}
          rows={6}
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) submit();
          }}
          placeholder="例如：我们客服每天收到 300 多张工单，人工判断该给谁处理很慢，想做个 Agent 自动分出类型和紧急度，再派给对应同事。"
        />
        <div className="modal-foot">
          <button className="btn ghost" onClick={onClose}>取消</button>
          <button className="btn primary" onClick={submit}>开始</button>
        </div>
      </div>
    </div>
  );
}
