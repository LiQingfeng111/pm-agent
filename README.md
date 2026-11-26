# PM Agent · 产品经理智能体

> 你说一句「做个自动翻译 Agent」，它像产品经理一样追问细节 → 出 PRD → 画工作流 + 给技术选型 → 陪你迭代 → 最后交落地任务包。

**状态**：个人可用工具（非生产级产品）。核心流程完整，但**没有鉴权、没有多用户隔离**，只适合本机运行。
详细评估见 [ASSESSMENT.md](ASSESSMENT.md)。

**技术栈**：React 18 + TypeScript + Vite · FastAPI · PostgreSQL 16 + pgvector
---

## 1. 它到底替你做什么

| 阶段 | 它做什么 | 你能看到什么 |
| --- | --- | --- |
| ① 需求澄清 | 扮演产品经理，一次问最多 3 个「不懂技术也能答」的选择题；每个术语都带括号解释 | 追问卡、8 维需求清晰度进度条、已确认/待确认槽位表 |
| ② PRD 成稿 | 把澄清结论写成 PRD（背景、目标用户、MVP 功能、Agent 设计、数据契约、指标、风险） | PRD 面板，可切换历史版本，可导出 Markdown |
| ③ 方案与选型 | 先联网查同行做法，再画工作流图（泳道 + 数据流），每层技术给 2-3 个候选并标贴合度 | SVG 工作流图（点节点看说明）、选型对比卡片、分期计划、参考来源 |
| ④ 对齐迭代 | 判断你是「认可」还是「要改」；你口头点名的技术（如「前端用 Vue」）直接覆盖勾选 | 每轮调整存成新版本，可回看历史 |
| ⑤ 落地执行 | 拆里程碑、任务（角色/人天/依赖）、接口契约、能跑的代码骨架、验收清单 | 落地包面板 + 已落盘的 Markdown / 代码文件 |

**话题冲突保护**：中途从「文档翻译」跳到「工单分诊」，它不会静默覆盖旧需求，而是先停下问你是「换方向」还是「补充」。

---

## 2. 快速开始

```powershell
cd pm-agent
.\scripts\start.ps1      # 会自动拉起 PostgreSQL + 检查前端产物 + 起后端
```

打开 <http://127.0.0.1:8765>。

已有环境：本机 PostgreSQL 16.4 免安装版在 `E:\pgsql`，数据目录 `E:\pgdata`，端口 **5433**（避开 WSL 占用的 5432）。

### 分步启动

```powershell
.\scripts\start-pg.ps1        # 只起数据库
.\scripts\dev-web.ps1         # 前端开发模式（热更新，5173 端口，API 代理到 8765）
.\scripts\start.ps1           # 生产模式（FastAPI 直接托管构建产物）
```

### 依赖

```powershell
E:\anaconda\python.exe -m pip install fastapi "uvicorn[standard]" httpx python-dotenv "psycopg[binary,pool]"
cd webapp; npm install
```

---

## 3. 配置（.env）

```ini
# ---- LLM：任何 OpenAI 兼容网关 ----
PM_LLM_BASE_URL=http://127.0.0.1:18326/v1
PM_LLM_API_KEY=sk-xxxx
PM_LLM_MODEL=lobsterai/deepseek-flash
PM_LLM_FALLBACK_MODEL=lobsterai/qwen3.8-max
PM_LLM_TEMPERATURE=0.4
PM_LLM_TIMEOUT=180

# ---- 服务 ----
PM_HOST=127.0.0.1
PM_PORT=8765

# ---- PostgreSQL ----
PM_PG_HOST=127.0.0.1
PM_PG_PORT=5433
PM_PG_DB=pmagent
PM_PG_USER=postgres
PM_PG_PASSWORD=pmagent_dev
PM_PG_POOL_MIN=1
PM_PG_POOL_MAX=8
PM_SEARCH_CACHE_TTL=3600

# ---- 联网检索：360 / bing / ddg（失败自动降级）----
PM_SEARCH_ENGINE=360
PM_SEARCH_TOP_K=5

# ---- GitHub（可选，配置后额度从 60/小时 提到 5000/小时，并解锁代码搜索）----
# PM_GITHUB_TOKEN=ghp_xxxxxxxx

# ---- pgvector / 向量化 ----
# 网关没有 /v1/embeddings，向量在本地算（模型从 ModelScope 下到 E:\models）
PM_EMBED_MODEL=E:\models\bge-m3
PM_EMBED_DEVICE=cpu
PM_EMBED_HF_ENDPOINT=https://hf-mirror.com
PM_EMBED_MIN_SCORE=0.50
```

