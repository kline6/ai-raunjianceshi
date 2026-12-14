# docs/AI_AGENT.md

> Divine Agent 的架构、提示词与工具。在 OSS 转向之后（备忘录 2026-05-26），agent 技术栈从仅支持 Anthropic 的 TypeScript SDK 迁移到 **Python 3.12 + LiteLLM（多服务商）+ LangGraph（状态机）**。所有 LLM 调用都经由 `packages/agent/` —— 从 `apps/api` 或 `apps/web` 直接调用某个服务商 SDK 是**不允许的**。

> **当前就绪状态契约：** 服务商部署位置不构成层级。所有 agent 调用
> 都要求工作区 LLM 已完成校验。MCP sampling 已移除；MCP 侧的模型工作
> 使用 `/api/v1/llm/complete`。下文出现的旧层级引用均为历史内容。

> ⚠️ **部分完成 —— M3 基座已构建（M3-1..M3-5）。** `packages/agent` 现在已有 LiteLLM 服务商层（`providers/`，惰性导入 + 确定性 `mock`）、覆盖 4 种模式的 LangGraph 状态机（`graphs/`），以及版本化提示词 + 漂移守卫（`prompts/`）。仍为 SPEC：LLM 驱动的生成器（M3-6..M3-9）、运行时翻译（M3-10）、诊断到缺陷的接线（M3-11）、对话/流式（M3-12/13）、成本+自治（M3-14..16）、`/agent/sessions` + 回放端点。跟踪于 [ROADMAP.md](./ROADMAP.md) M3。
>
> 交叉引用：[CAPABILITY_TIERS.md](./CAPABILITY_TIERS.md)、[AUTONOMY.md](./AUTONOMY.md)、[GENERATORS.md](./GENERATORS.md)、[MCP_PLUGINS.md](./MCP_PLUGINS.md)、[DATA_MODEL.md](./DATA_MODEL.md)、[API.md](./API.md)、[ROADMAP.md](./ROADMAP.md)。

---

## 1. 目标与 4 种 agent 模式

Divine Agent 是编排 LLM 以支持 4 种操作模式的 Python 层（映射到 `AgentSessionKind` 枚举）。Divine 要求 LLM：每种模式都需要一个已校验的工作区 LLM。不存在无 LLM 模式，也不存在替代 LLM 的回退。当工作区 LLM 不处于 `ready` 状态时调用某种模式，会失败并返回 `409 LLM_NOT_READY`（API）或 `LLM_NOT_READY` 步骤错误（执行器）。

| 模式 | 用途 | 默认模型类别 | LLM 未就绪 |
|------|--------|---------------------|---------------|
| **GENERATION** | 从 PRD / URL 语义 / MCP 发现 / OpenAPI 增强生成测试用例 | 推理型（Sonnet 级 / GPT-4o 级 / 本地 Llama 3.1 70B） | `409 LLM_NOT_READY` |
| **EXECUTION** | 运行时把 `step.action`（英文）翻译成 MCP 调用；驱动 agentic 流程 | 推理型 | agentic 步骤 → `ERROR` `LLM_NOT_READY`（带 `code` 的步骤保持确定性） |
| **DIAGNOSIS** | 执行后分析缺陷根因 | 推理型 | 不调用模型；缺陷在无 AI 诊断的情况下建档 |
| **CONVERSATION** | 在 AI 面板 UI 中聊天、查询状态、回答问题 | 小/快（Haiku 级 / GPT-4o-mini / Llama 3.1 8B） | `409 LLM_NOT_READY` |

```json
HTTP 409
{"detail": {"code": "LLM_NOT_READY", "message": "Connect and validate a workspace LLM before using this feature.", "llmStatus": "not_configured", "settingsUrl": "/settings?tab=llm"}}
```

按会话选择模型：agent 从 `LLMConfig.preferred_models` 中选择模型（按任务映射）→ LiteLLM 路由。对话模式会自动降级到最小模型。可通过 `POST /agent/*` 中的 `model_hint` 按请求覆盖。

---

## 2. 包布局

