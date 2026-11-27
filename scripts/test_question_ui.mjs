// 验证追问卡的三项改进：自己填、常驻提交键、自动追问
const PORT = process.argv[2] || '9370';

const http = async (p) => (await fetch(`http://127.0.0.1:${PORT}${p}`)).json();

async function main() {
  const t = (await http('/json/list')).find((x) => x.type === 'page' && x.url.includes('8765'));
  const ws = new WebSocket(t.webSocketDebuggerUrl);
  let id = 0; const pend = new Map(); const errs = [];
  const send = (m, p = {}) => new Promise((res) => {
    const i = ++id; pend.set(i, res); ws.send(JSON.stringify({ id: i, method: m, params: p }));
  });
  await new Promise((r) => ws.addEventListener('open', r));
  ws.addEventListener('message', (e) => {
    const m = JSON.parse(e.data);
    if (m.id && pend.has(m.id)) { pend.get(m.id)(m.result); pend.delete(m.id); return; }
    if (m.method === 'Runtime.exceptionThrown') errs.push(m.params.exceptionDetails.exception?.description || '');
  });
  await send('Runtime.enable');
  await send('Page.enable');

  const ev = async (x) => {
    const r = await send('Runtime.evaluate', { expression: x, returnByValue: true, awaitPromise: true });
    if (r?.exceptionDetails) errs.push('EVAL: ' + (r.exceptionDetails.exception?.description || ''));
    return r?.result?.value;
  };
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));

  await wait(2500);

  // 滚到最后一张追问卡
  await ev(`(() => {
    const cards = [...document.querySelectorAll('.qcard')];
    const last = cards[cards.length - 1];
    if (last) last.scrollIntoView({ block: 'center' });
    return cards.length;
  })()`);
  await wait(900);

  // === 检查 1：每题是否有「自己填」按钮 ===
  const check1 = await ev(`(() => {
    const cards = [...document.querySelectorAll('.qcard')];
    const last = cards[cards.length - 1];
    if (!last) return 'NO_CARD';
    const qs = last.querySelectorAll('.q');
    const customs = last.querySelectorAll('.opt-custom');
    return JSON.stringify({ questions: qs.length, customBtns: customs.length });
  })()`);
  console.log('① 自己填按钮: ' + check1);

  // === 检查 2：提交键是否始终可见（未选择时也应存在） ===
  const check2 = await ev(`(() => {
    const cards = [...document.querySelectorAll('.qcard')];
    const last = cards[cards.length - 1];
    if (!last) return 'NO_CARD';
    const bubble = last.closest('.bubble');
    const btn = bubble.querySelector('.qsubmit-btn');
    if (!btn) return 'NO_BUTTON';
    const r = btn.getBoundingClientRect();
    return JSON.stringify({
      text: btn.textContent.trim(),
      disabled: btn.disabled,
      width: Math.round(r.width),
      height: Math.round(r.height),
      visible: r.width > 0 && r.height > 0,
    });
  })()`);
  console.log('② 提交键: ' + check2);

  // === 检查 3：点选项后按钮状态变化 ===
  await ev(`(() => {
    const cards = [...document.querySelectorAll('.qcard')];
    const last = cards[cards.length - 1];
    const opt = last.querySelector('.opt:not(.opt-custom)');
    if (opt) opt.click();
    return true;
  })()`);
  await wait(500);

  const check3 = await ev(`(() => {
    const cards = [...document.querySelectorAll('.qcard')];
    const last = cards[cards.length - 1];
    const bubble = last.closest('.bubble');
    const btn = bubble.querySelector('.qsubmit-btn');
    const info = bubble.querySelector('.qs-count');
    return JSON.stringify({
      btnText: btn ? btn.textContent.trim() : null,
      btnDisabled: btn ? btn.disabled : null,
      info: info ? info.textContent.trim() : null,
      hasEnterKey: !!bubble.querySelector('.qs-enter'),
    });
  })()`);
  console.log('③ 选一项后: ' + check3);

  // === 检查 4：点「自己填」展开输入框 ===
  const check4 = await ev(`(() => {
    const cards = [...document.querySelectorAll('.qcard')];
    const last = cards[cards.length - 1];
    const custom = last.querySelector('.opt-custom');
    if (custom) custom.click();
    return true;
  })()`);
  await wait(600);

  const check5 = await ev(`(() => {
    const cards = [...document.querySelectorAll('.qcard')];
    const last = cards[cards.length - 1];
    const inp = last.querySelector('.q-custom-input');
    const bubble = last.closest('.bubble');
    const btn = bubble.querySelector('.qsubmit-btn');
    return JSON.stringify({
      inputShown: !!inp,
      focused: inp === document.activeElement,
      placeholder: inp ? inp.placeholder.slice(0, 20) : null,
      btnStillVisible: !!btn,
    });
  })()`);
  console.log('④ 展开自己填: ' + check5);

  // 截图
  const shot = await send('Page.captureScreenshot', { format: 'jpeg', quality: 92 });
  const { writeFileSync } = await import('node:fs');
  writeFileSync('docs/images/12-question-ui.jpg', Buffer.from(shot.data, 'base64'));
  console.log('  ✓ docs/images/12-question-ui.jpg');

  if (errs.length) {
    console.log('\n错误:');
    errs.slice(-5).forEach(e => console.log('  ' + String(e).split('\n')[0].slice(0, 140)));
  }
  process.exit(0);
}
main();
