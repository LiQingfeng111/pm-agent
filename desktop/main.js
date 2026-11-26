/**
 * Electron 主进程：启动 Python 后端 → 等待端口就绪 → 打开窗口。
 *
 * 关键设计：
 * 1. 后端不是"先手动跑起来"，而是由 Electron 自己拉起，随窗口关闭一起退出。
 * 2. 端口自动探测：8765 被占用就往后找，避免和手动开的 dev 服务冲突。
 * 3. Python 解释器按优先级探测：打包内置 > 环境变量 > 系统 PATH。
 * 4. 启动失败要把 stderr 显示在窗口里，而不是白屏 —— 否则用户完全不知道发生了什么。
 */
const { app, BrowserWindow, shell, dialog } = require('electron');
const { spawn, execFile } = require('child_process');
const path = require('path');
const fs = require('fs');
const net = require('net');

// 某些环境下（例如用 node 直接跑本文件，或 electron 以 node 模式启动），
// require('electron') 会返回可执行文件路径字符串而不是 API 对象。
// 这里显式报错，避免出现 "Cannot read properties of undefined" 这种看不懂的堆栈。
if (!app || typeof app.isPackaged === 'undefined') {
  console.error(
    '[pm-agent] 当前不是 Electron 运行时：require("electron") 返回了 ' +
      (typeof app) +
      '。请用 `npx electron .` 或打包后的 exe 启动。',
  );
  process.exit(1);
}

const isDev = !app.isPackaged;

// 固定 userData 目录名。
// 不设置的话，开发模式用 package.json 的 name（pm-agent-desktop），
// 打包后却用 productName（PMAgent），配置和数据会散落在两个目录里，
// 调试时极容易找错位置。
app.setName('PMAgent');

// 打包后 resources 目录结构：
//   resources/backend/app/**   （Python 代码）
//   resources/web/**           （前端构建产物）
const RES = isDev
  ? path.join(__dirname, '..')
  : process.resourcesPath;

const BACKEND_DIR = isDev ? path.join(__dirname, '..') : path.join(RES, 'backend');
const WEB_DIR = isDev ? path.join(__dirname, '..', 'web') : path.join(RES, 'web');

let win = null;
let splash = null;
let backend = null;
let backendPort = 0;

/** 端口是否可监听 */
function portFree(port) {
  return new Promise((resolve) => {
    const srv = net.createServer();
    srv.once('error', () => resolve(false));
    srv.once('listening', () => srv.close(() => resolve(true)));
    srv.listen(port, '127.0.0.1');
  });
}

async function pickPort(start = 8765, tries = 20) {
  for (let p = start; p < start + tries; p++) {
    if (await portFree(p)) return p;
  }
  throw new Error(`${start}-${start + tries} 端口全部被占用`);
}

/**
 * 读取配置：优先用户数据目录的 config.json，其次安装目录的 .env。
 *
 * 打包后 .env 不会跟进去（含 API Key，不适合塞进 exe），
 * 但桌面版又必须知道模型网关地址和 key。所以：
 *   1) 首次运行把模板写到 %APPDATA%/PMAgent/config.json，用户可自行修改；
 *   2) 读取后作为环境变量传给 Python 后端。
 */