---

## 4. 为什么是 PostgreSQL

不是「因为联网就要 PG」，而是这几件事 SQLite 扛不住：

| 需求 | SQLite 的问题 | PostgreSQL 的做法 |
| --- | --- | --- |
| 多轮长对话 + 版本快照并发写 | 单写锁，长事务期间其他写全等 | MVCC 并发读写，连接池 8 连接 |
| 检索结果复用 | 只能塞 JSON 文件或整表扫 | `search_cache` + `search_hits` 两表，`expires_at` 过期，`hit_count` 统计复用率 |
| 跨项目记忆检索 | 无索引，全表 LIKE | `pg_trgm` GIN 索引，`similarity()` 排序 |
| 产物按关键词回查 | 同上 | 消息体、标题、摘要都建 trgm 索引 |

**中文检索的坑**：PG 自带分词不含中文，`to_tsvector('simple', ...)` 会把整句中文当一个词。所以中文走 `pg_trgm` 的 trigram + `ILIKE` 子串匹配（GIN 索引同样支持），英文走全文索引。

表结构（`app/store_pg.py` 里 `SCHEMA`）：`projects` / `messages` / `versions` / `memories` / `search_cache` / `search_hits`。

**记忆单独建表**（原来是塞在 `projects.memory_json` 一个字段里），这样能去重、能跨项目检索、能按 `kind` 分类。

**已有数据已迁移**：旧 SQLite 的 3 个项目 / 29 条消息 / 6 个版本 / 13 条记忆全部导入，`PgStore.import_legacy_sqlite()` 可重跑。

---

## 4.1 pgvector：语义检索

### 装了什么

pgvector **0.8.7**（预编译包，`vector.dll` + `share/extension` 拷进 `E:\pgsql`，重启后 `CREATE EXTENSION vector` 生效）。

用 HNSW 索引（`vector_cosine_ops`），不是 IVFFlat：HNSW 不需要预先训练、增量插入不掉精度，适合这种持续写入的场景。

三张向量表：

| 表 | 存什么 | 用来做什么 |
| --- | --- | --- |
| `memory_vectors` | 每条记忆的向量 | 语义找「以前是不是聊过类似的事」 |
| `hit_vectors` | 每条抓取结果的向量 | 语义找「以前抓过的相关资料」，避免重复联网 |
| `project_vectors` | 项目核心需求的向量 | 判断「这轮说的是不是还在同一个产品上」 |

### 向量从哪来（关键）

**网关没有 embedding 接口**——实测 `/v1/embeddings` 对 `text-embedding-3-small`、`bge-m3`、`Qwen3-Embedding` 等十来个模型名全部 404，只有 chat 接口。所以向量在本地算：

- 模型：`BAAI/bge-m3`（**1024 维**、2.1GB、CPU 单条约 100-300ms）
- 下载：huggingface.co 不可达，hf-mirror 触发 429 限流，最终从 **ModelScope** 拿到权重，存在 `E:\models\bge-m3`
- 推理：不用 `sentence-transformers`（它强依赖 `datasets`，而本机 `huggingface_hub` 版本打架），直接 `transformers.AutoModel` + CLS 池化 + L2 归一化

**为什么从 bge-small-zh 换成 bge-m3**：小模型只有中文好，英文资料召回率低（相似度普遍 0.45-0.5）；m3 是多语言模型，实测：

| 测试 | bge-small-zh (512维) | bge-m3 (1024维) |
| --- | --- | --- |
| 中文查中文记忆 | 0.660 | **0.779** |
| 中文查英文资料 | 0.497 | **0.642** |
| 中文问句 ↔ 英文原句（跨语言） | — | **0.876** |

换模型后维度变了，`_migrate_vector_dim()` 会自动检测并重建向量表；然后必须跑一次全量重建：

```powershell
# 服务运行中时（推荐：模型常驻内存，另起进程会占两份内存且易崩）
Invoke-RestMethod -Method Post http://127.0.0.1:8765/api/vectors/reindex
```

### 一个真实的崩溃与修复

全量重建时服务进程反复段错误（`Exception code: 0xc0000005`, `Faulting module: c10.dll`）。

根因：`asyncio.to_thread` 会让多个请求**并发进入 torch 推理**，而 PyTorch 的 C++ 内核（c10.dll）不是线程安全的。修复：

