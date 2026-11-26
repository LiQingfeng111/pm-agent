/**
 * 截取 README 用的界面截图。
 *
 * 用法：
 *   1. 先启动后端与前端（scripts/start.ps1）
 *   2. 启动带调试端口的 Edge：
 *      msedge --headless=new --remote-debugging-port=9340 --window-size=1600,1000 about:blank
 *   3. node scripts/capture_screenshots.mjs 9340 <项目ID>
 *
 * 输出：docs/images/*.png
 */
import { writeFileSync, mkdirSync } from 'node:fs';
import { dirname, join } from 'node:path';

const PORT = process.argv[2] || '9340';
const PID = process.argv[3] || '';
const BASE = 'http://127.0.0.1:8765';
const OUT = 'docs/images';

mkdirSync(OUT, { recursive: true });

const http = async (p) => (await fetch(`http://127.0.0.1:${PORT}${p}`)).json();

async function main() {
  const targets = await http('/json/list');
  const page = targets.find((t) => t.type === 'page');
  if (!page) {
    console.error('找不到页面，请确认 Edge 已用 --remote-debugging-port 启动');
    process.exit(1);
  }

  const ws = new WebSocket(page.webSocketDebuggerUrl);
  let id = 0;
  const pend = new Map();

  const send = (method, params = {}) =>
    new Promise((res) => {
      const i = ++id;
      pend.set(i, res);
      ws.send(JSON.stringify({ id: i, method, params }));
    });

  await new Promise((r) => ws.addEventListener('open', r));
  ws.addEventListener('message', (e) => {
    const m = JSON.parse(e.data);
    if (m.id && pend.has(m.id)) {
      pend.get(m.id)(m.result);
      pend.delete(m.id);
    }
  });

  await send('Runtime.enable');
  await send('Page.enable');
  await send('Emulation.setDeviceMetricsOverride', {
    width: 1600, height: 1000, deviceScaleFactor: 1.5, mobile: false,
  });

  const ev = async (expr) => {
    const r = await send('Runtime.evaluate', {
      expression: expr, returnByValue: true, awaitPromise: true,
    });
    return r?.result?.value;
  };

  const wait = (ms) => new Promise((r) => setTimeout(r, ms));

  /**
   * 导航到指定 URL 并等待真正加载完成。
   *
   * 之前用 location.href 跳转后固定 sleep，结果截到的是 Edge 的
   * "同步浏览数据"提示页 —— 页面根本没跳过去。这里改用 Page.navigate
   * 并轮询 document.readyState，直到确实加载出我们的应用再截图。
   */
  const go = async (url, extraWait = 2500) => {
    await send('Page.navigate', { url });
    // 等 readyState 变成 complete，最多 20 秒
    for (let i = 0; i < 40; i++) {
      await wait(500);
      const state = await ev('document.readyState');
      if (state === 'complete') break;
    }
    await wait(extraWait);
  };

  /**
   * 打开某个项目。
   *
   * 踩坑：直接 Page.navigate 到 `#/p/<id>` 不会触发新导航（只有 hash 变化），
   * 而 React 的 useSession 只在挂载时读一次 hash，页面会停在首页。
   * 所以先导航到根路径确保新加载，再改 hash 触发路由。
   */
  const openProject = async (pid, extraWait = 3000) => {
    await send('Page.navigate', { url: `${BASE}/` });
    for (let i = 0; i < 40; i++) {
      await wait(500);
      if ((await ev('document.readyState')) === 'complete') break;
    }
    await wait(1200);
    // 设置 hash 并让 React 重新挂载（App 在 mount 时读 hash）
    await ev(`(() => { location.hash = '#/p/${pid}'; location.reload(); return true; })()`);
    for (let i = 0; i < 40; i++) {
      await wait(500);
      if ((await ev('document.readyState')) === 'complete') break;
    }
    await wait(extraWait);
  };

  /** 等待某个元素出现 */
  const waitFor = async (selector, timeout = 15000) => {
    const start = Date.now();
    while (Date.now() - start < timeout) {
      const ok = await ev(`!!document.querySelector(${JSON.stringify(selector)})`);
      if (ok) return true;
      await wait(400);
    }
    return false;
  };

  /** 点击某个 tab */
  const clickTab = async (label) => {
    const ok = await ev(`(() => {
      const t = [...document.querySelectorAll('.tab')].find(x => x.textContent.trim() === ${JSON.stringify(label)});
      if (!t) return false;
      t.click();
      return true;
    })()`);
    if (!ok) throw new Error(`找不到 tab: ${label}`);
    await wait(1600);
  };

  /** 确认页面确实是我们的应用，而不是浏览器内置页或首页 */
  const assertApp = async (needProject = false) => {
    const r = await ev(`(() => {
      const hasApp = !!document.querySelector('.app');
      const hasTitle = (document.title || '').includes('PM Agent');
      const inProject = !!document.querySelector('.chat-head h1');
      const hash = location.hash;
      return JSON.stringify({ hasApp, hasTitle, inProject, hash });
    })()`);
    const s = JSON.parse(r);
    if (!s.hasApp || !s.hasTitle) {
      throw new Error(`不是应用页面：${r}`);
    }
    if (needProject && !s.inProject) {
      throw new Error(`未进入项目页：${r}`);
    }
  };

  const shot = async (name, needProject = false) => {
    await assertApp(needProject);
    const r = await send('Page.captureScreenshot', { format: 'jpeg', quality: 88 });
    const file = join(OUT, `${name}.jpg`);
    writeFileSync(file, Buffer.from(r.data, 'base64'));
    console.log(`  ✓ ${file}`);
  };

  // 1. 首页（欢迎态，直接是对话框）
  console.log('截图：首页');
  await send('Page.navigate', { url: `${BASE}/` });
  for (let i = 0; i < 40; i++) {
    await wait(500);
    if ((await ev('document.readyState')) === 'complete') break;
  }
  await waitFor('.app');
  await wait(7000);  // 等 health 探活完成
  await shot('01-home');

  if (!PID) {
    console.log('未提供项目 ID，跳过项目页截图');
    process.exit(0);
  }

  // 2. 澄清对话（把追问卡滚到视野中间，且右侧停在「工作流」空态）
  console.log('截图：对话澄清');
  await openProject(PID, 3500);
  if (!(await waitFor('.chat-head h1'))) throw new Error('项目页未加载');
  // 滚到第一条追问卡
  await ev(`(() => {
    const q = document.querySelector('.qcard');
    const s = document.querySelector('.stream');
    if (q && s) {
      const qr = q.getBoundingClientRect();
      const sr = s.getBoundingClientRect();
      s.scrollTop += (qr.top - sr.top) - 40;
    } else if (s) {
      s.scrollTop = 0;
    }
    return true;
  })()`);
  await wait(1500);
  // 右侧停在 PRD（有内容可看，比空白的工作流图更能说明"边问边产出"）
  await clickTab('PRD');
  await waitFor('.doc h1');
  await wait(1000);
  await shot('02-discovery', true);

  // 3. 工作流图
  console.log('截图：工作流图');
  await clickTab('工作流');
  if (!(await waitFor('.graph-wrap'))) throw new Error('工作流图未渲染');
  await wait(1200);
  await shot('03-workflow', true);

  // 4. 技术选型
  console.log('截图：技术选型');
  await clickTab('选型');
  await waitFor('.opt-card');
  await wait(800);
  await shot('04-stack', true);

  // 5. PRD
  console.log('截图：PRD');
  await clickTab('PRD');
  await waitFor('.doc h1');
  await wait(800);
  await shot('05-prd', true);

  // 6. 落地包
  console.log('截图：落地包');
  await clickTab('落地包');
  await waitFor('.doc');
  await wait(800);
  await shot('06-exec', true);

  // 7. 交付文件
  console.log('截图：交付文件');
  await clickTab('文件');
  await wait(1200);
  await shot('07-files', true);

  console.log('\n全部截图完成 → ' + OUT);
  process.exit(0);
}

main().catch((e) => {
  console.error(e);
  process.exit(1);
});
