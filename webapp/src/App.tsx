import { useEffect, useMemo, useState } from 'react';
import { api } from './api';
import Health from './components/Health';
import Composer from './components/Composer';
import MessageList from './components/MessageList';
import ProjectList from './components/ProjectList';
import SidePanels from './components/SidePanels';
import StageBar from './components/StageBar';
import Modal from './components/Modal';
import { useSession } from './useSession';
import type { Action, HealthInfo, Project } from './types';

/** 欢迎态的一键示例（点一下等同直接说出这句话） */
const PRESETS = [
  { label: '自动翻译 Agent', icon: '🌐', idea: '做一个自动翻译 Agent，把公司英文技术文档批量翻成中文，术语要保持一致' },
  { label: '模拟面试 Agent', icon: '🎤', idea: '做一个面试练习 Agent，帮我模拟技术面试并根据我的回答打分' },
  { label: '工单分诊 Agent', icon: '🎫', idea: '做一个客服工单分诊 Agent，自动判断工单类型和紧急度并派给对应的人' },
  { label: '会议纪要 Agent', icon: '📝', idea: '做一个会议纪要 Agent，把会议录音转成结论、待办和负责人清单' },
  { label: '代码评审 Agent', icon: '🔍', idea: '做一个代码评审 Agent，自动检查 PR 里的风险和规范问题并给出修改建议' },
  { label: '数据问答 Agent', icon: '📊', idea: '做一个数据问答 Agent，让运营用自然语言提问就能查数据库拿到图表' },
];

