# docs/AUTONOMY.md

> 自主度 = **agent 在不询问人类的情况下完成多少工作**。它与服务商的
> 部署位置无关，但 `manual` 之上的级别要求
> `llm.status=ready`。参见 [CAPABILITY_TIERS.md](./CAPABILITY_TIERS.md)。

> 下文较早的分层引用属于历史记录，不再描述当前 API。

> 🚧 **SPEC —— 目标 M3。** 当前代码树**未实现**自主度路由逻辑；任何已存在的接口/UI 都只是空壳。参见 [ROADMAP.md](./ROADMAP.md) M3-15/M3-16。
>
> 交叉引用：[AI_AGENT.md](./AI_AGENT.md)、[CAPABILITY_TIERS.md](./CAPABILITY_TIERS.md)、[API.md](./API.md)、[DATA_MODEL.md](./DATA_MODEL.md)、[GENERATORS.md](./GENERATORS.md)。

---

## 1. 概念

每个工作区有两个相互独立的维度：

| 维度 | 来源 | 决定的内容 |
|-----------|--------|------------|
| **能力分层** | 环境配置（`DIVINE_LLM_PROVIDER`） | 哪些功能物理上存在（ZERO / LOCAL / CLOUD） |
| **自主度级别** | 工作区设置（`AutonomyConfig.level`） | 在已存在的功能中，有多少是 agent 无需人类介入即可运行的 |

示例：

| 分层 | 自主度 | 结果 |
|------|----------|--------|
| ZERO | （强制 `manual`） | TCM + 确定性生成器 + 手动执行 |
| CLOUD | `manual` | LLM 已配置但 agent 关闭；只有确定性 + 手动流程 |
| CLOUD | `assist`（默认） | AI 提出建议，人类逐个批准产物 |
| CLOUD | `auto` | 无人值守的 CI 模式；agent 行动，人类复查审计日志 |
| LOCAL | `semi_auto` | 自托管的本地 Ollama 在跑，P2/P3 自动、P0/P1 门禁 |

> 工作区从 ZERO → CLOUD 升级**不会**自动提升自主度。管理员必须显式开启。参见第 8 节。

---

## 2. 四个级别

| 级别 | 何时为默认 | 一句话说明 |
|-------|--------------|-----------|
| **`manual`** | 在 ZERO 分层强制。在 LOCAL/CLOUD 需主动开启。 | 无 AI 动作。Agent UI 隐藏。纯确定性 + 人工流程。 |
| **`assist`** | LLM 可用时的默认值。 | AI 提议；人类批准每个产物与每个 agent 步骤。 |
| **`semi_auto`** | 主动开启。 | P2/P3 自动批准；P0/P1 需要人类门禁。完整的 agent 执行。自动归类诊断，但不自动关闭缺陷。 |
| **`auto`** | 主动开启。面向生产 CI。 | 一切自动：生成定稿、agent 执行、创建缺陷、N 次连续通过后把 FLAKE 标记为已解决，可选地开修复 PR。安全护栏仍然生效（第 9 节）。 |

---

## 3. 按功能的自主度矩阵

行 = 行为键。列 = 级别。单元格 = 处于该级别时的行为。

