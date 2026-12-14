# docs/GENERATORS.md

> Divine 中测试用例生成的规范。生成器分为两族：**确定性**（在所有层级都可用，包括 ZERO）与 **LLM 驱动**（仅 CLOUD/LOCAL）。两者都接入 MCP 路由层（[MCP_PLUGINS.md](./MCP_PLUGINS.md)），因此其输出与执行器兼容。

> 🚧 **SPEC —— 部分已构建。** 确定性生成器（M2-1..4）位于分支 `feat/m2-generators-mcp`，尚未合并到 main。LLM 驱动的生成器目标为 M3。当前 main 分支树上没有任何与生成器相关的内容。见 [ROADMAP.md](./ROADMAP.md) M2/M3。
>
> 交叉引用：[AI_AGENT.md](./AI_AGENT.md)、[CAPABILITY_TIERS.md](./CAPABILITY_TIERS.md)、[AUTONOMY.md](./AUTONOMY.md)、[MCP_PLUGINS.md](./MCP_PLUGINS.md)、[DATA_MODEL.md](./DATA_MODEL.md)、[API.md](./API.md)。

---

## 1. 概念

生成器 = 「给定某种输入，产出 N 个可直接运行的测试用例」。生成流水线：

```
       input (URL, file, text, ...)
              │
              ↓
       target.classify   ← deterministic, rule-based
              │
              ↓
       resolve MCP provider for target  ← from /mcp/providers default mapping
              │
              ↓
       choose generator strategy
       ├── deterministic only (ZERO compatible)
       ├── deterministic + AI enrich (hybrid)
       └── AI-only (CLOUD/LOCAL)
              │
              ↓
       produce cases (with step.code where possible)
              │
              ↓
       persist as DRAFT (status depends on autonomy — see AUTONOMY.md § 3)
              │
              ↓
       user reviews in UI, approves → ACTIVE
```

每个生成的用例都携带：

- `generated_from` —— 来源溯源信息（`OPENAPI` | `RECORDER` | `CRAWLER` | `PRD` | `URL_SEMANTIC` | `MCP_DISCOVERY` | `OPENAPI_ENRICH`）
- `target_kind` —— 分类器输出（`BE_REST` | `BE_GRAPHQL` | `BE_GRPC` | `FE_WEB` | `FE_MOBILE` | `DATA` | `INFRA` | `MIXED` | `CUSTOM`）
- `mcp_provider` —— 按步骤（`step.mcp_provider`），因此单个用例可以混用多个服务商
- `status` —— 默认 `DRAFT`（可被自治设置覆盖为 `ACTIVE`；见 [AUTONOMY.md](./AUTONOMY.md)）

---

## 2. 目标分类（确定性）

生成之前的预处理步骤。嗅探输入，判定我们要测试的目标类型。不涉及 LLM。位于 `packages/agent/divine_agent/tools/target.py`（同时也作为工具暴露给 LLM —— 见 [AI_AGENT.md § 7](./AI_AGENT.md)）。

