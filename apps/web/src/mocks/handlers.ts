import { http, HttpResponse, type HttpHandler } from "msw";

import capabilitiesZero from "./fixtures/capabilities-zero.json";
import cases from "./fixtures/cases.json";
import coverage from "./fixtures/coverage.json";
import defects from "./fixtures/defects.json";
import docs from "./fixtures/docs.json";
import flaky from "./fixtures/flaky.json";
import heatmap from "./fixtures/heatmap.json";
import inbox from "./fixtures/inbox.json";
import integrations from "./fixtures/integrations.json";
import kpis from "./fixtures/kpis.json";
import mcpProviders from "./fixtures/mcp-providers.json";
import passRate from "./fixtures/pass-rate.json";
import readiness from "./fixtures/readiness.json";
import runs from "./fixtures/runs.json";
import suites from "./fixtures/suites.json";
import traceability from "./fixtures/traceability.json";

// axios 客户端使用的 base URL。handler 保持精简 —— 各页面的测试
// 通过 `server.use(...)` 覆盖。
// 用通配源，使同一套 handler 无论调用方使用
// 相对路径 `/api/v1/...`（浏览器）还是绝对测试 URL
//（Vitest 的 http 适配器）都能匹配。
const BASE = "*/api/v1";

export const handlers: HttpHandler[] = [
  // 能力（挂在根路径，不在 /api/v1 下）
  http.get("*/capabilities", () => HttpResponse.json(capabilitiesZero)),
  http.get(`${BASE}/capabilities`, () => HttpResponse.json(capabilitiesZero)),

  // LLM 配置（M3-2）—— 默认：未配置（404）。测试通过 server.use 覆盖。
  http.get(`${BASE}/workspaces/:wsId/llm-config`, () => new HttpResponse(null, { status: 404 })),
  http.put(`${BASE}/workspaces/:wsId/llm-config`, async ({ request }) => {
    const body = (await request.json()) as { provider: string; model: string };
    return HttpResponse.json({
      id: "llmcfg_test",
      provider: body.provider,
      model: body.model,
      apiKeyHint: null,
      config: {},
      isActive: true,
      status: "validation_required",
      lastValidatedAt: null,
    });
  }),
  http.post(`${BASE}/workspaces/:wsId/llm-config/test`, () =>
    HttpResponse.json({ ok: true, latencyMs: 12, modelEcho: "mock-1" }),
  ),
  http.delete(`${BASE}/workspaces/:wsId/llm-config`, () => new HttpResponse(null, { status: 204 })),
  http.get(`${BASE}/workspaces/:wsId/llm-config/models`, ({ request }) => {
    const url = new URL(request.url);
    return HttpResponse.json({ provider: url.searchParams.get("provider") ?? "", models: [] });
  }),

  // 分析
  http.get(`${BASE}/analytics/kpis`, () => HttpResponse.json(kpis)),
  http.get(`${BASE}/analytics/pass-rate`, () => HttpResponse.json(passRate)),
  http.get(`${BASE}/analytics/coverage`, () => HttpResponse.json(coverage)),
  http.get(`${BASE}/analytics/flaky`, () => HttpResponse.json(flaky.items)),
  http.get(`${BASE}/analytics/heatmap`, () => HttpResponse.json(heatmap.cells)),
  http.get(`${BASE}/analytics/readiness`, () => HttpResponse.json(readiness)),

  // 运行 —— /summary 必须排在 /:runId 参数匹配器之前。
  http.get(`${BASE}/runs/summary`, () =>
    HttpResponse.json({
      active: 1,
      today: 24,
      passed: 22,
      failed: 2,
      avgDurationMs: 84000,
      queued: 3,
    }),
  ),
  http.get(`${BASE}/runs`, () => HttpResponse.json(runs)),
  http.get(`${BASE}/runs/:runId`, ({ params }) => {
    const publicId = String(params["runId"]);
    return HttpResponse.json({
      id: `run_${publicId}`,
      public_id: publicId,
      project_id: "prj_demo",
      name: "Checkout flow rejects expired cards",
      branch: "main",
      commit_sha: "abcd123",
      env: "staging",
      status: "FAIL",
      trigger: "MANUAL",
      started_at: "2026-05-27T10:00:00Z",
      completed_at: "2026-05-27T10:01:14Z",
      duration_ms: 74000,
      summary: { total_steps: 4, passed_steps: 3, failed_steps: 1, duration_ms: 74000 },
      created_at: "2026-05-27T10:00:00Z",
      updated_at: "2026-05-27T10:01:14Z",
    });
  }),
  // M1d-32：取消 + 重跑（handler 在 M1c 已发出，这里为测试补 mock）
  http.post(`${BASE}/runs/:runId/cancel`, ({ params }) => {
    const publicId = String(params["runId"]);
    return HttpResponse.json({
      id: `run_${publicId}`,
      public_id: publicId,
      project_id: "prj_demo",
      name: "Checkout flow rejects expired cards",
      branch: "main",
      commit_sha: "abcd123",
      env: "staging",
      status: "CANCELED",
      trigger: "MANUAL",
      started_at: "2026-05-27T10:00:00Z",
      completed_at: "2026-05-27T10:00:30Z",
      duration_ms: 30000,
      summary: { total_steps: 4, passed_steps: 1, failed_steps: 0, duration_ms: 30000 },
      created_at: "2026-05-27T10:00:00Z",
      updated_at: "2026-05-27T10:00:30Z",
    });
  }),
  http.post(`${BASE}/runs/:runId/rerun`, () =>
    HttpResponse.json(
      {
        id: "run_RUN-502",
        public_id: "RUN-502",
        project_id: "prj_demo",
        name: "Checkout flow rejects expired cards",
        branch: "main",
        commit_sha: "abcd123",
        env: "staging",
        status: "QUEUED",
        trigger: "MANUAL",
        started_at: null,
        completed_at: null,
        duration_ms: null,
        summary: null,
        created_at: "2026-05-30T17:00:00Z",
        updated_at: "2026-05-30T17:00:00Z",
      },
      { status: 201 },
    ),
  ),

  http.get(`${BASE}/runs/:runId/steps`, ({ params }) =>
    HttpResponse.json({
      items: [
        {
          id: "rs_01",
          run_id: `run_${String(params["runId"])}`,
          case_id: "case_01",
          case_public_id: "TC-101",
          step_order: 1,
          outcome: "PASS",
          started_at: "2026-05-27T10:00:00Z",
          completed_at: "2026-05-27T10:00:10Z",
          duration_ms: 10000,
          error_message: null,
        },
        {
          id: "rs_02",
          run_id: `run_${String(params["runId"])}`,
          case_id: "case_01",
          case_public_id: "TC-101",
          step_order: 2,
          outcome: "FAIL",
          started_at: "2026-05-27T10:00:10Z",
          completed_at: "2026-05-27T10:00:30Z",
          duration_ms: 20000,
          error_message: "AssertionError: expected 200 got 500",
        },
      ],
    }),
  ),
  http.get(`${BASE}/runs/:runId/logs`, () =>
    HttpResponse.json({
      lines: [
        "2026-05-27T10:00:00Z [INFO] Starting run",
        "2026-05-27T10:00:10Z [PASS] Step 1: Navigate /checkout",
        "2026-05-27T10:00:30Z [FAIL] Step 2: AssertionError 500",
      ],
      nextCursor: null,
    }),
  ),
  http.get(`${BASE}/runs/:runId/artifacts`, () =>
    HttpResponse.json({
      items: [
        {
          id: "art_01",
          run_step_id: "rs_02",
          kind: "SCREENSHOT",
          mime_type: "image/png",
          size_bytes: 102400,
          created_at: "2026-05-27T10:00:30Z",
        },
        {
          id: "art_02",
          run_step_id: "rs_02",
          kind: "HAR",
          mime_type: "application/json",
          size_bytes: 51200,
          created_at: "2026-05-27T10:00:30Z",
        },
        {
          id: "art_03",
          run_step_id: "rs_04",
          kind: "SCREENSHOT",
          mime_type: "image/png",
          size_bytes: 98700,
          created_at: "2026-05-27T10:00:45Z",
        },
      ],
    }),
  ),
  http.get(`${BASE}/runs/:runId/artifacts/:artifactId`, ({ params }) =>
    HttpResponse.json({
      artifact_id: params["artifactId"],
      url: "https://example.invalid/blob/fake",
      kind: "SCREENSHOT",
      scheme: "https",
      expiresAt: "2099-01-01T00:00:00Z",
    }),
  ),

  // 工作区 API 密钥（M3）—— 默认空；各测试的覆盖再补密钥。
  http.get(`${BASE}/workspaces/:wsId/api-keys`, () => HttpResponse.json({ items: [] })),

  // 测试用例
  http.get(`${BASE}/test-cases`, () => HttpResponse.json(cases)),
  http.post(`${BASE}/test-cases`, async ({ request }) => {
    const body = (await request.json().catch(() => ({}))) as { suiteId?: string; name?: string };
    const publicId = "TC-NEW-99";
    return HttpResponse.json(
      {
        id: `case_${publicId}`,
        public_id: publicId,
        name: body.name ?? "New test case",
        description: null,
        preconditions: null,
        priority: "P2",
        status: "ACTIVE",
        source: "MANUAL",
        suite_id: body.suiteId ?? "ste_smoke",
        owner_id: null,
        tags: [],
        steps: [],
        last_run_id: null,
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
      },
      { status: 201 },
    );
  }),
  http.get(`${BASE}/test-cases/:caseId`, ({ params }) => {
    const publicId = String(params["caseId"]);
    const isNewOrEmpty = publicId === "TC-EMPTY" || publicId.startsWith("TC-NEW");
    return HttpResponse.json({
      id: `case_${publicId}`,
      public_id: publicId,
      name: isNewOrEmpty ? "Newly created test case" : "Checkout flow rejects expired cards",
      description: isNewOrEmpty ? null : "Verify expired card path returns a friendly error.",
      preconditions: isNewOrEmpty ? null : "User signed in with no saved payment method.",
      priority: isNewOrEmpty ? "P2" : "P1",
      status: "ACTIVE",
      source: "MANUAL",
      suite_id: "ste_smoke",
      owner_id: null,
      tags: isNewOrEmpty ? [] : ["checkout", "billing"],
      last_run_id: isNewOrEmpty ? null : "run_01",
      steps: isNewOrEmpty
        ? []
        : [
            {
              id: "stp_01",
              case_id: `case_${publicId}`,
              order: 1,
              action: "Navigate to /checkout",
              expected: "Checkout page loads",
              executable: true,
              mcp_provider: "playwright-mcp",
              target_kind: "FE_WEB",
              code: null,
              data: null,
            },
            {
              id: "stp_02",
              case_id: `case_${publicId}`,
              order: 2,
              action: "Enter card 4000 0000 0000 0002 (expired)",
              expected: "Form shows 'expired card' error",
              executable: true,
              mcp_provider: "playwright-mcp",
              target_kind: "FE_WEB",
              code: "await page.fill('#card', '4000000000000002')",
              data: null,
            },
          ],
      created_at: "2026-05-01T08:00:00Z",
      updated_at: "2026-05-25T14:30:00Z",
    });
  }),
  http.get(`${BASE}/test-cases/:caseId/steps`, () => HttpResponse.json({ items: [] })),

  // M12-3：按用例的像素差异阈值 —— PATCH 会把新值回显，使
  // ScreenshotDiffViewer 的阈值控件在测试/storybook 里能往返。
  http.patch(`${BASE}/test-cases/:caseId`, async ({ params, request }) => {
    const publicId = String(params["caseId"]);
    const body = (await request.json()) as { diffThreshold?: number | null };
    return HttpResponse.json({
      id: `case_${publicId}`,
      public_id: publicId,
      diff_threshold: body.diffThreshold ?? null,
    });
  }),

  // M1-12：步骤写端点 —— 精简桩（各测试通过 server.use 覆盖）
  http.post(`${BASE}/test-cases/:caseId/steps`, ({ params }) => {
    const publicId = String(params["caseId"]);
    return HttpResponse.json(
      {
        id: `case_${publicId}`,
        public_id: publicId,
        name: "Checkout flow rejects expired cards",
        description: null,
        preconditions: null,
        priority: "P1",
        status: "ACTIVE",
        source: "MANUAL",
        suite_id: "ste_smoke",
        owner_id: null,
        tags: [],
        steps: [
          {
            id: "stp_new",
            case_id: `case_${publicId}`,
            order: 1,
            action: "",
            expected: "",
            executable: true,
            mcp_provider: "playwright-mcp",
            target_kind: "FE_WEB",
            code: null,
            data: null,
          },
        ],
        created_at: "2026-05-01T08:00:00Z",
        updated_at: "2026-05-25T14:30:00Z",
      },
      { status: 201 },
    );
  }),

  http.patch(`${BASE}/test-cases/:caseId/steps`, ({ params }) => {
    const publicId = String(params["caseId"]);
    return HttpResponse.json({
      id: `case_${publicId}`,
      public_id: publicId,
      name: "Checkout flow rejects expired cards",
      description: null,
      preconditions: null,
      priority: "P1",
      status: "ACTIVE",
      source: "MANUAL",
      suite_id: "ste_smoke",
      owner_id: null,
      tags: [],
      steps: [],
      created_at: "2026-05-01T08:00:00Z",
      updated_at: "2026-05-25T14:30:00Z",
    });
  }),

  // M1d-23：软删除 + 恢复（204 No Content，幂等）
  http.delete(`${BASE}/test-cases/:caseId`, () => new HttpResponse(null, { status: 204 })),
  http.post(`${BASE}/test-cases/:caseId/restore`, () => new HttpResponse(null, { status: 204 })),

  // M1-14：步骤重排 —— 返回更新后的 TestCaseDetail
  http.patch(`${BASE}/test-cases/:caseId/steps/reorder`, ({ params }) => {
    const publicId = String(params["caseId"]);
    return HttpResponse.json({
      id: `case_${publicId}`,
      public_id: publicId,
      name: "Checkout flow rejects expired cards",
      description: null,
      preconditions: null,
      priority: "P1",
      status: "ACTIVE",
      source: "MANUAL",
      suite_id: "ste_smoke",
      owner_id: null,
      tags: [],
      steps: [
        {
          id: "stp_02",
          case_id: `case_${publicId}`,
          order: 1,
          action: "Enter card 4000 0000 0000 0002 (expired)",
          expected: "Form shows 'expired card' error",
          executable: true,
          mcp_provider: "playwright-mcp",
          target_kind: "FE_WEB",
          code: null,
          data: null,
        },
        {
          id: "stp_01",
          case_id: `case_${publicId}`,
          order: 2,
          action: "Navigate to /checkout",
          expected: "Checkout page loads",
          executable: true,
          mcp_provider: "playwright-mcp",
          target_kind: "FE_WEB",
          code: null,
          data: null,
        },
      ],
      created_at: "2026-05-01T08:00:00Z",
      updated_at: "2026-05-25T14:30:00Z",
    });
  }),

  // M1-15b：批量更新测试用例
  http.post(`${BASE}/test-cases/bulk-update`, () =>
    HttpResponse.json({ updated: 1, auditIds: ["aud_01"] }),
  ),

  // 缺陷
  http.get(`${BASE}/defects`, () => HttpResponse.json(defects)),
  http.get(`${BASE}/defects/:defectId`, ({ params }) => {
    const publicId = String(params["defectId"]);
    return HttpResponse.json({
      id: `def_${publicId}`,
      public_id: publicId,
      title: "Fixture defect",
      description: null,
      severity: "HIGH",
      status: "OPEN",
      agent_diagnosis_kind: "MANUAL_TRIAGE",
      run_public_id: "RUN-501",
      test_case_public_id: "TC-101",
      requirement_public_id: null,
      assignee_id: null,
      component: null,
      workspace_id: "ws_demo",
      external_issues: [],
      created_at: "2026-05-01T08:00:00Z",
      updated_at: "2026-05-25T14:30:00Z",
    });
  }),
  http.get(`${BASE}/defects/:defectId/timeline`, () => HttpResponse.json({ items: [] })),

  // 文档
  http.get(`${BASE}/documents`, () => HttpResponse.json(docs)),
  http.get(`${BASE}/documents/:documentId`, ({ params }) =>
    HttpResponse.json({ id: params["documentId"], title: "Fixture doc" }),
  ),

  // 集成
  http.get(`${BASE}/integrations`, () => HttpResponse.json(integrations.items)),
  http.get(`${BASE}/integrations/:integrationId`, ({ params }) =>
    HttpResponse.json({ id: params["integrationId"], kind: "JIRA", status: "CONNECTED" }),
  ),

  // 可追溯性
  http.get(`${BASE}/traceability/matrix`, () => HttpResponse.json(traceability)),

  // 项目 / 工作区 / 需求 / 测试集（精简桩）
  http.get(`${BASE}/projects`, () =>
    HttpResponse.json({ items: [{ id: "prj_demo", name: "Fixture project" }] }),
  ),
  http.get(`${BASE}/projects/:projectId`, ({ params }) =>
    HttpResponse.json({ id: params["projectId"], name: "Fixture project" }),
  ),
  http.get(`${BASE}/workspaces`, () => HttpResponse.json({ items: [] })),
  http.get(`${BASE}/workspaces/:workspaceId`, ({ params }) =>
    HttpResponse.json({ id: params["workspaceId"], name: "Fixture workspace" }),
  ),
  http.get(`${BASE}/workspaces/:workspaceId/members`, () => HttpResponse.json({ items: [] })),
  http.get(`${BASE}/requirements`, () => HttpResponse.json({ items: [] })),
  http.get(`${BASE}/requirements/:requirementId`, ({ params }) =>
    HttpResponse.json({ id: params["requirementId"], title: "Fixture requirement" }),
  ),
  http.get(`${BASE}/suites`, () => HttpResponse.json(suites.items)),
  http.get(`${BASE}/suites/:suiteId`, ({ params }) =>
    HttpResponse.json({ id: params["suiteId"], name: "Fixture suite" }),
  ),

  // 认证
  // 形状对应 packages/shared/openapi.json 里的 `MeResponse` —— 真实
  // 后端会返回该用户及其持有的全部工作区成员关系，以便
  // Sidebar 的工作区选择器和 `useActiveWorkspace` 播种器拿得到数据。
  http.get(`${BASE}/auth/me`, () =>
    HttpResponse.json({
      id: "550e8400-e29b-41d4-a716-446655440000",
      email: "zhangmin@example-retail.local",
      name: "张敏",
      avatar_url: null,
      must_change_password: false,
      is_superuser: false,
      memberships: [
        {
          workspace_id: "ws_1",
          role: "OWNER",
          workspace: {
            id: "ws_1",
            slug: "example-retail",
            name: "示例零售",
          },
        },
      ],
    }),
  ),

  // ----------------------------------------------------------------------
  // M1a 桩 —— M1b 页面引用、但真实后端尚未提供的端点
  // 测试可通过 `server.use(...)` 覆盖它们。
  // ----------------------------------------------------------------------
  // /audit-logs —— M1a 有表但没有公开端点。
  http.get(`${BASE}/audit-logs`, () => HttpResponse.json({ items: [] })),
  // /inbox —— M1b 功能；后端在 M2 落地。用静态 fixture 播种，使
  // 单测可以按用例通过 `server.use(...)` 覆盖成空/错误。
  http.get(`${BASE}/inbox`, () => HttpResponse.json(inbox)),
  // /runs/:id/network —— M1b 桩；HAR 驱动的视图稍后落地。
  http.get(`${BASE}/runs/:runId/network`, () => HttpResponse.json({ items: [] })),
  // /mcp/providers —— 注册表 CRUD（M2-6）。默认 mock；按测试
  // 通过 `server.use` 覆盖。
  http.get(`${BASE}/mcp/providers`, () => HttpResponse.json(mcpProviders)),
  http.get(`${BASE}/mcp/providers/:id`, ({ params }) =>
    HttpResponse.json({
      id: params["id"],
      name: "stub-mcp",
      kind: "custom",
      transport: "stdio",
      endpoint: "stub",
      healthStatus: "unknown",
      isBundled: false,
      enabled: true,
      tools: [],
      configJson: {},
      hasSecrets: false,
    }),
  ),
  http.post(`${BASE}/mcp/providers/test-connection`, () =>
    HttpResponse.json({
      ok: true,
      tools: [{ name: "echo", description: "echo back" }],
      serverVersion: "1.0.0",
    }),
  ),
  http.post(`${BASE}/mcp/providers`, async ({ request }) => {
    const body = (await request.json()) as Record<string, unknown>;
    return HttpResponse.json(
      {
        id: "mcp_new_stub",
        healthStatus: "unknown",
        isBundled: false,
        enabled: true,
        tools: [],
        configJson: {},
        hasSecrets: false,
        ...body,
      },
      { status: 201 },
    );
  }),
  http.patch(`${BASE}/mcp/providers/:id`, async ({ params, request }) => {
    const body = (await request.json()) as Record<string, unknown>;
    return HttpResponse.json({
      id: params["id"],
      name: "stub-mcp",
      kind: "custom",
      transport: "stdio",
      endpoint: "stub",
      healthStatus: "unknown",
      isBundled: false,
      enabled: true,
      tools: [],
      configJson: {},
      hasSecrets: false,
      ...body,
    });
  }),
  http.delete(`${BASE}/mcp/providers/:id`, () => new HttpResponse(null, { status: 204 })),
  http.post(`${BASE}/mcp/providers/:id/discover`, ({ params }) =>
    HttpResponse.json({
      id: params["id"],
      name: "stub-mcp",
      kind: "custom",
      transport: "stdio",
      endpoint: "stub",
      healthStatus: "ok",
      isBundled: false,
      enabled: true,
      tools: [{ name: "echo", description: "echo back" }],
      configJson: {},
      hasSecrets: false,
    }),
  ),
  http.get(`${BASE}/mcp/routing`, () =>
    HttpResponse.json({
      items: [
        { targetKind: "BE_REST", primary: "api-http-mcp", fallback: null, isOverride: false },
        { targetKind: "FE_WEB", primary: "playwright-mcp", fallback: null, isOverride: false },
        { targetKind: "DATA", primary: "postgres-mcp", fallback: null, isOverride: false },
      ],
    }),
  ),
  http.put(`${BASE}/mcp/routing`, async ({ request }) => {
    const body = (await request.json()) as {
      overrides: Record<string, { primary: string; fallback?: string | null }>;
    };
    const items = Object.entries(body.overrides).map(([targetKind, rule]) => ({
      targetKind,
      primary: rule.primary,
      fallback: rule.fallback ?? null,
      isOverride: true,
    }));
    return HttpResponse.json({ items });
  }),
  http.post(`${BASE}/mcp/providers/:id/invoke`, async ({ request }) => {
    const body = (await request.json()) as { tool: string; arguments: Record<string, unknown> };
    return HttpResponse.json({
      ok: true,
      output: {},
      stdout: JSON.stringify(body.arguments),
      stderr: "",
      durationMs: 3,
      error: null,
    });
  }),

  // ----------------------------------------------------------------------
  // M1e —— 认证/邀请/管理桩。按测试通过 `server.use` 覆盖。
  // ----------------------------------------------------------------------
  http.patch(`${BASE}/users/me/password`, () => new HttpResponse(null, { status: 204 })),
  http.get(`${BASE}/workspaces/:workspaceId/invitations`, () => HttpResponse.json({ items: [] })),
  http.post(`${BASE}/workspaces/:workspaceId/invitations`, () =>
    HttpResponse.json(
      {
        id: "inv_stub",
        email: "invitee@example.test",
        role: "QA",
        expires_at: "2099-06-07T10:00:00Z",
        accepted_at: null,
        revoked_at: null,
        link: "http://localhost/accept-invite?token=stub",
      },
      { status: 201 },
    ),
  ),
  http.post(
    `${BASE}/invitations/:invitationId/revoke`,
    () => new HttpResponse(null, { status: 204 }),
  ),
  http.post(`${BASE}/invitations/:invitationId/resend`, () =>
    HttpResponse.json({
      id: "inv_stub",
      email: "invitee@example.test",
      role: "QA",
      expires_at: "2099-06-14T10:00:00Z",
      accepted_at: null,
      revoked_at: null,
      link: "http://localhost/accept-invite?token=resent-stub",
    }),
  ),
  http.post(`${BASE}/admin/users/:userId/reset-password`, () =>
    HttpResponse.json({ temporaryPassword: "Tmp-Stub-Pw1" }),
  ),
  http.get(`${BASE}/admin/password-reset-requests`, () => HttpResponse.json({ items: [] })),

  // ----------------------------------------------------------------------
  // M2-5 —— 确定性生成器。OpenAPI + 爬虫走 SSE 流；录制器
  // 是普通请求/响应。按测试通过 `server.use` 覆盖。
  // ----------------------------------------------------------------------
  http.post(`${BASE}/generators/openapi`, () => sseResponse(deterministicFrames("openapi"))),
  http.post(`${BASE}/generators/crawler`, () => sseResponse(deterministicFrames("crawler"))),
  http.post(`${BASE}/generators/recorder/sessions`, () =>
    HttpResponse.json({
      session_id: "rec_stub",
      ws_room: "recorder:rec_stub",
      browser_url: "http://localhost:9333/devtools",
      is_headed: true,
      expires_at: "2099-06-01T10:30:00Z",
    }),
  ),
  http.get(`${BASE}/generators/recorder/sessions/:sessionId`, ({ params }) =>
    HttpResponse.json({
      id: params.sessionId,
      workspace_id: "ws_default",
      project_id: "prj_default",
      start_url: "https://app.example.com/login",
      status: "active",
      ws_room: `recorder:${params.sessionId}`,
      browser_url: `http://localhost:5173/api/v1/generators/recorder/sessions/${params.sessionId}/browse?url=https%3A%2F%2Fapp.example.com%2Flogin`,
      captured_events_count: 1,
      captured_events: [
        {
          kind: "navigate",
          timestamp: new Date().toISOString(),
          url: "https://app.example.com/login",
        },
      ],
      expires_at: "2099-06-01T10:30:00Z",
      created_at: "2026-06-01T10:00:00Z",
    }),
  ),
  http.post(`${BASE}/generators/recorder/sessions/:sessionId/finalize`, () =>
    HttpResponse.json({
      id: "tc_rec",
      public_id: "TC-9001",
      name: "Recorded session",
      description: null,
      status: "DRAFT",
      priority: "P2",
      source: "RECORDER",
      target_kind: "FE_WEB",
      suite_id: "ste_smoke",
      owner_id: null,
      tags: [],
      steps: [],
      created_at: "2026-06-01T10:00:00Z",
      updated_at: "2026-06-01T10:00:00Z",
    }),
  ),
  http.put(`${BASE}/generators/recorder/sessions/:sessionId/sync`, async ({ request }) => {
    const body = (await request.json().catch(() => ({}))) as { events?: unknown[] };
    const count = Array.isArray(body.events) ? body.events.length : 0;
    return HttpResponse.json({ ok: true, count });
  }),
  http.post(`${BASE}/generators/recorder/sessions/:sessionId/resume`, () =>
    HttpResponse.json({
      session_id: "rec_stub",
      ws_room: "recorder:rec_stub",
      browser_url: "http://localhost:9333/devtools",
      is_headed: true,
      expires_at: "2099-06-01T10:30:00Z",
    }),
  ),
  http.delete(
    `${BASE}/generators/recorder/sessions/:sessionId`,
    () => new HttpResponse(null, { status: 204 }),
  ),
];

