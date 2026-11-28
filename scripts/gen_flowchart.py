#!/usr/bin/env python3
"""生成 Agent Loop 架构流程图（Mermaid）。

用法：python scripts/gen_flowchart.py

输出：
- docs/ARCHITECTURE.md  含 Mermaid 流程图 + 技术栈说明 + 判定逻辑
- 可直接在 GitHub / VS Code / Typora 里预览

设计目标：让人能一眼看清
1. 每一部分用了什么技术
2. 哪里是循环（重试）
3. 哪里是判定分支
4. 状态怎么流转
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# ---------------------------------------------------------------------------
# 主流程图
# ---------------------------------------------------------------------------

MAIN_FLOW = """
```mermaid
flowchart LR
    %% 横向分层：左→右是全流程，每列是一个阶段
    %% 用 LR 而非 TD，是因为阶段之间有回退，纵向布局会把连线绕成一团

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

    subgraph L4["质量保障 · PRD 生成后 + 落地阶段"]
        direction TB
        V0["PRD 自洽检查<br/>指标数学 / 范围冲突"]
        V1{"规则自检<br/>19 条规则"}
        V2["LLM-3 带问题重生成<br/>最多 2 轮"]
        V3["LLM-4 交叉评审<br/>查语义矛盾"]
        V0 --> V1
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

**图例**：实线 = 流程流转，虚线 = 数据依赖，菱形 = 判定点。
"""

# ---------------------------------------------------------------------------
# 循环与重试逻辑
# ---------------------------------------------------------------------------

LOOP_SPEC = """
## 循环与重试点

Agent 里有 **4 个循环**，全部分布在特定位置。改造时要注意每个循环的退出条件，
否则容易无限重试。

### 循环 1：澄清 ↔ 追问（用户驱动）

```
while not ready_for_prd:
    分析槽位
    生成最多 3 个追问
    等待用户回答        ← 阻塞在这里
    更新槽位
```

- **退出条件**：8 个维度里 ≥6 个有明确答案 → `ready_for_prd=true`
- **风险**：用户一直含糊 → 永远出不了 PRD
- **缓解**：界面有「直接生成 PRD」按钮，允许用户强制跳过

### 循环 2：PRD 迭代（用户驱动）

```
while pending_changes:
    重新生成 PRD
    自检
    存为新版本
```

- **退出条件**：用户表示满意，主动进入下一阶段
- **不做自动循环**：每次都要用户确认，避免自作主张

### 循环 3：落地包自检重试（自动，最多 2 轮）

```
for attempt in range(2):
    plan, code = 生成落地包
    report = 规则自检()
    if report.ok():
        break
    plan, code = 带问题重新生成(report.errors)
```

- **退出条件**：`report.ok()` 或达到 2 轮上限
- **风险**：模型反复犯同样的错 → 死循环
- **缓解**：硬上限 2 轮；第二轮仍失败则保留结果并标注剩余问题

### 循环 4：LLM 调用内部重试（底层，最多 3 次）

```
for attempt in range(retries + 1):
    try:
        raw = 调用模型
        if finish_reason == "length":
            token_budget *= 2      ← token 翻倍重试
            raise 截断
        return 解析(raw)
    except 解析失败/网络错误:
        if attempt < retries:
            sleep(0.5 * (attempt+1))   ← 退避
            continue
        raise