/** 打开即对话：没有项目时底部直接是输入框，用户说完第一句才建项目 */
export default function App() {
  const s = useSession();
  const [projects, setProjects] = useState<Project[]>([]);
  const [health, setHealth] = useState<HealthInfo | null>(null);
  const [modal, setModal] = useState<'create' | 'redirect' | null>(null);
  const [creating, setCreating] = useState(false);
  const [tab, setTab] = useState('blueprint');
  // 窄屏时右侧面板是覆盖层，默认收起；点「看工作流图」等按钮时自动弹出
  const [panelOpen, setPanelOpen] = useState(false);

  /** 点消息里的按钮 → 切 tab，并在窄屏下把面板弹出来 */
  const goTab = (t: string) => {
    setTab(t);
    setPanelOpen(true);
  };

  /** 第一句话 → 建项目 → 立刻跑一轮澄清 */
  const createFromIdea = async (idea: string) => {
    const text = (idea || '').trim();
    if (!text || creating) return;
    setCreating(true);
    try {
      await s.create(text);
      void refreshProjects();
    } catch {
      /* 错误已在 session 里体现 */
    } finally {
      setCreating(false);
    }
  };

  const refreshProjects = async () => {
    try {
      const { projects: list } = await api.listProjects();
      setProjects(list);
    } catch {
      setProjects([]);
    }
  };

  const checkHealth = async () => {
    try {
      setHealth(await api.health());
    } catch {
      setHealth(null);
    }
  };

  useEffect(() => {
    void refreshProjects();
    void checkHealth();
    const t = setInterval(() => { void checkHealth(); }, 60_000);
    return () => clearInterval(t);
  }, []);

  // 每次项目状态变化后刷新左侧列表（阶段/完成度会变）
  useEffect(() => {
    if (s.project) void refreshProjects();
  }, [s.project?.stage, s.project?.completeness, s.project?.updated_at]);

  const onSubmitIdea = async (idea: string) => {
    setModal(null);
    if (modal === 'redirect') {
      await s.redirect(idea);
    } else {
      await s.create(idea);
    }
    void refreshProjects();
  };

  const onDelete = async (id: string) => {
    await api.deleteProject(id);
    if (s.pid === id) s.reset();
    void refreshProjects();
  };

  /** Composer 发起的动作（含点选项后发送） */
  const onSend = async (text: string) => {
    if (!s.pid) return;
    await s.run(s.pid, text, 'auto');
    void s.refresh();
  };

  /** 追问卡的结构化提交：answers 带 slot，后端直接回填槽位 */
  const onAnswer = async (
    answers: { slot: string; values: string[] }[],
    preview: string,
  ) => {
    if (!s.pid) return;
    // text 传一句人能看懂的摘要（用于对话流展示），
    // answers 才是真正写回槽位的结构化数据
    await s.run(s.pid, preview, 'auto', answers);
    void s.refresh();
  };

  const onAction = async (action: Action, label: string) => {
    if (!s.pid) return;
    await s.run(s.pid, '', action);
    void s.refresh();
    if (!label) return;
  };

  const stageProject = s.project;
  const quickActions = useMemo(() => {
    const stage = stageProject?.stage;
    const items: { label: string; action: Action; primary?: boolean }[] = [];
    if (stage === 'discovery') items.push({ label: '直接生成 PRD', action: 'gen_prd' });
    if (stage === 'prd') items.push({ label: '下一步：出方案', action: 'gen_blueprint', primary: true });
    if (stage === 'blueprint') {
      items.push({ label: '重画方案', action: 'gen_blueprint' });
      items.push({ label: '生成落地包', action: 'execute', primary: true });
    }
    if (stage === 'aligned') items.push({ label: '生成落地包', action: 'execute', primary: true });
    if (stage === 'done') items.push({ label: '更新落地包', action: 'execute' });
    return items;
  }, [stageProject?.stage]);

  return (
    <div className={`app ${s.project ? '' : 'no-project'}`}>
      <aside className="side">
        <div className="brand">
          <div className="logo">PM</div>
          <div>
            <div className="brand-title">产品经理智能体</div>
            <div className="brand-sub">追问 → PRD → 方案 → 落地</div>
          </div>
        </div>

        <button className="btn primary block" onClick={() => { s.reset(); }}>
          ＋ 新对话
        </button>

        <div className="side-label">进行中</div>
        <ProjectList
          projects={projects}
          currentId={s.pid}
          onOpen={(id) => { void s.open(id); }}
          onDelete={(id) => { void onDelete(id); }}
        />

        <div className="side-foot">
          <Health info={health} onRecheck={() => { void checkHealth(); }} />
        </div>
      </aside>

      {s.project ? (
        <>
          <main className="chat">
            <header className="chat-head">
              <div className="chat-head-left">
                <h1>{s.project.title}</h1>
                <div className="idea">{s.project.idea}</div>
              </div>
              <StageBar stage={s.project.stage} />
            </header>

            <MessageList
              messages={s.messages}
              busy={s.busy}
              status={s.status}
              error={s.error}
              onAction={onAction}
              onTab={goTab}
              onSend={onSend}
              onAnswer={onAnswer}
              onRedirect={() => setModal('redirect')}
            />

            <Composer
              disabled={false}
              busy={s.busy}
              quickActions={quickActions}
              onSend={onSend}
              onAction={onAction}
              onResearch={() => onAction('research', '联网查同类做法')}
              onRedirect={() => setModal('redirect')}
              statusLine={s.busy ? s.status : ''}
              model={health?.model ?? ''}
              dbLabel={health?.db?.ok ? 'PG' : 'DB 异常'}
              onStop={s.stop}
            />
          </main>

          <SidePanels
            pid={s.pid}
            project={s.project}
            versions={s.versions}
            tab={tab}
            onTab={goTab}
            onStackSaved={(p) => s.setProject(p)}
            open={panelOpen}
            onClose={() => setPanelOpen(false)}
          />
        </>
      ) : (
        /* 没有项目时：直接就是一个输入框。
           不弹窗、不建空项目 —— 用户打下第一句话时才真正创建。 */
        <main className="chat welcome-chat">
          <div className="intro">
            <div className="intro-badge">产品经理智能体</div>
            <h1>
              想做点什么？
            </h1>
            <p>
              用一句话说清你要的 Agent，我会像产品经理一样追问细节，
              边问边把 PRD、工作流图、技术选型和落地任务包做出来。
            </p>
            <div className="intro-chips">
              {PRESETS.map((p) => (
                <button
                  key={p.label}
                  className="intro-chip"
                  onClick={() => { void createFromIdea(p.idea); }}
                >
                  <span className="ic-icon">{p.icon}</span>
                  {p.label}
                </button>
              ))}
            </div>
          </div>

          <Composer
            disabled={false}
            busy={creating}
            placeholder="说说你想做什么产品…（Enter 发送）"
            onSend={(text) => { void createFromIdea(text); }}
            model={health?.model ?? ''}
            dbLabel={health?.db?.ok ? 'PG' : 'DB 异常'}
          />
        </main>
      )}

      <Modal
        open={modal !== null}
        mode={modal ?? 'create'}
        onClose={() => setModal(null)}
        onSubmit={(idea) => { void onSubmitIdea(idea); }}
      />
    </div>
  );
}