// ---------------------------------------------------------------------------
// 生成器 handler 用的 SSE 辅助函数。
// ---------------------------------------------------------------------------

/** 把 `{event, data}` 对渲染成单个 SSE 帧格式的流式响应。 */
function sseResponse(frames: { event: string; data: unknown }[]): Response {
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      const encoder = new TextEncoder();
      for (const f of frames) {
        controller.enqueue(
          encoder.encode(`event: ${f.event}\ndata: ${JSON.stringify(f.data)}\n\n`),
        );
      }
      controller.close();
    },
  });
  return new HttpResponse(stream, {
    headers: { "Content-Type": "text/event-stream", "Cache-Control": "no-cache" },
  });
}

/** 弹窗测试用的标准 progress → 2×case → complete 生命周期。 */
function deterministicFrames(kind: "openapi" | "crawler"): { event: string; data: unknown }[] {
  const phase = kind === "openapi" ? "parsed" : "crawling";
  return [
    { event: "progress", data: { phase, generator_run_id: "gen_stub" } },
    {
      event: "case",
      data: {
        public_id: "TC-2001",
        name: "GET /pets → 200",
        case_kind: "happy",
        tags: ["contract"],
      },
    },
    {
      event: "case",
      data: {
        public_id: "TC-2002",
        name: "GET /pets → schema valid",
        case_kind: "schema",
        tags: ["contract"],
      },
    },
    {
      event: "complete",
      data: {
        generator_run_id: "gen_stub",
        target_suite_id: "ste_smoke",
        cases_created: 2,
        public_ids: ["TC-2001", "TC-2002"],
        duration_ms: 42,
      },
    },
  ];
}
