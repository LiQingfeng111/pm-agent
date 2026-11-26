# 桌面版打包说明

## 为什么是 Electron 而不是 Tauri

Tauri 更轻（10MB vs 150MB），但需要 Rust 工具链。本机没有安装 `cargo` / `rustc`，装一整套 Rust 环境只为打个包不划算。Electron 依赖 Node，本机已有。

如果以后想要小体积，装好 Rust 后把 `main.js` 的逻辑搬到 Tauri 的 `main.rs` 即可，后端启动那段代码可以照搬。

## 目录结构

```
desktop/
├─ main.js          # 主进程：拉起 Python 后端 → 等端口 → 开窗口
├─ splash.html      # 启动画面（显示 Python 路径、端口、错误详情）
├─ package.json     # electron-builder 配置
└─ node_modules/    # electron + electron-builder
```

打包后：

```
产品经理智能体-1.0.0.exe        # 便携版，双击即用
└─ (运行时自解压到 %TEMP%，
   resources/
   ├─ backend/app/**            # Python 代码
   └─ web/**                    # 前端构建产物
```

## 关键设计

| 问题 | 处理 |
| --- | --- |
| 用户不想开浏览器、不想敲命令 | Electron 自动拉起 uvicorn，随窗口关闭一起退出 |
| 8765 被占用（比如手动开了 dev 服务） | 从 8765 往后探测，自动换端口 |
| 打包后写文件失败 | 数据目录指向 `%APPDATA%/产品经理智能体/data`，不写安装目录 |
| 启动失败一片白屏 | splash 页面实时显示 Python 路径、端口、后端 stderr |
| uvicorn 派生子进程，关窗口后端口不释放 | Windows 上用 `taskkill /f /t` 连树杀 |
| 重复双击开了多个实例抢端口 | `requestSingleInstanceLock()` 只允许一个实例 |
| 点击外链在应用里跳走 | `setWindowOpenHandler` 交给系统浏览器 |

## Python 解释器探测顺序

```
1. 环境变量 PM_PYTHON                    ← 用户可强制指定
2. resources/python/python.exe            ← 内置（需自行放入便携版 Python）
3. resources/backend/.venv/Scripts/python.exe
4. E:\anaconda\python.exe                 ← 本机默认
5. PATH 里的 python
```

**当前限制**：便携版依赖用户机器上已有 Python 环境。要真正"双击即用、不需要装 Python"，需要把便携版 Python（约 40MB）连同依赖打进 `resources/python/`。做法：

```powershell
# 1. 下载 Python embeddable package（3.11+）
# 2. 解压到 desktop/python/
# 3. 安装依赖到该目录
python -m pip install --target desktop/python/lib/site-packages `
  fastapi "uvicorn[standard]" httpx python-dotenv "psycopg[binary,pool]" transformers torch
# 4. 打包时把 python/ 也放进 extraResources
```

体积会从 ~180MB 涨到 ~1.5GB（torch 占大头）。如果不需要本地向量化，可以把 `app/embed.py` 降级为纯关键词模式，去掉 torch 依赖，体积能压到 300MB 以内。

## 构建命令

```powershell
cd desktop
npm install
npm run build      # 便携版 exe → ../dist-desktop/PMAgent-1.0.0.exe（约 70MB）
npm run pack       # 免打包试跑 → ../dist-desktop/win-unpacked/
npm start          # 开发模式（需要 electron 二进制）
```

## 已验证

| 项 | 结果 |
| --- | --- |
| 便携版 exe 双击启动 | ✅ 窗口正常，自动拉起后端 |
| 后端健康检查 | ✅ LLM / PostgreSQL / pgvector(1024维) 全通 |
| 端口自动避让 | ✅ 8765 被占用时自动换到 8770/8779 |
| 关闭窗口后清理 | ✅ taskkill /t 连树杀 uvicorn |
| 首次运行生成配置 | ✅ `%APPDATA%\PMAgent\config.json` |
| 数据写入用户目录 | ✅ 不写安装目录（便携版解压目录只读） |

## 打包时踩的坑

1. **`require('electron')` 返回 undefined**
   环境里残留 `ELECTRON_RUN_AS_NODE=1` 时，Electron 会以纯 Node 模式运行，拿不到 API 对象。启动前要清掉这个变量。

2. **electron-builder 解 winCodeSign 失败**
   `Cannot create symbolic link` —— 非管理员权限下 7z 无法创建 macOS 的 .dylib 软链。解决：`"signAndEditExecutable": false` + `"forceCodeSigning": false` 跳过签名（本来也没有证书）。

3. **`.env` 不进包 → API Key 丢失**
   `.env` 含密钥不适合塞 exe，但桌面版又必须知道网关地址。方案：`.env` 作为 `extraResources` 打进去，首次运行复制到 `%APPDATA%\PMAgent\config.json`，之后用户改那个文件即可。

4. **默认值必须与打包版一致**
   源码 `config.py` 里 `EMBED_MODEL` 默认值曾是 `bge-small-zh`（512 维），而 `store_pg.VECTOR_DIM` 是 1024。桌面版没有 `.env` 覆盖，直接维度不匹配。现在两处已对齐到 `bge-m3` / 1024，`SEARCH_ENGINE` 默认也改回 `360`。

5. **userData 目录名不一致**
   开发模式用 `package.json` 的 `name`（`pm-agent-desktop`），打包后用 `productName`（`PMAgent`），配置散落两处。用 `app.setName('PMAgent')` 固定。

6. **`PM_DATA_HOME` 拼出 `data/data/`**
   Electron 传的是 data 根目录，源码里又默认拼了 `data/` 前缀。加 `PM_DESKTOP=1` 标记区分两种模式。

## 当前限制

**Python 和 PostgreSQL 仍需本机已安装**。exe 里只有前端和 Python 源码，没有解释器和数据库。

要做到真正的「换台电脑双击就能用」，还需要：

| 组件 | 做法 | 体积代价 |
| --- | --- | --- |
| Python | 把 embeddable Python + 依赖放进 `resources/python/` | +1.5GB（torch 占大头） |
| PostgreSQL | 打包便携版 PG + 预建数据目录 | +200MB |
| 或改用 SQLite | 放弃 pgvector 语义检索 | 0 |

**去掉 torch 能立省 1.3GB**：`app/embed.py` 降级为纯关键词模式，语义检索功能关闭，但核心流程（追问/PRD/方案/落地）完全不受影响。

要不要做这一步，取决于你给谁用。自己用现在这样就够了；要发给别人就得补。