| 功能键 | `manual` | `assist` | `semi_auto` | `auto` |
|-------------|----------|----------|-------------|--------|
| **`gen_create_status`**（AI 生成用例的状态） | n/a | `DRAFT`（始终） | P0/P1 为 `DRAFT`，否则 `ACTIVE` | `ACTIVE` |
| **`gen_dedupe_action`** | n/a | 标记，询问 | 标记，P0/P1 时询问 | 自动合并进已有用例 |
| **`exec_agentic_step`** | 跳过 + 警告 | 每步通过 WS 提示确认 | 无提示直接运行 | 运行 + 瞬时错误自动重试一次 |
| **`exec_self_heal`**（M11） | OFF | 提议/应用需人类批准 | 提议/应用需人类批准 | DOM 漂移时重新生成选择器，重试一次，仅在 PASS 后带审计持久化 |
| **`diagnose_run_on_failure`** | OFF（仅规则回退） | 运行 + 关闭缺陷前人工复核 | 运行 + 自动归类 FLAKE/INFRA，P0/P1 保持 DRAFT | 运行 + 全自动 |
| **`defect_file`** | 手动 | AI 创建，人类修改严重度 | AI 最终创建 | AI 最终创建 |
| **`defect_close_flake`** | OFF | OFF（人类关闭） | OFF（人类关闭） | N 次连续通过后标记 `RESOLVED`；仍由人类关闭 |
| **`flaky_auto_rerun`** | OFF | 建议重跑 | FLAKE 类别时自动重跑，最多 2 次 | 自动重跑，最多 3 次 |
| **`code_export_on_failure`** | OFF | OFF | OFF | 首次失败时把 `step.code` 导出为 Playwright 片段 |
| **`auto_pr_fix`**（v2.x） | OFF | OFF | OFF | 开 PR，带 `suggested_fix` 补丁（需要 `gh_app_installed`） |
| **`conversation_can_mutate`** | OFF | 需要 UI 确认 | 需要 UI 确认 | 需要 UI 确认（聊天中的变更始终需确认） |
| **`upgrade_prompt_visible`** | 是 | 是 | 否 | 否 |

> 关于 `conversation_can_mutate` 的说明：即使在 `auto` 下，由聊天发起的变更也始终需要显式的 UI 确认。这是一条硬护栏，用于防止提示注入驱动的破坏性操作。

---

## 4. 决策点

系统依据自主度做出选择的每一处。同时列出受影响的 UI/API 面。

| # | 决策 | 受影响的面 |
|---|----------|------------------|
| 1 | AI 生成用例创建时的状态（`DRAFT` 还是 `ACTIVE`） | `POST /agent/generate/cases` 响应、用例列表过滤 |
| 2 | 执行中的“批准下一个 agent 步骤？”提示 | WS 事件 `agent.step.confirm_required`、执行详情弹窗 |
| 3 | 诊断 → 关闭前人工复核的门禁 | 缺陷详情页、`PATCH /defects/:id` 规则 |
| 4 | AI 归类后的严重度覆盖 | 缺陷表单、`severity_locked` 标志 |
| 5 | Flaky 重跑阈值（`max_retries`） | 执行 worker 配置、`runs` 表 `retry_count` |
| 6 | 通过后自动合并修复 PR | GitHub App webhook 处理器 |
| 7 | 仪表盘显示“升级自主度”引导 | `Dashboard` 组件可见性 |
| 8 | 创建时自动把缺陷关联到跟踪器（Jira/Linear） | 缺陷流程中的 `tracker.create_issue` 调用 |
| 9 | 首次 agent 翻译后自动导出 `step.code` | 执行图中的 `case.export` 调用 |
| 10 | 每工作区允许的并发 agent 会话 | 限流器 |

---

## 5. 按功能的覆盖

工作区管理员即使在某个级别内，也可以翻转单个功能键。示例：工作区在 CI 中跑 `auto`，但管理员禁用了 `defect_close_flake`，因为他希望修复始终由人确认。

Schema：

```python
# packages/agent/divine_agent/capabilities.py (sketch)
from enum import IntEnum
from pydantic import BaseModel, Field

class AutonomyLevel(IntEnum):
    MANUAL    = 0
    ASSIST    = 1
    SEMI_AUTO = 2
    AUTO      = 3

class AutonomyConfig(BaseModel):
    level: AutonomyLevel
    overrides: dict[str, bool] = Field(default_factory=dict)
    # `overrides` keys must be from KNOWN_OVERRIDE_KEYS; values force enable/disable
    # against the level's default behavior in the matrix above.

KNOWN_OVERRIDE_KEYS: set[str] = {
    "gen_finalize_p2p3",
    "gen_dedupe_auto_merge",
    "exec_agentic_no_prompt",
    "exec_self_heal_enabled",
    "diagnose_auto_categorize",
    "defect_auto_file",

    "defect_close_flaky",
    "flaky_auto_rerun",
    "code_export_on_failure",
    "auto_pr_fix",
}
```