```python
# packages/agent/divine_agent/tools/target.py
from enum import Enum
import re
from pydantic import BaseModel

class TargetKind(str, Enum):
    BE_REST     = "BE_REST"
    BE_GRAPHQL  = "BE_GRAPHQL"
    BE_GRPC     = "BE_GRPC"
    FE_WEB      = "FE_WEB"
    FE_MOBILE   = "FE_MOBILE"
    DATA        = "DATA"
    INFRA       = "INFRA"
    MIXED       = "MIXED"
    CUSTOM      = "CUSTOM"

class GenerationInput(BaseModel):
    url: str | None = None
    content_type: str | None = None
    filename: str | None = None
    body: str | None = None      # raw text / yaml / json blob

def classify(inp: GenerationInput) -> TargetKind:
    """Rule-based classifier. First match wins."""
    # URL sniffs
    if inp.url:
        if inp.url.endswith(("/openapi.json", "/openapi.yaml", "/swagger.json")):
            return TargetKind.BE_REST
        if "graphql" in inp.url.lower():
            return TargetKind.BE_GRAPHQL
        if inp.url.startswith(("postgresql://", "mysql://", "mongodb://")):
            return TargetKind.DATA
    # filename sniffs
    if inp.filename:
        low = inp.filename.lower()
        if low.endswith(".graphql"): return TargetKind.BE_GRAPHQL
        if low.endswith(".proto"):   return TargetKind.BE_GRPC
        if low.endswith((".apk", ".ipa")): return TargetKind.FE_MOBILE
    # content sniffs
    if inp.body:
        try:
            j = json.loads(inp.body)
            if isinstance(j, dict) and "openapi" in j: return TargetKind.BE_REST
            if isinstance(j, dict) and j.get("kind") == "Service" and "spec" in j:
                return TargetKind.INFRA
        except Exception:
            pass
        if re.search(r"^kind:\s*(Deployment|Service|StatefulSet|DaemonSet|Ingress|ConfigMap)\b",
                     inp.body, re.M):
            return TargetKind.INFRA
    # content-type
    if inp.content_type:
        if inp.content_type.startswith("text/html"):     return TargetKind.FE_WEB
        if inp.content_type.startswith("text/markdown"): return TargetKind.MIXED
        if inp.content_type.startswith("text/plain"):    return TargetKind.MIXED
    return TargetKind.CUSTOM
```

### 完整规则表

| 嗅探信号 | 判定 |
|--------------|----------|
| URL 以 `/openapi.json` 或 `/openapi.yaml` 或 `/swagger.json` 结尾 | `BE_REST` |
| JSON 正文含 `openapi:` 字段 | `BE_REST` |
| URL 含 `graphql` 或文件名 `*.graphql` 或 GraphQL introspection 返回 200 | `BE_GRAPHQL` |
| 文件名 `*.proto` | `BE_GRPC` |
| Content-Type `text/html` | `FE_WEB` |
| 文件名 `*.apk`、`*.ipa` | `FE_MOBILE` |
| URL scheme 为 `postgresql://`、`mysql://`、`mongodb://` | `DATA` |
| YAML/JSON 顶层 `kind: {Deployment, Service, StatefulSet, DaemonSet, Ingress, ConfigMap, Job, CronJob}` | `INFRA` |
| Content-Type `text/markdown` 或 `text/plain`（自由形式需求） | `MIXED` |
| 其他全部 | `CUSTOM` |

分类器**始终**是第一步；LLM 驱动的生成器也会调用它（通过 `target.classify` 工具），以保持一致的行为。

覆盖：调用方可在 `POST /agent/generate/cases` 或 `POST /generators/classify` 中显式提供 `target_kind` 以绕过分类。

---

## 3. 按目标划分的 MCP 路由

每个目标类型都有一个默认 MCP 服务商。工作区可覆盖。完整服务商目录 + 注册流程见 [MCP_PLUGINS.md](./MCP_PLUGINS.md)。

| 目标 | 默认 MCP 服务商 | 步骤类型 |
|--------|---------------------|-----------|
| `BE_REST` | `api-mcp` | `mcp.api.request` |
| `BE_GRAPHQL` | `graphql-mcp` | `mcp.graphql.query` / `mutation` |
| `BE_GRPC` | `grpc-mcp` | `mcp.grpc.call` |
| `FE_WEB` | `playwright-mcp`（录制器 + 爬虫）/ `browser-use-mcp`（语义） | `mcp.browser.*` |
| `FE_MOBILE` | `appium-mcp`（v2.x） | `mcp.mobile.*` |
| `DATA` | `postgres-mcp` / `mysql-mcp` / `mongo-mcp`（按 URL scheme） | `mcp.db.query` / `seed` |
| `INFRA` | `kubernetes-mcp` | `mcp.k8s.apply` / `get` |
| `MIXED` | 按步骤解析 | 视情况 |
| `CUSTOM` | 用户提供的 MCP 端点 | 视情况 |

