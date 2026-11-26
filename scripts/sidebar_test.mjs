// 验证侧边栏：收起/展开、搜索过滤、点击历史跳转
const PORT = process.argv[2] || '9335';

async function http(p) { return (await fetch(`http://127.0.0.1:${PORT}${p}`)).json(); }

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
  });
  await send('Runtime.enable');

  const ev = async (x) => {
    const r = await send('Runtime.evaluate', { expression: x, returnByValue: true, awaitPromise: true });
    if (r?.exceptionDetails) errs.push('EVAL ' + (r.exceptionDetails.exception?.description || ''));
    return r?.result?.value;
  };

  const sideW = () => ev(`Math.round(document.querySelector('.side').getBoundingClientRect().width)`);
  const itemCount = () => ev(`document.querySelectorAll('.project-item').length`);
  const groups = () => ev(`[...document.querySelectorAll('.pl-group-head')].map(e=>e.textContent.trim()).join(' | ')`);

  console.log('初始: 侧栏宽=' + await sideW() + 'px, 对话数=' + await itemCount() + ', 分组=[' + await groups() + ']');

  // 1) 收起
  await ev(`document.querySelector('.icon-btn')?.click()`);
  await new Promise((r) => setTimeout(r, 500));
  const collapsedW = await sideW();
  const hasRail = await ev(`!!document.querySelector('.side-rail')`);
  const dots = await ev(`document.querySelectorAll('.rail-dot').length`);
  console.log(`收起后: 宽=${collapsedW}px, 图标条=${hasRail}, 图标数=${dots}`);

  // 2) 展开
  await ev(`document.querySelector('.rail-btn')?.click()`);
  await new Promise((r) => setTimeout(r, 500));
  console.log(`展开后: 宽=${await sideW()}px, 列表恢复=${await itemCount()}条`);

  // 3) 搜索过滤
  const searchRes = await ev(`(() => {
    const inp = document.querySelector('.side-search input');
    if (!inp) return 'NO_INPUT';
    const setter = Object.getOwnPropertyDescriptor(
      window.HTMLInputElement.prototype, 'value').set;
    setter.call(inp, '工单');
    inp.dispatchEvent(new Event('input', { bubbles: true }));
    return 'set';
  })()`);
  await new Promise((r) => setTimeout(r, 400));
  const afterSearch = await ev(`(() => {
    const items = [...document.querySelectorAll('.project-item .pi-title')];
    return JSON.stringify({
      count: items.length,
      titles: items.slice(0, 4).map(e => e.textContent.slice(0, 22)),
    });
  })()`);
  console.log(`搜索「工单」(${searchRes}): ${afterSearch}`);

  // 4) 清空搜索
  await ev(`document.querySelector('.ss-clear')?.click()`);
  await new Promise((r) => setTimeout(r, 300));
  console.log('清空后: ' + await itemCount() + '条');

  // 5) 点第一条历史，验证跳转
  const firstTitle = await ev(`document.querySelector('.project-item .pi-title')?.textContent.trim()`);
  await ev(`document.querySelector('.project-item')?.click()`);
  await new Promise((r) => setTimeout(r, 2500));
  const opened = await ev(`JSON.stringify({
    hash: location.hash,
    headTitle: document.querySelector('.chat-head h1')?.textContent.trim().slice(0, 20),
    msgCount: document.querySelectorAll('.msg').length,
  })`);
  console.log(`点击「${String(firstTitle).slice(0, 18)}」→ ${opened}`);

  // 6) localStorage 记忆
  console.log('localStorage: ' + await ev(`localStorage.getItem('pm_side_collapsed')`));

  if (errs.length) {
    console.log('--- ERRORS ---');
    errs.slice(-5).forEach((e) => console.log('  ' + String(e).split('\n')[0].slice(0, 160)));
  }
  process.exit(0);
}
main();