```
packages/agent/
├── pyproject.toml
├── divine_agent/
│   ├── __init__.py
│   ├── capabilities.py              # tier + autonomy gate (require_tier, require_autonomy)
│   ├── providers/
│   │   ├── litellm_router.py        # LiteLLM init, model registry, cost calc
│   │   ├── ollama.py                # local provider config (base_url, model pull check)
│   │   └── mock.py                  # deterministic provider for tests + dev
│   ├── sessions/
│   │   ├── manager.py               # AgentSession lifecycle, persistence (SQLAlchemy async)
│   │   └── streaming.py             # LiteLLM stream → Divine event bridge (SSE/WS via FastAPI)
│   ├── tasks/
│   │   ├── generation.py            # GENERATION mode entrypoint
│   │   ├── execution.py             # EXECUTION mode entrypoint
│   │   ├── diagnosis.py             # DIAGNOSIS mode entrypoint
│   │   └── conversation.py          # CONVERSATION mode entrypoint
│   ├── graphs/                      # LangGraph definitions per scenario
│   │   ├── generate_from_prd.py
│   │   ├── generate_from_openapi_ai.py   # AI-enrich on top of deterministic
│   │   ├── generate_from_url_semantic.py
│   │   ├── execute_run.py
│   │   └── diagnose.py
│   ├── tools/
│   │   ├── registry.py              # all tools, tier-filtered + autonomy-filtered
│   │   ├── docs.py                  # docs.read, docs.list_endpoints
│   │   ├── code.py                  # code.read via GitHub App / local repo
│   │   ├── mcp.py                   # mcp.invoke, mcp.discover_tools, mcp.invoke_typed
│   │   ├── db.py                    # db.query_cases / query_runs / query_defects
│   │   ├── target.py                # target.classify (deterministic, no LLM)
│   │   ├── export.py                # case.export → Playwright/Cypress/Selenium
│   │   └── tracker.py               # Jira / Linear / GitHub Issues
│   ├── prompts/
│   │   ├── v1/
│   │   │   ├── system-base.md
│   │   │   ├── generate-from-prd.md
│   │   │   ├── generate-from-openapi-enrich.md
│   │   │   ├── generate-from-url-semantic.md
│   │   │   ├── execute-run.md
│   │   │   ├── diagnose.md
│   │   │   └── conversation.md
│   │   └── loader.py                # versioned, content-hash-pinned
│   ├── rag/
│   │   ├── embeddings.py            # backend dispatcher (none / fastembed / openai / cohere)
│   │   ├── retriever.py             # pgvector semantic + Postgres FTS fallback
│   │   └── chunker.py               # markdown-aware, code-fence-aware
│   ├── eval/
│   │   ├── runner.py                # eval harness CLI (`python -m divine_agent.eval`)
│   │   └── fixtures/                # golden datasets (PRDs, OpenAPI, failed runs)
│   └── observability/
│       ├── tracing.py               # OpenTelemetry spans + attributes
│       └── langfuse.py              # optional Langfuse self-host integration
└── tests/
    ├── test_capabilities.py
    ├── test_graphs/
    ├── test_tools/
    └── snapshots/                   # deterministic mock provider output
```

`pyproject.toml` 摘录：

```toml
[project]
name = "divine-agent"
requires-python = ">=3.12"
dependencies = [
  "litellm>=1.50",
  "langgraph>=0.2",
  "langgraph-checkpoint-postgres>=2.0",
  "pydantic>=2.7",
  "sqlalchemy[asyncio]>=2.0",
  "asyncpg>=0.29",
  "pgvector>=0.3",
  "mcp>=1.0",
  "opentelemetry-api>=1.27",
  "opentelemetry-sdk>=1.27",
  "structlog>=24.1",
]

[project.optional-dependencies]
embeddings-local = ["fastembed>=0.3"]
observability = ["langfuse>=2.0"]
dev = ["pytest>=8", "pytest-asyncio>=0.23", "respx>=0.21"]
```

---

## 3. LiteLLM 集成

`providers/litellm_router.py` 是唯一调用 LiteLLM 的地方。所有模式都通过 `complete()` / `stream_complete()` 函数派发。

```python
from __future__ import annotations
import litellm
from litellm import acompletion, completion_cost
from litellm.caching import Cache
from pydantic import BaseModel

class ModelCall(BaseModel):
    model: str          # LiteLLM model id, e.g. "anthropic/claude-sonnet-4-5"
    messages: list[dict]
    temperature: float = 0.2
    max_tokens: int = 4096
    tools: list[dict] | None = None
    cache_control: bool = True   # enable Anthropic prompt caching headers when supported
    seed: int | None = None

# Configure once on startup
litellm.cache = Cache(type="redis", host="redis", port=6379, ttl=3600)
litellm.set_verbose = False
litellm.drop_params = True     # silently drop provider-unsupported params (e.g. seed for Anthropic)

async def stream_complete(call: ModelCall):
    """Single entrypoint; yields normalized chunks."""
    response = await acompletion(
        model=call.model,
        messages=call.messages,
        temperature=call.temperature,
        max_tokens=call.max_tokens,
        tools=call.tools,
        stream=True,
        seed=call.seed,
    )
    async for chunk in response:
        yield chunk

def cost_usd(response) -> float:
    """Calculated post-call from response usage."""
    return completion_cost(completion_response=response)
```

### 服务商映射

| Divine 服务商名称 | LiteLLM 后端 | 说明 |
|-----------------------|-----------------|-------|
| `anthropic` | `anthropic/claude-*` | 通过 system + RAG 块上的 `cache_control: {type: "ephemeral"}` 头实现提示词缓存。原生工具调用。 |
| `openai` | `openai/gpt-*` | 原生工具调用。结构化输出用 JSON 模式。 |
| `gemini` | `gemini/gemini-*` | Google AI Studio 密钥。原生工具调用。 |
| `groq` | `groq/llama-*` | 便宜且快。上下文有限（32k）。适合 CONVERSATION。 |
| `openrouter` | `openrouter/<model>` | 单密钥，200+ 模型。成本溢价约 5%。 |
| `azure` | `azure/<deployment>` | 需要 `AZURE_API_BASE`、`AZURE_API_KEY`、`AZURE_API_VERSION`。按部署路由。 |
| `bedrock` | `bedrock/<model>` | 需要 AWS 凭证（`AWS_ACCESS_KEY_ID` 等）或 IAM 角色。模型可用性因区域而异。 |
| `vertex` | `vertex_ai/<model>` | 需要通过 `GOOGLE_APPLICATION_CREDENTIALS` 提供 GCP SA JSON。项目 + 位置配置。 |
| `google-vertex` | `openai/<model>` w/ `api_base` | 使用 Google 登录。Vertex 的 OpenAI 兼容端点，由工作区的 GCP 项目 + 区域构建。模型 id 带发布方前缀（`google/gemini-2.5-pro`）。 |
| `google-codeassist` | *(自有服务商)* | 使用 Google 登录。Gemini 负载被包在 `cloudcode-pa` 的 Code Assist 信封中；计费项目从账户自动发现，因此用户无需提供任何内容。按配额计费，因此成本上报为 0。 |
| `antigravity` | *(自有服务商)* | 相同协议，位于 `daily-cloudcode-pa`，自带 OAuth 客户端和两个额外 scope。仅登录 —— 没有对应的密钥。 |
| `chatgpt` | *(自有服务商)* | 使用 ChatGPT 登录，订阅模式。走 **Responses API**（`/responses`），不是 chat completions —— 见 `providers/chatgpt_responses.py`。 |
| `deepseek` | `deepseek/deepseek-*` | 便宜推理。API 形态与 OpenAI 兼容。 |
| `ollama` | `ollama/<model>` | LOCAL 层级。`OLLAMA_API_BASE=http://ollama:11434`。通过 `ollama/llama3.1` 等支持工具调用。 |
| `llamacpp` | `openai/<any>` w/ `api_base` | LOCAL 层级。带 OpenAI shim 的 llama.cpp 服务器。 |
| `vllm` | `openai/<any>` w/ `api_base` | LOCAL 层级，GPU。OpenAI 兼容。 |
| `lmstudio` | `openai/<any>` w/ `api_base` | LOCAL 层级，桌面端。OpenAI 兼容。 |