按工作区的覆盖存储在 `WorkspaceSetting.mcp_target_map`（JSONB），形态为 `{"FE_WEB": "browser-use-mcp", ...}`。

---

## 4. 确定性生成器（ZERO 层级可用）

三者都以**零 LLM 调用**运行。输出为带具体 `step.code` 的 `DRAFT` 测试用例。

### 4.1 OpenAPI 生成器

- **端点**：`POST /generators/openapi`
- **target_kind**：`BE_REST`
- **mcp_provider**：`api-mcp`
- **输入**：
  ```json
  {
    "spec_url": "https://api.acme.dev/openapi.json",
    "spec_content": null,
    "tags_filter": ["users", "orders"],
    "auth_profile_id": "auth_42"
  }
  ```
- **技术栈**：`openapi-pydantic` 用于解析 + 校验规格。

**算法（按操作）：**

```
for op in spec.paths.*.{get,post,put,patch,delete}:
   1. contract_test:
        request: build with default values from schema examples (or Faker by type)
        assert:  status code matches spec response definition
                 response body validates against response schema (jsonschema)
   2. auth_negative_test (if op.security present):
        - missing token → expect 401/403
        - invalid token "Bearer xxxx" → expect 401/403
   3. required_field_tests (one per required field):
        for each required field in request body schema:
          omit field → expect 4xx (typically 400 or 422)
   4. boundary_tests:
        for each schema field with min/max constraints:
          int field: send min-1 and max+1 → expect 4xx
          string field: send "" if minLength≥1, send "x"*(maxLength+1) → expect 4xx
   5. rate_limit_test (if x-ratelimit-* headers documented):
        burst (limit+1 requests) → expect 429 after threshold
```

**输出**：每个操作 5–20 个测试用例。每个步骤使用 `mcp.api.request`：

```yaml
- mcp_provider: api-mcp
  action: "POST /users with valid payload"
  expected: "201 Created and response matches User schema"
  code: |
    response = await mcp.api.request(
      method="POST",
      url="{{base_url}}/users",
      headers={"Authorization": "Bearer {{auth.token}}"},
      body={"email": "test+{{uuid}}@example.com", "name": "Test User"},
    )
    assert response.status == 201
    assert validate_jsonschema(response.body, User_schema)
```

质量基准：≥ 95% 的生成用例在无需人工编辑的情况下，对符合规范的 API 运行通过。

### 4.2 浏览器录制器

- **端点**：`POST /generators/recorder/sessions`（开始）+ `POST /generators/recorder/sessions/:id/finalize`（停止 + 产出用例）
- **target_kind**：`FE_WEB`
- **mcp_provider**：`playwright-mcp`（默认）或 `browser-use-mcp`（用户按会话选择）

**流程：**

```
1. User clicks "Record" in UI, picks starting URL + browser MCP provider
2. POST /generators/recorder/sessions → returns session_id + WS room
3. Backend opens MCP browser, calls mcp.browser.start_recording(session_id)
4. WS streams live preview frames + captured events to frontend
5. User demos manually: clicks, types, navigates
6. Recorder captures:
   - mcp.browser.navigate(url) on URL change
   - mcp.browser.click(selector) on click
   - mcp.browser.type(selector, text) on input (text masked if `<input type="password">`)
   - network requests (interesting ones: POST/PUT/DELETE, or 4xx/5xx)
   - assertions on visible text (user can click "Assert this text" overlay)
7. User clicks "Stop" → POST /generators/recorder/sessions/:id/finalize
8. Backend converts captured events into test case with one step per action
9. Returns DRAFT test case for user review
```

**输出**：一个测试用例，N 个步骤（每个捕获的动作一个步骤）。示例步骤：

