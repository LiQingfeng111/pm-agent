// 在不同窗口宽度下测试：面板是否还在、按钮点击是否可见
const PORT = process.argv[2] || '9334';

async function http(p) { return (await fetch(`http://127.0.0.1:${PORT}${p}`)).json(); }

async function main() {
  const t = (await http('/json/list')).find((x) => x.type === 'page' && x.url.includes('8765'));
  const ws = new WebSocket(t.webSocketDebuggerUrl);
  let id = 0; const pend = new Map();
  const send = (m, p = {}) => new Promise((res) => {
    const i = ++id; pend.set(i, res); ws.send(JSON.stringify({ id: i, method: m, params: p }));
  });
  await new Promise((r) => ws.addEventListener('open', r));
  ws.addEventListener('message', (e) => {
    const m = JSON.parse(e.data);
    if (m.id && pend.has(m.id)) { pend.get(m.id)(m.result); pend.delete(m.id); }
  });
  await send('Runtime.enable');

  const ev = async (x) => {
    const r = await send('Runtime.evaluate', { expression: x, returnByValue: true, awaitPromise: true });
    return r?.result?.value;
  };

  console.log('宽度   面板display  面板宽  可见  点击后tab  图容器  图宽  填充率');
  console.log('─'.repeat(76));

  for (const w of [1600, 1500, 1440, 1300, 1200, 1180, 1100, 1000, 950, 900, 860, 800]) {
    await send('Emulation.setDeviceMetricsOverride', {
      width: w, height: 900, deviceScaleFactor: 1, mobile: false,
    });
    await new Promise((r) => setTimeout(r, 450));

    // 切到文件再点「看工作流图」，看能否成功切回
    const info = await ev(`(() => {
      const panel = document.querySelector('.panel');
      const pcs = getComputedStyle(panel);
      const pr = panel.getBoundingClientRect();

      // 切到文件
      [...document.querySelectorAll('.tab')].find(t => t.textContent.trim() === '文件')?.click();
      return JSON.stringify({
        display: pcs.display,
        panelW: Math.round(pr.width),
        panelVisible: pcs.display !== 'none' && pr.width > 0,
      });
    })()`);
    const d = JSON.parse(info);

    // 点「看工作流图」
    await ev(`(() => {
      const b = [...document.querySelectorAll('.bubble button')]
        .find(x => x.textContent.trim().includes('看工作流图'));
      if (b) b.scrollIntoView({ block: 'center' });
      if (b) b.click();
      return !!b;
    })()`);
    await new Promise((r) => setTimeout(r, 600));

    const st = await ev(`(() => {
      const tab = document.querySelector('.tab.active');
      const wrap = document.querySelector('.graph-wrap');
      const svg = wrap ? wrap.querySelector('svg') : null;
      const wr = wrap ? wrap.getBoundingClientRect() : null;
      const sr = svg ? svg.getBoundingClientRect() : null;
      return JSON.stringify({
        tab: tab ? tab.textContent.trim() : 'NONE',
        wrapW: wr ? Math.round(wr.width) : 0,
        svgW: sr ? Math.round(sr.width) : 0,
        ratio: (sr && wr && wr.width) ? +(sr.width / wr.width).toFixed(2) : 0,
      });
    })()`);
    const s = JSON.parse(st);

    const bad = (!d.panelVisible ? '  ⚠面板隐藏' : '') +
                (s.ratio > 1.3 ? '  ⚠图溢出' : '');
    console.log(
      `${String(w).padEnd(6)} ${String(d.display).padEnd(11)} ${String(d.panelW).padEnd(6)} ` +
      `${String(d.panelVisible).padEnd(5)} ${s.tab.padEnd(9)} ${String(s.wrapW).padEnd(6)} ` +
      `${String(s.svgW).padEnd(5)} ${String(s.ratio).padEnd(6)}${bad}`
    );
  }

  await send('Emulation.clearDeviceMetricsOverride');
  process.exit(0);
}
main();
