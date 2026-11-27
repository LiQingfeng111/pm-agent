import { useCallback, useEffect, useRef, useState } from 'react';
import { api, streamTurn } from './api';
import type { Action, Message, Project, StreamEvent, VersionMeta } from './types';

export interface Versions {
  prd: VersionMeta[];
  blueprint: VersionMeta[];
  exec: VersionMeta[];
}

const EMPTY_VERSIONS: Versions = { prd: [], blueprint: [], exec: [] };

/**
 * 单个项目的全部状态与动作。
 * 把 SSE 事件收敛到一个 reducer 式的入口，组件只读状态。
 */
export function useSession() {
  const [pid, setPid] = useState<string | null>(null);
  const [project, setProject] = useState<Project | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [versions, setVersions] = useState<Versions>(EMPTY_VERSIONS);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState('');
  const [error, setError] = useState('');
  const abortRef = useRef<AbortController | null>(null);

  const load = useCallback(async (id: string) => {
    const data = await api.getProject(id);
    setPid(id);
    setProject(data.project);
    setMessages(data.messages ?? []);
    setVersions(data.versions ?? EMPTY_VERSIONS);
  }, []);

  const refresh = useCallback(async () => {
    if (!pid) return;
    const data = await api.getProject(pid);
    setProject(data.project);
    setMessages(data.messages ?? []);
    setVersions(data.versions ?? EMPTY_VERSIONS);
  }, [pid]);

  /** 跑一轮对话，边收边更新 */
  const run = useCallback(
    async (id: string, text: string, action: Action, answers: { slot: string; values: string[] }[] = []) => {
      if (busy) return;
      setBusy(true);
      setError('');
      setStatus('正在思考…');

      // 先把用户这句乐观地显示出来，避免输入后一片空白
      if (text) {
        setMessages((prev) => [
          ...prev,
          {
            seq: -Date.now(),
            project_id: id,
            role: 'user',
            kind: 'text',
            payload: { text },
            plain: text,
            created_at: new Date().toISOString(),
          } as Message,
        ]);
      }

      const onEvent = (ev: StreamEvent) => {
        switch (ev.type) {
          case 'status':
            setStatus(ev.text);
            break;
          case 'message':
            setMessages((prev) => [...prev, ev.message]);
            setStatus('');
            break;
          case 'state':
            setProject(ev.project);
            break;
          case 'note':
            if (ev.text) setStatus(ev.text);
            break;
          case 'error':
            setError(ev.text);
            break;
          case 'end':
            setStatus('');
            break;
          default:
            break;
        }
      };

      const ctrl = new AbortController();
      abortRef.current = ctrl;
      try {
        await streamTurn(id, text, action, answers, onEvent, ctrl.signal);
      } catch (e) {
        if ((e as Error).name !== 'AbortError') {
          setError((e as Error).message);
        }
      } finally {
        abortRef.current = null;
        setBusy(false);
        // 收尾以服务端为准，纠正乐观插入的临时消息
        try {
          await refresh();
        } catch {
          /* 收尾失败不覆盖已有界面 */
        }
      }
    },
    [busy, refresh],
  );

  const open = useCallback(
    async (id: string) => {
      await load(id);
      history.replaceState(null, '', `#/p/${id}`);
    },
    [load],
  );

  const create = useCallback(
    async (idea: string) => {
      const { project: p } = await api.createProject(idea);
      await open(p.id);
      await run(p.id, '', 'auto');
    },
    [open, run],
  );

  const redirect = useCallback(
    async (idea: string) => {
      if (!pid) return;
      const { project: p } = await api.redirect(pid, idea);
      await open(p.id);
      await run(p.id, '', 'auto');
    },
    [open, pid, run],
  );

  const stop = useCallback(() => {
    abortRef.current?.abort();
  }, []);

  const reset = useCallback(() => {
    setPid(null);
    setProject(null);
    setMessages([]);
    setVersions(EMPTY_VERSIONS);
    history.replaceState(null, '', location.pathname);
  }, []);

  // 刷新页面后按 hash 恢复上次打开的项目
  useEffect(() => {
    const m = location.hash.match(/^#\/p\/([a-z0-9]+)/i);
    if (m) load(m[1]).catch(() => reset());
    // 只在首次挂载时恢复
  }, [load, reset]);

  return {
    pid, project, messages, versions, busy, status, error,
    setProject, setError, run, open, create, redirect, stop, reset, refresh,
  };
}
