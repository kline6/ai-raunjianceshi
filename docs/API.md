# docs/API.md

> Divine OSS 的 REST 接口与 WebSocket 事件。除另有说明外，所有路由挂载在 `/api/v1/*`。输入/输出通过 **Pydantic v2** 校验（见 `packages/shared/schemas/`）。

> **当前就绪状态契约：** 公开响应暴露 `llm.status`，绝不暴露模型服务商分层。在已保存的工作区配置通过连接测试之前，MCP 与执行相关接口返回 `409 LLM_NOT_READY`。下文较早的分层示例均为历史内容；以生成的 OpenAPI 为准。

> ℹ️ **当前已构建：** 认证、工作区、TCM CRUD、执行、缺陷、需求、集成、Webhook、分析、能力、确定性生成器、MCP 服务商 CRUD、工作区 LLM 配置、agents/eval、代码导出以及测试策略 API。构建事实来源 = `apps/api/src/divine_api/routers/` + [ROADMAP.md](./ROADMAP.md)。
>
> 交叉链接：[DATA_MODEL.md](./DATA_MODEL.md) · [ARCHITECTURE.md](./ARCHITECTURE.md) · [CAPABILITY_TIERS.md](./CAPABILITY_TIERS.md) · [MCP_PLUGINS.md](./MCP_PLUGINS.md) · [AUTONOMY.md](./AUTONOMY.md) · [GENERATORS.md](./GENERATORS.md)。

---

## 1. 认证

Divine OSS 使用 **FastAPI-Users**（对自托管友好、多租户）处理会话 + OAuth，并为集成提供不透明 API 令牌。

| 方法 | 请求头 | 使用者 |
|--------|--------|---------|
| 会话 Cookie | `Cookie: divine_session=...` | Web 应用（FastAPI-Users Cookie 后端） |
| OAuth (Google / GitHub) | 重定向流程 `/auth/oauth/{provider}/{login,callback}` | Web 应用 SSO |
| Bearer 令牌 | `Authorization: Bearer suit_xxxxx` | CI 集成、SDK |

**API 令牌格式。** 默认 = **不透明**随机 32 字节令牌，前缀 `suit_`，服务端存储为 `sha256(token)`。校验 = 恒定时间哈希比较。令牌创建后**绝不**可再取回（仅展示一次）。

可选备用格式（设置 `DIVINE_API_TOKEN_FORMAT=paseto`）：签名 **PASETO v4 local** 令牌，携带 workspace + scopes 声明。适用于无状态的临时 CI 令牌。默认关闭，以保持 ZERO 零配置的简易性。

工作区上下文通过 `X-Workspace-Id: ws_xxx` 请求头或路径段 `/api/v1/ws/:wsId/...` 传递。

**401** 未认证，**403** 已认证但无权访问该工作区/资源。

---

## 2. 约定

- **版本管理：** 基于路径（`/api/v1`）。破坏性变更 → `/api/v2`。
- **分页：** 基于游标，通过 `?cursor=<id>&limit=20`。默认 limit 20，最大 100。
- **过滤：** 查询字符串，参数可重复（`?status=open&status=in_progress`）。
- **排序：** `?sort=createdAt:desc`。
- **错误：**
  ```json
  {
    "error": {
      "code": "RESOURCE_NOT_FOUND",
      "message": "Test case TC-9999 not found",
      "details": { "resourceType": "test_case", "id": "TC-9999" }
    }
  }
  ```
- **时间戳：** ISO 8601 UTC（`2026-05-22T14:32:01.024Z`）。
- **响应中的 ID：** 公开 ID（`TC-1045`）位于 `publicId` 字段；不透明的 `id`（cuid）仍可用于内部查询。
- **乐观并发：** 测试用例的变更接口接受可选的 `If-Unmodified-Since` 请求头（HTTP-date）。目前由 `PATCH /test-cases/:id` 与 `PATCH /test-cases/:id/steps` 遵循。若该请求头早于该行的 `updated_at`，服务端返回 **409 `CONCURRENT_MODIFICATION`**，并带 `details.serverUpdatedAt`，以便客户端重新拉取后重试。未提供该头 → 后写覆盖（现有行为）。

### 2.1 能力/分层感知的错误码

涉及 AI/MCP/自主度的接口会抛出专用错误码，以便前端渲染明确的横幅/门禁。

| 错误码 | HTTP | 触发条件 | 响应体结构 |
|------|:----:|---------|------------|
| `LLM_DISABLED` | **503** | 工作区分层=`ZERO`（未配置 LLM）但该接口需要 LLM | `{"error":{"code":"LLM_DISABLED","message":"This feature requires an LLM provider. Configure one in Settings → LLM.","docsUrl":"/docs/capability-tiers"}}` |
| `STEPS_REQUIRE_CODE_IN_ZERO_LLM` | **400** | 在 ZERO 下创建/执行用例时，某步骤只有 `action` 而无 `code` | `{"error":{"code":"STEPS_REQUIRE_CODE_IN_ZERO_LLM","message":"Step #3 has no executable code. ZERO tier cannot translate action → MCP call at runtime.","details":{"stepIndex":3,"caseId":"ckxxx"}}}` |
| `AUTONOMY_LEVEL_INSUFFICIENT` | **403** | 该操作需要更高的自主度（例如在 level=`assist` 时自动关闭缺陷） | `{"error":{"code":"AUTONOMY_LEVEL_INSUFFICIENT","message":"Auto-close requires autonomy=semi_auto. Current: assist.","details":{"required":"semi_auto","current":"assist"},"docsUrl":"/docs/autonomy"}}` |
| `MCP_PROVIDER_NOT_REGISTERED` | **404** | 步骤/执行引用了工作区中未注册的 MCP 服务商 | `{"error":{"code":"MCP_PROVIDER_NOT_REGISTERED","message":"MCP provider 'postgres-mcp' not registered.","details":{"name":"postgres-mcp"},"docsUrl":"/docs/mcp-plugins"}}` |
| `MCP_PROVIDER_UNHEALTHY` | **503** | 服务商已注册，但调用时 `health_status != healthy` | `{"error":{"code":"MCP_PROVIDER_UNHEALTHY","message":"MCP provider 'browser-use-mcp' is unhealthy (last check: 2026-05-26T10:12:01Z).","details":{"providerId":"mcp_xxx","lastHealth":"..."}}}` |
| `TARGET_KIND_UNSUPPORTED_IN_TIER` | **400** | 生成器/执行尝试在 ZERO 下使用需要 LLM 的 `target_kind`（例如 `FE_WEB` 语义爬取） | `{"error":{"code":"TARGET_KIND_UNSUPPORTED_IN_TIER","message":"Semantic FE_WEB crawl requires CLOUD or LOCAL tier.","details":{"targetKind":"FE_WEB","tier":"ZERO","alternatives":["/api/v1/generators/crawler"]}}}` |
| `INVALID_SOURCE_FOR_TIER` | **400** | `/agent/generate/cases` 使用了这样的 `source`：其在相应分层下的替代品是确定性生成器（见 §3.10） | `{"error":{"code":"INVALID_SOURCE_FOR_TIER","message":"OpenAPI generation is deterministic and available in ZERO tier via /generators/openapi.","details":{"source":"OPENAPI","tier":"ZERO","useEndpoint":"/api/v1/generators/openapi"}}}` |
| `CONCURRENT_MODIFICATION` | **409** | 在变更类接口上，`If-Unmodified-Since` 早于服务端的 `updated_at` | `{"error":{"code":"CONCURRENT_MODIFICATION","message":"Test case was modified by another client.","details":{"resourceType":"test_case","id":"TC-1045","serverUpdatedAt":"2026-05-26T07:11:00Z"}}}` |
| `CROSS_WORKSPACE_LINK` | **400** | 尝试关联分属不同工作区的需求与用例 | `{"error":{"code":"CROSS_WORKSPACE_LINK","message":"Requirement REQ-401 and case TC-1045 belong to different workspaces.","details":{"requirementWorkspaceId":"ws_a","caseWorkspaceId":"ws_b"}}}` |
| `CROSS_WORKSPACE_IDS` | **400** | 批量接口收到一个或多个不属于调用方工作区的 id | `{"error":{"code":"CROSS_WORKSPACE_IDS","message":"3 id(s) belong to a different workspace.","details":{"offendingIds":["TC-2001","TC-2002","TC-2007"]}}}` |
| `BULK_LIMIT_EXCEEDED` | **400** | 批量接口调用超过文档上限（当前为 100 个 id） | `{"error":{"code":"BULK_LIMIT_EXCEEDED","message":"bulk-update accepts at most 100 ids per request.","details":{"received":137,"limit":100}}}` |

前端经验法则：任何 4xx/5xx 且 `code` 在上表中 → 渲染**能力横幅**（而非 toast）。对 `CONCURRENT_MODIFICATION` 与 `CROSS_WORKSPACE_*`，改为渲染表单内联错误。

---

## 3. REST 接口

### 3.0 能力（公开）

暴露分层 + 自主度 + MCP + 向量嵌入状态。**无需认证** —— 前端启动时会在登录页之前拉取该接口，以便登录界面显示分层徽标。

| 方法 | 路径 | 用途 |
|--------|------|--------|
| GET | `/capabilities` | 公开；完整快照 |
| GET | `/capabilities/health` | 公开；轻量：`{tier, status, uptime}`，用于 k8s 存活探针 |

