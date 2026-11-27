import { useState } from 'react';
import type { Action, Question, Slots } from '../types';

const SLOT_LABELS: Record<string, string> = {
  problem: '核心问题',
  users: '目标用户',
  status_quo: '现状做法',
  core_actions: '核心动作',
  non_goals: '明确不做',
  delivery_form: '交付形态',
  success_metrics: '成功标准',
  constraints: '约束条件',
};

interface Props {
  payload: Record<string, any>;
  selected: Record<number, string[]>;
  setSelected: (fn: (prev: Record<number, string[]>) => Record<number, string[]>) => void;
  /** 用户自己补充的自由文本，按题号存 */
  customs: Record<number, string>;
  setCustoms: (fn: (prev: Record<number, string>) => Record<number, string>) => void;
  onSend: (text: string) => void;
  /** 结构化提交：带上 slot，后端直接写回槽位 */
  onAnswer: (answers: { slot: string; values: string[] }[], preview: string) => void;
  onAction: (action: Action, label: string) => void;
  onRedirect: () => void;
}

export default function QuestionCard({
  payload,
  selected,
  setSelected,
  customs,
  setCustoms,
  onSend,
  onAnswer,
  onAction,
  onRedirect,
}: Props) {
  const questions: Question[] = payload.questions ?? [];
  const slots: Slots = payload.slots ?? {};
  const completeness = payload.completeness ?? 0;

  // 每题是否展开「自己填」
  const [editing, setEditing] = useState<Record<number, boolean>>({});

  const toggle = (qi: number, opt: string) => {
    setSelected((prev) => {
      const cur = prev[qi] ?? [];
      return { ...prev, [qi]: cur.includes(opt) ? cur.filter((x) => x !== opt) : [...cur, opt] };
    });
  };

  const toggleEdit = (qi: number) => {
    setEditing((p) => ({ ...p, [qi]: !p[qi] }));
  };

  /** 汇总每题的选择 + 自定义输入，带上 slot */
  const buildAnswers = () => {
    const out: { slot: string; values: string[] }[] = [];
    const preview: string[] = [];
    questions.forEach((q, qi) => {
      const opts = selected[qi] ?? [];
      const custom = (customs[qi] ?? '').trim();
      const values = [...opts, ...(custom ? [custom] : [])];
      if (!values.length) return;
      // slot 由模型给出；缺失时退回用题号，后端会忽略无效 slot
      const slot = (q as any).slot || '';
      if (slot) out.push({ slot, values });
      preview.push(`${q.question}：${values.join('、')}`);
    });
    return { answers: out, preview };
  };

  const { answers, preview } = buildAnswers();
  const answeredCount = preview.length;

  const submit = () => {
    if (!answeredCount) return;
    // 有 slot 走结构化回填；没有就退回纯文本（兼容旧数据）
    if (answers.length) {
      onAnswer(answers, preview.join('；'));
    } else {
      onSend(preview.join('；'));
    }
  };

  return (
    <>
      <div className="tag">产品经理</div>
      <p>{payload.reply || payload.understanding}</p>

      {payload.topic_conflict && (
        <div className="conflict">
          ⚠️ 你刚说的方向和之前的需求不是同一件事。选一下我才知道怎么记：
        </div>
      )}

      {questions.length > 0 && (
        <div className="qcard">
          {questions.map((q, qi) => {
            const opts = q.options ?? [];
            const cur = selected[qi] ?? [];
            const isEditing = editing[qi];
            return (
              <div className="q" key={q.id ?? qi} data-answered={cur.length > 0 || (customs[qi] ?? '').trim() ? 'y' : 'n'}>
                <div className="q-title">
                  {qi + 1}. {q.question}
                </div>
                {q.why && <div className="q-why">为什么问：{q.why}</div>}
                {q.plain && <div className="q-plain">💡 {q.plain}</div>}

                <div className="q-opts">
                  {opts.map((o) => {
                    const on = cur.includes(o);
                    return (
                      <button
                        key={o}
                        className={`opt ${on ? 'on' : ''}`}
                        onClick={() => toggle(qi, o)}
                      >
                        {on ? '✓ ' : ''}{o}
                      </button>
                    );
                  })}

                  {/* 第四个选项：始终可见，点了才展开输入框 */}
                  <button
                    className={`opt opt-custom ${isEditing ? 'on' : ''}`}
                    onClick={() => toggleEdit(qi)}
                  >
                    {isEditing ? '收起' : '✎ 自己填'}
                  </button>
                </div>

                {(isEditing || (customs[qi] ?? '').trim()) && (
                  <input
                    className="q-custom-input"
                    autoFocus={isEditing}
                    value={customs[qi] ?? ''}
                    placeholder="直接写出你的答案，可以写得具体点"
                    onChange={(e) => {
                      const v = e.target.value;
                      setCustoms((prev) => ({ ...prev, [qi]: v }));
                    }}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' && !e.shiftKey) {
                        e.preventDefault();
                        submit();
                      }
                    }}
                  />
                )}
              </div>
            );
          })}
        </div>
      )}

      {/* ===== 提交区：固定在卡片底部，始终可见 ===== */}
      {questions.length > 0 && (
        <div className="qsubmit">
          <div className="qsubmit-info">
            {answeredCount === 0 ? (
              <span className="qs-hint">
                从上面选项中点选，或点「✎ 自己填」直接写答案
              </span>
            ) : (
              <span className="qs-count">
                已回答 <b>{answeredCount}</b> / {questions.length} 题
                {answeredCount < questions.length && (
                  <span className="qs-rest">
                    ，还可回答 {questions.length - answeredCount} 题
                  </span>
                )}
              </span>
            )}
          </div>
          <button
            className="btn primary qsubmit-btn"
            disabled={answeredCount === 0}
            onClick={() => {
              submit();
            }}
          >
            {answeredCount === 0 ? '请先选择或填写' : `提交 ${answeredCount} 个回答`}
            {answeredCount > 0 && <span className="qs-enter">↵</span>}
          </button>
        </div>
      )}

      <div className="score">
        <span>需求清晰度</span>
        <div className="bar">
          <i style={{ width: `${completeness}%` }} />
        </div>
        <span>{completeness}%</span>
      </div>

      <div className="slots">
        {Object.entries(SLOT_LABELS).map(([k, label]) => {
          const raw = slots[k];
          const val = Array.isArray(raw) ? raw.join('；') : raw;
          const miss = !val || !String(val).trim();
          return (
            <div className={`slot ${miss ? 'miss' : ''}`} key={k}>
              <div className="sk">{label}</div>
              <div className="sv">{miss ? '待确认' : String(val)}</div>
            </div>
          );
        })}
      </div>

      <div className="action-row">
        {payload.ready_for_prd && (
          <button className="btn primary tiny" onClick={() => onAction('gen_prd', '生成 PRD 草稿')}>
            生成 PRD 草稿
          </button>
        )}
        {payload.topic_conflict && (
          <button className="btn tiny" onClick={onRedirect}>
            我要换方向
          </button>
        )}
      </div>
    </>
  );
}
