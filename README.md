# PM Agent · 产品经理智能体

一个本地运行的 AI 产品经理。你把模糊的产品想法说给它，它会像产品经理一样追问细节，然后交付 PRD、工作流图、技术选型和可执行的落地任务包。

**它解决的问题**：从「我想做个 AI 客服」到「一份研发能直接开工的方案」，中间通常要经历需求澄清、写 PRD、架构设计、技术选型、任务拆解五个环节，耗时几天到几周。这个工具把这段过程压缩到一次对话里。

![首页](docs/images/01-home.jpg)

---

## 目录

- [它能做什么](#它能做什么)
- [界面预览](#界面预览)
- [快速开始](#快速开始)
- [配置说明](#配置说明)
- [工作原理](#工作原理)
- [HTTP API](#http-api)
- [项目结构](#项目结构)
- [已知限制](#已知限制)
- [常见问题](#常见问题)

> **想看完整的架构与 Agent Loop？** 见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)，
> 内含主流程图（Mermaid）、4 个循环的退出条件、19 条自检规则、各环节技术选型与失败降级策略。

---

## 它能做什么

### 五阶段工作流

工具把产品从想法到落地拆成五个阶段，每个阶段的产出物都能直接拿走用。

| 阶段 | 产出 | 说明 |
| --- | --- | --- |
| 1. 需求澄清 | 8 维需求画像 | 每轮最多问 3 个选择题，每个术语都带括号解释 |
| 2. PRD | 结构化产品需求文档 | 背景、问题陈述、目标用户、MVP 功能、Agent 设计、数据契约、指标、风险 |
| 3. 方案设计 | 泳道工作流图 + 技术选型对比 | 先联网调研同类产品，再给每层 2-3 个候选并标注贴合度 |
| 4. 对齐 | 可执行的技术栈 | 用户可以直接说「前端用 Vue」，会覆盖页面上的勾选 |
| 5. 落地 | 任务包 | 里程碑、任务拆解（角色/人天/依赖）、接口契约、代码骨架、验收清单 |

### 三个关键设计

**提问不带黑话**

每个问题都解释「为什么要问这个」，每个专业术语都带括号说明。例如：

> 你现在是怎么翻的？注意是「慢，术语前后不统一」，还是「格式每次都要手工修」，三种问题的解法完全不同。
>
> 💡 术语表就是一张「英文词 → 规定中文译法」的对照清单。有它，机器照着翻就不会一个词翻出三种说法。

**换话题不会丢需求**

对话进行到一半突然说「其实我想做工单分诊」，工具会停下来问你是「换方向」还是「在原需求上补充」，而不是静默把前面的需求覆盖掉。除了提示词约束，还会用向量相似度做二次校验。

**口头拍板会真的生效**

你说「前端就用 Vue 3」，它会覆盖页面上原本勾选的 React，并在回复里明确告诉你改了什么。不需要手动去点选型面板。

---

## 界面预览

### 需求澄清

左边是追问卡（含「为什么问」和术语解释）和需求清晰度槽位表，右边同步显示产出。问和答的每一轮都会更新右侧内容。

![需求澄清](docs/images/02-discovery.jpg)

### 工作流图与技术选型

左侧泳道按「入口层 / 编排层 / 能力层 / 数据层」分层，节点可点击查看具体职责。下方是分期计划。再往下是联网检索到的真实 GitHub 仓库，带 star 数和更新时间。

![工作流图](docs/images/03-workflow.jpg)

每层技术给 3 个候选，标注贴合度分数（0-100）、选择理由和代价。点选即可替换，保存后会同步回对话。

![技术选型](docs/images/04-stack.jpg)

### PRD 文档

结构化输出，支持历史版本切换（v1/v2/v3…）和导出 Markdown。

![PRD](docs/images/05-prd.jpg)

### 落地任务包

里程碑按周切分，任务拆解带角色、人天估算和前置依赖，可直接导入项目管理工具。

![落地包](docs/images/06-exec.jpg)

### 交付文件

所有产出自动落盘为 Markdown 和代码文件，可直接下载使用。

![交付文件](docs/images/07-files.jpg)

---

## 快速开始

### 前置要求

| 依赖 | 版本 | 是否必需 |
| --- | --- | --- |
| Python | 3.10+ | 必需 |
| PostgreSQL | 14+ | 必需 |
| pgvector | 0.7+ | 可选（语义检索） |
| Node.js | 18+ | 仅前端开发需要 |
| 大模型 API | 任意 OpenAI 兼容网关 | 必需 |

### 最简启动（Docker）

```bash
# 1. 启动 PostgreSQL（已自带 pgvector）
docker run -d --name pm-pg -p 5433:5432 \
  -e POSTGRES_PASSWORD=你的密码 \
  pgvector/pgvector:pg16

# 2. 安装 Python 依赖
pip install fastapi "uvicorn[standard]" httpx python-dotenv "psycopg[binary,pool]"

# 3. 配置
cp .env.example .env
# 编辑 .env，至少填 PM_LLM_API_KEY 和 PM_PG_PASSWORD

# 4. 构建前端（首次或修改前端后）
cd webapp && npm install && npm run build && cd ..

# 5. 启动
python -m uvicorn app.main:app --host 127.0.0.1 --port 8765
```

打开 http://127.0.0.1:8765

### 前端开发模式

```bash
cd webapp
npm run dev      # 5173 端口，热更新，API 代理到 8765
```

### Windows 一键脚本

```powershell
.\scripts\start.ps1        # 自动检查图形界面 + 数据库 + 后端
.\scripts\dev-web.ps1      # 前端热更新
```

---

## 配置说明

完整配置项见 [.env.example](.env.example)，每项都有注释。核心几项：

```ini
# 大模型（必填）
PM_LLM_BASE_URL=https://api.deepseek.com/v1
PM_LLM_API_KEY=sk-xxx
PM_LLM_MODEL=deepseek-chat

# 数据库（必填）
PM_PG_HOST=127.0.0.1
PM_PG_PORT=5433
PM_PG_PASSWORD=your-password
```

### 支持哪些模型服务商

只要兼容 OpenAI 协议即可。常见地址：

| 服务商 | BASE_URL |
| --- | --- |
| DeepSeek | `https://api.deepseek.com/v1` |
| 阿里通义 | `https://dashscope.aliyuncs.com/compatible-mode/v1` |
| 月之暗面 | `https://api.moonshot.cn/v1` |
| 智谱 GLM | `https://open.bigmodel.cn/api/paas/v4` |
| OpenRouter | `https://openrouter.ai/api/v1` |
| 本地 Ollama | `http://127.0.0.1:11434/v1` |
| 本地 vLLM | `http://127.0.0.1:8000/v1` |

### 语义检索可以关闭

默认会在本地加载 `bge-m3` 模型（2.2GB）做向量检索。如果不想装 torch 和模型，把下面这项留空即可：

```ini
PM_EMBED_MODEL=
```

关闭后自动退回关键词检索，**核心流程（追问 / PRD / 方案 / 落地）完全不受影响**。

---

## 工作原理

### 数据流

```
用户输入
   ↓
[澄清] 模型分析 → 8 维槽位 → 判断是否够清晰
   ↓
[PRD] 槽位 + 全量历史 + 行业基准 → 结构化需求文档 → 存为 v1
   ↓
[方案] 联网检索 + 向量复用 → 泳道图 + 技术选型 → 存为 v1
   ↓
[对齐] 判断认可/要改 → 口述选型覆盖
   ↓
[落地] 里程碑 + 任务 + 接口 + 代码骨架
   ↓
[自检] 19 条规则查硬伤 → 有阻塞则自动带问题重生成
   ↓
[评审] 独立模型查语义矛盾 → 落盘为文件
```

### 质量保障机制

这是本项目区别于"让大模型直接写 PRD"的地方：

| 机制 | 实现 | 作用 |
| --- | --- | --- |
| **分层上下文** | `app/context.py` | 落地阶段必传数据契约与非目标，避免接口与实体对不上 |
| **全量历史** | `context.full_history()` | 每个阶段都能看到完整对话，不再丢失用户约束 |
| **规则自检** | `app/verify.py`（19 条） | 确定性检查，同输入必同输出，可进 CI |
| **语义匹配** | bge-m3 + pgvector | 功能名「术语表管理」能对上接口 `/api/glossaries` |
| **自动修正** | `EXEC_FIX_SYSTEM` | 自检发现阻塞项时，带问题重生成一次 |
| **交叉评审** | `app/review.py` | 独立模型查指标冲突、架构不匹配等语义问题 |

**实测效果**：改造前生成的落地包平均有 2-4 处阻塞（P0 功能无对应接口/任务），
改造后为 0 处，且任务数从 14 增至 16、接口数从 8 增至 10 —— 补的是真缺的部分。

### 技术栈

| 层 | 选型 | 理由 |
| --- | --- | --- |
| 前端 | React 18 + TypeScript + Vite | 状态流清晰，类型与后端 schema 对齐 |
| 后端 | FastAPI | 原生异步，SSE 流式输出简单 |
| 存储 | PostgreSQL 16 | 需要 JSONB、全文索引、向量索引同时存在 |
| 向量 | pgvector + bge-m3 | 语义检索历史记忆与资料 |
| 检索 | 360 / Bing / DuckDuckGo | 网页检索，失败自动降级 |
| 仓库检索 | GitHub API | 技术选型时看真实仓库而非二手文章 |

### 为什么用 PostgreSQL

对话、版本快照、检索缓存、记忆、向量这五类数据都需要索引和并发读写：

- `projects` / `messages` / `versions`：对话与版本
- `memories`：长期记忆，单独建表以便去重和跨项目检索
- `search_cache` / `search_hits`：检索结果缓存，避免重复抓取
- `memory_vectors` / `hit_vectors` / `project_vectors`：pgvector 向量表

中文检索用 `pg_trgm` 的 GIN 索引（PG 自带分词不含中文），向量检索用 HNSW 索引。

### 流式输出

后端用 SSE 推送事件，前端边收边渲染，不需要等整轮生成完：

```
status  → 当前在做什么（"正在画工作流图…"）
message → 一条完整消息（追问卡 / PRD / 方案 / 落地包）
state   → 项目状态变更（阶段、完成度）
note    → 提示与快捷操作
files   → 已落盘的文件列表
error   → 错误
```

---

## HTTP API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/health` | 模型 / 数据库 / 检索 / 向量 四项连通性 |
| GET | `/api/stats` | 项目数、消息数、向量条数等概览 |
| GET | `/api/projects` | 项目列表 |
| POST | `/api/projects` | 新建项目 |
| GET | `/api/projects/{id}` | 项目详情（含全部消息与版本） |
| POST | `/api/projects/{id}/turn` | **对话流（SSE）** |
| POST | `/api/projects/{id}/redirect` | 换方向，重置澄清 |
| PUT | `/api/projects/{id}/stack` | 保存技术选型 |
| GET | `/api/projects/{id}/version/{kind}/{v}` | 取历史版本 |
| GET | `/api/projects/{id}/export/{kind}` | 导出 Markdown |
| GET | `/api/projects/{id}/files` | 列出落盘文件 |
| GET | `/api/search/semantic?q=` | 语义检索记忆与历史资料 |
| GET | `/api/memories?q=` | 跨项目检索长期记忆 |
| POST | `/api/vectors/reindex` | 重建向量索引 |

`turn` 的 `action` 参数：`auto`（按阶段自动路由）、`gen_prd`、`gen_blueprint`、`execute`、`research`。

---

## 项目结构

```
pm-agent/
├─ app/                    后端
│  ├─ config.py            配置（支持 .env / 环境变量）
│  ├─ store_pg.py          PostgreSQL 存储层（业务表 + 向量表）
│  ├─ engine.py            五阶段状态机，输出事件流
│  ├─ prompts.py           全部提示词与 JSON 契约
│  ├─ llm.py               模型客户端（JSON 约束 / 截断修复 / 回退）
│  ├─ search.py            多引擎网页检索 + PG 缓存
│  ├─ github.py            GitHub API 检索
│  ├─ embed.py             本地向量化（bge-m3）
│  ├─ vector_service.py    语义检索服务
│  └─ main.py              FastAPI 路由 + SSE
├─ webapp/                 前端源码（React + TS）
│  └─ src/
│     ├─ App.tsx           三栏布局与编排
│     ├─ useSession.ts     会话状态 + SSE 消费
│     ├─ api.ts            接口封装与流式解析
│     ├─ types.ts          与后端对齐的类型定义
│     └─ components/       10 个组件
├─ web/                    前端构建产物（后端直接托管）
├─ desktop/                Electron 桌面版
├─ docs/images/            README 截图
├─ scripts/                启动、测试、截图工具
├─ data/projects/<id>/     产出的 Markdown 与代码文件
└─ .env.example            配置模板
```

---

## 已知限制

**这是个人工具，不是生产级产品。**

| 限制 | 说明 |
| --- | --- |
| 无鉴权 | 任何能访问端口的人都能读写所有项目 |
| 无多用户隔离 | 所有对话在同一数据池 |
| 单机运行 | 未做并发优化，不适合多人同时使用 |
| 网页检索依赖 HTML 解析 | 搜索引擎改版会导致失效，会自动降级但可能返回空 |
| 模型输出长度限制 | 推理型模型 token 预算过小会导致正文为空，代码里设了下限保护 |
| 向量模型 2.2GB | 完全为了语义检索；关闭后功能不受影响但会失去记忆语义召回 |

---

## 常见问题

**Q：必须用 PostgreSQL 吗？SQLite 不行吗？**

不行。需要同时用到 JSONB、trigram 全文索引和 HNSW 向量索引，SQLite 三者都没有。

**Q：必须装 pgvector 吗？**

不必需。不装的话 `CREATE EXTENSION vector` 会失败，程序自动关闭语义检索，其余功能正常。

**Q：向量模型下载不下来怎么办？**

huggingface.co 在国内常不可达，hf-mirror.com 可能限流。建议从 [ModelScope](https://modelscope.cn/models/BAAI/bge-m3) 下载，然后配置本地路径。

**Q：换模型后向量报错说维度不匹配？**

向量维度由 `app/store_pg.py` 的 `VECTOR_DIM` 决定（默认 1024，对应 bge-m3）。换模型时需要同步改这个值，然后调用 `POST /api/vectors/reindex` 重建。

**Q：一次完整流程要多久？**

实测 2-4 分钟（取决于模型响应速度），产出约 12 节点工作流图、6 层技术选型、14 条任务、8 个接口、3 段代码骨架、8 个落盘文件。

---

## 测试

```bash
# 业务回归：话题冲突保护、口述选型覆盖、落地包完整性
python scripts/regression.py

# 向量能力：语义召回、话题漂移检测
python scripts/test_vector.py

# 端到端：完整跑一遍五阶段
python scripts/e2e_test.py
```

前端界面测试需要 Edge 调试端口：

```bash
node scripts/capture_screenshots.mjs 9340 <项目ID>   # 重新生成 README 截图
node scripts/responsive_test.mjs 9340                # 12 个宽度下的布局检查
```

---

## License

MIT
