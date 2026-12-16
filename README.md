# PM Agent · 产品经理智能体

[![Python](https://img.shields.io/badge/python-3.10+-blue)](https://www.python.org/)
[![React](https://img.shields.io/badge/react-18-61dafb)](https://react.dev/)
[![PostgreSQL](https://img.shields.io/badge/postgresql-16-336791)](https://www.postgresql.org/)
[![pgvector](https://img.shields.io/badge/pgvector-0.8.7-4a90d9?style=flat)](https://github.com/pgvector/pgvector)
[![License](https://img.shields.io/badge/license-MIT-green)](LICENSE)

> 一个**对话驱动**的产品经理智能体：追问澄清 → PRD → 工作流与选型 → 对齐 → 落地任务包。

不是"让大模型写 PRD"。核心区别在于：**阶段切换、上下文组装、一致性校验全由代码控制，模型只负责每个阶段的措辞。**

**跑起来后打开** → http://127.0.0.1:8765
详见 [快速开始](#快速开始)。

---

## 界面一览

<table>
<tr>
<td width="50%">

**① 首页 · 对话即入口**

没有欢迎页堆砌。打开就是输入框，说一句话就开始澄清。
下面列出 6 个常见场景，点一下直接进入。

![首页：左侧历史列表 + 中间标题与输入框](docs/images/01-home.jpg)

</td>
<td width="50%">

**② 需求澄清**

每轮最多 3 个问题，每个问题带「为什么这么问」和术语的直白解释。
右侧同步显示已确认的 8 个维度，看着它从 0% 涨到 74%。

![需求澄清：追问卡 + 选项 + 槽位表 + 右侧 PRD](docs/images/02-discovery.jpg)

</td>
</tr>
<tr>
<td>

**③ 工作流图**

左侧泳道按「入口层 / 编排层 / 能力层 / 数据层」分层，
节点可点击查看职责。下方是分期计划，再往下是联网检索到的真实 GitHub 仓库。

![工作流图：泳道分层 + 分期计划 + 参考来源](docs/images/03-workflow.jpg)

</td>
<td>

**④ 技术选型**

每层给 3 个候选，标注贴合度分数、选择理由和代价。
点选即可替换，保存后同步回对话。

![技术选型：3 候选对比 + 贴合度 + 代价说明](docs/images/04-stack.jpg)

</td>
</tr>
<tr>
<td>

**⑤ PRD 文档**

15 个字段的结构化文档，支持历史版本切换和导出 Markdown。

![PRD 文档：版本切换 + 结构化章节](docs/images/05-prd.jpg)

</td>
<td>

**⑥ 落地任务包**

里程碑按周切分，任务带角色、人天、前置依赖，
附接口契约和可跑的代码骨架。

![落地包：里程碑表 + 任务拆解表](docs/images/06-exec.jpg)

</td>
</tr>
<tr>
<td>

**⑦ 交付文件**

所有产出自动落盘为 Markdown 和代码文件，可直接下载。

![交付文件列表](docs/images/07-files.jpg)

</td>
<td>

**⑧ 架构页 · 内置流程审查**

不用翻文档。界面上直接看主流程图、4 个循环的退出条件、
技术栈选型理由、22 条自检规则。

![架构页：主流程图 + 图例 + 实时状态](docs/images/08-arch-flow.jpg)

</td>
</tr>
</table>

> **追问卡细节**：每题都有「✎ 自己填」可选自定义答案；底部提交键随滚动常驻，
> 已答几题一目了然。

![追问卡：每题带自己填选项 + 底部常驻提交键](docs/images/12-question-ui.jpg)

---

## 架构总览

### 和基线比：一句话 LLM 对话 vs PM Agent

![基线对比：上带是一次性 LLM 对话（红），下带是 PM Agent（绿）。五阶段流程对齐，含 Hybrid RAG、pgvector、全量历史、交叉评审四个能力面板，以及上下文隔离 / 覆盖旧数字 / RRF 融合三个改动徽章](docs/images/baseline-vs-ours.png)

上带是「一句话让模型想一个产品」的基线做法；下带是本项目。两带逐列对齐，
同一列是同一种角色。差异集中在四处：

| 维度 | 基线的做法 | 本项目的做法 |
|---|---|---|
| 需求澄清 | 一次 prompt 直接生成 | 逐轮追问，缺什么问什么，**最多 3 个候选 + 你自己填** |
| 质量把关 | 模型自己说「我觉得行」 | **22 条确定性规则**（同输入必同输出）+ 独立模型交叉评审 |
| 检索 | 无 / 临时拼上下文 | **语义 + 关键词双路召回 → RRF 融合**，pgvector + bge-m3 |
| 上下文 | 一锤子买卖 | 全量历史（30k 预算）+ 分层摘要，**不丢用户约束** |
| 可审查性 | 只有一个答案 | **完整 JSONL 轨迹**，每次调用的 prompt 和输出都能翻 |

### 一张图看完整个系统

![架构图：用户 → FastAPI（SSE 流式）→ 五阶段状态机（编排层）→ 能力层（LLM + 检索）→ 质量保障（规则 22 条 + 交叉评审）→ 存储（PostgreSQL + pgvector）→ 产出（PRD / 方案 / 落地包 / 代码）。实线是流程流转，虚线是数据依赖，菱形是判定点](docs/images/architecture.png)

> 下面还有 Mermaid 版本（GitHub 上会渲染成可交互的图）。
> 完整说明见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

```mermaid
flowchart LR
    subgraph L1["入口"]
        direction TB
        U["用户输入<br/>一句话想法"]
        API["FastAPI<br/>POST /turn"]
        U --> API
    end

    subgraph L2["编排 · 五阶段状态机"]
        direction TB
        R{"当前<br/>stage?"}
        S1["① 澄清<br/>8 维槽位"]
        S2["② PRD<br/>15 字段"]
        S3["③ 方案<br/>图 + 选型"]
        S4["④ 对齐<br/>确认/改"]
        S5["⑤ 落地包<br/>任务+接口+代码"]
        R -->|discovery| S1
        R -->|prd| S2
        R -->|blueprint| S3
        R -->|aligned| S4
        R -->|done| S5
        S1 -->|ready| S2
        S2 -->|认可| S3
        S3 --> S4
        S4 -->|aligned| S5
        S5 -->|要改| S3
    end

    subgraph L3["能力层 · 按阶段调用"]
        direction TB
        C1["LLM 分析需求<br/>+ 生成追问"]
        C2["检索行业基准<br/>+ LLM 生成 PRD"]
        C3["向量复用 + 网页 + GitHub<br/>LLM-1 画图 / LLM-2 选型"]
        C4["LLM 判断用户在<br/>认可还是要改"]
        C5["LLM-1 任务拆解<br/>LLM-2 接口+代码"]
        C1 --> C2 --> C3 --> C4 --> C5
    end

    subgraph L4["质量保障 · 落地阶段专属"]
        direction TB
        V1{"规则自检<br/>22 条"}
        V2["LLM-3 带问题重生成<br/>最多 2 轮"]
        V3["LLM-4 交叉评审<br/>查语义矛盾"]
        V1 -->|有阻塞| V2
        V2 -->|重检| V1
        V1 -->|通过| V3
    end

    subgraph L5["存储 · PostgreSQL 16"]
        direction TB
        P1["projects / messages<br/>versions"]
        P2["memories<br/>长期记忆"]
        P3["search_cache / search_hits<br/>检索缓存"]
        P4["pgvector 1024 维<br/>3 张向量表"]
    end

    subgraph L6["产出"]
        direction TB
        O1["PRD.md"]
        O2["方案与选型.md"]
        O3["落地包.md"]
        O4["代码骨架"]
    end

    API --> R
    S1 -.-> C1
    S2 -.-> C2
    S3 -.-> C3
    S4 -.-> C4
    S5 -.-> C5
    C2 -.->|读基准| P3
    C3 -.->|语义复用| P4
    C5 --> V1
    V3 --> O1
    V3 --> O2
    V3 --> O3
    V3 --> O4

    S1 -.->|读写| P1
    S1 -.->|存约束| P2
```

### 每一部分用什么技术

| 环节 | 技术 | 为什么选它 | 失败时怎么办 |
| --- | --- | --- | --- |
| 前端 | React 18 + TypeScript + Vite | 状态流清晰；类型与后端 schema 对齐 | 构建产物在 `web/`，FastAPI 直接托管 |
| 接口层 | FastAPI + SSE | 原生异步；SSE 比 WebSocket 简单够用 | 断线后前端可重新拉 `/api/projects/{id}` |
| 模型调用 | OpenAI 兼容协议 | 换服务商只改 `.env` 三行 | 主模型失败切备用，都失败则报错给用户 |
| JSON 约束 | `response_format` + 自研解析器 | 部分网关不支持 json_mode | 解析器能修复截断、剥离围栏、找平衡括号 |
| 存储 | PostgreSQL 16 | 需要 JSONB + 全文索引 + 向量索引三者同时存在 | 连接失败则服务不可用（无降级） |
| 中文检索 | pg_trgm + GIN | PG 自带分词不含中文 | 退回 `ILIKE` 子串匹配 |
| 向量检索 | pgvector + HNSW | 需要语义找历史记忆与资料 | 扩展缺失则关闭语义，退回关键词 |
| 向量化 | bge-m3（本地） | 网关无 `/v1/embeddings` 接口 | 模型加载失败则关闭语义检索 |
| 网页检索 | 360 → Bing → DDG | 360 中文相关度最好，逐级降级 | 全失败不阻塞，方案改为纯经验判断 |
| 仓库检索 | GitHub REST API | 搜索引擎几乎不返回 GitHub | 限流则冷却 60 分钟 |
| 规则自检 | 纯 Python（22 条） | 确定性，同输入必同输出，可进 CI | 检查本身出错则跳过 |
| 语义匹配 | bge-m3 + 余弦相似度 | 功能名与接口路径字符串对不上 | 向量不可用则退回字符串匹配 |
| 交叉评审 | 独立 LLM 调用 | 查规则查不出的语义矛盾 | 失败则不返回评审结果，不阻塞 |

### Agent Loop 怎么写（核心）

四个循环，分布在特定位置。改造时要注意每个循环的退出条件，否则容易无限重试。

**循环 1：澄清 ↔ 追问（用户驱动）**

```python
# app/engine.py · stage_discovery
while not ready_for_prd:
    分析槽位()          # 8 个维度，看哪些还空着
    生成最多 3 个追问()  # 每题带选项 + 术语解释
    # ← 阻塞在这里，等用户回答
    更新槽位()
# 退出条件：8 个维度里 ≥6 个有明确答案
# 风险：用户一直含糊 → 永远出不了 PRD
# 缓解：界面有「直接生成 PRD」按钮，允许强制跳过
```

**循环 2：PRD 迭代（用户驱动，不自动循环）**

```python
# 每次迭代都要用户确认，避免模型自作主张
while pending_changes:
    重新生成_PRD()
    自检()
    存为新版本()        # v1 → v2 → v3，可回看
```

**循环 3：落地包自检重试（自动，最多 2 轮）**

```python
# app/engine.py · stage_execute
for attempt in range(2):
    plan, code = 生成落地包()
    report = 规则自检()          # 22 条，确定性
    if report.ok():
        break                    # 通过，继续交叉评审
    plan, code = 带问题重新生成(report.errors)
# 退出条件：report.ok() 或达到 2 轮上限
# 风险：模型反复犯同样的错 → 死循环
# 缓解：硬上限 2 轮；第二轮仍失败则保留结果并标注剩余问题
```

**循环 4：LLM 调用内部重试（底层，最多 3 次）**

```python
# app/llm.py · chat_json
for attempt in range(retries + 1):
    try:
        raw = 调用模型()
        if finish_reason == "length":
            token_budget *= 2       # 关键是翻倍重试，不是原样重试
            raise 截断
        return 解析(raw)
    except 解析失败 or 网络错误:
        if attempt < retries:
            sleep(0.5 * (attempt + 1))   # 退避
            continue
        raise
# 模型回退：主模型失败后切 PM_LLM_FALLBACK_MODEL
```

### 质量怎么保证

这是本项目区别于"让大模型直接写 PRD"的地方。

| 机制 | 实现 | 作用 |
| --- | --- | --- |
| **分层上下文** | `app/context.py` | 落地阶段必传数据契约与非目标，避免接口与实体对不上 |
| **全量历史** | `context.full_history()` | 每个阶段都能看到完整对话，不再丢失用户约束 |
| **规则自检** | `app/verify.py`（22 条） | 确定性检查，同输入必同输出，可进 CI |
| **语义匹配** | bge-m3 + pgvector | 功能名「术语表管理」能对上接口 `/api/glossaries` |
| **自动修正** | `EXEC_FIX_SYSTEM` | 自检发现阻塞项时，带问题重生成一次 |
| **交叉评审** | `app/review.py` | 独立模型查指标冲突、架构不匹配等语义问题 |

**实测效果**：改造前生成的落地包平均有 2-4 处阻塞（P0 功能无对应接口/任务），
改造后为 0 处，且任务数从 14 增至 16、接口数从 8 增至 10 —— 补的是真缺的部分。

---

## 快速开始

### 前置

| 依赖 | 版本 | 是否必需 |
| --- | --- | --- |
| Python | 3.10+ | 必需 |
| PostgreSQL | 14+ | 必需 |
| pgvector | 0.7+ | 可选（语义检索） |
| Node.js | 18+ | 仅前端开发需要 |
| 大模型 API | 任意 OpenAI 兼容网关 | 必需 |

### 三行命令

```bash
# 1. 装依赖
pip install fastapi "uvicorn[standard]" httpx python-dotenv "psycopg[binary,pool]"

# 2. 配环境（至少要填 PM_LLM_API_KEY 和 PM_PG_PASSWORD）
cp .env.example .env

# 3. 启动
python -m uvicorn app.main:app --host 127.0.0.1 --port 8765
```

### 起来之后打开哪个地址 ← **看这里**

```
http://127.0.0.1:8765
```

前端已构建好放在 `web/`，后端直接托管，**不需要单独起前端服务**。

只有改了前端代码后才需要：

```bash
cd webapp && npm install && npm run build   # 产物输出到 ../web
```

### 启动过程中会发生什么

1. 读取 `.env`，缺 `PM_LLM_API_KEY` 会在日志里警告
2. 连接 PostgreSQL，自动建 9 张表（6 业务 + 3 向量）
3. 尝试加载 pgvector，失败则关闭语义检索（不影响主流程）
4. 首次调用模型时才加载 bge-m3（约 4 秒，2.2GB）

### ⚠️ 强烈建议配置 GitHub Token

未配置 `PM_GITHUB_TOKEN` 时，GitHub 搜索 API 只有 **10 次/分钟**，
跑 2-3 个项目就会触发限流（冷却 60 分钟），技术选型环节会拿不到参考仓库。

配置后额度提升到 **30 次/分钟**（core 接口从 60/小时 → 5000/小时）：

```bash
# .env
PM_GITHUB_TOKEN=ghp_xxxxxxxx
```

去 https://github.com/settings/tokens 生成，只需勾选 `public_repo`（或留空权限）。
health 接口的 `github.search_remaining` 可以看剩余额度。

### 遇到问题

| 现象 | 原因 | 解决 |
| --- | --- | --- |
| `ModuleNotFoundError: No module named 'app'` | 不在项目根目录 | `cd` 到有 `app/` 的那一层 |
| `连接数据库失败` | PostgreSQL 没起 | `docker run -d -p 5433:5432 -e POSTGRES_PASSWORD=xxx pgvector/pgvector:pg16` |
| `LLM=False` | key 无效或网关地址错 | 检查 `.env` 的 `PM_LLM_BASE_URL` 和 `PM_LLM_API_KEY` |
| 回应很慢 / 卡住 | 模型网关超时 | 换模型，或调大 `PM_LLM_TIMEOUT` |
| 中文显示成方块 | 字体缺失 | 装思源黑体或微软雅黑 |

---

## 页面 / 接口清单

### 界面

| 位置 | 内容 |
| --- | --- |
| 左侧栏 | 对话历史（按更新时间倒序），可删除 |
| 中间 | 对话流：追问卡、PRD 卡、方案卡、落地包卡、检索结果 |
| 右侧 · 工作流 | 泳道流程图 + 分期计划 + 参考来源 |
| 右侧 · 选型 | 每层候选对比，可点选替换 |
| 右侧 · PRD | 结构化文档，版本切换，导出 Markdown |
| 右侧 · 落地包 | 里程碑 + 任务 + 接口 + 代码骨架 |
| 右侧 · 文件 | 已落盘的 Markdown 与代码 |
| 右侧 · 架构 | 流程图 + 循环说明 + 技术栈 + 自检规则 |

### 主要接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/health` | 模型 / 数据库 / 检索 / 向量四项连通性 |
| GET | `/api/projects` | 项目列表 |
| POST | `/api/projects` | 新建项目 |
| POST | `/api/projects/{id}/turn` | **对话流（SSE）** |
| POST | `/api/projects/{id}/redirect` | 换方向，重置澄清 |
| PUT | `/api/projects/{id}/stack` | 保存选型 |
| GET | `/api/projects/{id}/export/{kind}` | 导出 Markdown |
| GET | `/api/architecture` | 架构文档 + 运行时数据 |
| GET | `/api/search/semantic?q=` | 语义检索记忆与资料 |
| POST | `/api/vectors/reindex` | 重建向量索引 |

---

## 设计上几个关键决定

### 0. 为什么不是「问一句就给一份 PRD」

最直觉的基线做法是：用户说一句想法，模型一次生成 PRD。
这个项目做的**不是**这件事，四个关键差异：

| # | 创新点 | 基线的缺陷 | 本项目的做法 | 怎么验证它有用 |
|---|---|---|---|---|
| 1 | **澄清闭环** | 一句话出来的 PRD 全是猜的 | 逐轮追问 + 槽位回填，缺失项自动追问 | 3 轮澄清后 `completeness` 从 0 到 100% |
| 2 | **确定性自检** | 模型只能自己说「我觉得可以」 | 22 条纯 Python 规则，**输入一样输出必一样**，可进 CI | 38 个历史项目实测命中真问题，误报 0 |
| 3 | **双路检索 + RRF** | 无检索 / 只塞一段临时上下文 | 语义 + 关键词各自召回 → RRF 融合 → 按需外抓 | 90% 库内召回是外部拿不到的 |
| 4 | **可审查轨迹** | 只有一个黑盒答案 | 每次调用记 prompt / 输出 / 耗时，JSONL 可回放 | `PM_TRACE=1` 一条命令导全量报告 |

### 个人承担的部分

这个项目从第一行代码到上线版本全部由我完成：

- **架构设计**：五阶段状态机、上下文分层预算、SSE 流式链路
- **后端实现**：16 个 Python 模块 / 6600+ 行（FastAPI + PostgreSQL + pgvector + bge-m3）
- **前端实现**：18 个 TSX/TS 模块 / 2800+ 行（React + TypeScript + Vite）
- **质量体系**：22 条自检规则的编写与**误报清零**（每条规则上线前都跑遍 38 个历史项目）
- **数据层**：向量检索、RRF 融合、时效衰减、URL 去重、上下文隔离
- **工程化**：GitHub Actions CI（语法 + 单测 + tsc + 文档校验）、24 个提交的完整演进记录
- **踩坑与取舍**：每一条设计决定都有实测数据支撑，不是拍脑袋写的

几个能体现判断力的取舍：

- **话题漂移检测**：做了 A/B 测试，同主题 / 换主题的相似度区间重叠
  （区分度 −0.068，负的）→ 阈值调不准，直接**删掉这个功能**，不硬凑
- **指标自洽检查**：误报率做到 0 才上线，前后修了 8 个误报
  （「使用率不是准确率」「只交付 X 不是排除项」……）
- **mermaid 太重**：3.5MB vs 手绘 SVG 216KB，**砍掉 mermaid 依赖**
- **GitHub 检索排序**：按 star 排全是刷星仓库，改相关度排序

### 1. 上下文分层，不是全塞

落地阶段只收到 PRD 的部分字段，但**哪些字段必须全量传**是精心选的：

```python
# app/context.py · prd_for_exec
{
    "non_goals":     全量,   # 决定"不做什么"，漏了会生成多余功能
    "data_contract": 全量,   # 实体定义，漏了接口字段对不上
    "workflows":     全量,   # 端到端流程，漏了接口覆盖不全
    "mvp_features":  只 P0/P1，描述截断 120 字,  # 细节在契约里
}
```

**改造前只传了 4 个字段（不含契约和非目标），接口和实体对不上就是这么来的。**

同时有 token 预算控制（18K 字符），超了从低优先级开始丢。

### 2. 语义匹配的阈值是实测标定的

规则自检需要判断「P0 功能在接口里有没有覆盖」。字符串匹配不行 ——
「术语表管理」和 `POST /api/glossaries` 一个字都对不上。

改用向量余弦相似度后，实测了正负例分布：

```
正例（真对应）  0.653 ~ 0.799
负例（不该对应）0.418 ~ 0.565
────────────────────────────
取 0.60 作为分界
```

这个阈值不是拍脑袋，是量出来的。

### 3. 全量历史的预算控制

历史全量传，但总长超 30K 字符时：
- **永远保留**第一条（用户原始需求）
- **永远保留**最后 3 条（当前状态）
- 中间从近到远填充，装不下的省略并标注「中间省略 N 条」

不筛选内容，只控长度 —— 因为筛选会丢掉「我们是给客服用的」这种关键上下文。

### 4. 自检用规则，不用模型

`app/verify.py` 是纯 Python，22 条规则，零模型依赖。

好处：
- 同输入必同输出，可进 CI
- 每条问题能精确指向位置
- 不会产生幻觉

模型能干的事放在 `app/review.py`（交叉评审），只作提示不阻塞交付。

#### 22 条规则分布

| 组 | 条数 | 覆盖 |
|---|---|---|
| `PRD-001~006` | 6 | 完整性：功能有无、优先级、指标测法、数据契约、非目标 |
| `PRD-007~012` | 6 | **自洽性**：指标之间算不算得通（见下） |
| `CON-001~006` | 6 | PRD 与落地包的一致性（功能↔接口、实体↔接口） |
| `EXEC-001~004` | 4 | 落地包内部（任务→接口→代码→验收的引用完整性） |

#### PRD 自洽性检查在生成后立刻跑，不等落地阶段

这一类问题是实测中最常见的硬伤 —— PRD 每一条单看都合理，
**放在一起算就矛盾**。交叉评审能抓到，但那是落地阶段，
PRD 早定稿了，改起来成本高。

所以改成 PRD 一生成就查（`verify.check_prd_only()`）：

| 规则 | 查什么 | 真实案例 |
|---|---|---|
| `PRD-007` | 逐题准确率能否支撑整份通过率<br/>`上限 = 准确率^题数` | 逐题 90%，却要求一份 10 题整份通过率 70%<br/>→ `0.9^10 = 34.9%`，做不到 |
| `PRD-008` | 单件耗时 vs 整份耗时 | 单题 60 秒，整份只给 20 秒 |
| `PRD-009` | P0 功能是否落进非目标范围 | 非目标写「不做主观题评分」，P0 却有「作文自动打分」 |
| `PRD-010` | 日均处理量 × 单件耗时 vs 一个班次 | 500 张 × 45 秒 = 6.25 小时（可行） |
| `PRD-011` | 占用率低到不合理，两者可能不同口径 | 300 单 × 10 秒 = 0.8 小时 |
| `PRD-012` | **基线侧**是否自洽 | 现状 260 张 × 160 秒 = 11.6 小时，一个 8 小时班次装不下<br/>→ 说明「日均 260」和「单张 160 秒」不是同一口径 |

`PRD-012` 值得单独说：目标侧算通了不代表基线侧合理。
实测处方审核项目里，目标侧 500×45s=6.25h 看着没问题，
但基线侧 260×160s=**11.6 小时**，一个班次根本装不下 ——
说明这两个基线数字一个是团队总量、一个是纯操作时间。

#### 误报是这类规则最大的敌人

写这几条规则时踩的坑比规则本身还多，都记在代码注释里：

| 误报 | 原因 | 修法 |
|---|---|---|
| 「使用率 ≥80%」被当准确率 | 只看百分比不看量纲 | 只认准确率/一致率/正确率，跳过使用率/留存/覆盖率 |
| 指标和自己比 | 「生成准确率」既归逐题又归整份 | 同名不比对 |
| 「只交付 Markdown」被当排除项 | 非目标的正面描述被切开当关键词 | 「只做/只交付/只输出…」之后整段砍掉 |
| 月处理量被当日量 | 分词没区分周期 | 只从指标名和目标判断周期，不看 how 字段 |
| 基线 30 分钟被当目标耗时 | 「从 30 分钟降到 5 分钟」取了前者 | 优先取「降到」之后的值做目标侧校验 |
| AI 分诊 300 单×10 秒报警 | 占用率阈值定得太高 | 从 15% 降到 3%，AI 自动分诊本来就是低占用 |

**34 个历史项目跑下来：命中 2~3 次，全部是真问题，误报 0。**

规则检查最大的风险不是漏报，而是误报太多导致没人再信它。
所以每条规则上线前都要在全部历史项目上跑一遍，误报清零才算能用。

### 5. 架构图不用 mermaid 渲染

前端架构页试过引入 mermaid 10，产物体积从 216KB 涨到 **3.5MB**：

```
flowchart-elk-definition   1416 KB
mindmap-definition          538 KB
katex                       255 KB
mermaid.core                246 KB
...还有 gantt/pie/gitGraph 等十几种用不到的
```

而界面只需要 2 张固定的图。改用手绘 SVG 后体积回到 216KB。
Mermaid 源码仍保留在 `docs/ARCHITECTURE.md`，GitHub 和 VS Code 可直接预览。

---

## 项目结构

```
pm-agent/
├─ app/                    后端
│  ├─ config.py            配置（.env / 环境变量）
│  ├─ context.py           分层上下文组装（关键：决定每个阶段看到什么）
│  ├─ store_pg.py          PostgreSQL 存储层（6 业务表 + 3 向量表）
│  ├─ engine.py            五阶段状态机，输出 SSE 事件流
│  ├─ prompts.py           全部提示词与 JSON 契约
│  ├─ llm.py               模型客户端（JSON 约束 / 截断修复 / 回退）
│  ├─ verify.py            规则自检（22 条，纯 Python）
│  ├─ review.py            交叉评审（独立模型）
│  ├─ search.py            多引擎检索 + 向量复用
│  ├─ github.py            GitHub API 检索
│  ├─ embed.py             本地向量化（bge-m3）
│  ├─ vector_service.py    语义检索与匹配
│  └─ main.py              FastAPI 路由 + SSE
├─ webapp/                 前端源码（React + TS）
│  └─ src/
│     ├─ App.tsx           三栏布局与编排
│     ├─ useSession.ts     会话状态 + SSE 消费
│     ├─ api.ts            接口封装与流式解析
│     ├─ types.ts          与后端对齐的类型
│     └─ components/       13 个组件
├─ web/                    前端构建产物（后端托管）
├─ desktop/                Electron 桌面版
├─ docs/
│  ├─ ARCHITECTURE.md      架构与 Agent Loop 完整说明
│  └─ images/              README 截图
├─ scripts/                启动、测试、截图、图表生成
└─ data/projects/<id>/     产出的 Markdown 与代码
```

---

## 测试

```bash
# 业务回归：话题冲突保护、口述选型覆盖、落地包完整性
python scripts/regression.py

# 向量能力：语义召回、话题漂移检测
python scripts/test_vector.py

# 端到端：完整跑一遍五阶段
python scripts/e2e_test.py

# 规则自检
python scripts/test_verify.py
```

界面测试需要 Edge 调试端口：

```bash
node scripts/capture_screenshots.mjs 9340 <项目ID>   # 重新生成 README 截图
node scripts/responsive_test.mjs 9340                # 12 个宽度下的布局检查
node scripts/click_strict.mjs 9340                   # 真实鼠标点击验证
```

图表生成：

```bash
python scripts/draw_architecture.py    # 架构图 PNG
python scripts/gen_flowchart.py        # ARCHITECTURE.md 的 Mermaid 版本
```

---

## 已知限制

**这是个人工具，不是生产级产品。**

| 限制 | 说明 |
| --- | --- |
| 无鉴权 | 任何能访问端口的人都能读写所有项目 |
| 无多用户隔离 | 所有对话在同一数据池 |
| 单机运行 | 未做并发优化，不适合多人同时使用 |
| 网页检索依赖 HTML 解析 | 搜索引擎改版会导致失效，会自动降级 |
| 向量模型 2.2GB | 只为语义检索；设 `PM_EMBED_MODEL=` 留空可关闭 |
| 数字基线需人工确认 | 模型补的指标会标注「建议值，待确认」，需与用户核对 |

---

## License

MIT