```

- **退出条件**：成功解析，或重试耗尽
- **特殊处理**：`finish_reason=length` 时 token 预算翻倍（上限 16000）
- **模型回退**：主模型失败后切换到 `PM_LLM_FALLBACK_MODEL`
"""

# ---------------------------------------------------------------------------
# 技术栈
# ---------------------------------------------------------------------------

TECH_STACK = """
## 各环节技术选型

| 环节 | 技术 | 为什么选它 | 失败时怎么办 |
| --- | --- | --- | --- |
| 前端 | React 18 + TypeScript + Vite | 状态流清晰；类型与后端 schema 对齐 | 构建产物在 `web/`，FastAPI 直接托管 |
| 接口层 | FastAPI + SSE | 原生异步；SSE 比 WebSocket 简单，够用 | 断线后前端可重新拉 `/api/projects/{id}` |
| 模型调用 | OpenAI 兼容协议 | 换服务商只改 `.env` 三行 | 主模型失败切备用；都失败则报错给用户 |
| JSON 约束 | `response_format` + 自研解析器 | 部分网关不支持 json_mode | 解析器能修复截断、剥离围栏、找平衡括号 |
| 存储 | PostgreSQL 16 | 需要 JSONB + 全文索引 + 向量索引 | 连接失败则整个服务不可用（无降级） |
| 中文检索 | pg_trgm + GIN | PG 自带分词不含中文 | 退回 `ILIKE` 子串匹配 |
| 向量检索 | pgvector + HNSW | 需要语义找历史记忆与资料 | 扩展缺失则关闭语义，退回关键词 |
| 向量化 | bge-m3（本地） | 网关无 `/v1/embeddings` 接口 | 模型加载失败则关闭语义检索 |
| 网页检索 | 360 → Bing → DDG | 360 中文相关度最好，逐级降级 | 全失败则不阻塞，方案改为纯经验判断 |
| 仓库检索 | GitHub REST API | 搜索引擎几乎不返回 GitHub | 限流则冷却 60 分钟，退回普通搜索 |
| 规则自检 | 纯 Python（19 条规则） | 确定性，同输入必同输出，可进 CI | 检查本身出错则跳过，不影响交付 |
| 语义匹配 | bge-m3 + 余弦相似度 | 功能名与接口路径字符串对不上 | 向量不可用则退回字符串匹配 |
| 交叉评审 | 独立 LLM 调用 | 查规则查不出的语义矛盾 | 失败则不返回评审结果，不阻塞 |
| 桌面端 | Electron 32 | 本机无 Rust 工具链，Tauri 不可用 | 便携版 exe，自带 Python 检测 |
"""

# ---------------------------------------------------------------------------
# 状态机
# ---------------------------------------------------------------------------

STATE_MACHINE = """
## 状态流转

```mermaid
stateDiagram-v2
    [*] --> discovery
    discovery --> prd: 槽位足够清晰
    prd --> prd: 用户要求修改
    prd --> blueprint: 用户认可
    blueprint --> blueprint: 用户要求改方案
    blueprint --> aligned: 用户拍板
    aligned --> done: 生成落地包
    done --> done: 要求更新落地包
    discovery --> discovery: 换方向（redirect）