function loadConfig() {
  const userDir = app.getPath('userData');
  const cfgPath = path.join(userDir, 'config.json');

  // 默认配置只是占位，必须由用户填真实值。
  // 这里刻意不放作者的网关地址/密钥，避免误以为 clone 下来能直接跑。
  const defaults = {
    PM_LLM_BASE_URL: 'https://api.deepseek.com/v1',
    PM_LLM_API_KEY: '',
    PM_LLM_MODEL: 'deepseek-chat',
    PM_LLM_FALLBACK_MODEL: '',
    PM_PG_HOST: '127.0.0.1',
    PM_PG_PORT: '5433',
    PM_PG_DB: 'pmagent',
    PM_PG_USER: 'postgres',
    PM_PG_PASSWORD: 'postgres',
    PM_SEARCH_ENGINE: '360',
    // 留空 = 关闭语义检索（省 6.5GB 依赖）；填路径则启用
    PM_EMBED_MODEL: '',
    PM_EMBED_DEVICE: 'cpu',
  };

  // 1) 先从安装目录/开发目录的 .env 里抄一份（首次运行时）
  const envFile = path.join(BACKEND_DIR, '.env');
  const fromDotEnv = {};
  if (fs.existsSync(envFile)) {
    const txt = fs.readFileSync(envFile, 'utf8');
    for (const line of txt.split(/\r?\n/)) {
      const m = line.match(/^\s*([A-Z0-9_]+)\s*=\s*(.*)\s*$/);
      if (m && !m[1].startsWith('#')) fromDotEnv[m[1]] = m[2].trim();
    }
  }

  // 2) config.json 不存在则创建（合并默认值 + .env 里的真实 key）
  let cfg = {};
  if (fs.existsSync(cfgPath)) {
    try {
      cfg = JSON.parse(fs.readFileSync(cfgPath, 'utf8'));
    } catch {
      cfg = {};
    }
  } else {
    cfg = { ...defaults, ...fromDotEnv };
    try {
      fs.mkdirSync(userDir, { recursive: true });
      fs.writeFileSync(cfgPath, JSON.stringify(cfg, null, 2), 'utf8');
      logToWindow(`已生成配置文件: ${cfgPath}`);
    } catch (e) {
      logToWindow(`写配置文件失败: ${e.message}`);
    }
  }

  const merged = { ...defaults, ...fromDotEnv, ...cfg };
  if (!merged.PM_LLM_API_KEY) {
    logToWindow('⚠ 未配置 PM_LLM_API_KEY，模型调用会失败');
    logToWindow(`  请编辑 ${cfgPath}`);
  }
  return merged;
}
function findPython() {
  const cands = [
    process.env.PM_PYTHON,
    path.join(RES, 'python', 'python.exe'),          // 内置解释器（若打包）
    path.join(RES, 'backend', '.venv', 'Scripts', 'python.exe'),
    'E:\\anaconda\\python.exe',
    'python',
  ].filter(Boolean);

  for (const c of cands) {
    if (c === 'python') return c;
    if (fs.existsSync(c)) return c;
  }
  return 'python';
}
/** 轮询健康检查直到通过 */
function waitHealthy(port, timeoutMs = 90_000) {
  const started = Date.now();
  return new Promise((resolve, reject) => {
    const tick = async () => {
      if (Date.now() - started > timeoutMs) {
        return reject(new Error('后端启动超时（90 秒）'));
      }
      try {
        const r = await fetch(`http://127.0.0.1:${port}/api/health`, {
          signal: AbortSignal.timeout(3000),
        });
        if (r.ok) return resolve(true);
      } catch {
        /* 还没起来，继续等 */
      }
      setTimeout(tick, 800);
    };
    tick();
  });
}