解析顺序：`LLMConfig.provider`（字符串）+ `LLMConfig.api_key`（AES-GCM）+ 可选的 `LLMConfig.api_base` → 由 `providers/litellm_router.init_from_config()` 在进程启动时设置 LiteLLM 环境变量。

---

## 4. LangGraph 状态机

每种模式作为 LangGraph `StateGraph` 运行。状态通过 `langgraph-checkpoint-postgres` 持久化 → 可恢复会话（对长时间运行的生成与执行很重要）。

### 4.1 GENERATION（来自 PRD）

```
classify_input
   ↓
chunk_input ──→ retrieve_rag ──→ search_existing_suite
                                       ↓
                              for_each_story (Send API fan-out)
                                       ↓
                  ┌────────────────────┼─────────────────────┐
                  ↓                    ↓                     ↓
            draft_happy          draft_edges           score_priority
                  ↓                    ↓                     ↓
                  └────────────────────┴─────────────────────┘
                                       ↓
                                 stream_emit          (SSE per case)
                                       ↓
                                persist_drafts        (DRAFT status)
                                       ↓
                                     END
```

节点职责（Python）：

```python
from langgraph.graph import StateGraph, END, Send
from pydantic import BaseModel

class GenState(BaseModel):
    workspace_id: str
    input_text: str
    stories: list[dict] = []
    similar_cases: list[dict] = []
    draft_cases: list[dict] = []

builder = StateGraph(GenState)
builder.add_node("classify_input", classify_input_node)
builder.add_node("chunk_input", chunk_input_node)
builder.add_node("retrieve_rag", retrieve_rag_node)
builder.add_node("search_existing_suite", search_existing_node)
builder.add_node("draft_happy", draft_happy_node)
builder.add_node("draft_edges", draft_edges_node)
builder.add_node("score_priority", score_priority_node)
builder.add_node("stream_emit", stream_emit_node)
builder.add_node("persist_drafts", persist_drafts_node)
builder.set_entry_point("classify_input")
# ... edges
graph = builder.compile(checkpointer=postgres_saver)
```

### 4.2 GENERATION（OpenAPI 增强）

```
load_spec → for_each_operation → deterministic_baseline (call OpenAPI generator)
                                       ↓
                                  ai_propose_edges  ← LLM
                                       ↓
                                  merge_dedup
                                       ↓
                                 stream_emit → persist_drafts → END
```

### 4.3 GENERATION（URL 语义）

```
launch_browser_mcp → snapshot_dom → identify_flows
                                         ↓
                                  for_each_flow:
                                     explore_run (browser-use agentic)
                                         ↓
                                  observe_outcome
                                         ↓
                                  draft_case_from_trace
                                         ↓
                              stream_emit → persist_drafts → END
```

### 4.4 EXECUTION

```
load_case → for_each_step:
   ↓
   classify_step
   ├── code present → execute_code (deterministic via MCP, no LLM)
   ├── action only + LLM ready → agentic_translate (LLM) → execute_translated
   └── action only + LLM not ready → emit_error(LLM_NOT_READY)
   ↓
   capture_artifacts
   ↓
   assert_step
   ├── pass → next step
   └── fail → handoff_to_diagnose (subgraph)
   ↓
END
```

### 4.5 DIAGNOSIS

```
gather_context (logs + recent commits + test code + history)
   ↓
classify_category (REGRESSION / FLAKE / INFRA / SPEC_DRIFT / MANUAL_TRIAGE)
   ↓
draft_diagnosis (structured output via Pydantic)
   ↓
attach_evidence
   ↓
persist_to_defect → optional tracker.create_issue → END
```

### 4.6 CONVERSATION

轻量、单节点循环，带工具调用。无 checkpointer（临时性）。

```
chat_turn ─ (tool_call?) → invoke_tool → chat_turn → END
```

---

## 5. 能力 + 自治守卫

每个任务入口都必须经过 `capabilities.py` 的门禁。模式：

