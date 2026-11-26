// 严格测试：关闭平滑滚动，等动画结束再点，确认到底哪些按钮失效
const PORT = process.argv[2] || '9334';

async function http(p) { return (await fetch(`http://127.0.0.1:${PORT}${p}`)).json(); }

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

  // 关键：关掉平滑滚动，消除测试干扰
  await ev(`(() => {
    const s = document.querySelector('.stream');
    s.style.scrollBehavior = 'auto';
    return true;
  })()`);

  const tabNow = () => ev(`document.querySelector('.tab.active')?.textContent.trim()`);

  /** 滚到能看见按钮，并返回其中心坐标 + 命中信息 */
  const place = async (text) => {
    await ev(`(() => {
      const b = [...document.querySelectorAll('.bubble button')]
        .find(x => x.textContent.trim().includes(${JSON.stringify(text)}));
      if (!b) return null;
      const st = document.querySelector('.stream');
      const sr = st.getBoundingClientRect();
      const br = b.getBoundingClientRect();
      st.scrollTop += (br.top - sr.top) - sr.height / 2 + br.height / 2;
      return true;
    })()`);
    await new Promise((r) => setTimeout(r, 200));
    return ev(`(() => {
      const b = [...document.querySelectorAll('.bubble button')]
        .find(x => x.textContent.trim().includes(${JSON.stringify(text)}));
      if (!b) return null;
      const r = b.getBoundingClientRect();
      const cx = Math.round(r.left + r.width / 2);
      const cy = Math.round(r.top + r.height / 2);
      const top = document.elementFromPoint(cx, cy);
      return JSON.stringify({
        x: cx, y: cy,
        inVP: r.top >= 0 && r.bottom <= innerHeight,
        hit: top ? top.tagName + '.' + String(top.className).split(' ')[0] : null,
        self: top ? (b === top || b.contains(top)) : false,
        tab: b.dataset.tab || b.dataset.act || '(no data attr)',
      });
    })()`);
  };

  const mouseClick = async (x, y) => {
    await send('Input.dispatchMouseEvent', { type: 'mouseMoved', x, y, button: 'none', buttons: 0 });
    await new Promise((r) => setTimeout(r, 100));
    await send('Input.dispatchMouseEvent', { type: 'mousePressed', x, y, button: 'left', buttons: 1, clickCount: 1 });
    await new Promise((r) => setTimeout(r, 60));
    await send('Input.dispatchMouseEvent', { type: 'mouseReleased', x, y, button: 'left', buttons: 0, clickCount: 1 });
    await new Promise((r) => setTimeout(r, 650));
  };

  console.log('目标tab  按钮            起点   →终点   结果    命中信息');
  console.log('─'.repeat(78));

  const cases = [
    ['查看完整 PRD', 'PRD'],
    ['看工作流图', '工作流'],
    ['调整选型', '选型'],
    ['查看落地包', '落地包'],
    ['交付文件', '文件'],
  ];

  for (const [label, expect] of cases) {
    // 先把 tab 切到一个不相干的位置，便于观察点击是否真的生效
    const startTab = expect === '文件' ? '选型' : '文件';
    await ev(`(() => {
      const b = [...document.querySelectorAll('.tab')]
        .find(x => x.textContent.trim() === ${JSON.stringify(startTab)});
      if (b) b.click(); return true;
    })()`);
    await new Promise((r) => setTimeout(r, 300));
    const before = await tabNow();

    const info = await place(label);
    if (!info) { console.log(`${label.padEnd(13)} 未找到`); continue; }
    const d = JSON.parse(info);

    let res;
    if (!d.self || !d.inVP) {
      res = '无法点击(被遮挡/视口外)';
    } else {
      await mouseClick(d.x, d.y);
      res = '';
    }
    const after = await tabNow();
    const verdict = after === expect ? '成功' : (res || '失败');
    console.log(
      `${label.padEnd(13)} ${(d.hit || '').padEnd(16)} ${String(d.y).padStart(4)} → ${after.padEnd(6)} ${verdict.padEnd(8)} self=${d.self} text=${d.tab}`
    );
  }

  if (errs.length) {
    console.log('\n--- 运行时错误 ---');
    errs.slice(-8).forEach((e) => console.log('  ' + String(e).split('\n')[0].slice(0, 190)));
  }
  process.exit(0);
}
main();