- `_encode_sync` 加 `_infer_lock` 强制串行
- `torch.set_num_threads(1)`，避免内部并行与外部线程争抢
- `embed()` 分批（32 条/批）控峰值内存（本机 15.7GB 偏紧）
- reindex 接口加 `asyncio.Lock`，同一时刻只允许一个重建任务

修复后 10 并发语义查询全部 200，服务稳定。

### 实际效果

实测语义召回（`/api/search/semantic?q=翻译时术语必须统一`，bge-m3）：

```
0.779  核心诉求：批量翻译英文技术文档为中文，术语必须一致
0.779  硬性要求：同一术语在全文中译法一致
0.772  硬约束：同一文档全篇术语译法必须一致
```

话题漂移检测：同一项目先聊「英文文档翻译」，追问「客服团队每周 200 篇…」时相似度足够高不报警；改说「我想改成做客服工单自动分诊派单」时低于阈值，触发 `topic_conflict` 让模型确认。

**降级设计**：embedding 模型加载失败或 pgvector 未装时，所有语义方法返回空，检索自动退回 `pg_trgm` 关键词模式，主流程不中断。

### 相关接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/search/semantic?q=` | 同时语义检索记忆与历史抓取结果 |
| POST | `/api/vectors/reindex?project_id=` | 给记忆补向量 |

---

## 4.2 GitHub 检索（为什么单独开一条通道）

**先回答问题：原来的联网不搜 GitHub。** 实测中文查询在 360/Bing 上返回的全是 CSDN、掘金、知乎的二手文章，GitHub 一条都没有；即使写 `site:github.com`，搜索引擎也经常忽略这个限定。

而技术选型恰恰最该看真实仓库——star、最近更新时间、README 比二手博客有参考价值得多。所以加了 `app/github.py`，直连 GitHub 官方 API：

| 能力 | 说明 |
| --- | --- |
| `search_repos(query)` | 搜仓库，返回 star / 语言 / 更新时间 / 描述 |
| `search_code(query)` | 搜代码片段，**需要 token**，未鉴权时 GitHub 直接拒绝 |
| `readme(full_name)` | 取 README 纯文本，判断是否贴合项目 |
| `health_sync()` | 查剩余配额，给 `/api/health` 用 |

在 `deep_search` 里与普通搜索**并行**执行，GitHub 结果排在前面，喂给模型时带 `[GitHub]` 标记。

### 三个必须处理的坑

**1. GitHub 不认中文查询。** 仓库描述以英文为主，直接拿「术语一致的文档翻译」去搜，要么 0 结果，要么返回完全无关的高星仓库。所以做了词表映射：

```
「术语一致的文档翻译」→ translation translator document glossary terminology consistent
「AI 工单分诊 agent 开源」→ AI agent ticket triage
```

**2. 词越多结果越少。** GitHub 是多词 AND 语义，映射后只取前 3 个核心词。

**3. 必须设相关性闸门。** 按 star 排序会带出一堆「★379305 · 学编程」这类高星但无关的仓库。现在的规则是：仓库名/描述/topics 里命中词数要达到一半以上才收，否则丢弃。宁可返回 0 条交给普通搜索，也不塞噪音。

**限流**：未鉴权 60 次/小时（search API 更少，10 次/分钟）。触发后冷却 60 分钟不再请求，结果进内存缓存 30 分钟。想要更高额度在 `.env` 里配 `PM_GITHUB_TOKEN`（5000 次/小时，且能解锁代码搜索）。

**降级**：GitHub 不可用、被限流、或用中文且词表未命中时，一律返回空，检索自动退回 360/Bing，主流程不中断。

---

## 5. 前端为什么换 React

| | 原来（原生 JS） | 现在（React + TS + Vite） |
| --- | --- | --- |
| 状态管理 | 全局 `state` 对象 + 手动 `renderXxx()` | `useSession` hook + 单向数据流 |
| 消息渲染 | `innerHTML` 拼字符串，每处都要手动 `esc()` | JSX 自动转义，XSS 风险天然消掉 |
| 追问卡交互 | 每个气泡重新绑事件，容易丢 | 组件内 `useState`，天然隔离 |
| 文档渲染 | 自己写了个简易 markdown 解析器 | 结构化组件（`DocView`），表格/列表直接映射 |
| 类型安全 | 无 | 全量 TS 类型（`types.ts` 与后端 schema 对齐） |

