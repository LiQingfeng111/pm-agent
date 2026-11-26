import type { ExecPlan, Prd } from '../types';

/** 把 PRD / 落地包渲染成结构化文档视图（纯 React，不拼 HTML 字符串） */
export default function DocView({ kind, data }: { kind: 'prd' | 'exec'; data: Prd | ExecPlan }) {
  return <div className="doc">{kind === 'prd' ? <PrdBody prd={data as Prd} /> : <ExecBody ex={data as ExecPlan} />}</div>;
}

function Section({ title, children }: { title: string; children?: React.ReactNode }) {
  if (!children) return null;
  return (
    <>
      <h2>{title}</h2>
      {children}
    </>
  );
}

function Table({ head, rows }: { head: string[]; rows: (string | number | undefined)[][] }) {
  if (!rows.length) return null;
  return (
    <table>
      <thead>
        <tr>{head.map((h) => <th key={h}>{h}</th>)}</tr>
      </thead>
      <tbody>
        {rows.map((r, i) => (
          <tr key={i}>
            {r.map((c, j) => <td key={j}>{c ?? ''}</td>)}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function PrdBody({ prd }: { prd: Prd }) {
  if (!prd || !prd.title) return <div className="empty">澄清几轮后，我会出 PRD</div>;

  const ad = prd.agent_design ?? {};

  return (
    <>
      <h1>{prd.title}</h1>
      {prd.one_liner && <blockquote>{prd.one_liner}</blockquote>}

      <Section title="背景">{prd.background && <p>{prd.background}</p>}</Section>
      <Section title="问题陈述">{prd.problem_statement && <p>{prd.problem_statement}</p>}</Section>

      <Section title="目标用户">
        <Table
          head={['角色', '痛点', '场景']}
          rows={(prd.target_users ?? []).map((u) => [u.name, u.pain, u.scenario])}
        />
      </Section>

      <Section title="目标">
        {(prd.goals ?? []).length > 0 && (
          <ul>{prd.goals!.map((g, i) => <li key={i}>{g}</li>)}</ul>
        )}
      </Section>

      <Section title="非目标（本期不做）">
        {(prd.non_goals ?? []).length > 0 && (
          <ul>{prd.non_goals!.map((g, i) => <li key={i}>{g}</li>)}</ul>
        )}
      </Section>

      <Section title="MVP 功能">
        <Table
          head={['优先级', '功能', '说明（输入→处理→输出）']}
          rows={(prd.mvp_features ?? []).map((f) => [f.priority, f.name, f.desc])}
        />
      </Section>

      <Section title="关键流程">
        {(prd.workflows ?? []).map((w, i) => (
          <div key={i}>
            <h3>{w.name}</h3>
            <ol>{(w.steps ?? []).map((s, j) => <li key={j}>{s}</li>)}</ol>
          </div>
        ))}
      </Section>

      <Section title="Agent 设计">
        {ad.input_parsing && <p><b>输入理解</b>：{ad.input_parsing}</p>}
        {(ad.tools ?? []).length > 0 && (
          <>
            <p><b>工具</b></p>
            <ul>{ad.tools!.map((t, i) => <li key={i}>{t}</li>)}</ul>
          </>
        )}
        {ad.memory && <p><b>记忆</b>：{ad.memory}</p>}
        {ad.fallback && <p><b>失败兜底</b>：{ad.fallback}</p>}
        {ad.human_in_the_loop && <p><b>人工介入</b>：{ad.human_in_the_loop}</p>}
      </Section>

      <Section title="数据契约">
        <Table
          head={['实体', '字段', '说明']}
          rows={(prd.data_contract ?? []).map((d) => [d.entity, d.fields, d.note])}
        />
      </Section>

      <Section title="成功指标">
        <Table
          head={['指标', '目标', '怎么测']}
          rows={(prd.metrics ?? []).map((m) => [m.name, m.target, m.how])}
        />
      </Section>

      <Section title="风险">
        {(prd.risks ?? []).length > 0 && <ul>{prd.risks!.map((r, i) => <li key={i}>{r}</li>)}</ul>}
      </Section>

      <Section title="待拍板">
        {(prd.open_questions ?? []).length > 0 && (
          <ul>{prd.open_questions!.map((r, i) => <li key={i}>{r}</li>)}</ul>
        )}
      </Section>
    </>
  );
}

function ExecBody({ ex }: { ex: ExecPlan }) {
  if (!ex || (!ex.tasks?.length && !ex.milestones?.length)) {
    return <div className="empty">还没有落地包</div>;
  }

  return (
    <>
      {ex.handoff && <blockquote>{ex.handoff}</blockquote>}

      <Section title="里程碑">
        <Table
          head={['里程碑', '时间', '可验收产出']}
          rows={(ex.milestones ?? []).map((m) => [m.name, m.week, m.deliverable])}
        />
      </Section>

      <Section title="任务拆解">
        <Table
          head={['任务', '角色', '人天', '依赖']}
          rows={(ex.tasks ?? []).map((t) => [
            `${t.title}${t.desc ? ` — ${t.desc}` : ''}`,
            t.owner_role,
            t.estimate,
            t.depends || '-',
          ])}
        />
      </Section>

      <Section title="接口">
        <Table
          head={['方法', '路径', '请求', '响应']}
          rows={(ex.api_spec ?? []).map((a) => [a.method, a.path, a.req, a.resp])}
        />
      </Section>

      <Section title="目录结构">
        {(ex.file_tree ?? []).length > 0 && <pre>{ex.file_tree!.join('\n')}</pre>}
      </Section>

      {(ex.code_samples ?? []).map((c, i) => (
        <Section key={i} title={`代码骨架 ${i + 1} · ${c.path}`}>
          <p>{c.note}</p>
          <pre>{c.code}</pre>
        </Section>
      ))}

      <Section title="验收标准">
        {(ex.acceptance ?? []).length > 0 && (
          <ul>{ex.acceptance!.map((a, i) => <li key={i}>☐ {a}</li>)}</ul>
        )}
      </Section>
    </>
  );
}