```yaml
- mcp_provider: playwright-mcp
  action: "Click 'Sign in' button"
  expected: "Login modal appears"
  code: |
    await mcp.browser.click('button[data-test="signin"]')
    await mcp.browser.wait_for('[role="dialog"][aria-label="Sign in"]', timeout_ms=3000)
```

用户可在保存前编辑任意步骤。生命周期存储在 `recorder_sessions` 表中（最多活跃 30 分钟，之后自动终结）。

质量基准：≥ 90% 的录制用例在相同应用版本上回放通过。

### 4.3 启发式 URL 爬虫

- **端点**：`POST /generators/crawler`
- **target_kind**：`FE_WEB`
- **mcp_provider**：`playwright-mcp`

**输入：**

```json
{
  "start_url": "https://app.acme.dev",
  "max_depth": 2,
  "max_pages": 20,
  "same_origin_only": true,
  "auth": {
    "profile_id": "auth_42",
    "login_steps": [...]
  }
}
```

**算法：**

```
queue = [start_url]
visited = set()
while queue and len(visited) < max_pages:
   url = queue.pop()
   if url in visited or depth(url) > max_depth: continue
   visited.add(url)
   await mcp.browser.navigate(url)

   # smoke assertion: page loaded, no console error
   console = await mcp.browser.get_console_log()
   case_smoke = TestCase(
     name=f"smoke: {url} loads without errors",
     steps=[
       Step(action=f"navigate to {url}", code=f"await mcp.browser.navigate('{url}')"),
       Step(action="no console errors", code="assert not any(l.level=='error' for l in console)"),
     ],
   )
   emit(case_smoke)

   # detect interactive elements
   elements = await mcp.browser.eval("...")  # buttons, links, forms

   # for each form: fill with Faker, submit, capture outcome
   for form in elements.forms:
     case_form = TestCase(
       name=f"form: {form.id or form.action} submits",
       steps=[
         Step(action=f"navigate to {url}", code=...),
         *[Step(action=f"fill {field.name}", code=f"await mcp.browser.type('{field.selector}', '{faker(field.type)}')")
           for field in form.fields],
         Step(action="submit", code=f"await mcp.browser.click('{form.submit_selector}')"),
         Step(action="expect success indicator", code="..."),
       ],
     )
     emit(case_form)

   # enqueue same-origin links
   for link in elements.links:
     if same_origin(link.href, start_url): queue.append(link.href)
```

Faker 的语言区域取自工作区设置（默认 `en_US`；支持 `id_ID`、`ja_JP` 等）。

**输出**：每个发现的流程生成骨架用例。

质量说明：这是**冒烟测试级别**。爬虫并不理解意图 —— 一个标着「Subscribe to newsletter」的表单会被填入随机 Faker 邮箱并提交，与业务含义无关。用例在被信任之前需要人工整理。质量基准：≥ 70% 的生成用例运行通过；其余是可用的起点骨架。

---

## 5. LLM 驱动的生成器（仅 CLOUD/LOCAL）

全部要求 `tier ∈ {CLOUD, LOCAL}`。在 ZERO 下返回 `503 LLM_DISABLED`。由定义在 `packages/agent/divine_agent/graphs/` 中的 LangGraph 状态机驱动（[AI_AGENT.md § 4](./AI_AGENT.md)）。

### 5.1 PRD 自然语言

- **端点**：`POST /agent/generate/cases`，`source: "PRD"`
- **target_kind**：`MIXED`（LangGraph 按用户故事分解为子目标）
- **图**：`graphs/generate_from_prd.py`
- **使用的工具**：`docs.read`、`search.suite`、`target.classify`、`cases.create`

用户上传 PRD 文本/markdown。Agent：

1. 对输入分块，从既有 PRD 中检索相关上下文。
2. 抽取用户故事 + 验收标准。
3. 对每个故事：调用 `target.classify` 判定该故事测的是哪个目标（一个结算故事可能分解为 `BE_REST` + `FE_WEB` 子用例）。
4. 为每个故事起草正常路径 + 1–3 个边界变体。
5. 通过 SSE 流式输出用例。

