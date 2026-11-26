// 用 CDP 驱动 Edge 验证「打开即对话」的完整交互
const CDP_PORT = process.argv[2] || '9333';

async function http(path) {
  const r = await fetch(`http://127.0.0.1:${CDP_PORT}${path}`);
  return r.json();
}

async function main() {
  const targets = await http('/json/list');
  const page = targets.find((t) => t.type === 'page' && t.url.includes('8765'));
  if (!page) {
    console.log('NO_PAGE');
    process.exit(1);
  }
  const ws = new WebSocket(page.webSocketDebuggerUrl);
  let id = 0;
  const pending = new Map();

  const send = (method, params = {}) =>
    new Promise((resolve) => {
      const mid = ++id;
      pending.set(mid, resolve);
      ws.send(JSON.stringify({ id: mid, method, params }));
    });

  await new Promise((r) => ws.addEventListener('open', r));
  ws.addEventListener('message', (e) => {
    const msg = JSON.parse(e.data);
    if (msg.id && pending.has(msg.id)) {
      pending.get(msg.id)(msg.result);
      pending.delete(msg.id);
    }
  });

  const evalJs = async (expr) => {
    const r = await send('Runtime.evaluate', {
      expression: expr,
      returnByValue: true,
      awaitPromise: true,
    });
    return r?.result?.value;
  };

  // 1) 欢迎页是否就位
  const welcome = await evalJs(`(() => {
    const ta = document.querySelector('.welcome-chat textarea');
    const h1 = document.querySelector('.intro h1');
    const chips = document.querySelectorAll('.intro-chip').length;
    return JSON.stringify({
      hasTextarea: !!ta,
      placeholder: ta ? ta.placeholder : null,
      heading: h1 ? h1.textContent : null,
      chips,
      visible: ta ? ta.getBoundingClientRect().height : 0,
    });
  })()`);
  console.log('WELCOME: ' + welcome);

  // 2) 在欢迎页输入并回车
  await evalJs(`(() => {
    const ta = document.querySelector('.welcome-chat textarea');
    const setter = Object.getOwnPropertyDescriptor(
      window.HTMLTextAreaElement.prototype, 'value').set;
    setter.call(ta, '做一个会议纪要 Agent，把录音转成结论和待办');
    ta.dispatchEvent(new Event('input', { bubbles: true }));
    ta.focus();
    return true;
  })()`);
  await new Promise((r) => setTimeout(r, 300));
  await evalJs(`(() => {
    const ta = document.querySelector('.welcome-chat textarea');
    ta.dispatchEvent(new KeyboardEvent('keydown', {
      key: 'Enter', code: 'Enter', bubbles: true, cancelable: true,
    }));
    return true;
  })()`);

  // 3) 等待项目创建 + 首轮澄清
  for (let i = 0; i < 40; i++) {
    await new Promise((r) => setTimeout(r, 1000));
    const st = await evalJs(`(() => {
      const url = location.hash;
      const title = document.querySelector('.chat-head h1');
      const msgs = document.querySelectorAll('.msg').length;
      const qs = document.querySelectorAll('.qcard .q').length;
      const busy = !!document.querySelector('.pulse-dot');
      return JSON.stringify({ url, title: title ? title.textContent : null, msgs, qs, busy });
    })()`);
    const s = JSON.parse(st);
    if (s.msgs >= 2 && !s.busy) {
      console.log('AFTER_SEND: ' + st);
      process.exit(0);
    }
    if (i % 5 === 0) console.log('  waiting… ' + st);
  }
  console.log('TIMEOUT');
  process.exit(1);
}

main().catch((e) => {
  console.error('ERR', e);
  process.exit(1);
});