开发时 `npm run dev` 走 5173 热更新，构建产物输出到 `../web`，由 FastAPI 直接托管，部署仍是单进程。

### 样式约定（踩过的坑）

**所有样式必须用 class 选择器，禁止 `#id`**。原生 JS 版用的是 `textarea#input` 这类 ID 选择器，迁到 React 后组件没有 id，输入框就完全失去样式、被 flex 压成一条 30px 的缝。

其他约定：
- `.side / .chat / .panel` 各自 `min-height: 0` + `overflow: hidden`，滚动只发生在其内部容器，外层永不滚动
- 首页（未选项目）走 `.app.no-project`，只留两列，不渲染右侧产物面板
- 工作流图必须缩放到容器内（最小 0.34），**不能只露出左边一截** —— 否则用户点「看工作流图」后看到的是一片空的，会以为按钮坏了

### 按钮"点了没反应"的三个真实原因

这类问题排查起来很费时间，记下来：

1. **面板在小屏被 `display:none`**（已修）。原来 `@media (max-width:900px)` 直接把 `.panel` 隐藏了，点「看工作流图」确实切了 tab，但面板不可见 → 看起来毫无反应。现在改成上下堆叠布局，600px 以下变成可收起的覆盖层。
2. **按钮在滚动区外**。长对话里消息累积到 6000+ 像素，「看工作流图」按钮在视口外。JS `.click()` 能触发，真实鼠标点不到。排查时要用 `Input.dispatchMouseEvent` 而不是 `element.click()`。
3. **图溢出被裁**。图宽固定 1156px 而容器只有 400-700px，填充率一度到 3.21 —— 只看得见左边三分之一。现在按容器宽度缩放。

**测试工具**（都在 `scripts/`）：
- `click_strict.mjs` — 用真实鼠标事件（CDP `Input.dispatchMouseEvent`）逐个点按钮，报告命中元素与 tab 变化
- `responsive_test.mjs` — 12 个宽度下检查面板可见性与图填充率
- `ui_test.mjs` — 欢迎页输入 → 自动建项目 → 首轮追问
- `sidebar_test.mjs` — 侧栏收起/展开、搜索过滤、历史跳转

```powershell
# 需要先用调试端口启动 Edge
& 'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe' `
  --headless=new --remote-debugging-port=9334 `
  --user-data-dir=<临时目录> "http://127.0.0.1:8765/#/p/<项目id>"
node scripts\click_strict.mjs 9334
node scripts\responsive_test.mjs 9334
```

### 页面结构

| 场景 | 布局 |
| --- | --- |
| 未选项目 | 侧栏 + 全宽对话入口（标题 + 示例按钮 + 输入框） |
| 已选项目 | 侧栏 + 对话流 + 右侧产物面板（工作流图 / 选型 / PRD / 落地包 / 文件） |

### 左侧对话历史栏

- **可收起**：点标题右侧 `‹` 收起成 56px 图标条（首字缩略图 + 阶段配色），点 `☰` 展开；状态存 `localStorage`
- **搜索过滤**：按标题和原始想法匹配，实时过滤；有内容时显示清除按钮
- **时间分组**：今天 / 昨天 / 本周 / 本月 / 更早，每组带条数
- **阶段色点**：澄清(灰) → PRD(蓝) → 方案(紫) → 对齐(橙) → 交付(绿)，一眼看出每条对话走到哪
- 窄屏（<900px）自动横排成顶部条，不再挤占对话宽度

**数据都在**：对话历史是 PostgreSQL 的 `projects` 表，`GET /api/projects` 按 `updated_at` 倒序返回。之前"历史找不到"是因为侧栏只有 232px 固定宽度、无搜索、19 个项目全堆在一起，不是数据丢了。

```powershell
# 直接查库确认
E:\pgsql\bin\psql.exe -h 127.0.0.1 -p 5433 -U postgres -d pmagent `
  -c "SELECT id, title, stage, updated_at FROM projects ORDER BY updated_at DESC LIMIT 10;"