提示词 + 节点图见 [AI_AGENT.md § 8.1](./AI_AGENT.md)。

### 5.2 URL 语义（browser-use AI）

- **端点**：`POST /agent/generate/cases`，`source: "URL_SEMANTIC"`
- **target_kind**：`FE_WEB`
- **mcp_provider**：`browser-use-mcp`（语义感知）—— 可覆盖
- **图**：`graphs/generate_from_url_semantic.py`
- **技术栈**：`browser-use` Python 库包装 MCP 浏览器，暴露语义原语（「find checkout flow」、「find login」）。

用户提供一个 URL + 可选的意图提示（「test the signup + onboarding journey」）。Agent 运行探索循环：

1. 启动浏览器 MCP，导航到 URL。
2. 快照 DOM + 识别候选流程（表单、多步弹窗、导航菜单）。
3. 对每个流程，驱动一次 agentic 探索执行以观察成功判据。
4. 按发现的流程各起草一个用例，使用观察到的选择器 + 结果。

最慢的模式（10–30 秒/用例）。UI 显示每个用例的进度。

### 5.3 MCP 工具发现

- **端点**：`POST /agent/generate/cases`，`source: "MCP_DISCOVERY"`
- **target_kind**：`CUSTOM`
- **图**：`graphs/generate_from_mcp_discovery.py`（单节点 + 工具循环）

用户注册一个自定义 MCP 服务器（`POST /mcp/providers`）并触发发现。Agent：

1. 调用 `mcp.discover_tools(provider_id)` → 得到工具名 + 描述 + 输入 schema 的列表。
2. 对每个工具，规划合法 + 非法的调用。
3. 生成覆盖每个工具路径的测试用例。

适用于测试自研 MCP 服务器（例如一个自定义的 `payments-mcp`，暴露 `mcp.payments.charge`、`mcp.payments.refund`）。

### 5.4 OpenAPI 增强（混合）

- **端点**：`POST /generators/openapi?enrich=true`（或 `POST /agent/generate/cases`，`source: "OPENAPI_ENRICH"`）
- **target_kind**：`BE_REST`
- **mcp_provider**：`api-mcp`
- **图**：`graphs/generate_from_openapi_ai.py`

混合方式：确定性基线 + AI 补充。

1. 运行 § 4.1 的确定性生成器 → N 个基线用例。
2. 对每个操作，agent 接收操作摘要、描述、示例、schema → 提出仅靠规则无法推导的额外边界用例（语义上不寻常的输入、从描述中体察到的业务规则违背）。
3. 合并 + 去重（对用例名 + 步骤签名做 Levenshtein；阈值 0.85）。
4. 用户审阅合并后的集合，可逐条接受/拒绝 AI 建议。

若 LLM 调用失败或超时，则回退到仅确定性输出，并发出一个警告事件。

---

## 6. 按层级划分的可用性矩阵

| 生成器 | ZERO | LOCAL | CLOUD |
|-----------|:----:|:-----:|:-----:|
| OpenAPI（§ 4.1） | 是 | 是 | 是 |
| 浏览器录制器（§ 4.2） | 是 | 是 | 是 |
| 启发式爬虫（§ 4.3） | 是 | 是 | 是 |
| PRD 自然语言（§ 5.1） | 否（503） | 是 | 是 |
| URL 语义（§ 5.2） | 否（503） | 是 | 是 |
| MCP 发现（§ 5.3） | 否（503） | 是 | 是 |
| OpenAPI 增强（§ 5.4） | 否（自动降级到 § 4.1） | 是 | 是 |

在 ZERO 下，`POST /agent/generate/cases` 返回：

```json
HTTP 503
{
  "code": "LLM_DISABLED",
  "message": "AI generation requires LLM provider configuration.",
  "hint": "Use deterministic generators: POST /generators/openapi, /generators/recorder/sessions, /generators/crawler",
  "available_alternatives": ["openapi", "recorder", "crawler"]
}
```

