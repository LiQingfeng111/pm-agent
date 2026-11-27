/**
 * 把 docs/ARCHITECTURE.md 里的 Mermaid 图渲染成 PNG。
 *
 * 做法：起一个本地页面加载 mermaid CDN，注入图源码，
 * 等渲染完成后用 CDP 截取那一个元素。
 *
 * 为什么不用 mmdc：需要额外装 puppeteer 和 chromium，体积大。
 * 本机已有 Edge，直接用 CDP 更省事。
 */
import { writeFileSync, readFileSync, mkdirSync } from 'node:fs';
import { execSync } from 'node:child_process';

const PORT = process.argv[2] || '9360';
const MD = 'docs/ARCHITECTURE.md';
const OUT = 'docs/images';

mkdirSync(OUT, { recursive: true });

const md = readFileSync(MD, 'utf8');
const blocks = [...md.matchAll(/```mermaid\r?\n([\s\S]*?)```/g)].map((m) => m[1]);
console.log(`找到 ${blocks.length} 张 mermaid 图`);

const http = async (p) => (await fetch(`http://127.0.0.1:${PORT}${p}`)).json();

async function main() {
  const targets = await http('/json/list');
  const page = targets.find((t) => t.type === 'page');
  if (!page) {
    console.error('没有可用页面，请先用 --remote-debugging-port=' + PORT + ' 启动 Edge');
    process.exit(1);
  }

  const ws = new WebSocket(page.webSocketDebuggerUrl);
  let id = 0;
  const pend = new Map();
  const send = (m, p = {}) =>
    new Promise((res) => {
      const i = ++id;
      pend.set(i, res);
      ws.send(JSON.stringify({ id: i, method: m, params: p }));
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

  // 建一个空白页，只放 mermaid 容器
  const html = `<!doctype html><html><head><meta charset="utf-8">
<style>
  body { margin:0; background:#0c1017; padding:28px;
         font-family: "Segoe UI","Microsoft YaHei",sans-serif; }
  #wrap { display:inline-block; }
  .mermaid { background:#fff; padding:24px; border-radius:12px; }
  #title { color:#8fb4ff; font-size:13px; margin-bottom:10px; letter-spacing:.05em; }
</style></head>
<body><div id="title"></div><div id="wrap"><div class="mermaid" id="m"></div></div>
<script type="module">
  import mermaid from 'https://cdn.jsdelivr.net/npm/mermaid@10/dist/mermaid.esm.min.mjs';
  mermaid.initialize({
    startOnLoad: false,
    theme: 'base',
    themeVariables: {
      background: '#ffffff',
      primaryColor: '#eef2f8',
      primaryTextColor: '#1a2332',
      primaryBorderColor: '#94a3b8',
      lineColor: '#64748b',
      textColor: '#1a2332',
      fontSize: '14px',
      fontFamily: '"Microsoft YaHei", "Segoe UI", sans-serif'
    },
    flowchart: { curve: 'basis', padding: 16, nodeSpacing: 34, rankSpacing: 48, useMaxWidth: false }
  });
  window.__render = async (code, title) => {
    document.getElementById('title').textContent = title || '';
    const el = document.getElementById('m');
    el.removeAttribute('data-processed');
    el.textContent = code;
    try {
      const { svg } = await mermaid.render('g' + Date.now(), code);
      el.innerHTML = svg;
      const s = el.querySelector('svg');
      if (s) { s.style.maxWidth = 'none'; s.style.height = 'auto'; }
      return { ok: true, w: Math.round(el.getBoundingClientRect().width + 48),
               h: Math.round(el.getBoundingClientRect().height + 48) };
    } catch (e) {
      return { ok: false, err: String(e.message || e) };
    }
  };
  window.__ready = true;
</script></body></html>`;

  // 用 data URL 加载，避免依赖本地服务器
  const dataUrl = 'data:text/html;charset=utf-8,' + encodeURIComponent(html);
  await send('Page.navigate', { url: dataUrl });

  // 等 mermaid 加载完成
  const ev = async (expr) => {
    const r = await send('Runtime.evaluate', {
      expression: expr, returnByValue: true, awaitPromise: true,
    });
    return r?.result?.value;
  };

  let ready = false;
  for (let i = 0; i < 40; i++) {
    await new Promise((r) => setTimeout(r, 500));
    ready = await ev('!!window.__ready');
    if (ready) break;
  }
  if (!ready) {
    console.error('mermaid 加载失败（CDN 可能不可达）');
    process.exit(1);
  }
  console.log('mermaid 就绪');

  const names = ['architecture', 'state-machine'];
  const titles = ['系统架构', '状态流转'];

  for (let i = 0; i < blocks.length && i < names.length; i++) {
    const res = await ev(
      `window.__render(${JSON.stringify(blocks[i])}, ${JSON.stringify(titles[i] || '')})`,
    );
    if (!res?.ok) {
      console.error(`  图 ${i + 1} 渲染失败: ${res?.err}`);
      continue;
    }
    await new Promise((r) => setTimeout(r, 600));

    const file = `${OUT}/${names[i]}.png`;
    const shot = await send('Page.captureScreenshot', {
      format: 'png',
      clip: { x: 0, y: 0, width: res.w, height: res.h, scale: 2 },
      captureBeyondViewport: true,
    });
    writeFileSync(file, Buffer.from(shot.data, 'base64'));
    console.log(`  ✓ ${file}  (${res.w}x${res.h})`);
  }

  process.exit(0);
}

main().catch((e) => {
  console.error(e);
  process.exit(1);
});
