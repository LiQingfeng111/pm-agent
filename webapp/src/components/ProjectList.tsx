import type { Project } from '../types';

const LABELS: Record<string, string> = {
  discovery: '澄清',
  prd: 'PRD',
  blueprint: '方案',
  aligned: '对齐',
  execute: '落地',
  done: '交付',
};

export default function ProjectList({
  projects,
  currentId,
  onOpen,
  onDelete,
}: {
  projects: Project[];
  currentId: string | null;
  onOpen: (id: string) => void;
  onDelete: (id: string) => void;
}) {
  if (!projects.length) return <div className="empty-mini">还没有项目</div>;

  return (
    <div className="project-list">
      {projects.map((p) => (
        <div
          key={p.id}
          className={`project-item ${p.id === currentId ? 'active' : ''}`}
          onClick={() => onOpen(p.id)}
        >
          <div className="pi-title">{p.title || '未命名'}</div>
          <div className="pi-meta">
            {LABELS[p.stage] ?? p.stage} · {p.completeness}%
          </div>
          <button
            className="pi-del"
            title="删除"
            onClick={(e) => {
              e.stopPropagation();
              if (confirm('删除这个项目？不可恢复。')) onDelete(p.id);
            }}
          >
            ×
          </button>
        </div>
      ))}
    </div>
  );
}
