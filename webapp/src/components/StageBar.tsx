import type { Stage } from '../types';

const STAGES: { key: Stage; label: string }[] = [
  { key: 'discovery', label: '澄清' },
  { key: 'prd', label: 'PRD' },
  { key: 'blueprint', label: '方案' },
  { key: 'aligned', label: '对齐' },
  { key: 'execute', label: '落地' },
  { key: 'done', label: '交付' },
];

export default function StageBar({ stage }: { stage?: Stage }) {
  const cur = Math.max(0, STAGES.findIndex((s) => s.key === (stage ?? 'discovery')));
  return (
    <div className="steps">
      {STAGES.map((s, i) => {
        const cls = i < cur ? 'done' : i === cur ? 'now' : '';
        return (
          <div key={s.key} className={`step ${cls}`}>
            <span className="sd" />
            {s.label}
          </div>
        );
      })}
    </div>
  );
}