> 权威 schema：见 [CAPABILITY_TIERS.md § 10](./CAPABILITY_TIERS.md#10-capability-endpoint-contract)。下方结构逐字镜像该章节；此处若出现偏差，属于本文档的缺陷，而非契约的缺陷。

**`GET /capabilities` 响应示例（CLOUD 分层）：**
```json
{
  "tier": "CLOUD",
  "llm": {
    "provider": "anthropic",
    "model": "claude-sonnet-4-5",
    "base_url": null,
    "is_test_provider": false
  },
  "embeddings": {
    "enabled": true,
    "backend": "openai",
    "model": "text-embedding-3-small",
    "dim": 1536
  },
  "features": {
    "manual_tcm": true,
    "deterministic_runner": true,
    "deterministic_generator_openapi": true,
    "deterministic_generator_recorder": true,
    "deterministic_generator_crawler": true,
    "ai_generation": true,
    "ai_execution_agentic": true,
    "ai_diagnose": true,
    "ai_conversation": true,
    "semantic_search": true,
    "fts_search": true,
    "auto_defect_filing_ai": true,
    "auto_defect_filing_rule": true
  },
  "autonomy": {
    "available": ["manual", "assist", "semi_auto", "auto"],
    "default": "assist"
  },
  "mcpProviders": [
    { "id": "mcp_aaa", "name": "playwright-mcp", "kind": "playwright", "health": "healthy", "isDefault": true },
    { "id": "mcp_bbb", "name": "api-mcp",        "kind": "api",        "health": "healthy", "isDefault": true },
    { "id": "mcp_ccc", "name": "postgres-mcp",   "kind": "postgres",   "health": "unknown", "isDefault": false }
  ],
  "version": "1.0.0"
}
```

**`GET /capabilities/health` 响应示例：**
```json
{ "tier": "ZERO", "status": "ok", "uptimeSec": 123456 }
```

### 3.1 认证与工作区

| 方法 | 路径 | 用途 |
|--------|------|--------|
| GET | `/auth/me` | 当前用户 + 成员关系 |
| GET | `/workspaces` | 列出用户的工作区 |
| POST | `/workspaces` | 创建工作区 |
| GET | `/workspaces/:id` | 工作区详情 |
| PATCH | `/workspaces/:id` | 更新工作区设置 |
| GET | `/workspaces/:id/members` | 列出成员 |
| POST | `/workspaces/:id/members` | 邀请成员（email + role） |
| DELETE | `/workspaces/:id/members/:userId` | 移除成员 |
| DELETE | `/workspaces/:id` | **仅 OWNER** —— 销毁工作区；返回 `202 Accepted` + 异步清理任务 id |
| GET | `/audit-logs` | 工作区范围的审计轨迹，游标分页（`?cursor=&action=&resource_type=&user_id=&from=&to=&limit=50`） |

**M1e 本地认证 + 仅邀请制入驻**

| 方法 | 路径 | 用途 |
|--------|------|--------|
| POST | `/auth/cookie/login` | 密码登录；FastAPI-Users 表单体 `username` + `password`；设置 `divine_session` Cookie |
| POST | `/auth/forgot-password` | 启动重置密码流程；在 SMTP 就绪前，将加密的重置链接留存供超级管理员查看 |
| POST | `/auth/reset-password` | 完成 FastAPI-Users 重置密码流程 |
| PATCH | `/api/v1/users/me/password` | 当前用户修改密码；需要 `current_password` + `new_password` |
| POST | `/api/v1/workspaces/:id/invitations` | ADMIN/OWNER 创建邀请链接；仅返回一次原始链接 |
| GET | `/api/v1/workspaces/:id/invitations` | ADMIN/OWNER 列出邀请 |
| POST | `/api/v1/invitations/:id/revoke` | ADMIN/OWNER 撤销邀请 |
| POST | `/api/v1/invitations/:id/resend` | ADMIN/OWNER 轮换令牌并仅返回一次新的原始链接 |
| GET | `/api/v1/invitations/validate?token=` | 为 `/accept-invite` 提供公开邀请校验 |
| POST | `/api/v1/auth/accept-invite` | 公开接受邀请；请求体要求 `email` 与邀请匹配（个人、一次性链接）。创建被邀请的账号，或认领一个未激活的占位账号，并签发会话 Cookie。若该 email 已拥有活跃账号，则仅附加成员关系（`requires_login: true`，不发 Cookie）—— 账号本身绝不被修改 |
| POST | `/api/v1/admin/users/:userId/reset-password` | 仅 `is_superuser`；返回一次性临时密码 |
| GET | `/api/v1/admin/password-reset-requests` | 仅 `is_superuser`；解密后列出重置链接 |
| GET/PATCH | `/users/me` | FastAPI-Users 自带路由（无前缀，**不在** `/api/v1` 下）。`PATCH` 接受 `{name}` —— Divine 在 `UserRead`/`UserUpdate` 上新增的字段 —— 用于重命名当前登录用户。`email`/`password` 字段虽存在于 schema，但 Web UI 不使用，改动走上面的专用路由 |

**程序化 API 密钥**（`routers/api_keys.py`）—— 密钥以 `Role.QA` 身份认证（见 `deps/api_key.py`），因此下文各处都拒绝 VIEWER。

| 方法 | 路径 | 用途 |
|--------|------|--------|
| GET | `/api/v1/workspaces/:id/api-keys` | 列出密钥。ADMIN/OWNER 可见工作区全部密钥（令牌可再次复制）；QA 仅可见自己创建的密钥（`key: null`） |
| POST | `/api/v1/workspaces/:id/api-keys` | 签发密钥。**QA/ADMIN/OWNER** —— 明文 `key` 仅返回一次 |
| DELETE | `/api/v1/workspaces/:id/api-keys/:keyId` | 撤销密钥。QA 只能撤销自己的（否则 404）；ADMIN/OWNER 可撤销任意 |
| GET | `/api/v1/api-keys/whoami` | 校验密钥（Bearer 或 `X-API-Key`）；返回其认证到的工作区 |

M1e 之后 `POST /auth/register` 有意不挂载。首次安装引导完成后，Divine OSS 即仅限邀请。

**DELETE `/workspaces/:id`** 请求体（必填）：
```json
{ "confirm_slug": "acme-prod" }
```
`confirm_slug` 必须等于工作区的 `slug`。不匹配 → `400`，且 `details.expectedSlug` 被脱敏。成功时：
```json
{ "jobId": "job_xxx", "status": "QUEUED" }
```
清理是异步的：拆除 MCP 服务商会话、删除 R2 中的产物、按资源族各用一个事务删除行。订阅 `workspace:<wsId>` 获取终态 `workspace.deleted` 事件（或轮询 `GET /jobs/:jobId` —— 这不在 M1d 范围内）。

**GET `/audit-logs`** 说明：
- `action` 支持 glob（`integration.*`、`case.deleted`、`*`）。默认全部。
- `from` / `to` 为 ISO 8601 UTC，闭区间。
- `limit` 默认 50，最大 200。
- 游标不透明（编码 `(created_at, id)` 对）。响应中缺少 `next_cursor` 时，说明调用方已到达日志头部。
- 若调用方在工作区中低于 `ADMIN`，返回 `403`。

响应：
```json
{
  "items": [
    {
      "id": "audit_xxx",
      "action": "case.updated",
      "resourceType": "test_case",
      "resourceId": "TC-1045",
      "userId": "u_maya",
      "createdAt": "2026-05-26T07:11:00Z",
      "details": { "diff": { "priority": ["P1", "P0"] } }
    }
  ],
  "next_cursor": "eyJjcmVhdGVkQXQiOiI..."
}
```

### 3.2 项目

| 方法 | 路径 | 用途 |
|--------|------|--------|
| GET | `/projects` | 列出项目（工作区范围） |
| POST | `/projects` | 创建项目 |
| GET | `/projects/:id` | 详情 |
| PATCH | `/projects/:id` | 更新 |
| DELETE | `/projects/:id` | 软删除 |

### 3.3 测试用例

| 方法 | 路径 | 用途 |
|--------|------|--------|
| GET | `/test-cases` | 列表，支持过滤：`?suiteId&status&source&priority&tag&q` |
| POST | `/test-cases` | 创建手工用例 |
| GET | `/test-cases/:id` | 详情（含步骤） |
| PATCH | `/test-cases/:id` | 更新元数据（遵循 `If-Unmodified-Since`） |
| DELETE | `/test-cases/:id` | 软删除 |
| POST | `/test-cases/:id/restore` | 恢复软删除的用例；幂等 |
| POST | `/test-cases/:id/duplicate` | 克隆 |
| POST | `/test-cases/:id/run` | 触发临时执行 |
| PATCH | `/test-cases/:id/steps` | 替换全部步骤（原子，遵循 `If-Unmodified-Since`） |
| PATCH | `/test-cases/:id/steps/reorder` | 对已有步骤 id 做原子重排 |
| POST | `/test-cases/:id/steps` | 追加步骤 |
| POST | `/test-cases/:id/self-heal/propose` | 提出仅涉及选择器的修复方案（LOCAL/CLOUD，自主度 assist+） |
| POST | `/test-cases/:id/self-heal/apply` | 应用已批准的修复，带过期代码保护 |
| POST | `/test-cases/bulk-update` | 对 ≤100 个用例执行批量操作（单事务） |
| POST | `/steps/test-once` | 通过 MCP 执行器派发单个步骤；返回内联结果 + 产物 url（角色：QA+） |

**POST `/test-cases/:id/restore`** —— 无请求体。返回 `204 No Content`。成功恢复后再次 POST 仍返回 `204`（幂等）。用例从未存在或已被硬删除则返回 `404`。

**POST `/test-cases/bulk-update`** 请求体：
```json
{
  "ids": ["TC-1045", "TC-1046", "TC-1047"],
  "action": "set_priority",
  "payload": { "priority": "P0" }
}
```
合法的 `action` 取值：`delete`（软删除）、`move_to_suite`（需 `payload.suiteId`）、`set_priority`（`payload.priority`）、`add_tags`（`payload.tags: string[]`）、`remove_tags`（`payload.tags: string[]`）。

- 每请求硬上限 **100** 个 id → 超出则 `400 BULK_LIMIT_EXCEEDED`。
- 所有 id 必须属于调用方工作区 → 否则 `400 CROSS_WORKSPACE_IDS`，并带违规 id。
- 在单个数据库事务中执行；要么全部行变更，要么全部不变。
- 每个被变更的用例产出一条 `audit_log` 记录；响应返回这些 id，便于 UI 对应。

响应：
```json
{ "updated": 3, "audit_ids": ["audit_a", "audit_b", "audit_c"] }
```

**PATCH `/test-cases/:id/steps/reorder`** 请求体：
```json
{ "step_ids_in_order": ["step_a", "step_c", "step_b"] }
```
原子：每个已存在的步骤 id 必须恰好出现一次；否则 `400`，带 `details.missing` / `details.duplicate` / `details.unknown`。返回更新后的步骤列表（结构与 `GET /test-cases/:id` 的 `steps` 相同）。

**选择器自愈。** `POST /test-cases/:id/self-heal/propose` 接受：

```json
{
  "step_id": "step_a",
  "error": "Timeout waiting for locator('#submit')",
  "dom_snapshot": "<button data-testid=\"save\">Save</button>"
}
```

响应包含 `old_selector`、`new_selector`、`updated_code`、理由说明、置信度，以及用于乐观锁的 `code_sha256` 指纹。服务端会校验该失败确实带有选择器漂移的证据，且恰好只有一个选择器字段发生变化；模型不能替换任意步骤代码。

`POST /test-cases/:id/self-heal/apply` 提交已审阅的选择器对以及 `code_sha256`。当自主度为 `manual`、工作区为 ZERO，或步骤在提案之后发生变化时，该请求被拒绝。此变更会写入审计日志。在常规执行中，完整的 propose → save → 单次重试 流程仅在自主度为 `auto` 且生效的 `exec_self_heal_enabled=true` 时自动发生；assist 与 semi-auto 仍需人工批准。auto 模式先将补丁暂存于内存，只有在单次重试通过时才持久化。

**POST `/steps/test-once`** 请求体：
```json
{
  "step": {
    "action": "Open /login",
    "expected": "Login form visible",
    "mcpProvider": "playwright-mcp",
    "targetKind": "FE_WEB",
    "code": "await page.goto('/login'); await expect(page.locator('form')).toBeVisible();"
  },
  "context": {
    "env": "staging",
    "variables": { "BASE_URL": "https://staging.example.com" }
  }
}
```
同步执行：使用工作区的默认路由，通过 MCP 执行器派发一个步骤（可通过设置 `step.mcpProvider` 覆盖）。返回：
```json
{
  "outcome": "PASS",
  "durationMs": 812,
  "logs": [
    { "level": "info", "message": "navigation complete", "time": "..." }
  ],
  "artifacts": [
    { "kind": "screenshot", "url": "https://r2.divine.io/signed/..." }
  ]
}
```
角色门禁：`QA` 或更高。错误以标准 MCP 错误向外传播（`MCP_PROVIDER_NOT_REGISTERED`、`MCP_PROVIDER_UNHEALTHY`、`STEPS_REQUIRE_CODE_IN_ZERO_LLM`）。供 [UI_SPEC §3.2.2 "Test step now"](./UI_SPEC.md) 的内联按钮使用。

**POST `/test-cases` 示例**：
```json
{
  "suiteId": "ckxxxx",
  "name": "使用正确密码登录",
  "description": "...",
  "priority": "P0",
  "source": "MANUAL",
  "steps": [
    {
      "order": 1,
      "action": "Open /login",
      "expected": "Login form visible",
      "mcpProvider": "playwright-mcp",
      "targetKind": "FE_WEB",
      "code": "await page.goto('/login'); await expect(page.locator('form')).toBeVisible();"
    },
    {
      "order": 2,
      "action": "Type valid creds",
      "expected": "Dashboard loads",
      "mcpProvider": "playwright-mcp",
      "targetKind": "FE_WEB"
    }
  ],
  "tags": ["smoke", "auth"]
}
```

**步骤校验器行为（按分层）。** 校验器在 `POST /test-cases` 与 `PATCH /test-cases/:id/steps` 上运行：

| 分层 | 步骤含 `code` | 步骤仅有 `action` | 两者皆缺 |
|------|-----------------|-----------------------|-------------------|
| **ZERO** | 接受 | **400 `STEPS_REQUIRE_CODE_IN_ZERO_LLM`**（工作区须设置 `strict_zero_validation=true`，默认开启） | 400 无效 |
| **LOCAL/CLOUD** | 接受 | 接受（执行时把 action→code 翻译） | 400 无效 |

在所有分层中 `mcpProvider` 均为必填；字段缺失 → 若该名称对工作区未知则 400 `MCP_PROVIDER_NOT_REGISTERED`，否则接受。`targetKind` 省略时默认 `FE_WEB`。

### 3.4 测试集

| 方法 | 路径 | 用途 |
|--------|------|--------|
| GET | `/suites?projectId=...` | 列表 |
| POST | `/suites` | 创建 |
| PATCH | `/suites/:id` | 重命名 / 重排（可选 `case_order: string[]` 用于原子重排用例） |
| DELETE | `/suites/:id` | 软删除（级联需确认） |
| POST | `/suites/:id/restore` | 恢复软删除的测试集；幂等（返回 204） |

**PATCH `/suites/:id`** 请求体字段（均可选，至少提供一个）：
```json
{
  "name": "Smoke — Checkout",
  "description": "...",
  "case_order": ["TC-1045", "TC-1046", "TC-1047"]
}
```
提供 `case_order` 时，当前位于该测试集中的每个用例 id 必须恰好出现一次；否则 `400`，带 `details.missing` / `details.unknown`。不属于该测试集的用例 id → 若属跨工作区则 `400 CROSS_WORKSPACE_IDS`，否则 `400` 带 `details.notInSuite`。重排与任何元数据更新在同一事务中执行。

**POST `/suites/:id/restore`** —— 无请求体。返回 `204 No Content`。幂等：恢复后再次 POST 仍返回 `204`。**不会**自动恢复子用例 —— 需通过 `POST /test-cases/:id/restore` 逐个恢复（或将来的 `POST /suites/:id/restore?cascade=true`，不在 M1d 范围内）。

### 3.5 执行

| 方法 | 路径 | 用途 |
|--------|------|--------|
| GET | `/runs` | 列表，过滤：`?status&projectId&branch&env` |
| POST | `/runs` | 创建并排队执行 |
| GET | `/runs/:id` | 详情（含汇总） |
| GET | `/runs/:id/steps` | 执行的步骤及其结果 |
| GET | `/runs/:id/logs?cursor=...` | 便于流式消费的游标分页 |
| GET | `/runs/:id/artifacts` | 列出产物 |
| GET | `/runs/:id/artifacts/:artifactId` | 签名 URL（预签名 S3 或流式网关 URL） |
| GET | `/runs/:id/artifacts/:artifactId/raw` | 流式读取产物（支持 range 请求，token/cookie/key 认证） |
| HEAD | `/runs/:id/artifacts/:artifactId/raw` | 元数据探测（Content-Length、ETag、Accept-Ranges） |
| POST | `/runs/:id/cancel` | 取消 |
| POST | `/runs/:id/rerun` | 以相同执行配置重新触发 |

**POST `/runs` 示例**：
```json
{
  "projectId": "ckxxxx",
  "name": "Checkout E2E · Chrome 124",
  "selection": { "type": "suite", "ids": ["ckxxxx"] },
  // or { "type": "cases", "ids": ["TC-1045", "TC-1046"] }
  // or { "type": "tag", "tags": ["smoke"] }
  "branch": "main",
  "commitSha": "a7f3e21",
  "env": "staging",
  "trigger": "MANUAL",
  "parallelism": 4,
  "mcpRoutingOverride": {
    "FE_WEB": "playwright-mcp-headful",
    "BE_REST": "api-mcp"
  }
}
```

> `mcpProvider` 在一次执行上**不再是顶层字段** —— 每个 `TestStep` 各自携带。可选的 `mcpRoutingOverride` 建立 `targetKind → 服务商名称` 映射，使单次执行可按分类切换服务商（例如把 headless 换成 headful）。执行器会把 `tier_at_runtime` 持久化到 `Run` 行，以便历史复现保持正确。

### 3.6 缺陷

| 方法 | 路径 | 用途 |
|--------|------|--------|
| GET | `/defects` | 列表，过滤：`?status&severity&assigneeId&component` |
| POST | `/defects` | 手工创建（agent 内部也使用同一接口） |
| GET | `/defects/:id` | 详情 |
| PATCH | `/defects/:id` | 更新（status、assignee、severity） |
| POST | `/defects/:id/sync-external` | 强制重新同步到 Jira/Linear |
| GET | `/defects/:id/timeline` | 活动日志 |

### 3.7 需求与可追溯性

| 方法 | 路径 | 用途 |
|--------|------|--------|
| GET | `/requirements` | 列表（含关联计数） |
| POST | `/requirements` | 创建 |
| GET | `/requirements/:id` | 详情（含关联用例 + 缺陷） |
| POST | `/requirements/:id/links` | 新增关联 `{ caseId }` |
| DELETE | `/requirements/:id/links/:caseId` | 移除关联 |
| GET | `/traceability/matrix?projectId=...` | 用于网格视图的完整矩阵 |

**矩阵响应示例**：
```json
{
  "requirements": [
    { "id": "REQ-401", "title": "Sign in with Google", "tests": ["TC-1045"], "defects": ["SUIT-1284"] }
  ],
  "cases": [ { "id": "TC-1045", "name": "...", "source": "AI", "status": "FAIL" } ],
  "defects": [ { "id": "SUIT-1284", "title": "...", "severity": "CRITICAL", "status": "OPEN" } ]
}
```

### 3.8 分析

| 方法 | 路径 | 用途 |
|--------|------|--------|
| GET | `/analytics/kpis?projectId&period=7d` | 通过率、耗时、执行次数 |
| GET | `/analytics/pass-rate?projectId&period=30d` | 时间序列 |
| GET | `/analytics/flaky?projectId&minRate=0.05` | 不稳定用例列表 |
| GET | `/analytics/heatmap?projectId&period=14d` | 执行次数网格（日 × 小时） |
| GET | `/analytics/readiness?projectId` | 发布就绪评分 + 阻塞项 |
| GET | `/analytics/coverage?projectId` | 按测试集 + 需求维度的覆盖 |

### 3.9 集成

| 方法 | 路径 | 用途 |
|--------|------|--------|
| GET | `/integrations` | 列出工作区的集成 |
| POST | `/integrations` | 连接新集成 |
| GET | `/integrations/:id` | 详情（密钥脱敏） |
| PATCH | `/integrations/:id` | 更新配置 |
| POST | `/integrations/:id/test` | 冒烟测试连接（针对已存在、已持久化的集成） |
| DELETE | `/integrations/:id` | 断开 |
| POST | `/integrations/:id/sync` | 触发手动同步 |
| POST | `/integrations/jira/test-connection` | 在持久化**之前**校验 Jira 凭据 |
| POST | `/integrations/github/test-connection` | 在持久化**之前**校验 GitHub App 凭据 |

**保存前凭据校验。** `*/test-connection` 接口用给定的环境变量启动一次相应的 MCP 适配器，调用一个廉价的「whoami」类工具，然后丢弃该进程。它们从不在 `integrations` 中持久化任何行。设置 → 集成 的连接弹窗用它来在用户点击保存之前更新表单的状态胶囊。M1d 的 Jira 仅提供 **PAT / cloud-token**（无 OAuth 流程）；OAuth 推迟到 v1.x。

**POST `/integrations/jira/test-connection`** 请求体：
```json
{
  "jira_url": "https://acme.atlassian.net",
  "jira_email": "ops@acme.com",
  "jira_token": "ATATT3xFfGF0...",
  "jira_auth_type": "cloud_token"
}
```
`jira_auth_type` ∈ `cloud_token | pat`。以环境变量 `JIRA_URL` / `JIRA_EMAIL` / `JIRA_TOKEN` / `JIRA_AUTH_TYPE` 启动 `jirac-mcp`，然后针对 `GET /rest/api/3/myself` 调用 `jira_api_request` 工具。响应：
```json
{ "ok": true, "account_id": "5b10ac8d82e05b22cc7d4ef5", "display_name": "张敏" }
```
或
```json
{ "ok": false, "error": { "code": "JIRA_AUTH", "message": "401 Unauthorized" } }
```

**POST `/integrations/github/test-connection`** 请求体：
```json
{
  "app_installation_id": "48291023",
  "private_key_pem": "<PEM-encoded RSA private key — see docs/DEPLOYMENT.md for GitHub App setup>"
}
```
用由 App 私钥派生出的 installation token 启动 `github-mcp-server`，调用 `get_authenticated_user`（若 App 令牌不可用用户接口，则改用 `list_repositories`）。响应结构与 Jira 一致：`{ ok, account_id?, display_name?, error? }`。该接口绝不持久化 `private_key_pem` 字段，也绝不记录日志。

两个接口端到端强制 10s 超时，并要求角色 `ADMIN`+。

**MCP 集成 POST 请求体**：
```json
{
  "kind": "MCP_BROWSER_USE",
  "name": "Browser-Use Staging",
  "config": {
    "endpoint": "browser-use://staging",
    "concurrency": 4,
    "headless": true
  },
  "secrets": {
    "apiKey": "buk_xxxxx"
  }
}
```

> 为 OSS 转型扩展了 `kind` 枚举。合法取值：`GITHUB, GITLAB, JENKINS, JIRA, LINEAR, SLACK, OPENAPI, MCP_BROWSER_USE, MCP_PLAYWRIGHT, MCP_CUSTOM, MCP_API, MCP_POSTGRES, MCP_KUBERNETES, MCP_GRAPHQL, MCP_GRPC, MCP_APPIUM, MCP_MONGO, MCP_MYSQL`。完整列表见 [DATA_MODEL.md §6](./DATA_MODEL.md#6-enums)。对于 `MCP_*` 类，优先使用 [§3.16 MCP Providers](#316-mcp-providers) 下的专用 MCP 注册表 —— `/integrations` 接口保留用于向后兼容以及 CI/CD 服务商。

### 3.10 Agent（AI）

| 方法 | 路径 | 用途 |
|--------|------|--------|
| POST | `/agent/sessions` | 开始新的 agent 会话 |
| GET | `/agent/sessions/:id` | 会话 + 消息 |
| POST | `/agent/sessions/:id/messages` | 发送用户消息（返回 SSE 流） |
| POST | `/agent/generate/cases` | 一次性生成，详见下文 |
| POST | `/agent/diagnose/defect/:defectId` | 重新执行根因分析 |
| POST | `/agent/suggest/edge-cases` | 为已有用例提供边界场景建议 |

**POST `/agent/generate/cases`** 请求：
```json
{
  "source": "PRD",   // PRD | OPENAPI | URL_SEMANTIC | MCP
  "input": {
    "type": "text",
    "value": "PRD-2026-Q1 § 4.2 ..."
    // OR { "type": "url", "value": "https://api.divine.io/openapi.json" }
    // OR { "type": "documentId", "value": "doc_xxx" }
  },
  "targetSuiteId": "ckxxxx",
  "targetKind": "FE_WEB",   // optional, classifier override
  "options": {
    "maxCases": 10,
    "priorityHint": "P0",
    "tagPrefix": "oauth"
  }
}
```

响应：**Server-Sent Events** 流
```
event: progress
data: { "stage": "reading", "message": "Reading PRD section..." }

event: case
data: { "id": "draft_1", "publicId": "TC-1050", "name": "Google OAuth — happy path", "steps": [...] }

event: case
data: { "id": "draft_2", ... }

event: complete
data: { "totalGenerated": 5, "sessionId": "sess_xxx", "tokensUsed": 4821 }
```

前端使用 EventSource，在用例流式返回时即时渲染。

**`/agent/generate/cases` 的分层行为。** 四种 `source` 取值都需要 LLM。在 ZERO 分层下该接口**总是**报错 —— 但错误形态取决于是不是存在确定性替代方案：

| `source` | 在 ZERO 下的行为 | 在 LOCAL / CLOUD 下的行为 |
|----------|----------------|--------------------------|
| `PRD` | **503 `LLM_DISABLED`**（无确定性等价物） | 流式返回用例 |
| `URL_SEMANTIC` | **503 `LLM_DISABLED`**（启发式爬虫 ≠ 语义理解） | 流式返回用例 |
| `MCP` | **503 `LLM_DISABLED`**（由 LLM 驱动的工具发现） | 流式返回用例 |
| `OPENAPI` | **400 `INVALID_SOURCE_FOR_TIER`**，并带提示 `{"useEndpoint":"/api/v1/generators/openapi"}` —— 确定性的 `/generators/openapi` 无需 LLM 即可产出相同的用例，调用方应改用该接口 | 流式返回用例 |

> 在 ZERO 下对 `OPENAPI` 返回 **400 + 提示**（而不是自动路由）是有意为之：让 `/agent/*` 保持「AI agent 接口」的语义，并显式暴露确定性替代品，从而让用户学会使用正确的工具。见 [§3.17 Generators](#317-generators)。

400 响应体示例：
```json
{
  "error": {
    "code": "INVALID_SOURCE_FOR_TIER",
    "message": "OpenAPI generation is deterministic and available in ZERO tier via /generators/openapi.",
    "details": { "source": "OPENAPI", "tier": "ZERO", "useEndpoint": "/api/v1/generators/openapi" }
  }
}
```

### 3.11 文档（RAG 来源）

| 方法 | 路径 | 用途 |
|--------|------|--------|
| GET | `/documents` | 列出已索引的来源 |
| POST | `/documents` | 新增（PRD URL、OpenAPI URL、前端 URL） |
| POST | `/documents/:id/resync` | 重新索引 |
| DELETE | `/documents/:id` | 移除 + 丢弃分块 |

### 3.12 Webhook（来自 CI/git 服务商的入站请求）

| 方法 | 路径 | 服务商 |
|--------|------|----------|
| POST | `/webhooks/github` | GitHub Actions、push、PR |
| POST | `/webhooks/gitlab` | GitLab CI |
| POST | `/webhooks/jenkins` | Jenkins 构建后 |
| POST | `/webhooks/jira` | Jira 议题更新（用于状态回同步） |

每个 webhook 都用集成接入时设置的密钥校验 HMAC 签名。

### 3.13 SDK / 公开 API（供用户集成）

同一批 `/api/v1/*` 接口，但使用 Bearer 令牌。每个令牌限流 1000 req/min。

附加辅助接口：
| 方法 | 路径 | 用途 |
|--------|------|--------|
| POST | `/sdk/runs/start` | 精简形式：`{ tag, branch, commit }` → 返回 runId |
| POST | `/sdk/runs/:id/report` | 外部执行器上报步骤结果 |
| POST | `/sdk/runs/:id/complete` | 收尾定稿 |

### 3.14 LLM 配置

工作区范围的服务商 LLM 配置。密钥以 AES-GCM 加密存储（[DATA_MODEL.md §12](./DATA_MODEL.md#12-encryption-aes-gcm)）；API 绝不返回明文密钥。

| 方法 | 路径 | 用途 |
|--------|------|--------|
| GET | `/workspaces/:id/llm-config` | 当前配置（密钥脱敏为 `sk-****`） |
| PUT | `/workspaces/:id/llm-config` | 设置/轮换服务商 + 密钥（密钥只写） |
| POST | `/workspaces/:id/llm-config/test` | LiteLLM `health_check` 往返测试 |
| DELETE | `/workspaces/:id/llm-config` | 清除配置；下次能力刷新时分层降级为 ZERO |
| GET | `/workspaces/:id/llm-config/models` | 列出所配置服务商的可用模型（供 设置 → LLM 的模型下拉框使用） |
| POST | `/workspaces/:id/llm-config/chatgpt/login` | 启动「Sign in with ChatGPT」流程（ADMIN+） |
| GET | `/workspaces/:id/llm-config/chatgpt/login/:flowId` | 轮询该流程：用户批准前为 `pending` |
| POST | `/workspaces/:id/llm-config/chatgpt/login/:flowId/finish` | 把已批准的登录态保存为当前配置 |
| DELETE | `/workspaces/:id/llm-config/chatgpt/login/:flowId` | 放弃该流程 |

**GET `/workspaces/:id/llm-config/models` 响应。** 返回 `provider` 查询参数所指服务商的模型元数据数组。数据由 `apps/api/src/divine_api/routers/llm_config.py` 中的精选目录支撑。对于 Code Assist 类服务商（`google-codeassist`、`antigravity`）—— 其登录态即工作区的当前配置 —— 会先读取账号自身的可用权益列表，目录作为回退：Antigravity 的模型集合变动足够频繁，随版本发布的表会很快过时。无目录条目的服务商返回空数组。

```json
{
  "provider": "anthropic",
  "models": [
    {
      "id": "claude-sonnet-4-5-20250929",
      "name": "Claude Sonnet 4.5",
      "contextWindow": 200000,
      "maxOutput": 8192,
      "pricing": { "input_per_1m_usd": 3.00, "output_per_1m_usd": 15.00 }
    },
    {
      "id": "claude-haiku-4-5",
      "name": "Claude Haiku 4.5",
      "contextWindow": 200000,
      "maxOutput": 8192,
      "pricing": { "input_per_1m_usd": 0.80, "output_per_1m_usd": 4.00 }
    }
  ]
}
```

**PUT `/workspaces/:id/llm-config`** 请求体：
```json
{
  "provider": "anthropic",      // anthropic | openai | gemini | groq | openrouter | ollama | llamacpp | vllm | lmstudio | …
  "model": "claude-sonnet-4-5-20250929",
  "apiKey": "sk-ant-…",         // write-only; never returned
  "config": {                    // optional, provider-specific
    "baseUrl": "https://api.anthropic.com",
    "timeoutMs": 60000,
    "conversation_model": "claude-haiku-4-5"   // optional override for CONVERSATION mode; defaults to provider's smallest model (e.g. claude-haiku-4-5, gpt-4o-mini). Other modes use top-level `model`.
  }
}
```

> `config_json.conversation_model` 让工作区在 AI 聊天面板使用廉价/快速的小模型，同时为 GENERATION / EXECUTION / DIAGNOSIS 保留重量级的 `model`。省略时，`packages/agent/providers/litellm_router.py` 中的 agent 解析器会从 `GET /llm-config/models` 返回的目录中挑选该服务商最小的模型。

**GET 响应**（密钥脱敏）：
```json
{
  "id": "llmcfg_xxx",
  "provider": "anthropic",
  "model": "claude-sonnet-4-5-20250929",
  "apiKeyHint": "sk-ant-…last4",
  "config": { "baseUrl": "https://api.anthropic.com", "timeoutMs": 60000 },
  "isActive": true,
  "lastValidatedAt": "2026-05-26T07:11:00Z",
  "authMethod": "api_key",      // api_key | oauth
  "oauthAccount": null,          // signed-in ChatGPT account, when authMethod=oauth
  "createdAt": "...",
  "updatedAt": "..."
}
```

#### 使用 ChatGPT 登录

粘贴密钥之外的另一条路：管理员用自己的 ChatGPT 账号完成认证，Divine 存储得到的凭据（AES-GCM，`llm_configs.oauth_tokens_encrypted`），并在读取路径上刷新它。实现基于开源 Codex CLI 流程 —— OpenAI 并未为此发布第三方 OAuth 计划 —— 因此 Divine 复用 Codex 的公开 client id，可通过 `DIVINE_CHATGPT_OAUTH_CLIENT_ID` 覆盖。

**POST `/chatgpt/login`** 请求体 `{ "mode": "auto" }`（`auto` | `device` | `browser`）。只有来自 localhost 的请求，`auto` 才解析为 `browser`：重定向必须落到操作者所在机器的 1455 端口，因为该 OAuth 客户端只把这一条重定向 URI 列入白名单。其余情况一律使用设备码，无需监听端口。

```json
// mode=device
{ "flowId": "…", "mode": "device",
  "verificationUrl": "https://auth.openai.com/codex/device",
  "userCode": "ABCD-EFGH", "intervalS": 5 }
// mode=browser
{ "flowId": "…", "mode": "browser", "authorizeUrl": "https://auth.openai.com/oauth/authorize?…", "intervalS": 2 }
```

**GET `/chatgpt/login/:flowId`** → `{"status":"pending"}`，随后 `{"status":"ready","account":"dev@example.com"}`，或 `{"status":"error","code":"DEVICE_POLL_FAILED","message":"…"}`。一旦就绪，轮询是幂等的 —— 一次性授权码只会被消耗一次。流程随其设备码在 15 分钟后过期，此后为 `UNKNOWN_FLOW`。

**POST `/chatgpt/login/:flowId/finish`** 请求体：
```json
{ "credentialMode": "subscription", "model": "gpt-5.6" }
```
* `subscription` —— 保留令牌；服务商变为 `chatgpt`，调用消耗用户的 ChatGPT 套餐。经由 `divine_core.llm_credentials` 路由，它提供后端 URL 与 `chatgpt-account-id` 请求头，并在令牌距过期不足五分钟时刷新。**尚未在真实端点上验证** —— 它可能只接受 Responses-API 的载荷，那样就需要替换 OpenAI 协议映射；UI 将该选项标注为实验性。
* `api_key` —— 用 id token 换取真实的 OpenAI API key（RFC 8693 令牌交换）；服务商变为 `openai`，用量按 API 费率计费。

返回与 `GET /llm-config` 相同的响应体，副作用与 `PUT` 一致。失败时以 **422** 应答 `{"code": …, "message": …}` —— 例如 `NOT_APPROVED`、`UNKNOWN_FLOW`、`API_KEY_EXCHANGE_FAILED`、`CALLBACK_PORT_BUSY`。

#### 使用 Google 登录

在 Google 上是同样的思路，结果存为服务商 `google-vertex`：Divine 以登录用户的身份调用 Vertex AI 的 OpenAI 兼容端点。内置 OAuth 客户端即 Gemini CLI 的公开客户端；运维方可用 `DIVINE_LLM_GOOGLE_OAUTH_CLIENT_ID` / `_SECRET` 覆盖它，该客户端必须是 **Desktop app** 类型（只有该类型接受 `http://127.0.0.1:<any port>` 重定向）。

**POST `/google/login`** 请求体 `{ "mode": "auto" }`（`auto` | `browser` | `paste`）。只有来自 localhost 的请求，`auto` 才解析为 `browser`，此时重定向能落到回环监听上。其余情况一律 `paste`。没有设备码选项：Google 仅对 `openid`/`email`/`profile`、Drive 与 YouTube 作用域允许该流程，而本登录需要 `cloud-platform`。

```json
{ "flowId": "…", "mode": "browser", "authorizeUrl": "https://accounts.google.com/o/oauth2/v2/auth?…", "intervalS": 2 }
```

**GET `/google/login/:flowId`** → `{"status":"pending"}`，随后 `{"status":"ready","email":"dev@example.com","hasRefreshToken":true}`，或 `{"status":"error","code":"CODE_EXCHANGE_FAILED","message":"…"}`。仅在 `browser` 模式下有实际意义；`paste` 没有可等待的监听。

**POST `/google/login/:flowId/callback`** 请求体 `{ "callbackUrl": "http://127.0.0.1:8765/?state=…&code=…" }`。这是 `paste` 的兜底：浏览器落到一个无人应答的回环 URL，用户把地址栏内容复制回来。返回与轮询相同的响应体。若 URL 来自另一次登录，则应答 **422** `STATE_MISMATCH`。

**GET `/google/login/:flowId/projects`** → `{"projects":[{"projectId":"…","name":"…"}]}`。Vertex 端点所基于的项目无法从令牌推导出来，必须选定；该接口把这件事变成一个选择项，而不是手工敲 id。当 Resource Manager 被禁用或账号缺少 `resourcemanager.projects.get` 时，应答 `{"projects":[]}` —— 此时 UI 改为要求输入 id，因为登录本身已经成功。未批准前：**422** `NOT_APPROVED`。

**GET `/google/login/:flowId/models`** → `{"provider":"google-codeassist","models":[{"id":"…"}]}`。登录账号可调用的模型。当该界面无法读取时返回空列表；此时 UI 允许手工输入模型。仅对 Code Assist 后端有意义。

**POST `/google/login/:flowId/finish`** 请求体：
```json
{ "model": "gemini-2.5-pro", "backend": "code_assist" }
{ "model": "google/gemini-2.5-pro", "backend": "vertex", "gcpProject": "my-project-123", "gcpLocation": "us-central1" }
```
`backend` 决定这一次授权用在何处。`code_assist` 不再要求其他信息 —— 项目从账号中发现，并存为 `google-codeassist`（若登录以 `{"variant":"antigravity"}` 启动，则为 `antigravity`；已为其内置一个客户端，`DIVINE_LLM_ANTIGRAVITY_OAUTH_CLIENT_ID` / `_SECRET` 只用于覆盖该客户端）。`vertex` 需要 `gcpProject` 与 `gcpLocation`，这两者并非装饰 —— 其端点由它们构造。当 Google 未返回 refresh token 时以 **422** `NO_REFRESH_TOKEN` 拒绝，否则会留下一个一小时后就失效的凭据。其他错误码：`NOT_APPROVED`、`UNKNOWN_FLOW`、`OAUTH_CLIENT_UNSET`、`MISSING_VERTEX_TARGET`。

返回与 `GET /llm-config` 相同的响应体，副作用与 `PUT` 一致。

**POST `/test` 响应：**
```json
{ "ok": true, "latencyMs": 412, "modelEcho": "claude-sonnet-4-5-20250929" }
```
或
```json
{ "ok": false, "error": { "code": "PROVIDER_AUTH", "message": "401 from anthropic.com" } }
```

副作用：
- `PUT` ⇒ 重新计算 `workspace_capabilities` 行（分层可能从 ZERO 翻转成 CLOUD/LOCAL）+ 发出 `capability.changed` WS 事件。
- `DELETE` ⇒ 分层回到 ZERO；正在运行的 agent 会话在现有 LLM 上完成，新会话被拒绝。

### 3.15 自主度

| 方法 | 路径 | 用途 |
|--------|------|--------|
| GET | `/workspaces/:id/autonomy` | 当前等级 + 按功能的覆盖 |
| PUT | `/workspaces/:id/autonomy` | 设置等级（`manual` / `assist` / `semi_auto` / `auto`）+ 可选覆盖 |
| GET | `/workspaces/:id/autonomy/audit` | 自主度变更历史的翻页记录 |

**GET 响应：**
```json
{
  "level": "assist",
  "perFeature": {
    "ai_generation": "assist",
    "ai_diagnosis": "assist",
    "defect_filing": "manual"
  },
  "tier": "CLOUD",
  "updatedAt": "2026-05-26T07:00:12Z",
  "updatedBy": "u_maya"
}
```

**PUT 请求体：**
```json
{
  "level": "semi_auto",
  "perFeature": { "defect_filing": "auto" }
}
```

当下游动作超出所配置的等级时，抛出 403 `AUTONOMY_LEVEL_INSUFFICIENT`。按功能的覆盖需要角色 `ADMIN` 或 `OWNER`。每次变更都会向审计表追加一行；通过 `/audit` 呈现。

### 3.16 MCP 服务商

工作区范围的 MCP 服务器注册表。与 `/integrations` 不同 —— 这里是执行测试步骤的运行时适配器。见 [MCP_PLUGINS.md](./MCP_PLUGINS.md)。

| 方法 | 路径 | 用途 |
|--------|------|--------|
| GET | `/mcp/providers` | 列出已注册的 MCP 服务器 + 健康状态 |
| POST | `/mcp/providers` | 注册自定义 MCP 服务器（除非 `validate=false`，否则会校验并发现工具） |
| POST | `/mcp/providers/test-connection` | 试连 + `tools/list`，不持久化（注册弹窗使用） |
| GET | `/mcp/providers/:id` | 详情（密钥脱敏） |
| PATCH | `/mcp/providers/:id` | 更新配置 / 端点 |
| DELETE | `/mcp/providers/:id` | 注销 |
| POST | `/mcp/providers/:id/health` | 强制健康探测（返回最新结果） |
| POST | `/mcp/providers/:id/invoke` | **开发辅助** —— 调用任意工具以校验配置（门禁到 `ADMIN`+） |
| GET | `/mcp/providers/:id/tools` | 列出 MCP 服务器暴露的工具（内省） |
| GET | `/mcp/routing` | 当前的 `targetKind → providerId` 默认映射 |
| PUT | `/mcp/routing` | 覆盖默认路由（工作区范围） |

**POST `/mcp/providers`** 请求体：
```json
{
  "name": "postgres-mcp-staging",
  "kind": "postgres",     // browser-use | playwright | api | postgres | kubernetes | graphql | grpc | appium | mongo | mysql | custom
  "endpoint": "stdio:///opt/mcp/postgres-mcp",
  "transport": "stdio",   // stdio | sse | ws
  "configJson": { "schema": "public", "maxConnections": 4 },
  "secretsJson": { "connectionString": "postgres://…" },
  "isDefaultForTarget": { "DATA": true }
}
```

> **M2-6 已构建：** `GET/POST /mcp/providers`、`GET/PATCH/DELETE /mcp/providers/:id` 已在 [`routers/mcp_providers.py`](../apps/api/src/divine_api/routers/mcp_providers.py) 交付。`GET /mcp/providers` 返回内置服务（合成的 `builtin:<name>` id，`isBundled=true`，只读），叠加在自定义工作区行之上。写入字段使用 camelCase 别名（`configJson` / `secretsJson` / `isDefaultForTarget`）；`secretsJson` 只写，绝不回显。**M2-7 已构建：** `POST /mcp/providers` 会连接 + 握手 + 运行 `tools/list`，并持久化发现到的工具目录 + `health_status=ok` + 版本锁定，除非 `validate=false`；探测失败返回 `422 {code: MCP_REGISTRATION_FAILED}` 且不写入任何行。`POST /mcp/providers/test-connection` 做同样的探测但不持久化。**M2-8 已构建：** `POST /mcp/providers/:id/discover` 重跑 `tools/list` 并持久化目录 + 健康状态 + `last_health_at`；`POST /mcp/providers/:id/invoke` 是开发辅助的工具浏览器路径 —— 门禁到 `ADMIN`+，审计日志记录 `invocation_source=tool_browser` + `arg_hash`（原始参数绝不存储），且对内置服务商拒绝（409）。`/routing` 在 M2-9 实现。

**GET `/mcp/providers/:id/tools` 响应：**
```json
{
  "providerId": "mcp_xxx",
  "tools": [
    { "name": "query", "description": "Execute read-only SQL", "inputSchema": { "$ref": "..." } },
    { "name": "exec",  "description": "Execute mutation", "inputSchema": { "$ref": "..." } }
  ],
  "discoveredAt": "2026-05-26T07:00:00Z"
}
```

**POST `/mcp/providers/:id/invoke`**（仅开发用，需要 `ADMIN`）：
```json
{ "tool": "query", "input": { "sql": "SELECT 1" } }
```

**PUT `/mcp/routing`** 请求体（M2-9 —— 键为 `target_kind`，值按**名称**固定一个服务商）：
```json
{
  "overrides": {
    "BE_REST": { "primary": "api-http-mcp", "fallback": "vendor-x-http" },
    "DATA": { "primary": "mysql-mcp", "fallback": null }
  }
}
```

> **M2-9 已构建：** `GET /mcp/routing` 返回生效的路由表（来自 `divine_mcp.routing.DEFAULT_ROUTING` 的内置默认值，叠加工作区覆盖，每行标记 `isOverride`）。`PUT /mcp/routing`（ADMIN+）**替换**覆盖映射，并校验每个被引用的服务商名称已知且已启用（否则 `422 MCP_PROVIDER_NOT_REGISTERED`），以及每个键都是合法的 `target_kind`（否则 `422 INVALID_TARGET_KIND`）。存储在 `workspace_capabilities.features_json.routing_overrides` 下，形态为 `{primary, fallback}`，执行器通过 `resolve_provider` 消费。（历史列 `workspaces.mcp_routing_overrides` **不是**运行时来源。）

错误：
- `404 MCP_PROVIDER_NOT_REGISTERED`：目标 id 未知。
- `503 MCP_PROVIDER_UNHEALTHY`：调用的服务商最近一次健康探测失败。

### 3.17 生成器

确定性 + LLM 驱动的测试生成器。确定性生成器（`/openapi`、`/recorder`、`/crawler`、`/classify`）在**包括 ZERO 在内的所有分层**可用。

| 方法 | 路径 | 用途 | 需要 LLM？ |
|--------|------|--------|:-:|
| POST | `/generators/openapi` | 解析 OpenAPI 规范，为每个 operation 产出带可执行 `step.code` 的用例。**(M3-8)** 当 LLM 可用时，`options.includeLlmEdgeCases` 追加 AI 边界/模糊/负向用例（否则跳过） | 核心：否 / 边界：可选 |
| POST | `/generators/recorder/sessions` | 启动浏览器录制会话 → 返回 `sessionId` + WS 房间 | 否 |
| POST | `/generators/recorder/sessions/:id/finalize` | 停止录制，落地为一个测试用例 | 否 |
| POST | `/generators/crawler` | 启发式 BFS 爬取，用 Faker 填充表单，产出冒烟用例 | 否 |
| POST | `/generators/prd` | **(M3-6)** LLM 从 PRD 中提取用户故事 → DRAFT 用例（agentic 步骤）。SSE。无活跃 LLM 时 **409 `LLM_NOT_CONFIGURED`**；模型在返回用例之前撞到输出上限（8192 tokens）时给出 `LLM_OUTPUT_TRUNCATED` 错误帧 | **是（CLOUD/LOCAL）** |
| POST | `/generators/mcp-discovery` | **(M3-9)** LLM 探索已注册 MCP 服务商的工具目录 → DRAFT 契约用例。SSE。无活跃 LLM 时 **409**；服务商未知时 **404**；无工具时给出 `EMPTY_CATALOG` 错误帧；模型在返回用例之前撞到输出上限（8192 tokens）时给出 `LLM_OUTPUT_TRUNCATED` 错误帧 | **是（CLOUD/LOCAL）** |
| POST | `/generators/url-semantic` | **(M3-7)** LLM 针对某个 URL 分解意图（"checkout flow"）→ FE_WEB 旅程用例（playwright-mcp）。SSE。无活跃 LLM 时 **409**；模型在返回用例之前撞到输出上限（8192 tokens）时给出 `LLM_OUTPUT_TRUNCATED` 错误帧 | **是（CLOUD/LOCAL）** |
| POST | `/agent/chat` | **(M3-12/M3-13)** 对话模式 —— 流式发送 `token` SSE 帧；工具请求发出一个 `tool` 帧 + `agent.tool.call` WS 事件。可选的 `model` 让本轮向服务商提供的某个模型提问（不改动工作区配置）；若该模型不在其提供范围内则 **400**。无活跃 LLM 时 **409** | **是（CLOUD/LOCAL）** |
| POST | `/llm/complete` | 供生命周期/MCP 客户端使用的一次性补全代理（计划富集、Playwright codegen）。认证：API key（`sk_divine_…`）或会话。请求体 `{prompt, system?, maxTokens?, temperature?}` → `{content, model, tokensIn, tokensOut, costUsd}`。无活跃 LLM（ZERO）时 **409**；服务商报错时 **502** | 隐式（409 = ZERO） |
| GET | `/workspaces/:id/cost` | **(M3-14)** 按服务商/按类型的 LLM 花费汇总 + 软性每日预算（`overBudget`/`alert`） | 否 |
| GET/PUT | `/workspaces/:id/autonomy` | **(M3-15/M3-16)** 自主度等级 + 按功能覆盖 + 计算出的 `effective`。PUT 需 ADMIN+，会审计。ZERO 下只能为 `manual` | 否 |
| POST | `/generators/classify` | 工具类：输入 → `{targetKind, recommendedMcp, recommendedStrategy}` | 否 |

**POST `/generators/openapi`** 请求体：
```json
{
  "specUrl": "https://api.divine.io/openapi.json",
  // OR "specContent": "<raw YAML/JSON>",
  "targetSuiteId": "ckxxxx",
  "options": {
    "includeNegativeAuth": true,
    "includeSchemaValidation": true,
    "tagPrefix": "api-contract"
  }
}
```
响应：
```json
{
  "generatorRunId": "gen_xxx",
  "targetSuiteId": "ckxxxx",
  "casesCreated": 47,
  "publicIds": ["TC-2001", "TC-2002", "..."],
  "durationMs": 312
}
```

**POST `/generators/recorder/sessions`** 请求体：
```json
{
  "projectId": "ckxxxx",
  "startUrl": "https://staging.example.com",
  "mcpProvider": "playwright-mcp"
}
```
响应：
```json
{
  "sessionId": "rec_xxx",
  "wsRoom": "recorder:rec_xxx",
  "browserUrl": "http://recorder.local:9222/devtools",
  "expiresAt": "2026-05-26T08:00:00Z"
}
```

**POST `/generators/recorder/sessions/:id/finalize`** 请求体：
```json
{
  "targetSuiteId": "ckxxxx",
  "name": "Checkout — recorded happy path",
  "priority": "P1"
}
```
返回生成的 `TestCase`（带 `source: "RECORDER"`）。

**POST `/generators/crawler`** 请求体：
```json
{
  "projectId": "ckxxxx",
  "url": "https://staging.example.com",
  "depth": 3,
  "authConfig": { "kind": "form", "loginUrl": "/login", "credentials": { "u": "...", "p": "..." } },
  "targetSuiteId": "ckxxxx"
}
```

**POST `/generators/classify`** 请求体 —— 自动路由预览：
```json
{ "input": { "type": "url", "value": "https://api.example.com/openapi.json" } }
```
响应：
```json
{
  "targetKind": "BE_REST",
  "recommendedMcp": { "id": "mcp_xxx", "name": "api-mcp" },
  "recommendedStrategy": "openapi-generator",
  "alternatives": [
    { "strategy": "url-semantic", "requiresTier": "CLOUD" }
  ]
}
```

### 3.18 代码导出

把测试用例导出为目标框架下可运行的代码。始终可用（导出本身不需要 LLM —— 它只是遍历 `step.code`）。

| 方法 | 路径 | 用途 |
|--------|------|--------|
| GET | `/test-cases/:id/export?target=playwright` | 返回生成的代码（text/plain）+ `Content-Disposition: attachment` |

支持的 `target` 取值：`playwright`（默认）、`cypress`、`selenium`。

响应（200）：
```
Content-Type: text/plain; charset=utf-8
Content-Disposition: attachment; filename="TC-1045.spec.ts"

import { test, expect } from '@playwright/test';

test('Login with valid credentials', async ({ page }) => {
  await page.goto('/login');
  ...
});
```

会向 `code_exports` 写入一行以便审计。

### 3.19 Eval（v1.x —— 后端随 v1.0 交付，暂无 UI）

| 方法 | 路径 | 用途 |
|--------|------|--------|
| POST | `/eval/runs` | 启动一个 eval 测试集（门禁到 `ADMIN`+，仅 CLOUD/LOCAL） |
| GET | `/eval/runs/:id` | 结果 |

**POST 请求体：**
```json
{
  "evalSuiteName": "generate-from-prd-v1",
  "promptVersionId": "pv_xxx",
  "model": "claude-sonnet-4-5-20250929",
  "fixturesPath": "evals/fixtures/prd-001/"
}
```
**GET 响应：**
```json
{
  "id": "eval_xxx",
  "evalSuiteName": "generate-from-prd-v1",
  "fixturesCount": 25,
  "passed": 23,
  "failed": 2,
  "model": "claude-sonnet-4-5-20250929",
  "promptVersionId": "pv_xxx",
  "results": [
    { "fixture": "checkout-001", "passed": true, "score": 0.94 },
    { "fixture": "checkout-002", "passed": false, "reason": "missed edge case 'sold-out'" }
  ],
  "runAt": "2026-05-26T08:11:00Z"
}
```

---

## 4. WebSocket 事件

路径：`/ws`，**原生 FastAPI WebSocket**（不使用 Socket.io）。认证通过 `?token=<bearer>` 查询字符串，或在 HTTP 升级阶段使用 `Authorization` 请求头。

连接后，客户端通过下面显式的 `subscribe.*` 事件加入房间：
- `workspace:<wsId>` —— 全局通知（缺陷创建、集成错误、能力/MCP 变更）
- `run:<runId>` —— 某次执行的实时更新
- `agent-session:<sessionId>` —— 消息流
- `recorder:<sessionId>` —— 录制器捕获步骤的实时预览

线上格式：每帧是一个 JSON 信封 `{"type": "<event>", "data": {...}}` —— 客户端侧因此保持与 Socket.io 兼容，但不使用 Socket.io 协议。

### 服务端 → 客户端事件

| 事件 | 载荷 | 触发时机 |
|-------|---------|---------|
| `run.queued` | `{ runId, position }` | 执行进入队列 |
| `run.started` | `{ runId, startedAt, tier, mcpSession }` | Worker 领取任务 |
| `run.step.started` | `{ runId, stepIndex, action, mcpProvider, targetKind }` | 步骤开始 |
| `run.step.log` | `{ runId, stepIndex, level, message, time }` | 流式日志行 |
| `run.step.completed` | `{ runId, stepIndex, outcome, durationMs, artifacts }` | 步骤完成 |
| `run.completed` | `{ runId, status, summary }` | 执行完成 |
| `defect.created` | `{ defectId, severity, testCaseId, runId, diagnosisKind }` | 自动创建 |
| `defect.updated` | `{ defect: DefectRead }` | 状态 / 严重度 / 指派变更。房间：`workspace:<wsId>` |
| `case.created` | `{ case: TestCaseRead }` | TC 创建成功。房间：`workspace:<wsId>` |
| `case.updated` | `{ case: TestCaseRead }` | TC 的元数据 / 标签修补。房间：`workspace:<wsId>` |
| `case.steps.replaced` | `{ case_id, step_count }` | 原子替换步骤（`PATCH /test-cases/:id/steps` 或 `/steps/reorder`）。房间：`workspace:<wsId>` |
| `integration.error` | `{ integration_id, kind, error_code, message }` | 适配器或 webhook 接收方失败（对硬错误取代 `integration.status`）。房间：`workspace:<wsId>` |
| `agent.message.delta` | `{ sessionId, role, contentDelta }` | 令牌流式输出 |
| `agent.tool.start` | `{ sessionId, toolName, input, mcpProvider? }` | Agent 调用工具 |
| `agent.tool.end` | `{ sessionId, toolName, output, durationMs }` | 工具完成 |
| `agent.tool.routed` | `{ sessionId, toolName, targetKind, chosenMcpProvider, alternatives }` | **新增** —— 当 agent 为某次工具调用选定 MCP 时，在 `agent.tool.start` 之前发出（透明性 / 调试） |
| `agent.session.completed` | `{ sessionId, summary, costUsd }` | 会话结束 |
| `integration.status` | `{ integrationId, status, error? }` | 健康状态变化 |
| `mcp.provider.health` | `{ providerId, name, status, latencyMs?, error? }` | **新增** —— MCP 服务商健康探测状态变化 |
| `capability.changed` | `{ tier, autonomy, provider?, model?, embeddings, mcpProviderCount }` | **新增** —— 分层/自主度/LLM 配置/MCP 变更时广播到 `workspace:<wsId>` |
| `generator.recorder.step` | `{ sessionId, stepIndex, action, selector, url, screenshotUrl? }` | **新增** —— 实时预览：录制器刚捕获一个步骤 |

### 客户端 → 服务端事件

| 事件 | 载荷 | 用途 |
|-------|---------|--------|
| `subscribe.workspace` | `{ wsId }` | 加入工作区房间（能力 / MCP / 缺陷通知） |
| `subscribe.run` | `{ runId }` | 加入执行房间 |
| `unsubscribe.run` | `{ runId }` | 离开执行房间 |
| `subscribe.recorder` | `{ sessionId }` | 加入录制器实时预览房间 |
| `agent.cancel` | `{ sessionId }` | 在生成过程中停止 agent |

---

## 5. 限流

| 受众 | 限制 |
|----------|-------|
| Web 用户（会话 Cookie） | 600 req/min |
| API 令牌 | 1000 req/min |
| Webhook | 不限，但必须带签名 |
| Agent 接口 | 每工作区 60 req/min |
| 生成类（LLM） | 每工作区 20 req/min |

`429` 响应会带以秒为单位的 `Retry-After` 响应头。

**按分层的说明。**

- **ZERO** —— 没有需要限流的 LLM 接口。确定性生成器接口（`/generators/openapi`、`/generators/recorder/*`、`/generators/crawler`、`/generators/classify`）共用常规 API 预算。
- **LOCAL** —— 本地服务商（Ollama / llama.cpp / vLLM）的 RPM 受模型服务器自身并发度约束；除工作区上限外，Divine 不额外施加 LLM 侧的限制。
- **CLOUD** —— LiteLLM 执行上游服务商的 RPM/TPM。Divine 按 `(workspace_id, provider, model)` 跟踪剩余预算，并在可能时依据上游 `retry-after` 响应头推导出 `Retry-After` 返回 `429`。
- 所有生成类接口（`/agent/generate/cases`、`/agent/diagnose/*`、`/agent/suggest/*`）在每个工作区**共享同一份 LiteLLM 限流预算** —— 生成的突发会拖慢诊断，反之亦然。预算可通过 `DIVINE_LLM_RPM_LIMIT` 环境变量配置。

---

## 6. SDK

**目标版本 M4：**

- `divine-py` —— Python SDK，由 OpenAPI 经 `openapi-python-client` 生成。主 SDK（与后端语言一致；CI 工具与 CLI 内部使用）。
- `@kline/divine-sdk` —— TypeScript SDK，经 `openapi-typescript-codegen` 生成。面向浏览器/Node 集成用户。
- `divine` —— CLI，单一 Python 入口，通过 [`uv`](https://github.com/astral-sh/uv) 安装：`uv tool install divine`，然后 `divine run --suite smoke --branch main`。

**Python（主）：**

```python
from divine import DivineClient

divine = DivineClient(api_key=os.environ["DIVINE_TOKEN"])

run = divine.runs.start(
    project_id="prj_xxx",
    selection={"type": "tag", "tags": ["smoke"]},
    branch="main",
)

async for event in divine.runs.watch(run.id):
    print(event.type, event.payload)
```

**TypeScript（浏览器/Node）：**

```ts
import { DivineClient } from '@kline/divine-sdk';

const divine = new DivineClient({ apiKey: process.env.DIVINE_TOKEN });

const run = await divine.runs.start({
  projectId: 'prj_xxx',
  selection: { type: 'tag', tags: ['smoke'] },
  branch: 'main',
});

for await (const event of divine.runs.watch(run.id)) {
  console.log(event.type, event.payload);
}
```

---

## 7. OpenAPI 生成

FastAPI 在 `GET /openapi.json` 自动生成 **OpenAPI 3.1**（Swagger UI 位于 `/docs`，ReDoc 位于 `/redoc`）。Pydantic v2 schema 同时驱动运行时请求/响应校验**和** OpenAPI 文档 —— 不存在另一套 schema 语言。

SDK 代码生成流水线：

- Python SDK（`divine-py`）→ 由 [`openapi-python-client`](https://github.com/openapi-generators/openapi-python-client) 生成
- TS SDK（`@kline/divine-sdk`）→ 由 [`openapi-typescript-codegen`](https://github.com/ferdikoomen/openapi-typescript-codegen) 生成

构建产物 `openapi.json` 在每个版本提交到 `packages/shared/openapi.json`，使 SDK 代码生成可从 tag 复现。

---

## 8. 新增接口时的规则

1. **先写 Pydantic schema**，放在 `packages/shared/schemas/<resource>.py`（请求 + 响应模型，带 `model_config = ConfigDict(from_attributes=True)`）
2. **把接口表补进本文档**（第 3 节）—— 若有新错误码，也补进 §2.1
3. **实现处理器**，在 `apps/api/src/routes/<resource>.py` 中使用 FastAPI `APIRouter`，并在 `apps/api/src/main.py` 中注册。若接口依赖 LLM，`Depends(require_tier(...))` 为强制要求
4. **编写 pytest**，在 `apps/api/tests/test_<resource>.py`（pytest-asyncio strict）—— 最低要求：happy path + 1 条错误路径 + 相关时 1 条分层门禁路径
5. **更新 SDK**（从 `openapi.json` 重新生成 —— 在仓库根执行 `make sdk` 会同时重新生成两者）
6. **提交 PR**，包含文档 diff + 若触及 schema 则附 Alembic 迁移

---

## 9. 生命周期上报（Phase 2，面向发布方）

由 API key（或会话）认证的接口，供 `divine test` 生命周期 / MCP 发布方使用。全部按租户隔离，且从不入队 ARQ。

| 接口 | 用途 |
|---|---|
| `POST /api/v1/ingest/resolve-project` | 校验/修复项目绑定。请求体 `{projectId?, projectSlug?, projectName?}` → `{status: valid\|repaired\|missing, projectId, matchedBy, candidates[]}`。只读 —— 从不创建。 |
| `POST /api/v1/test-cases/bulk-import` | Upsert 生成的用例（以 `(suite, slug)` 幂等，`name` 作为回退；数据库约束 `uq_test_cases_suite_slug`，迁移 0046）。显式给出的 `projectId` 必须存在（否则 404 —— 不做隐式重建）；id 为空时用 `projectSlug` 查找或创建。`markStale: true` 会把载荷中缺失的 MCP 用例标记为 `STALE`；重新导入 STALE 用例会将其重新激活。返回 `{suiteId, projectId, imported[], stale[]}`。 |
| `POST /api/v1/runs/ingest` | 记录生命周期结果。向后兼容的一次性调用省略 `runId`/`finalize`，并创建一条已完成的执行。增量式发布方先发送不带 `runId` 的 `finalize: false`（创建 `RUNNING`），随后每次请求用返回的 `runId` 追加一条结果，最后发送一个空的 `finalize: true` 请求。重试 `(runId, case)` 是幂等的。结果会在 `run_steps.state_snapshot` 中携带可选的 `failureKind`。返回 `{runId, projectId, status, total, passed, failed}`。 |

用例导入接受 `testingApproach`、`testLevel`、`framework`、`strategyId`
与 `strategyRef`。执行上报接受 `coverageSummary`；`GET /runs/:id`
以 `coverage_summary` 返回它。

---

## 10. 测试策略

所有变更都需要 QA、ADMIN 或 OWNER 成员身份，并写入审计事件。
草稿创建与批准在 ZERO 下可用。富化需要 LOCAL 或 CLOUD。

| 接口 | 用途 |
|---|---|
| `GET /projects/:projectId/test-strategies` | 列出项目的策略版本，最新的在前。 |
| `POST /projects/:projectId/test-strategies/draft` | 基于访问信号与项目上下文构建确定性的风险导向草稿。 |
| `PUT /test-strategies/:strategyId` | 替换草稿中已校验的策略文档。 |
| `POST /test-strategies/:strategyId/approve` | 批准草稿并取代先前已批准的版本。 |
| `POST /test-strategies/:strategyId/enrich` | 通过 `packages/agent` 用工作区 LLM 富化草稿。 |

选择与输出规则见 [TESTING_APPROACHES.md](./TESTING_APPROACHES.md)。