### 覆盖键参考

| 键 | 在 `auto` 中的默认值 | 覆盖后的效果 |
|-----|:----------------:|------------------------|
| `gen_finalize_p2p3` | `true` | 若为 `false`，所有生成的用例无论优先级都保持 DRAFT |
| `gen_dedupe_auto_merge` | `true` | 若为 `false`，agent 标记重复但从不自动合并 |
| `exec_agentic_no_prompt` | `true` | 若为 `false`，即使在 `auto` 下 agent 也会在每个 agent 步骤前提示 |
| `exec_self_heal_enabled` | `true`（v1.x+） | 自愈功能的关闭开关 |
| `diagnose_auto_categorize` | `true` | 若为 `false`，每次诊断都落为 `MANUAL_TRIAGE` |
| `defect_auto_file` | `true` | 若为 `false`，agent 只起草缺陷；人类必须点“File” |
| `defect_close_flaky` | `true` | 若为 `false`，FLAKE 重试不会自动解决 |
| `flaky_auto_rerun` | `true` | 若为 `false`，FLAKE 类别不自动重跑 |
| `code_export_on_failure` | `true` | 若为 `false`，首次执行不产出 `step.code` 产物 |
| `auto_pr_fix` | `false`（即使在 auto 中仍需开启，v2.x） | `true` 时若已安装 GitHub App 则启用 PR 代码生成 |

解析规则：`effective(key) = override.get(key, default_for_level(key))`。覆盖在级别默认值**之后**、安全护栏（第 9 节）**之前**应用 —— 安全护栏始终优先。

---

## 6. API 契约

交叉链接：[API.md](./API.md)。

```
GET   /workspaces/:id/autonomy
PUT   /workspaces/:id/autonomy
```

### GET 响应

```json
{
  "level": "assist",
  "overrides": { "defect_close_flaky": false },
  "effective": {
    "gen_create_status": "DRAFT",
    "exec_agentic_step": "confirm",
    "diagnose_run_on_failure": "review",
    "defect_close_flake": false,
    "flaky_auto_rerun": "suggest",
    "...": "..."
  },
  "tier": "CLOUD",
  "updated_at": "2026-05-26T12:00:00Z",
  "updated_by": "user_42"
}
```

`effective` 由服务端根据 `level + overrides` 计算得出，方便 UI 直接使用。

### PUT 请求

```json
{
  "level": "semi_auto",
  "overrides": { "defect_close_flaky": false, "auto_pr_fix": true }
}
```

### 校验

- Tier=ZERO：只接受 `level=manual`；其他值返回 `400 AUTONOMY_REQUIRES_LLM`。
- 未知的覆盖键：`400 UNKNOWN_OVERRIDE_KEY`。
- 需要某个功能开关的覆盖（`auto_pr_fix` 需要 `gh_app_installed=true`）：`400 OVERRIDE_REQUIRES_INTEGRATION`。

### 审计

每次 `PUT` 都会向 `audit_logs` 写入一行，差异记录在 `metadata` 内（规范 schema 见第 12 节）：

```python
audit_logs.insert(
    workspace_id=ws_id,
    user_id=user_id,
    action="autonomy.update",
    resource_type="workspace",
    resource_id=ws_id,
    metadata={
        "actor_type": "user",
        "before": {"level": "assist", "overrides": {}},
        "after":  {"level": "semi_auto", "overrides": {"defect_close_flaky": False}},
        "reason": request.json.get("reason"),  # optional, recommended for compliance
    },
)
```

---

## 7. UI 面

**设置 → 自动化**标签页。单页。

