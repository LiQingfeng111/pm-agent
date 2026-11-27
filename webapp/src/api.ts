import type {
  Action,
  HealthInfo,
  Message,
  Project,
  StreamEvent,
  VersionMeta,
} from './types';

async function json<T>(url: string, init?: RequestInit): Promise<T> {
  const r = await fetch(url, {
    headers: { 'Content-Type': 'application/json' },
    ...init,
    body: init?.body ? JSON.stringify(init.body) : undefined,
  });
  if (!r.ok) {
    let detail = r.statusText;
    try {
      const j = await r.json();
      detail = j.detail ?? detail;
    } catch {
      /* 响应不是 JSON，用状态文本 */
    }
    throw new Error(detail);
  }
  return r.json() as Promise<T>;
}

export const api = {
  health: () => json<HealthInfo>('/api/health'),

  stats: () =>
    json<{
      ok: boolean;
      projects?: number;
      delivered?: number;
      messages?: number;
      versions?: number;
      memories?: number;
      search_entries?: number;
      search_reuse?: number;
      vector?: { enabled?: boolean; dim?: number; memories?: number; hits?: number };
    }>('/api/stats'),

  architecture: () =>
    json<{
      ok: boolean;
      markdown: string;
      mermaid: string[];
      runtime: Record<string, any>;
      rule_count: number;
      rule_codes: string[];
    }>('/api/architecture'),

  listProjects: () => json<{ projects: Project[] }>('/api/projects'),

  createProject: (idea: string) =>
    json<{ project: Project }>('/api/projects', { method: 'POST', body: { idea } as any }),

  getProject: (pid: string) =>
    json<{
      project: Project;
      messages: Message[];
      versions: { prd: VersionMeta[]; blueprint: VersionMeta[]; exec: VersionMeta[] };
    }>(`/api/projects/${pid}`),

  deleteProject: (pid: string) =>
    json<{ ok: boolean }>(`/api/projects/${pid}`, { method: 'DELETE' }),

  redirect: (pid: string, idea: string) =>
    json<{ project: Project }>(`/api/projects/${pid}/redirect`, {
      method: 'POST',
      body: { idea } as any,
    }),

  setStack: (pid: string, stack: Record<string, string>) =>
    json<{ project: Project }>(`/api/projects/${pid}/stack`, {
      method: 'PUT',
      body: { stack } as any,
    }),

  version: (pid: string, kind: string, version: number) =>
    json<{ version: VersionMeta }>(`/api/projects/${pid}/version/${kind}/${version}`),

  exportDoc: (pid: string, kind: string) =>
    json<{ filename: string; content: string }>(`/api/projects/${pid}/export/${kind}`),

  files: (pid: string) =>
    json<{ files: { name: string; size: number }[] }>(`/api/projects/${pid}/files`),

  readFile: (pid: string, name: string) =>
    json<{ name: string; content: string }>(
      `/api/projects/${pid}/files/${encodeURIComponent(name)}`,
    ),

  search: (q: string, k = 5) =>
    json<{ queries: string[]; results: { title: string; url: string; snippet: string }[] }>(
      `/api/search?q=${encodeURIComponent(q)}&k=${k}`,
    ),
};

/**
 * 用 fetch + ReadableStream 消费 SSE。
 * 不能用 EventSource：它的接口只支持 GET，而我们需要 POST 携带对话内容。
 */
export async function streamTurn(
  pid: string,
  text: string,
  action: Action,
  answers: { slot: string; values: string[] }[],
  onEvent: (ev: StreamEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const resp = await fetch(`/api/projects/${pid}/turn`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ text, action, answers }),
    signal,
  });
  if (!resp.ok || !resp.body) throw new Error(`请求失败 ${resp.status}`);

  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buf = '';

  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    const parts = buf.split('\n\n');
    buf = parts.pop() ?? '';
    for (const part of parts) {
      const line = part.split('\n').find((l) => l.startsWith('data:'));
      if (!line) continue;
      try {
        onEvent(JSON.parse(line.slice(5).trim()) as StreamEvent);
      } catch {
        /* 半包或不合法 JSON，跳过 */
      }
    }
  }
}