---

## 7. API 端点

交叉链接：[API.md](./API.md)。摘要：

| 方法 | 路径 | 用途 | 层级要求 |
|--------|------|---------|------------------|
| `POST` | `/generators/classify` | 对输入运行目标分类器 | ZERO |
| `POST` | `/generators/openapi` | 确定性 OpenAPI 生成 | ZERO |
| `POST` | `/generators/recorder/sessions` | 启动录制器会话 | ZERO |
| `WS` | `/generators/recorder/sessions/:id/stream` | 实时预览 + 事件捕获 | ZERO |
| `POST` | `/generators/recorder/sessions/:id/finalize` | 停止 + 产出用例 | ZERO |
| `POST` | `/generators/crawler` | 运行启发式爬虫 | ZERO |
| `POST` | `/agent/generate/cases` | LLM 驱动；请求体：`source` ∈ {PRD, URL_SEMANTIC, MCP_DISCOVERY, OPENAPI_ENRICH} | LOCAL 或 CLOUD |
| `GET` | `/agent/sessions/:id/stream` | 任意 AI 生成的 SSE 事件 | LOCAL 或 CLOUD |
| `GET` | `/test-cases/:id/export?target=playwright\|cypress\|selenium` | 导出现有用例的代码 | ZERO |

所有生成器都写入 `test_cases`，默认 `status=DRAFT`；最终状态取决于自治设置（见 [AUTONOMY.md § 3](./AUTONOMY.md)，键 `gen_create_status`）。

---

## 8. UI 流程

测试集页面中的生成弹窗是一个 5 步向导：

```
Step 1: "What are you testing?"
  ◯ Backend (REST / GraphQL / gRPC)
  ◯ Frontend (Web)
  ◯ Mobile           [v2.x]
  ◯ Data (DB)
  ◯ Infrastructure   [v1.x]
  ◯ Mixed (PRD → multiple)
  ◯ Custom (MCP)

Step 2: Source input
  - if Backend: OpenAPI URL / spec file / GraphQL endpoint URL / .proto file
  - if Frontend: start URL + auth profile
  - if Mixed: paste PRD / upload markdown
  - if Custom: MCP provider picker
  (Step 1 + 2 combined drives target.classify; result shown back to user for confirmation)

Step 3: MCP provider
  Default for target shown pre-selected.
  "Use different MCP provider for this target?" → dropdown of registered providers.
  Link: "Manage MCP providers" → /integrations/mcp.

Step 4: Strategy
  ◯ Deterministic only (ZERO compatible; works without LLM)
  ◯ Deterministic + AI enrich (recommended; hybrid)        [LLM required]
  ◯ AI-only (PRD-style; semantic)                           [LLM required]
  Disabled options show tooltip "Requires LLM provider — configure in Settings → LLM".

Step 5: Review
  Streaming preview of generated cases (SSE).
  Per-case checkboxes (default checked).
  Inline edit (name, steps).
  Bottom action: [ Add N cases to suite ]  → POST to /test-cases (batch).
```


---

## 9. 混合 MCP 的单个测试用例示例

真实示例：电商结算 E2E。单个测试用例，5 个步骤，3 个不同的 MCP 服务商。