function logToWindow(msg) {
  if (win && !win.isDestroyed()) {
    const safe = String(msg).replace(/\\/g, '\\\\').replace(/`/g, '\\`').slice(-3000);
    win.webContents
      .executeJavaScript(
        `(() => { const el = document.getElementById('boot-log');
                  if (el) el.textContent += ${JSON.stringify(safe + '\n')}; })()`,
      )
      .catch(() => {});
  }
}

function showBootError(title, detail) {
  if (splash && !splash.isDestroyed()) {
    splash.webContents
      .executeJavaScript(
        `(() => {
           const box = document.getElementById('boot-error');
           if (box) {
             box.style.display = 'block';
             box.querySelector('.t').textContent = ${JSON.stringify(title)};
             box.querySelector('.d').textContent = ${JSON.stringify(String(detail).slice(0, 2000))};
           }
         })()`,
      )
      .catch(() => {});
    splash.setSize(720, 560);
    splash.center();
  } else {
    dialog.showErrorBox(title, String(detail).slice(0, 2000));
  }
}

async function startBackend() {
  backendPort = await pickPort(8765);
  const py = findPython();

  // 桌面版的数据（项目文件、SQLite 遗留）写到用户目录，不写安装目录：
  // 便携版 exe 解压到临时目录后是只读的，写进去会直接失败。
  const dataHome = path.join(app.getPath('userData'), 'data');
  fs.mkdirSync(path.join(dataHome, 'projects'), { recursive: true });

  const cfg = loadConfig();

  logToWindow(`Python: ${py}`);
  logToWindow(`后端目录: ${BACKEND_DIR}`);
  logToWindow(`数据目录: ${dataHome}`);
  logToWindow(`前端目录: ${WEB_DIR}`);
  logToWindow(`端口: ${backendPort}`);
  logToWindow(`模型: ${cfg.PM_LLM_MODEL} @ ${cfg.PM_LLM_BASE_URL}`);

  const mainPy = path.join(BACKEND_DIR, 'app', 'main.py');
  if (!fs.existsSync(mainPy)) {
    throw new Error(
      `找不到后端代码：${mainPy}\n请检查打包产物或目录结构。`,
    );
  }

  backend = spawn(
    py,
    ['-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', String(backendPort)],
    {
      cwd: BACKEND_DIR,
      env: {
        ...process.env,
        ...cfg,                       // 关键：配置文件里的值覆盖环境
        PYTHONIOENCODING: 'utf-8',
        PYTHONUNBUFFERED: '1',
        PM_HOST: '127.0.0.1',
        PM_PORT: String(backendPort),
        PM_DATA_HOME: dataHome,
        PM_WEB_DIR: WEB_DIR,
        PM_DESKTOP: '1',
      },
      windowsHide: true,
    },
  );

  backend.stdout?.on('data', (d) => logToWindow('[out] ' + d.toString().trim()));
  backend.stderr?.on('data', (d) => {
    const t = d.toString().trim();
    if (t) logToWindow('[err] ' + t);
  });
  backend.on('error', (e) => {
    showBootError('无法启动 Python 后端', `${e.message}\n\n探测到的解释器: ${py}\n可以设置环境变量 PM_PYTHON 指定完整路径。`);
  });
  backend.on('exit', (code) => {
    logToWindow(`后端进程退出 code=${code}`);
    if (code !== 0 && win && !win.isDestroyed()) {
      win.webContents.executeJavaScript(
        `(() => { const el = document.getElementById('boot-log');
                  if (el) el.textContent += '\\n[后端已退出 code=${code}]\\n'; })()`,
      ).catch(() => {});
    }
  });

  await waitHealthy(backendPort);
  return backendPort;
}

function createSplash() {
  splash = new BrowserWindow({
    width: 520,
    height: 340,
    frame: false,
    resizable: true,
    backgroundColor: '#0c1017',
    center: true,
    show: true,
  });
  splash.loadFile(path.join(__dirname, 'splash.html'));
}

function createMain(port) {
  win = new BrowserWindow({
    width: 1440,
    height: 920,
    minWidth: 980,
    minHeight: 640,
    backgroundColor: '#0c1017',
    title: '产品经理智能体',
    show: false,
    autoHideMenuBar: true,
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  win.loadURL(`http://127.0.0.1:${port}/`);

  win.once('ready-to-show', () => {
    if (splash && !splash.isDestroyed()) splash.close();
    win.show();
  });

  // 外链用系统浏览器打开，不在应用里跳走
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:/.test(url)) shell.openExternal(url);
    return { action: 'deny' };
  });

  win.on('closed', () => {
    win = null;
  });
}

function stopBackend() {
  if (!backend) return;
  try {
    if (process.platform === 'win32') {
      // uvicorn 会派生子进程，必须连树一起杀，否则端口不释放
      execFile('taskkill', ['/pid', String(backend.pid), '/f', '/t'], () => {});
    } else {
      backend.kill('SIGTERM');
    }
  } catch {
    /* 忽略 */
  }
  backend = null;
}

app.whenReady().then(async () => {
  createSplash();
  try {
    const port = await startBackend();
    logToWindow('后端就绪，正在打开窗口…');
    createMain(port);
  } catch (e) {
    showBootError('启动失败', e.message || String(e));
  }
});

app.on('window-all-closed', () => {
  stopBackend();
  app.quit();
});

app.on('before-quit', stopBackend);

// 只允许单实例，避免重复起多个后端抢端口
const gotLock = app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
} else {
  app.on('second-instance', () => {
    if (win) {
      if (win.isMinimized()) win.restore();
      win.focus();
    }
  });
}