```

数据表 `projects.stage` 记录当前状态，`turn` 记录轮次，`completeness` 记录清晰度。

**换方向特殊处理**：`POST /api/projects/{id}/redirect` 会重置 `stage=discovery`、
清空 `prd`/`blueprint`/`exec`，但保留项目 ID 和消息历史（便于追溯）。
"""

# ---------------------------------------------------------------------------
# 自检规则清单
# ---------------------------------------------------------------------------

VERIFY_RULES = """
## 自检规则清单

规则定义在 `app/verify.py`，共 19 条。

### PRD 完整性（6 条）

| 代码 | 检查 | 级别 |
| --- | --- | --- |
| PRD-001 | 有功能定义 | error |
| PRD-002 | 每个功能有优先级 | error |
| PRD-003 | 每个指标有测量方法 | warn |
| PRD-004 | 指标数值需确认来源 | info |
| PRD-005 | 有数据契约 | error |
| PRD-006 | 有明确非目标 | warn |

### PRD 自洽性（6 条，生成后立刻跑）

这一类是「每条单看合理，放在一起算不通」。

| 代码 | 检查 | 级别 | 判据 |
| --- | --- | --- | --- |
| PRD-007 | 逐题准确率能否支撑整份通过率 | error | `上限 = 准确率 ^ 题数` |
| PRD-008 | 单件耗时 vs 整份耗时 | error | 整份时长 < 单件时长即矛盾 |
| PRD-009 | P0 功能是否落进非目标范围 | warn | 功能名含非目标核心词 |
| PRD-010 | 日均量 × 单件耗时 vs 班次 | error | 总时 > 8 小时 |
| PRD-011 | 占用率低到不合理 | warn | 总时 < 班次 3% |
| PRD-012 | 基线侧是否自洽 | warn | 「从 A 提升到 B」的 A 侧算不通 |

### PRD ↔ 落地包一致性（6 条）

| 代码 | 检查 | 级别 | 匹配方式 |
| --- | --- | --- | --- |
| CON-001 | P0 功能在任务/接口里被覆盖 | error | **向量语义**（阈值 0.55） |
| CON-002 | 语义相似度偏低需确认 | info | 向量 |
| CON-003 | 接口数 ≥ P0 功能数 | warn | 计数 |
| CON-004 | 数据实体在接口里有对应路径 | warn | **向量语义**（阈值 0.50） |
| CON-005 | 验收标准有足够支撑 | info | 计数 |
| CON-006 | 非目标未被误实现 | warn | 关键词 |

### 落地包内部（4 条）

| 代码 | 检查 | 级别 |
| --- | --- | --- |
| EXEC-001 | 有任务拆解 | error |
| EXEC-002 | 任务依赖指向存在的任务 | warn |
| EXEC-003 | 代码骨架路径在目录结构里 | warn |
| EXEC-004 | 代码引用无未声明依赖 | warn |

### 语义匹配的阈值说明

向量语义匹配用余弦相似度，阈值取：

- **P0 功能覆盖**：0.55（低于此认为没覆盖）
- **数据实体覆盖**：0.50（实体名是中文、路径是英文，语义桥接更宽松）

阈值来源于实测：同一功能的描述与对应接口路径，相似度通常在 0.6-0.8；
无关内容的相似度在 0.3-0.45。0.5-0.55 是分界带。

调整阈值会影响误报率：
- 降低阈值 → 漏报减少，误报增加（把无关的当成覆盖）
- 提高阈值 → 误报减少，漏报增加（明明覆盖了还说没覆盖）
"""

# ---------------------------------------------------------------------------
# 上下文传递
# ---------------------------------------------------------------------------

CONTEXT_FLOW = """
## 上下文传递

每个阶段收到的信息不同。这是最容易出错的地方 —— 传少了模型瞎猜，传多了挤占空间。

| 阶段 | 收到什么 | 预算 |
| --- | --- | --- |
| 澄清 | 原始想法 + 槽位 + **全量历史** | 12K 字符 |
| PRD | 槽位 + **全量历史** + 长期记忆 + 行业基准 + 上一版 | 12K |
| 方案 | PRD 全貌 + **全量历史** + 检索结果 + 上一版 | 14K |
| 对齐 | 方案摘要 + 当前选型 + **全量历史** + 用户本轮输入 | 8K |
| 落地 | **PRD 关键字段（含契约/非目标/流程）** + 方案 + **全量历史** | 18K |

### 落地阶段为什么特殊

`context.prd_for_exec()` 做了字段筛选，不是随便挑：

```python
{
  "non_goals":    全量,      # 决定"不做什么"，漏了会生成多余功能
  "data_contract": 全量,     # 实体定义，漏了接口字段对不上
  "workflows":     全量,     # 端到端流程，漏了接口覆盖不全
  "mvp_features":  只 P0/P1，描述截断 120 字,   # 细节在契约里
}
```

**改造前只传了 4 个字段，漏掉契约和非目标，导致接口和实体对不上。**
这是本项目最大的一处逻辑缺陷，已修复。

### 全量历史的预算控制

历史全量传，但总长超过预算时：
- 永远保留第一条（用户原始需求）
- 永远保留最后 3 条（当前状态）
- 中间从近到远填充，装不下的省略并标注「中间省略 N 条」
"""


def count_rules() -> int:
    """从 verify.py 里数实际规则条数，避免文档写死数字后跟代码脱节。"""
    import re

    src = (ROOT / "app" / "verify.py").read_text(encoding="utf-8")
    codes = set(re.findall(r'"((?:PRD|CON|EXEC)-\d{3})"', src))
    return len(codes)


def main() -> int:
    n_rules = count_rules()
    print(f"实际规则条数: {n_rules}")

    # 把模板里的 19 替换成实际数字
    global MAIN_FLOW, TECH_STACK, VERIFY_RULES
    MAIN_FLOW = MAIN_FLOW.replace("19 条规则", f"{n_rules} 条规则")
    TECH_STACK = TECH_STACK.replace("19 条规则", f"{n_rules} 条规则")
    VERIFY_RULES = VERIFY_RULES.replace("共 19 条", f"共 {n_rules} 条")

    content = f"""# 架构与 Agent Loop

本文档描述 Agent 的完整执行逻辑，便于审查和修改。

## 目录

- [主流程图](#主流程图)
- [循环与重试点](#循环与重试点)
- [各环节技术选型](#各环节技术选型)
- [状态流转](#状态流转)
- [自检规则清单](#自检规则清单)
- [上下文传递](#上下文传递)

---

## 主流程图

{MAIN_FLOW}

---

{LOOP_SPEC}

---

{TECH_STACK}

---

{STATE_MACHINE}

---

{VERIFY_RULES}

---

{CONTEXT_FLOW}

---

## 关键代码位置

| 想改什么 | 看哪个文件 |
| --- | --- |
| 阶段流转逻辑 | `app/engine.py` 的 `turn()` |
| 各阶段的处理 | `app/engine.py` 的 `stage_*` 方法 |
| 提示词 | `app/prompts.py` |
| 上下文组装 | `app/context.py` |
| 自检规则 | `app/verify.py` |
| 交叉评审 | `app/review.py` |
| 模型调用与重试 | `app/llm.py` |
| 检索 | `app/search.py` + `app/github.py` |
| 向量化 | `app/embed.py` + `app/vector_service.py` |
| 存储 | `app/store_pg.py` |
"""

    out = ROOT / "docs" / "ARCHITECTURE.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(content, encoding="utf-8")
    print(f"已生成 {out}（{len(content)} 字符）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