```

---

## 6. 目录结构

```
pm-agent/
├─ app/                   # 后端
│  ├─ config.py           # 配置（含 PG 与检索）
│  ├─ store_pg.py         # PostgreSQL 存储层（含旧库迁移）
│  ├─ store.py            # 旧 SQLite 实现，保留作迁移参考
│  ├─ llm.py              # LLM 客户端：JSON 强约束 / 截断修复 / 模型回退
│  ├─ prompts.py          # 全部提示词
│  ├─ search.py           # 多引擎检索 + PG 缓存
│  ├─ engine.py           # 五阶段状态机
│  └─ main.py             # FastAPI + SSE
├─ webapp/                # 前端源码（React + TS）
│  ├─ src/
│  │  ├─ App.tsx          # 三栏布局与编排
│  │  ├─ useSession.ts    # 会话状态 + SSE 消费
│  │  ├─ api.ts           # 接口封装（含流式解析）
│  │  ├─ types.ts         # 与后端对齐的类型
│  │  └─ components/      # FlowGraph / QuestionCard / DocView / StackPanel …
│  └─ vite.config.ts      # 构建到 ../web，dev 代理 /api
├─ web/                   # 构建产物（FastAPI 托管）
├─ data/projects/<id>/    # 落盘的 PRD、方案、落地包、代码片段
└─ scripts/
   ├─ start.ps1           # 一键启动（PG → 前端 → 后端）
   ├─ start-pg.ps1        # 只起 PostgreSQL
   ├─ dev-web.ps1         # 前端热更新
   ├─ e2e_test.py         # 端到端
   └─ regression.py       # 回归（冲突保护 / 选型覆盖 / 落地包完整性）
```

---

## 7. API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/health` | 模型 / 联网 / PG 三项连通性 + 缓存统计 |
| GET/POST | `/api/projects` | 列表 / 新建 |
| GET | `/api/projects/{id}` | 详情（含消息与版本） |
| POST | `/api/projects/{id}/turn` | **SSE 事件流**：`status`/`message`/`state`/`note`/`files`/`error`/`end` |
| POST | `/api/projects/{id}/redirect` | 换方向，重置澄清 |
| PUT | `/api/projects/{id}/stack` | 保存选型 |
| GET | `/api/projects/{id}/version/{kind}/{v}` | 历史版本 |
| GET | `/api/projects/{id}/export/{kind}` | 导出 Markdown |
| GET | `/api/projects/{id}/files[/{name}]` | 列 / 读落盘文件 |
| GET | `/api/search/history?q=` | **PG 检索历史抓取结果**（trgm） |
| GET | `/api/memories?q=` | **PG 跨项目检索记忆** |

`turn` 的 `action`：`auto` / `gen_prd` / `gen_blueprint` / `execute` / `research`。

---

## 8. 测试

```powershell
E:\anaconda\python.exe scripts\test_vector.py    # pgvector：语义召回 / 话题漂移
E:\anaconda\python.exe scripts\regression.py     # 冲突保护 / 口述选型覆盖 / 落地包完整性
E:\anaconda\python.exe scripts\e2e_test.py       # 全流程
```

实测一次完整流程 2-4 分钟，产出 13 节点工作流图、6 层选型、14 条任务、8 个接口、3 段代码骨架、8 个落盘文件。

---

## 9. 已知取舍

- **单次输出上限**：推理型模型会先耗 reasoning token，`max_tokens` 太小会导致正文为空。`llm.py` 里设了 `MIN_JSON_TOKENS=1200` 下限，并把方案拆成「图 + 选型」、落地拆成「任务 + 代码」两次调用。
- **模型会挂**：`lobsterai/*` 系列曾整批 502，现在主模型 `trae/deepseek-v4.1-flash`、回退 `trae/DeepSeek-V4-Flash`。网关的可用性会变，换模型只需改 `.env` 两行。
- **向量模型是 bge-m3**：1024 维多语言，中英文都能用；代价是首次加载约 4 秒、常驻内存约 2.2GB。
- **检索是抓取式**：360/Bing 页面结构变化会导致解析失效，自动降级到下一个引擎；全失败不阻塞主流程。
- **话题冲突靠模型判断 + 向量佐证**：向量相似度只作为提示注入，最终判定仍由模型给，界面有「换方向」按钮兜底。
- **数据库是本地免安装版**：`E:\pgsql`（程序）+ `E:\pgdata`（数据），没注册成 Windows 服务，重启机器后跑一次 `start-pg.ps1`。
- **环境坑已修**：`torchvision` 曾与 `torch` 版本不匹配（`operator torchvision::nms does not exist`），已对齐为 torch 2.11+cu128 / torchvision 0.26（`--no-deps` 装，避免拉低 torch）。
- **单机单用户**：没有鉴权，只监听 127.0.0.1，不要直接暴露公网。
