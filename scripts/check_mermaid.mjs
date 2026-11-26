// 用 mermaid 官方 parser 校验 ARCHITECTURE.md 里的所有 mermaid 块
// flowchart 需要 DOMPurify，所以用 jsdom 造一个完整的 DOM 环境
import { readFileSync } from 'node:fs';
import { JSDOM } from 'jsdom';

const md = readFileSync('docs/ARCHITECTURE.md', 'utf8');
const blocks = [...md.matchAll(/```mermaid\r?\n([\s\S]*?)```/g)].map((m) => m[1]);
console.log(`找到 ${blocks.length} 个 mermaid 块\n`);

// 架设 DOM：mermaid 的 sanitize 与 render 都依赖它
const dom = new JSDOM('<!doctype html><html><body></body></html>', {
  pretendToBeVisual: true,
});
const { window } = dom;

globalThis.window = window;
globalThis.document = window.document;
// Node 24 的 globalThis.navigator 是只读 getter，用 defineProperty 覆盖
try {
  Object.defineProperty(globalThis, 'navigator', {
    value: window.navigator,
    configurable: true,
    writable: true,
  });
} catch {
  /* 某些环境不允许覆盖，跳过（mermaid parse 不依赖它） */
}
globalThis.DOMParser = window.DOMParser;
globalThis.Element = window.Element;
globalThis.SVGElement = window.SVGElement;
globalThis.HTMLElement = window.HTMLElement;
globalThis.Node = window.Node;
globalThis.getComputedStyle = window.getComputedStyle;

// mermaid 会用 DOMPurify 做 XSS 清洗
const createDOMPurify = (await import('dompurify')).default;
const purify = createDOMPurify(window);
window.DOMPurify = purify;
globalThis.DOMPurify = purify;

const mermaid = (await import('mermaid')).default;
mermaid.initialize({
  startOnLoad: false,
  suppressErrorRendering: true,
  securityLevel: 'loose',
});

let failed = 0;
for (let i = 0; i < blocks.length; i++) {
  const code = blocks[i];
  const kind = code.trim().split('\n')[0].trim();
  try {
    await mermaid.parse(code);
    console.log(`  ✅ 图 ${i + 1} (${kind}) 语法通过`);
  } catch (e) {
    failed++;
    const msg = String(e.message || e);
    console.log(`  ❌ 图 ${i + 1} (${kind}) 语法错误：`);
    console.log('     ' + msg.split('\n').slice(0, 6).join('\n     '));
  }
}

console.log(`\n${failed ? `${failed} 个失败` : '全部通过'}`);
process.exit(failed ? 1 : 0);