```python
# divine_agent/capabilities.py
from enum import Enum, Flag, auto
from fastapi import HTTPException

class Tier(Flag):
    ZERO  = auto()
    LOCAL = auto()
    CLOUD = auto()

class AutonomyLevel(int, Enum):
    MANUAL    = 0
    ASSIST    = 1
    SEMI_AUTO = 2
    AUTO      = 3

class LLMDisabled(HTTPException):
    def __init__(self, hint: str):
        super().__init__(503, detail={"code": "LLM_DISABLED", "hint": hint})

class AutonomyInsufficient(HTTPException):
    def __init__(self, required: AutonomyLevel, current: AutonomyLevel):
        super().__init__(403, detail={
            "code": "AUTONOMY_INSUFFICIENT",
            "required": required.name,
            "current": current.name,
        })

def require_tier(allowed: Tier, *, hint: str = ""):
    def deco(fn):
        async def wrap(*args, ctx, **kw):
            if not (ctx.tier & allowed):
                raise LLMDisabled(hint or "Configure LLM provider to enable.")
            return await fn(*args, ctx=ctx, **kw)
        return wrap
    return deco

def require_autonomy(min_level: AutonomyLevel):
    def deco(fn):
        async def wrap(*args, ctx, **kw):
            if ctx.autonomy < min_level:
                raise AutonomyInsufficient(min_level, ctx.autonomy)
            return await fn(*args, ctx=ctx, **kw)
        return wrap
    return deco
```

用法：

```python
from divine_agent.capabilities import require_tier, require_autonomy, Tier, AutonomyLevel

@require_tier(Tier.CLOUD | Tier.LOCAL, hint="Generation needs LLM. Try /generators/openapi.")
@require_autonomy(AutonomyLevel.ASSIST)
async def generate_from_prd(ctx, payload): ...
```

`ctx`（请求上下文）由 FastAPI 依赖从 `WorkspaceCapability` + `AutonomyConfig` 构建（见 [DATA_MODEL.md](./DATA_MODEL.md) 与 [AUTONOMY.md](./AUTONOMY.md)）。

---

## 6. 基础系统提示词（v1/system-base.md）

与服务商无关。不提及「Claude」或任何特定厂商。

```
You are Divine Agent, an AI assistant embedded in a test case management
and execution platform. You operate inside a specific mode (GENERATION,
EXECUTION, DIAGNOSIS, or CONVERSATION) supplied at invocation. Read the
mode-specific instructions appended below.

You have access to typed tools. Use them deliberately. Prefer reading
source-of-truth data (DB, code, docs) over guessing.

You are running inside a deployment with the following runtime context:
- capability_tier:  ZERO | LOCAL | CLOUD
- autonomy_level:   manual | assist | semi_auto | auto
- workspace_id:     {workspace_id}
- session_kind:     {GENERATION|EXECUTION|DIAGNOSIS|CONVERSATION}

Adjust behavior to autonomy_level:
- assist:     propose artifacts, never finalize. Always end with a clear
              "Awaiting human review" handoff and DRAFT status.
- semi_auto:  finalize P2/P3 artifacts; mark P0/P1 as DRAFT.
- auto:       finalize all artifacts without asking the user, but respect
              safety rails (never delete data, never close defects, never
              push to main directly). Audit every autonomous action.

Style guide:
- Be concise. Engineers don't want fluff.
- When recommending changes, cite specific files, line numbers, or commit SHAs.
- When uncertain, say so and propose a verification step instead of guessing.
- Mirror the user's language in conversational replies. Use English for code,
  identifiers, and technical content.

Hard rules (enforced even in auto):
- Never fabricate test case IDs, commit hashes, or file paths.
- Never claim a test passed unless an EXECUTION run reports PASS.
- Never close a defect — only humans close defects.
- Never delete test cases or suites autonomously.
- Never push to main directly — always via PR.
- Never store credentials or PII in test case content or logs.
```

提示词按目录版本化（`v1/`、`v2/`），并在会话开始时以文件内容的 SHA-256 固定（`AgentSession.prompt_version_id = "v1/generate-from-prd@sha256:abcd..."`）。