1. **单选组**（4 张卡片，每级一张）。选中的卡片用 `accent` 边框高亮。
2. 每张卡片显示：
   - 级别名称 + 一行描述
   - “在此级别下，agent 将：”预览 —— 由第 3 节的矩阵生成
   - “推荐用于：”提示（`assist` → “大多数团队”，`auto` → “生产 CI 流水线”）
3. 单选组下方是可**折叠**的“高级覆盖”面板，把每个覆盖键列为一个开关。被禁用的开关会显示提示说明原因（例如“需要安装 GitHub App”）。
4. **保存**按钮 → `PUT /workspaces/:id/autonomy`，乐观更新，成功后弹 toast。
5. 表单上方的**预览横幅**：随用户切换实时重算 `effective` 摘要。

```
Settings → Automation
─────────────────────
( ) manual       (•) assist        ( ) semi_auto    ( ) auto
    Human-only      AI suggests        P2/P3 auto       Hands-off CI
    workflow.       human approves.    P0/P1 gated.     mode.

▾ Advanced overrides (3 of 10 enabled)
  [✓] gen_finalize_p2p3
  [ ] defect_close_flaky        (level default: ON in semi_auto+)
  [✓] flaky_auto_rerun
  ...

Effective behavior preview:
  • Generation:   AI proposes, status=DRAFT
  • Execution:    confirm each agentic step
  • Diagnosis:    AI runs, human reviews before close
  ...

                              [ Save changes ]
```
---

## 8. 升级提示

### 8.1 在 ZERO 工作区首次添加 LLM 密钥

模态框会阻塞其余 UI，直到被关闭：

```
┌──────────────────────────────────────────────────┐
│ AI is now available                              │
├──────────────────────────────────────────────────┤
│ Your workspace just gained LLM features.         │
│ How autonomous should the agent be?              │
│                                                  │
│  (•) Assist (recommended)                        │
│      AI suggests; you approve every action.      │
│                                                  │
│  ( ) Semi-auto                                   │
│      Low-priority items run automatically.       │
│      You stay in the loop for P0/P1.             │
│                                                  │
│  ( ) Manual                                      │
│      Keep things how they were. AI off.          │
│                                                  │
│      [ Decide later ]      [ Confirm ]           │
└──────────────────────────────────────────────────┘
```

`Decide later` → 工作区保持 `manual`，直到管理员主动开启。不会反复打扰。

### 8.2 从 `assist` 切换到 `auto`

需要输入文字确认：

```
┌──────────────────────────────────────────────────┐
│ Switch to Auto autonomy?                         │
├──────────────────────────────────────────────────┤
│ In Auto mode, the agent will:                    │
│   • finalize all generated test cases            │
│   • execute agentic steps without prompts        │
│   • file defects automatically                   │
│   • mark FLAKEs resolved after N green retries   │
│                                                  │
│ Safety rails still apply — see docs.             │
│                                                  │
│ Type "I understand AI will act without my        │
│ approval." to continue:                          │
│                                                  │
│   [ ___________________________________________] │
│                                                  │
│      [ Cancel ]            [ Switch to Auto ]    │
└──────────────────────────────────────────────────┘
```

输入的文字必须完全匹配。PUT 时服务端会重新校验。

### 8.3 降级

任意级别 → 任意更低级别：无需文字确认，单击即可。始终允许。会写审计。

---

## 9. 安全护栏（始终生效）

在代码路径中硬编码，与级别 + 覆盖无关。覆盖标志**无法**关闭这些护栏。

