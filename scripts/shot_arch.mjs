// 截图架构面板的各个子标签
const PORT = process.argv[2] || '9350';

const http = async (p) => (await fetch(`http://127.0.0.1:${PORT}${p}`)).json();

async function main() {
  const t = (await http('/json/list')).find((x) => x.type === 'page' && x.url.includes('8765'));
  if (!t) { console.log('NO_PAGE'); process.exit(1); }

  const ws = new WebSocket(t.webSocketDebuggerUrl);
  let id = 0; const pend = new Map(); const errs = [];
  const send = (m, p = {}) => new Promise((res) => {
    const i = ++id; pend.set(i, res); ws.send(JSON.stringify({ id: i, method: m, params: p }));
  });
  await new Promise((r) => ws.addEventListener('open', r));
  ws.addEventListener('message', (e) => {
    const m = JSON.parse(e.data);
    if (m.id && pend.has(m.id)) { pend.get(m.id)(m.result); pend.delete(m.id); return; }
    if (m.method === 'Runtime.exceptionThrown') {
      errs.push(m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text);
    }
    if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') {
      errs.push('console: ' + (m.params.args || []).map(a => a.value ?? a.description).join(' '));
    }
  });
  await send('Runtime.enable');
  await send('Page.enable');

  const ev = async (x) => {
    const r = await send('Runtime.evaluate', { expression: x, returnByValue: true, awaitPromise: true });
    if (r?.exceptionDetails) errs.push('EVAL: ' + (r.exceptionDetails.exception?.description || ''));
    return r?.result?.value;
  };
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));

  // 切到架构 tab
  const ok = await ev(`(() => {
    const b = [...document.querySelectorAll('.tab')].find(x => x.textContent.trim() === '架构');
    if (!b) return false;
    b.click(); return true;
  })()`);
  console.log('切到架构 tab: ' + ok);
  await wait(2500);

  const state = await ev(`(() => {
    const graph = document.querySelector('.arch-graph svg');
    const nodes = graph ? graph.querySelectorAll('g[style]').length : 0;
    const paths = graph ? graph.querySelectorAll('path').length : 0;
    const tabs = [...document.querySelectorAll('.arch-tab')].map(t => t.textContent.trim());
    return JSON.stringify({
      hasGraph: !!graph,
      svgSize: graph ? [Math.round(graph.getBoundingClientRect().width), Math.round(graph.getBoundingClientRect().height)] : null,
      nodeGroups: nodes,
      pathCount: paths,
      subTabs: tabs,
      badge: document.querySelector('.arch-badge')?.textContent?.trim(),
      errText: document.querySelector('.err-box')?.textContent?.slice(0, 120) || null,
    });
  })()`);
  console.log('状态: ' + state);

  const shot = async (name) => {
    const r = await send('Page.captureScreenshot', { format: 'jpeg', quality: 90 });
    const { writeFileSync } = await import('node:fs');
    writeFileSync(`docs/images/${name}.jpg`, Buffer.from(r.data, 'base64'));
    console.log(`  ✓ docs/images/${name}.jpg`);
  };

  await shot('08-arch-flow');

  // 依次点其它子标签
  for (const [label, file] of [['循环', '09-arch-loops'], ['技术栈', '10-arch-stack'], ['自检规则', '11-arch-rules']]) {
    const r = await ev(`(() => {
      const b = [...document.querySelectorAll('.arch-tab')].find(x => x.textContent.trim() === '${label}');
      if (!b) return false;
      b.click(); return true;
    })()`);
    await wait(1200);
    const content = await ev(`(() => {
      const d = document.querySelector('.arch-doc');
      return d ? d.textContent.trim().slice(0, 60) : null;
    })()`);
    console.log(`  ${label}: clicked=${r} 内容="${content}"`);
    await shot(file);
  }

  if (errs.length) {
    console.log('\n--- 错误 ---');
    errs.slice(-8).forEach(e => console.log('  ' + String(e).split('\n')[0].slice(0, 150)));
  }
  process.exit(0);
}
main();