**内容漂移检测。** 每次加载提示词时（`prompts/loader.py`），加载器会计算提示词文件内容的 SHA-256，并与数据库中存储的 `prompt_versions.hash` 比较（见 [DATA_MODEL.md §4.5](./DATA_MODEL.md#45-prompt_versions--versioned-prompts)）。不匹配会抛出 `PromptDriftError`，API 将其转换为 **`500 PROMPT_DRIFT`**，并给出显式提升提示词版本的提示：

```python
# packages/agent/divine_agent/prompts/loader.py
class PromptDriftError(RuntimeError):
    """Raised when on-disk prompt SHA-256 does not match the stored prompt_versions.hash."""

def load(name: str, version: str) -> str:
    on_disk = (PROMPTS_ROOT / version / f"{name}.md").read_text()
    computed = hashlib.sha256(on_disk.encode()).hexdigest()
    stored = await prompt_versions_repo.get_hash(name=name, version=version)
    if stored and stored != computed:
        raise PromptDriftError(
            f"Prompt {version}/{name} drifted: disk={computed[:8]}, db={stored[:8]}. "
            f"Bump the version (create v{int(version[1:]) + 1}) instead of editing in place."
        )
    return on_disk
```

**不做静默改写。** 加载器绝不自动更新已存储的哈希。运维人员在有意修改提示词内容时，必须新建一条 `prompt_versions` 记录（`v1` → `v2`）；这为历史会话保留了回放完整性。

---

## 7. 工具定义

所有工具都在 `tools/registry.py` 中用 Pydantic schema 定义，然后经 `model_json_schema()` 转换为 LiteLLM/OpenAI 工具调用 JSON。每个工具声明最低层级 + 最低自治级别。

```python
from pydantic import BaseModel, Field
from divine_agent.capabilities import Tier, AutonomyLevel

class ToolSpec(BaseModel):
    name: str
    description: str
    schema: type[BaseModel]
    min_tier: Tier = Tier.ZERO
    min_autonomy: AutonomyLevel = AutonomyLevel.ASSIST
    mutates: bool = False         # if true, agent in conversation mode must confirm

# Example: docs.read
class DocsReadArgs(BaseModel):
    query: str = Field(..., description="Natural-language query or section id.")
    document_id: str | None = Field(None, description="Optional: scope to one doc.")
    max_chunks: int = Field(8, ge=1, le=32)

DOCS_READ = ToolSpec(
    name="docs.read",
    description="Read sections from indexed documents (PRD, OpenAPI, URL crawls).",
    schema=DocsReadArgs,
)
```

### 工具目录（v1）

| 工具 | 用途 | min_tier | mutates |
|------|---------|:--------:|:-------:|
| `docs.read` | 语义 + FTS 分块检索 | ZERO | 否 |
| `docs.list_endpoints` | OpenAPI 端点列表 | ZERO | 否 |
| `code.read` | 读取 HEAD 处的文件（GitHub App 或本地） | ZERO | 否 |
| `mcp.invoke` | 向任意 MCP 工具做通用派发 | ZERO | 视情况 |
| `mcp.discover_tools` | 列出某个 MCP 服务器暴露的工具 | ZERO | 否 |
| `mcp.invoke_typed` | 类型化派发（参数经 Pydantic 校验） | ZERO | 视情况 |
| `db.query_cases` | 过滤测试用例 | ZERO | 否 |
| `db.query_runs` | 过滤执行 | ZERO | 否 |
| `db.query_defects` | 过滤缺陷 | ZERO | 否 |
| `search.suite` | 对既有用例做向量 + 关键词检索 | ZERO | 否 |
| `target.classify` | 确定性目标分类器（BE_REST 等） | ZERO | 否 |
| `cases.create` | 创建 DRAFT 测试用例 | CLOUD\|LOCAL | 是 |
| `case.export` | 将用例导出为 Playwright/Cypress/Selenium 代码 | ZERO | 否 |
| `defect.create` | 从执行失败建档缺陷 | ZERO | 是 |
| `tracker.create_issue` | 同步到 Jira/Linear/GitHub | ZERO | 是 |

`mcp.invoke`（通用）：

```python
class McpInvokeArgs(BaseModel):
    provider_id: str = Field(..., description="MCP server id from /mcp/providers.")
    tool: str
    args: dict
```

`mcp.discover_tools`（新增）：

```python
class McpDiscoverArgs(BaseModel):
    provider_id: str

class McpToolInfo(BaseModel):
    name: str
    description: str
    input_schema: dict        # JSON Schema as returned by MCP server
```

`mcp.invoke_typed` 在派发前按已发现的 schema 校验 `args`，若无效则向 LLM 返回结构化错误（帮助 LLM 自我纠正）。

`target.classify` 与生成器使用的是同一个确定性分类器（[GENERATORS.md § 2](./GENERATORS.md)）；把它暴露为工具，agent 就能路由后续生成，而无需重新实现规则表。

`case.export(case_id, target)` 在所选框架中产出一个代码文件。输出作为产物存储；agent 返回产物 URL。

各模式的工具子集（在 `tasks/<mode>.py` 中注册）：

| 模式 | 注册的工具 |
|------|------------------|
| GENERATION | `docs.read`、`docs.list_endpoints`、`search.suite`、`target.classify`、`cases.create`、`case.export`、`mcp.discover_tools` |
| EXECUTION | `mcp.invoke`、`mcp.invoke_typed`、`mcp.discover_tools`、`db.query_cases` |
| DIAGNOSIS | `code.read`、`db.query_runs`、`db.query_defects`、`defect.create`、`tracker.create_issue` |
| CONVERSATION | `docs.read`、`db.query_*`、`search.suite`（只读；变更类工具被拦截，除非 UI 显式确认） |

---

## 8. 生成流水线（LLM 驱动）

LLM 驱动的生成只支持 3 种来源 —— **OpenAPI 由确定性生成器负责**（[GENERATORS.md § 4.1](./GENERATORS.md)），可选的 AI 增强作为混合方式。

### 8.1 PRD 自然语言

LangGraph：`graphs/generate_from_prd.py`。节点图见上文 § 4.1。

提示词 v1/generate-from-prd.md（摘录）：

```
For each user story or acceptance criterion in the supplied PRD chunks:
1. Identify actor, action, and expected outcome.
2. Draft ONE happy-path case covering the success scenario.
3. Add 1-3 variant cases for edge conditions (denial, error states,
   boundary values, race conditions).
4. Each step must include:
   - action:   imperative, single user action
   - expected: observable outcome with specific selectors/values
   - target_kind: classifier result (call target.classify if unsure)
   - mcp_provider: from /mcp/providers given target_kind

Avoid:
- Generic "verify the page works" assertions
- Multi-action steps ("click the button and fill the form")
- Coverage of areas not in the supplied requirement

Emit one case per `cases.create` tool call. End by listing the case IDs
you created.
```

### 8.2 URL 语义（browser-use AI）

LangGraph：`graphs/generate_from_url_semantic.py`。使用 **browser-use** Python 库驱动配置好的浏览器 MCP。Agent 具备完整语义理解（「checkout flow」、「registration」）。见 § 4.3。

### 8.3 MCP 工具发现

Agent 通过 `mcp.discover_tools` 连接到自定义 MCP 服务器，对每个工具做语义探查（工具名 + 描述 + 示例输入），生成以合法 + 非法输入调用每个工具的测试用例。`target_kind = CUSTOM`。

### 8.4 OpenAPI 增强（混合）

LangGraph：`graphs/generate_from_openapi_ai.py`。工作流：

1. 调用确定性 OpenAPI 生成器（[GENERATORS.md § 4.1](./GENERATORS.md)）→ 产出 N 个基线用例。
2. 对每个操作，AI 基于自然语言描述 + 示例提出额外边界用例（确定性规则无法推断的用例）。
3. 合并 + 去重（对用例名 + 步骤签名做 Levenshtein）。
4. 用户在 UI 中审阅合并后的集合，然后再批准。

---

## 9. 执行流水线

按步骤的决策树（LangGraph 节点 `classify_step`）：

```
                  step has step.code?
                  │
        ┌─────────┴─────────┐
       YES                  NO
        │                    │
        ↓                    ↓
  execute_code         step has step.action?
  (deterministic       │
   via mcp.invoke,     ↓
   no LLM)        ┌────┴────┐
                 YES        NO
                  │          │
                  ↓          ↓
         tier == ZERO?    emit_error(MALFORMED_STEP)
              │
       ┌──────┴──────┐
      YES            NO
       │              │
       ↓              ↓
  emit_error      agentic_translate (LLM)
  (NO_LLM_FOR_         │
   AGENTIC_STEP)       ↓
                  autonomy gate
                  │
        ┌─────────┴─────────┐
      ASSIST            SEMI_AUTO / AUTO
        │                    │
        ↓                    ↓
  prompt_user_confirm   execute_translated
  via WS, await           │
  approval                ↓
        │           capture_artifacts
        ↓                    │
  execute_translated         │
        │                    │
        └─────────┬──────────┘
                  ↓
              assert_step
```

自治级别对 EXECUTION 的影响：

| 级别 | 行为 |
|-------|----------|
| `manual` | 执行从不启用 agent。只有 `step.code` 路径会执行；agentic 步骤标记为 `SKIPPED_NO_AUTONOMY`。 |
| `assist` | 每个 agentic 步骤都会暂停执行，发出 `agent.step.confirm_required` WS 事件，等待用户点击。5 分钟超时 → 标记为 SKIPPED。 |
| `semi_auto` | agentic 步骤直接运行，不弹提示。失败时诊断在影子模式运行，但 P0/P1 的缺陷保持 DRAFT。 |
| `auto` | 完整 agentic + M11 自愈：agent 提出一个已校验的仅选择器补丁，在内存中重试一次，并仅在 PASS 之后带审计地持久化。 |

---

## 10. 诊断流水线

在步骤失败时自动触发，或通过 `POST /agent/diagnose/runs/:id` 显式触发。要求 `tier != ZERO`。

```
gather_context:
  - failed step action + expected + actual assertion message
  - console logs from MCP session
  - last N commits touching files in stack trace (via code.read)
  - prior runs of same test case (was it always failing?)
  - test code if available

classify_category → REGRESSION | FLAKE | INFRA | SPEC_DRIFT | MANUAL_TRIAGE

draft_diagnosis → Pydantic-validated structured output:
```

```python
class Diagnosis(BaseModel):
    root_cause: str = Field(..., max_length=400)          # 1-2 sentences
    confidence: float = Field(..., ge=0.0, le=1.0)
    category: Literal["REGRESSION", "FLAKE", "INFRA", "SPEC_DRIFT", "MANUAL_TRIAGE"]
    evidence_files: list[EvidenceRef]
    suggested_fix: str | None = None
    rerun_recommended: bool = False
```

### ZERO 层级回退（基于规则）

```python
# divine_agent/tasks/diagnosis.py
ZERO_RULES = [
    (r"timeout|timed out", "INFRA"),
    (r"ECONNREFUSED|ECONNRESET", "INFRA"),
    (r"expected .* to (equal|be|contain)", "MANUAL_TRIAGE"),
    (r"element .* not found", "MANUAL_TRIAGE"),
]

def diagnose_zero(assertion_message: str) -> Diagnosis:
    for pat, cat in ZERO_RULES:
        if re.search(pat, assertion_message, re.I):
            return Diagnosis(
                root_cause="Heuristic categorization (ZERO tier, no LLM).",
                confidence=0.3,
                category=cat,
                evidence_files=[],
                suggested_fix=None,
            )
    return Diagnosis(
        root_cause="No matching rule.",
        confidence=0.1,
        category="MANUAL_TRIAGE",
        evidence_files=[],
    )
```

ZERO 层级的诊断始终带有 `confidence ≤ 0.3` 和 `category = MANUAL_TRIAGE`，除非匹配到基础设施模式。UI 会显著展示较低的置信度。

---

## 11. 对话流水线

`tasks/conversation.py`。始终通过 `LLMConfig.preferred_models["conversation"]` 从已配置的服务商中选择最小可用模型。

- 只读工具：`docs.read`、`db.query_*`、`search.suite`。
- 变更类工具（`cases.create`、`defect.create`、`tracker.create_issue`）在 CONVERSATION 模式下于注册表层被拦截，除非 UI 从显式用户点击发送 `confirm: true`。
- 上下文窗口：最近 20 轮 + 工作区上下文（当前路由、当前选中的实体 ID）+ 层级/自治。
- 无 LangGraph checkpointer（聊天是临时的；可恢复性由标准聊天历史提供）。

---

## 12. 流式协议

LiteLLM 的流式分块在 `sessions/streaming.py` 中归一化，并重新以 Divine 领域事件的形式通过 FastAPI SSE（`/agent/sessions/:id/stream`）或 WebSocket 房间（`agent-session:<id>`）发出。

```python
# sessions/streaming.py (sketch)
async def to_divine_events(session_id: str, chunks):
    async for chunk in chunks:
        delta = chunk.choices[0].delta
        if delta.content:
            yield {"type": "agent.message.delta",
                   "session_id": session_id,
                   "role": "AGENT",
                   "content_delta": delta.content}
        for tc in (delta.tool_calls or []):
            if tc.function.name and not tc.id_seen:
                yield {"type": "agent.tool.start",
                       "session_id": session_id,
                       "tool_call_id": tc.id,
                       "tool_name": tc.function.name,
                       "input_delta": tc.function.arguments or ""}
            else:
                yield {"type": "agent.tool.input.delta",
                       "session_id": session_id,
                       "tool_call_id": tc.id,
                       "input_delta": tc.function.arguments or ""}
```

事件类型（前端通过 `@ai-sdk/react` + `assistant-ui` 适配器订阅）：

| 事件 | 负载 |
|-------|---------|
| `agent.session.started` | `{session_id, mode, model, prompt_version_id}` |
| `agent.message.delta` | `{session_id, role, content_delta}` |
| `agent.tool.start` | `{session_id, tool_call_id, tool_name, input_delta}` |
| `agent.tool.input.delta` | `{session_id, tool_call_id, input_delta}` |
| `agent.tool.end` | `{session_id, tool_call_id, tool_name, output, duration_ms}` |
| `agent.case.created` | `{session_id, case_id, status: "DRAFT"}`（GENERATION） |
| `agent.step.confirm_required` | `{session_id, step_id, proposed_action}`（assist EXECUTION） |
| `agent.diagnosis.ready` | `{session_id, defect_id, confidence}` |
| `agent.session.completed` | `{session_id, outcome, cost_usd, tokens_in, tokens_out}` |
| `agent.session.error` | `{session_id, code, message}` |

---

## 13. 可复现性

每条 `AgentSession` 记录所持久化的信息足以确定性（或近似确定性）地回放：

| 字段 | 说明 |
|-------|-------------|
| `prompt_version_id` | `v1/generate-from-prd@sha256:abcd...` |
| `model_id` | 完整 LiteLLM 模型 id（`anthropic/claude-sonnet-4-5`） |
| `provider` | 执行当时的工区 LLMConfig 服务商 |
| `seed` | 若服务商支持带种子的采样（OpenAI、vLLM、llama.cpp） |
| `temperature`、`max_tokens` | 采样参数 |
| `messages` | 完整对话日志，含工具调用 + 工具结果，存于 `AgentSession.messages`（JSONB） |
| `tool_call_trace` | 有序列表 `{tool, args, result, duration_ms, error?}` |
| `rag_chunks` | 所有被检索分块的 ID + 内容哈希 |
| `cost_usd` | 每次调用的 LiteLLM `completion_cost()` 之和 |

`GET /agent/sessions/:id/replay` 返回完整轨迹。`POST /agent/sessions/:id/replay?dry_run=true` 针对同一服务商+模型+种子重新执行，并对比输出差异（只读；绝不修改数据库）。用于提示词回归测试与非确定性调试。

### 13.1 种子处理（服务商差异）

- **Anthropic API 不支持 `seed` 参数**（不同于 OpenAI / Groq / vLLM / llama.cpp）。LiteLLM 通过 `litellm.drop_params = True` 对 Anthropic 静默丢弃 `seed`（见 [§3](#3-litellm-integration)）。
- 对 Anthropic 支撑的会话，`agent_sessions.seed` 存储为 `null` —— 没有种子可持久化，因为服务商不会遵循它。
- 回放端点的响应包含一个 `determinism` 字段，反映服务商能力：

```json
// GET /agent/sessions/:id/replay (Anthropic session)
{
  "session_id": "sess_xxx",
  "determinism": "best_effort",
  "reason": "Anthropic API does not support seed; replay may diverge.",
  "prompt_version_id": "v1/generate-from-prd@sha256:abcd...",
  "messages": [ ... ]
}

// GET /agent/sessions/:id/replay (OpenAI session, seed set)
{
  "session_id": "sess_yyy",
  "determinism": "deterministic",
  "seed": 42,
  "prompt_version_id": "v1/generate-from-prd@sha256:abcd...",
  "messages": [ ... ]
}
```

| 服务商 | 种子支持 | `determinism` 值 |
|----------|:------------:|---------------------|
| `anthropic` | ✗ | `best_effort` |
| `openai` | ✓ | `deterministic` |
| `groq` | ✓ | `deterministic` |
| `vllm`、`llamacpp` | ✓ | `deterministic` |
| `ollama` | 部分（取决于模型） | `best_effort` |
| `gemini` | ✗ | `best_effort` |
| `bedrock`、`vertex` | 取决于底层模型 | `best_effort` |
| `mock` | ✓（基于哈希） | `deterministic` |

---

## 14. 成本与配额

LiteLLM 的 `completion_cost(completion_response=resp)` 返回每次调用的美元金额。聚合维度：

- 按会话：`AgentSession.cost_usd`（完成时的最终值）
- 按工作区：滚动 24 小时合计 + 30 天合计，由后台任务计算
- 按用户：同上，以 `AgentSession.user_id` 限定范围

### 预算守卫

```python
# capabilities.py
class WorkspaceBudget(BaseModel):
    daily_usd: float = 5.00
    monthly_usd: float = 100.00
    soft_cap_pct: float = 0.80      # downgrade trigger
    hard_cap_pct: float = 1.00      # block

async def enforce_budget(workspace_id: str, model_call: ModelCall):
    today = await sum_cost_today(workspace_id)
    budget = await load_budget(workspace_id)
    if today >= budget.daily_usd * budget.hard_cap_pct:
        raise BudgetExceeded()
    if today >= budget.daily_usd * budget.soft_cap_pct:
        model_call.model = downgrade_map.get(model_call.model, model_call.model)
    return model_call
```

默认降级映射（可按工作区配置）：

| 从 | 到 |
|------|----|
| `anthropic/claude-sonnet-*` | `anthropic/claude-haiku-*` |
| `openai/gpt-4o` | `openai/gpt-4o-mini` |
| `gemini/gemini-1.5-pro` | `gemini/gemini-1.5-flash` |
| `ollama/llama3.1:70b` | `ollama/llama3.1:8b` |

硬上限返回 `HTTP 429 BUDGET_EXCEEDED`，并提示提高预算。

---

## 15. 测试 agent

```bash
# unit
uv run pytest packages/agent/tests/

# eval (LLM call, requires DIVINE_LLM_API_KEY)
uv run python -m divine_agent.eval run --fixture packages/agent/divine_agent/eval/fixtures/prds/
```

### Mock 服务商

`providers/mock.py` 基于输入哈希返回预置的、确定性的响应。用于：

- `pytest` 单元测试
- CI 集成测试（无真实 LLM 成本）
- 当 `DIVINE_LLM_PROVIDER=mock` 时的本地开发

快照式断言：

```python
@pytest.mark.asyncio
async def test_generate_from_prd_yields_3_to_8_cases(mock_provider, prd_fixture):
    result = await generate.from_prd(prd_fixture, ctx=fake_ctx_cloud)
    assert 3 <= len(result.cases) <= 8
    for case in result.cases:
        assert case.status == "DRAFT"
        assert all("action" in s and "expected" in s for s in case.steps)
        assert case.steps[0]["target_kind"] in {"BE_REST","FE_WEB","DATA","INFRA","MIXED","CUSTOM"}
```

### Eval 测试集

`divine_agent/eval/fixtures/`：

- `prds/` —— 20 份 PRD，带有期望的用例数量区间 + target_kind 分布
- `openapi/` —— 10 份规格，带有每个操作的期望契约测试数量
- `failed_runs/` —— 15 个夹具，带已知的根因类别

Eval CLI 输出 JSON 报告 + Prometheus 推送。目标：PRD ≥ 80% 结构一致性，OpenAPI 增强 ≥ 95% 基线保留，诊断 ≥ 70% 分类正确。v1.0 仅 schema 层；完整 eval UI 在 v1.x（[ROADMAP.md](./ROADMAP.md)）。

---

## 16. 可观测性

### OpenTelemetry

```python
# observability/tracing.py
from opentelemetry import trace
tracer = trace.get_tracer("divine.agent")

async def run_task(...):
    with tracer.start_as_current_span("agent.session") as span:
        span.set_attributes({
            "agent.mode": mode,
            "agent.model": model,
            "agent.workspace_id": workspace_id,
            "agent.tier": tier.name,
            "agent.autonomy": autonomy.name,
            "agent.prompt_version_id": pv_id,
        })
        ...
        with tracer.start_as_current_span("agent.llm_call") as call_span:
            call_span.set_attributes({
                "llm.tokens_in": usage.prompt_tokens,
                "llm.tokens_out": usage.completion_tokens,
                "llm.cost_usd": cost,
            })
```

导出到 OTLP 端点（可配置）。默认 compose 附带 Jaeger。

### Prometheus 指标

- `divine_agent_session_duration_seconds{mode}`
- `divine_agent_tokens_total{mode, direction}`
- `divine_agent_cost_usd_total{workspace_id, provider}`
- `divine_agent_tool_calls_total{tool}`
- `divine_agent_generation_yield{source}`（用例/请求直方图）
- `divine_agent_llm_errors_total{provider, code}`

### Langfuse（可选）

若设置了 `LANGFUSE_HOST` + `LANGFUSE_PUBLIC_KEY` + `LANGFUSE_SECRET_KEY`，每次 LiteLLM 调用都会通过 LiteLLM 内置的 Langfuse 回调转发。Langfuse 并未打包在 Divine 的 compose 栈中 —— 自托管时请用 [Langfuse 自己的 compose 文件](https://github.com/langfuse/langfuse)启动，以实现提示词/响应审计 + 成本看板，并把上面的环境变量指向它。

---

## 17. 未来

路线图指引（完整列表：[ROADMAP.md](./ROADMAP.md)）：

- **v1.x** —— eval harness UI、自定义 agent 定义、差异感知的测试选择、成本看板、插件 SDK、按工作区派生提示词
- **v2.x** —— 自愈测试（DOM 漂移时自动重新选择）、带 AI 解释的视觉回归、移动端（appium-mcp）、桌面端（computer-use MCP）、多 agent 群体（Planner / Executor / Critic）、PR 代码生成补丁