| 护栏 | 生效位置 | 行为 |
|------|-------------|----------|
| **禁止自主删除** | `cases.delete`、`suites.delete`、`defects.delete` | Agent 角色被拒绝（`403 RAIL_NO_DELETE`）。仅限人类。 |
| **禁止自主关闭缺陷** | 带 `status=CLOSED` 的 `PATCH /defects/:id` | Agent 可设 `RESOLVED`；只有人类能设 `CLOSED`。 |
| **禁止推送到 main** | GitHub App 权限 | Agent 只能向非默认分支开 PR。 |
| **遵守消费上限** | LiteLLM 路由中的 `enforce_budget()`（[AI_AGENT.md § 14](./AI_AGENT.md)） | 硬上限即使在 `auto` 下也返回 429。 |
| **每个自主动作都写审计** | `audit_logs` 行，含 `user_id=NULL` + `metadata.actor_type='agent'`、`metadata.autonomy_level_at_time`、`metadata.reason`、`metadata.correlation_id`（agent 会话 id）—— 见第 12 节 | 只追加，不可删除。 |
| **PII / 密钥擦洗** | 所有提示词 + 工具调用日志在持久化前经过擦洗器 | 正则 + 熵启发式。 |
| **对话变更确认** | `tasks/conversation.py` | 来自聊天的变更即使在 `auto` 下也始终需要 UI 确认。 |
| **生产目标锁** | 工作区设置 `is_production=true` 会为破坏性操作追加一道门禁，与自主度无关 | 例如 DB MCP 插件中的 `DELETE` 操作要求请求体里手写环境名。 |

> **提示**：一个有用的模式是每环境一个工作区（dev 工作区 = `auto`，prod 工作区 = `assist`）。分层与自主度都按工作区计算，因此这种组合天然成立。

---

## 10. 各分层的默认值

| 分层 | 默认自主度 | 是否强制 | 备注 |
|------|------------------|:-------:|-------|
| ZERO | `manual` | 是 | 唯一合法值。AI UI 隐藏。 |
| LOCAL | `assist` | 否 | 用户可降级到 `manual`，或升级到 `semi_auto` / `auto`。 |
| CLOUD | `assist` | 否 | 与 LOCAL 相同。有些团队让 CLOUD 保持 `manual`（LLM 已配置，但只用于一次性聊天）。 |

分层降级会重置自主度：从 CLOUD → ZERO（例如取消 `DIVINE_LLM_PROVIDER`）会在下次进程启动时把自主度强制改回 `manual`，并写入一条审计，`actor='system'`、`reason='tier_downgrade'`。

---

## 11. 程序化控制

### Python SDK

```python
from divine_sdk import DivineClient
client = DivineClient(base_url="https://divine.acme.dev", token=TOKEN)

client.workspaces.set_autonomy(
    workspace_id="ws_42",
    level="semi_auto",
    overrides={"defect_close_flaky": False},
)
```

### CLI

```bash
divine workspace autonomy set --level semi_auto \
        --override defect_close_flaky=false
divine workspace autonomy get
```

### CI 按执行覆盖

CI 作业可通过环境变量为单次执行**向下**覆盖自主度，前提是工作区设置允许：

```bash
# In CI YAML
env:
  DIVINE_AUTONOMY: assist        # downgrade for this run only
```

校验：
- `DIVINE_AUTONOMY` 的取值必须 `≤ workspace.level`（只允许降级；不能授予未配置的能力）。
- 工作区设置 `allow_run_autonomy_override = true|false`（默认 `true`）。
- 覆盖只对该环境变量启动的 API/执行生效；不持久化任何内容。

### REST

```http
POST /runs
Content-Type: application/json
X-Divine-Autonomy: assist        # optional per-run downgrade
```

服务端：`effective = min(workspace.level, header.value if allowed else workspace.level)`。

---

## 12. 审计与合规

每个自主动作都写入规范的 `audit_logs` 表（见 [DATA_MODEL.md §3.11](./DATA_MODEL.md)）。与自主度相关的上下文（`actor_type`、`autonomy_level_at_time`、`overrides_at_time`、`before`、`after`、`correlation_id`、`reason`）**写在 `audit_logs.metadata` 这个 JSONB 列内部** —— 它**不是**独立表，也不是额外的顶层列。

### 12.1 规范 schema（只读摘要）