```yaml
id: tc_checkout_happy_path
name: "Checkout: signed-in user pays for cart with valid card"
suite_id: suite_checkout
target_kind: MIXED
generated_from: PRD
priority: P0
tags: [checkout, e2e, critical-path]
status: ACTIVE

steps:
  - id: s1
    order: 1
    mcp_provider: postgres-mcp
    target_kind: DATA
    action: "Seed DB with test user + cart with 1 item"
    expected: "Rows present in users + carts + cart_items tables"
    code: |
      await mcp.db.query("""
        INSERT INTO users (id, email, password_hash)
        VALUES ('{{user_id}}', 'test+{{run_id}}@example.com', '{{hash}}')
      """)
      await mcp.db.query("""
        INSERT INTO carts (id, user_id) VALUES ('{{cart_id}}', '{{user_id}}')
      """)
      await mcp.db.query("""
        INSERT INTO cart_items (cart_id, product_id, qty, unit_price_cents)
        VALUES ('{{cart_id}}', 'prod_42', 1, 1999)
      """)

  - id: s2
    order: 2
    mcp_provider: api-mcp
    target_kind: BE_REST
    action: "Login to obtain session token"
    expected: "200 OK, token returned"
    code: |
      response = await mcp.api.request(
        method="POST",
        url="{{base_url}}/auth/login",
        body={"email": "test+{{run_id}}@example.com", "password": "{{password}}"},
      )
      assert response.status == 200
      set_var("auth_token", response.body["token"])

  - id: s3
    order: 3
    mcp_provider: playwright-mcp
    target_kind: FE_WEB
    action: "Open browser, login, navigate to checkout, fill card, submit"
    expected: "URL becomes /order/confirmation/* and order ID is visible"
    code: |
      await mcp.browser.navigate("{{app_url}}/login")
      await mcp.browser.type('input[name="email"]', "test+{{run_id}}@example.com")
      await mcp.browser.type('input[name="password"]', "{{password}}")
      await mcp.browser.click('button[type="submit"]')
      await mcp.browser.wait_for('[data-test="user-menu"]', timeout_ms=5000)
      await mcp.browser.navigate("{{app_url}}/checkout")
      await mcp.browser.type('input[name="card_number"]', "4242424242424242")
      await mcp.browser.type('input[name="card_exp"]',    "12/30")
      await mcp.browser.type('input[name="card_cvc"]',    "123")
      await mcp.browser.click('button[data-test="pay-now"]')
      await mcp.browser.wait_for('[data-test="order-id"]', timeout_ms=10000)
      order_id = await mcp.browser.eval(
        "document.querySelector('[data-test=order-id]').textContent"
      )
      set_var("order_id", order_id)

  - id: s4
    order: 4
    mcp_provider: api-mcp
    target_kind: BE_REST
    action: "Verify order via API"
    expected: "Order exists, status=PAID, total=1999"
    code: |
      response = await mcp.api.request(
        method="GET",
        url="{{base_url}}/orders/{{order_id}}",
        headers={"Authorization": "Bearer {{auth_token}}"},
      )
      assert response.status == 200
      assert response.body["status"] == "PAID"
      assert response.body["total_cents"] == 1999

  - id: s5
    order: 5
    mcp_provider: postgres-mcp
    target_kind: DATA
    action: "Verify DB state: order row + payments row + cart cleared"
    expected: "1 order row PAID, 1 payment row, 0 cart_items rows"
    code: |
      rows = await mcp.db.query(
        "SELECT status FROM orders WHERE id = '{{order_id}}'"
      )
      assert len(rows) == 1 and rows[0]["status"] == "PAID"
      payments = await mcp.db.query(
        "SELECT * FROM payments WHERE order_id = '{{order_id}}'"
      )
      assert len(payments) == 1
      cart_items = await mcp.db.query(
        "SELECT * FROM cart_items WHERE cart_id = '{{cart_id}}'"
      )
      assert len(cart_items) == 0
```

执行器按服务商类型池化 MCP 连接；发往同一服务商的并发步骤复用同一会话。池规范见 [MCP_PLUGINS.md](./MCP_PLUGINS.md)。

---

## 10. 代码导出（独立但相关）

- **端点**：`GET /test-cases/:id/export?target=playwright|cypress|selenium`
- **工具**：`case.export(case_id, target)`，见 [AI_AGENT.md § 7](./AI_AGENT.md)
- **可用层级**：所有层级（无需 LLM；转换是确定性的）

每个 `step.code` 由按服务商划分的适配器逐个转换到目标框架的惯用写法。适配器位于 `packages/agent/divine_agent/exporters/`：

