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
  onSend: (text: string) => void;
  onAction: (action: Action, label: string) => void;
  onRedirect: () => void;
}

export default function QuestionCard({
  payload,
  selected,
  setSelected,
  onSend,
  onAction,
  onRedirect,
}: Props) {
  const questions: Question[] = payload.questions ?? [];
  const slots: Slots = payload.slots ?? {};
  const completeness = payload.completeness ?? 0;

  const toggle = (qi: number, opt: string) => {
    setSelected((prev) => {
      const cur = prev[qi] ?? [];
      return { ...prev, [qi]: cur.includes(opt) ? cur.filter((x) => x !== opt) : [...cur, opt] };
    });
  };

  const picked = Object.entries(selected)
    .flatMap(([qi, opts]) => opts.map((o) => `${questions[Number(qi)]?.question ?? ''}：${o}`))
    .filter(Boolean);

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
          {questions.map((q, qi) => (
            <div className="q" key={q.id ?? qi}>
              <div className="q-title">
                {qi + 1}. {q.question}
              </div>
              {q.why && <div className="q-why">为什么问：{q.why}</div>}
              {q.plain && <div className="q-plain">💡 {q.plain}</div>}
              <div className="q-opts">
                {(q.options ?? []).map((o) => {
                  const on = (selected[qi] ?? []).includes(o);
                  return (
                    <button
                      key={o}
                      className={`opt ${on ? 'on' : ''}`}
                      onClick={() => toggle(qi, o)}
                    >
                      {o}
                    </button>
                  );
                })}
              </div>
            </div>
          ))}
        </div>
      )}

      {picked.length > 0 && (
        <div className="action-row">
          <button className="btn primary tiny" onClick={() => onSend(picked.join('；'))}>
            发送已选 {picked.length} 项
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
