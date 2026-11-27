// 端到端验证：在真实界面上点「自己填」，看内容是否真的进了对应槽位
const PORT = process.argv[2] || '9370';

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
    if (m.method === 'Runtime.exceptionThrown')
      errs.push(m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text);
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

  // 1. 检查最近一张追问卡有没有 slot
  const check = await ev(`(() => {
    const cards = [...document.querySelectorAll('.qcard')];
    const last = cards[cards.length - 1];
    if (!last) return JSON.stringify({err:'NO_CARD'});
    const qs = [...last.querySelectorAll('.q')];
    return JSON.stringify({
      questions: qs.length,
      customBtns: last.querySelectorAll('.opt-custom').length,
    });
  })()`);
  console.log('追问卡: ' + check);

  // 2. 在第一个问题上点「自己填」并输入内容
  const typed = '测试输入：我们三人小队每周看十份合同，人工要三小时';
  await ev(`(() => {
    const cards = [...document.querySelectorAll('.qcard')];
    const last = cards[cards.length - 1];
    const q = last.querySelector('.q');
    const cbtn = q.querySelector('.opt-custom');
    if (cbtn) cbtn.click();
    return true;
  })()`);
  await wait(600);

  await ev(`(() => {
    const cards = [...document.querySelectorAll('.qcard')];
    const last = cards[cards.length - 1];
    const inp = last.querySelector('.q-custom-input');
    if (!inp) return false;
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
    setter.call(inp, ${JSON.stringify(typed)});
    inp.dispatchEvent(new Event('input', { bubbles: true }));
    return inp.value;
  })()`);
  await wait(500);

  // 3. 检查提交键状态 + 是否带上了答案
  const before = await ev(`(() => {
    const cards = [...document.querySelectorAll('.qcard')];
    const last = cards[cards.length - 1];
    const bubble = last.closest('.bubble');
    const btn = bubble.querySelector('.qsubmit-btn');
    return JSON.stringify({
      btnText: btn ? btn.textContent.trim() : null,
      disabled: btn ? btn.disabled : null,
      info: bubble.querySelector('.qs-count')?.textContent?.trim() || null,
    });
  })()`);
  console.log('输入后提交键: ' + before);

  // 4. 点击提交，看后端日志/界面是否有「已记录」
  await ev(`(() => {
    const cards = [...document.querySelectorAll('.qcard')];
    const last = cards[cards.length - 1];
    const bubble = last.closest('.bubble');
    const btn = bubble.querySelector('.qsubmit-btn');
    if (btn && !btn.disabled) { btn.click(); return true; }
    return false;
  })()`);
  console.log('已点击提交，等待后端处理…');
  await wait(6000);

  // 5. 检查是否出现了「已记录 N 项回答」的状态提示
  const after = await ev(`(() => {
    const t = document.body.innerText;
    const m = t.match(/已记录 \\d+ 项回答[^\\n]*/);
    const status = document.querySelector('.status-line, .status')?.textContent?.trim() || '';
    return JSON.stringify({ recorded: m ? m[0] : null, status: status.slice(0, 60) });
  })()`);
  console.log('提交结果: ' + after);

  const shot = await send('Page.captureScreenshot', { format: 'jpeg', quality: 92 });
  const { writeFileSync } = await import('node:fs');
  writeFileSync('docs/images/13-answer-backfill.jpg', Buffer.from(shot.data, 'base64'));
  console.log('  ✓ docs/images/13-answer-backfill.jpg');

  if (errs.length) {
    console.log('\n错误:');
    errs.slice(-5).forEach(e => console.log('  ' + String(e).split('\n')[0].slice(0, 140)));
  }
  process.exit(0);
}
main();