- `playwright.py` —— 生成 `import { test } from "@playwright/test"`，配合 `page.click()`、`page.fill()`、`page.goto()`。输出 `.spec.ts`。
- `cypress.py` —— 生成 `describe()` + `it()` 块，配合 `cy.visit()`、`cy.get().click()`、`cy.get().type()`。输出 `.cy.ts`。
- `selenium.py` —— 生成带 `WebDriverWait` + `expected_conditions` 的 Python 代码。输出 `.py`。

各目标的注意事项：

| 目标 | mcp.browser.* 映射 | 限制 |
|--------|----------------------|-------------|
| `playwright` | 直接（1:1）—— Playwright MCP 封装 Playwright | 完全保真 |
| `cypress` | `mcp.browser.click()` → `cy.get(sel).click()`；剥除 async/await | 不支持跨源；`mcp.api.request` → `cy.request` |
| `selenium` | `mcp.browser.click()` → `driver.find_element(...).click()`；`wait_for` → `WebDriverWait(...).until(EC.presence_of_element_located(...))` | 更慢；需要显式等待 |

非浏览器步骤（`mcp.api.request`、`mcp.db.query` 等）导出为目标语言的原生 HTTP/数据库客户端调用（Python 用 `requests`，TS 用 `axios` 等）。

代码导出对**混合 MCP 用例是有损的**：一个结算用例的 Cypress 导出会把数据库种子内联为 `cy.task('db:seed', ...)` 占位；用户必须自行接线 Cypress task。导出混合 MCP 用例时 UI 会显示警告。

---

## 11. 质量基准

通过 eval 测试集跟踪（[AI_AGENT.md § 15](./AI_AGENT.md)）。在 CI 中每周针对夹具运行，结果推送到 Prometheus。

| 生成器 | 指标 | 目标 |
|-----------|--------|:------:|
| OpenAPI（§ 4.1） | 无需人工编辑即运行通过的用例占比 | ≥ 95% |
| 浏览器录制器（§ 4.2） | 首次回放即运行通过的用例占比 | ≥ 90% |
| 启发式爬虫（§ 4.3） | 运行通过的用例占比（冒烟级） | ≥ 70% |
| PRD（§ 5.1） | 结构有效且相关的用例占比（LLM-as-judge 评估） | ≥ 80% |
| URL 语义（§ 5.2） | 运行通过的用例占比 | ≥ 75% |
| MCP 发现（§ 5.3） | 被 ≥ 1 个用例覆盖的工具占比 | ≥ 90% |
| OpenAPI 增强（§ 5.4） | 基线保留 + N 个 AI 新增用例进入 LLM-judge 排名前 50% | ≥ 95% 基线 / ≥ 50% AI 新增 |

基准回退会阻塞发布。eval harness 的 CLI 为 `uv run python -m divine_agent.eval run`。

---

## 12. 用自定义生成器扩展

规划于 v1.x（插件 SDK；见 [ROADMAP.md](./ROADMAP.md)）。暂定形态：

```python
# packages/agent/divine_agent/generators/_protocol.py
from typing import Protocol, AsyncIterator
from divine_shared.schemas import TestCase, GenerationInput, GenerationContext

class Generator(Protocol):
    """Implement this and register via entry point `divine.generators`."""
    name: str
    target_kinds: list[TargetKind]
    requires_tier: Tier             # min tier required

    async def generate(
        self,
        inp: GenerationInput,
        ctx: GenerationContext,
    ) -> AsyncIterator[TestCase]: ...
```

通过 `importlib.metadata.entry_points(group="divine.generators")` 发现。SDK 包 `kline-divine-sdk`（Python）将暴露 `Generator` 协议 + 测试辅助 + 一个 CLI 脚手架（`divine sdk new-generator`）。在 v1.x 发布之前，新增内容必须放在仓库内的 `packages/agent/divine_agent/generators/` 下。