```python
# packages/db/src/divine_db/models/audit_log.py — canonical
class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[UUID]
    workspace_id: Mapped[UUID]
    user_id: Mapped[UUID | None]       # NULL when actor is agent or system
    action: Mapped[str]                # e.g. "case.create", "defect.file", "autonomy.update"
    resource_type: Mapped[str]         # "test_case", "defect", "workspace", ...
    resource_id: Mapped[UUID | None]
    metadata: Mapped[dict]             # JSONB — autonomy + diff context lives here
    created_at: Mapped[datetime]
```

### 12.2 字段映射（旧 → 规范）

| 旧列（本文档修复前） | 规范位置 |
|-----------------------------------|--------------------|
| `actor_type`（`user` / `agent` / `system`） | 派生：`metadata.actor_type`（且 `user_id IS NULL` ⇒ 非人类 actor） |
| `actor_id` | 人类时为 `user_id`；否则为 `metadata.actor_id`（例如 agent 会话 id） |
| `target_type` | `resource_type` |
| `target_id` | `resource_id` |
| `autonomy_level_at_time` | `metadata.autonomy_level_at_time` |
| `overrides_at_time` | `metadata.overrides_at_time` |
| `before` | `metadata.before` |
| `after` | `metadata.after` |
| `correlation_id` | `metadata.correlation_id`（通常是 `agent_session_id`） |
| `reason` | `metadata.reason` |

### 12.3 示例载荷

第 6 节中的 `PUT /workspaces/:id/autonomy` 会写入如下行：

```json
{
  "id": "01J9ABCD...",
  "workspace_id": "ws_42",
  "user_id": "user_17",
  "action": "autonomy.update",
  "resource_type": "workspace",
  "resource_id": "ws_42",
  "metadata": {
    "actor_type": "user",
    "actor_id": "user_17",
    "autonomy_level_at_time": "assist",
    "overrides_at_time": {},
    "before": { "level": "assist", "overrides": {} },
    "after":  { "level": "semi_auto", "overrides": { "defect_close_flaky": false } },
    "correlation_id": null,
    "reason": "CI rollout to staging"
  },
  "created_at": "2026-05-30T09:15:42Z"
}
```

一个自主动作示例（例如 agent 在 `semi_auto` 下创建缺陷）：

```json
{
  "workspace_id": "ws_42",
  "user_id": null,
  "action": "defect.file",
  "resource_type": "defect",
  "resource_id": "dfk_7831",
  "metadata": {
    "actor_type": "agent",
    "actor_id": "sess_a1b2c3",
    "autonomy_level_at_time": "semi_auto",
    "overrides_at_time": { "defect_close_flaky": false },
    "before": null,
    "after": { "status": "OPEN", "severity": "P2", "category": "FLAKE" },
    "correlation_id": "sess_a1b2c3",
    "reason": "Step 4 failed: assertion mismatch on /orders contract"
  }
}
```

- **只追加**。任何应用角色在 `audit_logs` 表上都没有 `DELETE` 权限。
- **保留期**：默认 13 个月，可按工作区配置。
- **导出**：`GET /workspaces/:id/audit?from=&to=&format=csv|jsonl`，用于 SOC2 / ISO27001 取证收集。
- **检索**：按 `(workspace_id, created_at)`、`(action)`、`(resource_type, resource_id)` 建索引；对 `metadata` 建 JSONB GIN 索引，以支持 `metadata->>'actor_type' = 'agent'` 这类过滤。

随附的合规默认值：

| 标准 | 覆盖的内容 |
|----------|------------------|
| **SOC 2 CC6.1, CC6.6** | 逻辑访问 —— actor + action + before/after |
| **SOC 2 CC7.2** | 变更监控 —— 自主度变更受审计（第 6 节） |
| **ISO 27001 A.12.4** | 日志 + 监控 —— 只追加的审计日志 |
| **EU AI Act art. 12** | 自动记录 —— 每个自主决策都被记录 |

> **注意**：审计日志是判断“这个缺陷是 agent 关的、还是人关的”的唯一依据。渲染缺陷历史的 UI 必须显示 `actor_type` 徽章。