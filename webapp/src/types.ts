/** 与后端 API 对齐的类型定义 */

export type Stage = 'discovery' | 'prd' | 'blueprint' | 'aligned' | 'execute' | 'done';

export interface Slots {
  problem?: string;
  users?: string;
  status_quo?: string;
  core_actions?: string[];
  non_goals?: string[];
  delivery_form?: string;
  success_metrics?: string[];
  constraints?: string;
  [k: string]: unknown;
}

export interface Question {
  id?: string;
  question: string;
  why?: string;
  plain?: string;
  options?: string[];
  multi?: boolean;
}

export interface PrdFeature {
  name: string;
  desc: string;
  priority: string;
}

export interface Prd {
  title?: string;
  one_liner?: string;
  background?: string;
  problem_statement?: string;
  target_users?: { name: string; pain: string; scenario: string }[];
  goals?: string[];
  non_goals?: string[];
  mvp_features?: PrdFeature[];
  workflows?: { name: string; steps: string[] }[];
  agent_design?: {
    input_parsing?: string;
    tools?: string[];
    memory?: string;
    fallback?: string;
    human_in_the_loop?: string;
  };
  data_contract?: { entity: string; fields: string; note: string }[];
  metrics?: { name: string; target: string; how: string }[];
  risks?: string[];
  open_questions?: string[];
  tech_hint?: string;
  _slots?: Slots;
  [k: string]: unknown;
}

export interface GraphNode {
  id: string;
  label: string;
  type: string;
  lane: string;
  desc: string;
}

export interface GraphEdge {
  from: string;
  to: string;
  label: string;
}

export interface TechOption {
  name: string;
  why: string;
  tradeoff: string;
  fit: number;
}

export interface TechLayer {
  layer: string;
  recommended: string;
  options: TechOption[];
}

export interface Blueprint {
  summary?: string;
  architecture_style?: string;
  nodes?: GraphNode[];
  edges?: GraphEdge[];
  tech_options?: TechLayer[];
  phases?: { name: string; days: number | string; output: string }[];
  risks?: string[];
  effort?: string;
  _web?: { title: string; url: string }[];
  [k: string]: unknown;
}

export interface ExecPlan {
  milestones?: { name: string; week: string; deliverable: string }[];
  tasks?: {
    title: string;
    owner_role: string;
    estimate: number;
    depends: string;
    desc: string;
  }[];
  file_tree?: string[];
  api_spec?: { method: string; path: string; req: string; resp: string }[];
  code_samples?: { path: string; lang: string; note: string; code: string }[];
  acceptance?: string[];
  handoff?: string;
  [k: string]: unknown;
}

export interface Project {
  id: string;
  title: string;
  idea: string;
  stage: Stage;
  completeness: number;
  turn: number;
  memory?: string[];
  stack?: Record<string, string>;
  prd?: Prd;
  blueprint?: Blueprint;
  exec?: ExecPlan;
  created_at?: string;
  updated_at?: string;
}

export type MessageKind = 'text' | 'questions' | 'prd' | 'blueprint' | 'exec' | 'web';

export interface Message {
  seq: number;
  project_id: string;
  role: 'user' | 'assistant';
  kind: MessageKind;
  payload: Record<string, any>;
  plain: string;
  created_at: string;
}

export interface VersionMeta {
  seq: number;
  project_id: string;
  kind: 'prd' | 'blueprint' | 'exec';
  version: number;
  note: string;
  created_at: string;
  payload?: Record<string, any>;
}

export type Action = 'auto' | 'gen_prd' | 'gen_blueprint' | 'execute' | 'research';

/** SSE 事件 */
export type StreamEvent =
  | { type: 'status'; text: string }
  | { type: 'message'; message: Message }
  | { type: 'state'; project: Project }
  | { type: 'note'; text?: string; action?: Action | '' }
  | { type: 'files'; paths: { name: string; path: string; bytes: number }[] }
  | { type: 'error'; text: string }
  | { type: 'end' };

export interface HealthInfo {
  ok: boolean;
  llm: { ok: boolean; model?: string; error?: string; sample?: string };
  search: { ok: boolean; engine?: string; count?: number; error?: string };
  model: string;
  db?: {
    ok: boolean;
    backend?: string;
    version?: string;
    database?: string;
    error?: string;
    stats?: { entries?: number; reuse?: number; fresh?: number };
    vector?: {
      ok: boolean;
      model?: string;
      dim?: number;
      device?: string;
      error?: string;
      vector_table?: boolean;
      stats?: {
        enabled?: boolean;
        dim?: number;
        memories?: number;
        hits?: number;
        projects?: number;
      };
    };
  };
}
