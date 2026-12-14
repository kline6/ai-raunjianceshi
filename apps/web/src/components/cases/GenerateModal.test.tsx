import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { GenerateModal } from "@/components/cases/GenerateModal";
import i18n from "@/i18n";
import type { components } from "@/lib/api-types";
import * as generatorClient from "@/lib/generator-client";
import { CLOUD_CAPS, ZERO_CAPS, setCaps, resetCaps } from "@/test/capabilities";
import { server } from "@/mocks/server";
import { useActiveWorkspace } from "@/stores/use-active-workspace";

type Suite = components["schemas"]["SuitePublic"];

const SUITES: Suite[] = [
  {
    id: "ste_smoke",
    project_id: "prj_demo",
    name: "Smoke",
    description: null,
    order: 0,
    case_count: 0,
    created_at: "2026-05-01T08:00:00Z",
    updated_at: "2026-05-01T08:00:00Z",
  },
];

function renderModal(props?: Partial<React.ComponentProps<typeof GenerateModal>>) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const onClose = vi.fn();
  render(
    <QueryClientProvider client={queryClient}>
      <GenerateModal open onClose={onClose} suites={SUITES} projectId="prj_demo" {...props} />
    </QueryClientProvider>,
  );
  return { onClose, queryClient };
}

describe("GenerateModal", () => {
  const initialLanguage = i18n.language;
  beforeEach(async () => {
    await i18n.changeLanguage("zh");
    setCaps(ZERO_CAPS);
    useActiveWorkspace.setState({ workspaceId: "ws_demo" });
  });
  afterEach(async () => {
    cleanup();
    await i18n.changeLanguage(initialLanguage);
    resetCaps();
    useActiveWorkspace.setState({ workspaceId: null });
  });

  it("ZERO: AI strategies are rendered but disabled", () => {
    renderModal();
    expect(screen.getByTestId("gen-strategy-prd")).toBeDisabled();
    // 三种确定性策略都存在。
    expect(screen.getByTestId("gen-strategy-openapi")).toBeInTheDocument();
    expect(screen.getByTestId("gen-strategy-crawler")).toBeInTheDocument();
    expect(screen.getByTestId("gen-strategy-recorder")).toBeInTheDocument();
  });

  it.each([0, 1])("checks PRD drafts from the actual stream, count %i", async (count) => {
    setCaps(CLOUD_CAPS);
    const user = userEvent.setup();
    let body: unknown;
    server.use(http.post("*/api/v1/generators/prd", async ({ request }) => {
      body = await request.json();
      return new HttpResponse(
        (count ? 'event: case\ndata: {"name":"购物车","public_id":"TC-1","tags":[]}\n\n' : "") +
        'event: complete\ndata: ' + JSON.stringify({
          cases_created: count, public_ids: count ? ["TC-1"] : [], target_suite_id: "ste_smoke",
          generator_run_id: "gen-1", duration_ms: 2,
        }) + "\n\n",
        { headers: { "Content-Type": "text/event-stream" } },
      );
    }));
    const { queryClient } = renderModal({ initialStrategy: "prd" });
    const invalidate = vi.spyOn(queryClient, "invalidateQueries");
    await user.type(screen.getByTestId("gen-prd-text"), "  ");
    expect(screen.getByTestId("gen-prd-text")).toHaveAccessibleDescription(/请输入非空/);
    expect(screen.getByTestId("gen-run-btn")).toBeDisabled();
    await user.type(screen.getByTestId("gen-prd-text"), "购物车");
    await user.click(screen.getByTestId("gen-run-btn"));
    await screen.findByText(count ? "购物车" : /未生成有效用例/);
    expect(body).toMatchObject({ prd_text: "购物车", target_suite_id: "ste_smoke" });
    await screen.findByTestId(count ? "gen-complete" : "gen-error");
    if (count) {
      expect(invalidate).toHaveBeenCalledWith({ queryKey: ["suites", "prj_demo"] });
    }
  });

  it.each([
    ["incomplete", 'event: progress\ndata: {"phase":"drafting"}\r\n\r\n', /生成中断/],
    ["malformed", 'event: case\ndata: {bad json}\n\n', /生成数据格式错误/],
    ["wrong shape", 'event: case\ndata: {"name":{"title":"意外"}}\n\nevent: complete\ndata: {"cases_created":1}\n\n', /生成数据格式错误/],
    ["wrong suite", 'event: case\ndata: {"public_id":"TC-1","name":"提交"}\n\nevent: complete\ndata: {"cases_created":1,"target_suite_id":"other","public_ids":["TC-1"]}\n\n', /不一致/],
    ["wrong ids", 'event: case\ndata: {"public_id":"TC-1","name":"提交"}\n\nevent: complete\ndata: {"cases_created":1,"target_suite_id":"ste_smoke","public_ids":["TC-2"]}\n\n', /不一致/],
    ["model schema", 'event: error\ndata: {"code":"GENERATION_FAILED","reason":"INVALID_CASE_FIELD","message":"模型错误 cases[0].title"}\n\n', /cases\[0\]\.title/],
  ] as const)("never shows success on %s PRD output; preserves the requirement for retry", async (_, frames, message) => {
    setCaps(CLOUD_CAPS);
    server.use(http.post("*/api/v1/generators/prd", () =>
      new HttpResponse(frames, { headers: { "Content-Type": "text/event-stream" } }),
    ));
    const user = userEvent.setup();
    renderModal({ initialStrategy: "prd" });
    await user.type(screen.getByTestId("gen-prd-text"), "提交订单");
    await user.click(screen.getByTestId("gen-run-btn"));
    expect(await screen.findByTestId("gen-error")).toHaveTextContent(message);
    expect(screen.queryByTestId("gen-complete")).not.toBeInTheDocument();
    await user.click(screen.getByTestId("gen-back"));
    expect(screen.getByTestId("gen-prd-text")).toHaveValue("提交订单");
  });

  it.each([
    ["zh", "error", "incomplete", /补充请求失败。已保存 1 条草稿。缺少断言：第 2 项、追加顺序/],
    ["en", "error", "incomplete", /follow-up request failed.*Missing assertions: Item 2, append order/],
    ["zh", "complete", "matched", /请求模型 2 次，匹配到 1 项/],
    ["zh", "complete", "not_assessed", /未核验需求覆盖/],
    ["zh", "complete", "incomplete", /生成数据格式错误/],
  ] as const)("shows %s PRD %s (%s) without claiming execution success", async (locale, terminal, status, expected) => {
    await i18n.changeLanguage(locale);
    setCaps(CLOUD_CAPS);
    const summary = {
      cases_created: 1, target_suite_id: "ste_smoke", public_ids: ["TC-1"],
      code: "PRD_COVERAGE_INCOMPLETE", message: "partial", reason: "PROVIDER_UNAVAILABLE",
      coverage: {
        status, matched: status === "not_assessed" ? [] : ["item_1"],
        missing: status === "incomplete" ? ["item_2", "append_order"] : [], attempts: 2,
        review_required: true,
      },
    };
    server.use(http.post("*/api/v1/generators/prd", () => new HttpResponse(
      'event: case\ndata: {"name":"Checkout","public_id":"TC-1","tags":[]}\n\n' +
      "event: " + terminal + "\ndata: " + JSON.stringify(summary) + "\n\n",
      { headers: { "Content-Type": "text/event-stream" } },
    )));
    const user = userEvent.setup();
    renderModal({ initialStrategy: "prd" });
    await user.type(screen.getByTestId("gen-prd-text"), "购物车结算");
    await user.click(screen.getByTestId("gen-run-btn"));
    expect(await screen.findByTestId(status === "incomplete" ? "gen-error" : "gen-prd-review")).toHaveTextContent(expected);
    if (status === "incomplete") {
      expect(screen.queryByTestId("gen-complete")).not.toBeInTheDocument();
      expect(screen.getByTestId("gen-case-row")).toHaveTextContent("TC-1");
      await user.click(screen.getByTestId("gen-back"));
      expect(screen.getByTestId("gen-prd-text")).toHaveValue("购物车结算");
    }
  });

  it("uses the English PRD flow and displays a pre-stream validation error", async () => {
    await i18n.changeLanguage("en");
    setCaps(CLOUD_CAPS);
    const user = userEvent.setup();
    server.use(http.post("*/api/v1/generators/prd", () =>
      HttpResponse.json({ detail: { error: { code: "LLM_NOT_READY", message: "Validate the model first." } } }, { status: 409 }),
    ));
    renderModal({ initialStrategy: "prd" });
    await user.type(screen.getByRole("textbox", { name: /requirements or user story/i }), "Checkout");
    await user.click(screen.getByTestId("gen-run-btn"));
    expect(await screen.findByRole("alert")).toHaveTextContent("Validate the model first.");
  });

  it("streams OpenAPI generation end-to-end and shows the cases + complete banner", async () => {
    const user = userEvent.setup();
    renderModal();

    await user.click(screen.getByTestId("gen-strategy-openapi"));
    await user.click(screen.getByTestId("gen-next"));

    await user.type(screen.getByTestId("gen-openapi-url"), "https://api.example.com/openapi.json");
    await user.click(screen.getByTestId("gen-run-btn"));

    // 流式用例行通过 SSE 到达。
    await waitFor(() => {
      expect(screen.getAllByTestId("gen-case-row")).toHaveLength(2);
    });
    expect(screen.getByText("GET /pets → 200")).toBeInTheDocument();

    // 终态 `complete` 帧翻转为成功横幅。
    await screen.findByTestId("gen-complete");
    expect(screen.getByTestId("gen-complete")).toHaveTextContent("2 条用例已添加到测试集");
    expect(screen.getByTestId("gen-done")).toBeInTheDocument();
  });

  it("deep-links to the crawler config when given an initialStrategy", async () => {
    const user = userEvent.setup();
    renderModal({ initialStrategy: "crawler" });

    // 为爬虫直接跳到步骤 2（配置）。
    expect(screen.getByTestId("gen-configure-step")).toBeInTheDocument();
    expect(screen.getByTestId("gen-crawler-url")).toBeInTheDocument();

    await user.type(screen.getByTestId("gen-crawler-url"), "https://app.example.com");
    await user.click(screen.getByTestId("gen-run-btn"));

    await waitFor(() => {
      expect(screen.getAllByTestId("gen-case-row")).toHaveLength(2);
    });
    await screen.findByTestId("gen-complete");
  });

  it("surfaces an in-band SSE error frame", async () => {
    server.use(
      http.post("*/api/v1/generators/openapi", () => {
        const body =
          "event: error\ndata: " +
          JSON.stringify({ code: "INVALID_SPEC", message: "not a valid OpenAPI document" }) +
          "\n\n";
        return new HttpResponse(body, {
          headers: { "Content-Type": "text/event-stream" },
        });
      }),
    );
    const user = userEvent.setup();
    renderModal({ initialStrategy: "openapi" });

    await user.type(screen.getByTestId("gen-openapi-url"), "https://bad/spec.json");
    await user.click(screen.getByTestId("gen-run-btn"));

    const err = await screen.findByTestId("gen-error");
    expect(err).toHaveTextContent("not a valid OpenAPI document");
  });

  it("recorder: start a session then finalize into a case", async () => {
    const user = userEvent.setup();
    renderModal({ initialStrategy: "recorder" });

    await user.type(screen.getByTestId("gen-recorder-url"), "https://app.example.com/login");
    await user.type(screen.getByTestId("gen-recorder-name"), "Login happy path");
    await user.click(screen.getByTestId("gen-run-btn")); // 「开始录制」

    // 会话已打开 → 带定稿控件的实时面板。
    await screen.findByTestId("gen-recorder-live-panel");
    await user.click(screen.getByTestId("gen-recorder-finalize"));

    await screen.findByTestId("gen-complete");
    expect(screen.getByTestId("gen-complete")).toHaveTextContent("草稿用例");
  });

  it("recorder: displays actual error message when recorder fails to start", async () => {
    server.use(
      http.post("*/api/v1/generators/recorder/sessions", () => {
        return HttpResponse.json({ detail: "mcp transport unavailable" }, { status: 503 });
      }),
    );
    const user = userEvent.setup();
    renderModal({ initialStrategy: "recorder" });

    await user.type(screen.getByTestId("gen-recorder-url"), "https://app.example.com/login");
    await user.click(screen.getByTestId("gen-run-btn"));

    const err = await screen.findByTestId("gen-error");
    expect(err).toHaveTextContent("mcp transport unavailable");
  });

  it("recorder: allows selecting browser MCP provider", async () => {
    let capturedProvider = "";
    server.use(
      http.post("*/api/v1/generators/recorder/sessions", async ({ request }) => {
        const body = (await request.json()) as { mcp_provider: string };
        capturedProvider = body.mcp_provider;
        return HttpResponse.json({
          session_id: "rec_sess_custom",
          ws_room: "rec_sess_custom",
          browser_url: null,
          expires_at: "2026-05-29T09:00:00Z",
        });
      }),
    );
    const user = userEvent.setup();
    renderModal({ initialStrategy: "recorder" });

    // 验证 MCP 选择器存在且带选项
    const select = screen.getByTestId("gen-recorder-mcp-select");
    expect(select).toBeInTheDocument();

    await user.type(screen.getByTestId("gen-recorder-url"), "https://app.example.com/login");
    await user.click(screen.getByTestId("gen-run-btn"));

    await screen.findByTestId("gen-recorder-live-panel");
    expect(capturedProvider).toBe("playwright-mcp");
  });

  it("recorder: allows deleting and editing captured steps before finalize", async () => {
    let capturedFinalizeBody: Record<string, unknown> | null = null;
    server.use(
      http.post("*/api/v1/generators/recorder/sessions/:sessionId/finalize", async ({ request }) => {
        capturedFinalizeBody = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json({
          id: "tc_rec",
          public_id: "TC-9002",
          name: "Edited Flow",
          description: null,
          status: "DRAFT",
          priority: "P2",
          source: "RECORDER",
          target_kind: "FE_WEB",
          suite_id: "ste_smoke",
          owner_id: null,
          tags: [],
        });
      }),
    );
    const user = userEvent.setup();
    renderModal({ initialStrategy: "recorder" });

    await user.type(screen.getByTestId("gen-recorder-url"), "https://app.example.com/login");
    await user.type(screen.getByTestId("gen-recorder-name"), "Edited Flow");
    await user.click(screen.getByTestId("gen-run-btn"));

    await screen.findByTestId("gen-recorder-live-panel");
    // 初始步骤 0 来自 mock 会话（导航到登录页）
    await screen.findByTestId("gen-recorder-step-0");

    // 添加步骤
    await user.click(screen.getByTestId("gen-recorder-add-step"));
    expect(screen.getByTestId("gen-recorder-customized-badge")).toBeInTheDocument();

    // 新步骤当前处于编辑模式（索引 1）
    await screen.findByTestId("gen-recorder-step-edit-1");
    await user.type(screen.getByTestId("gen-step-edit-selector"), "#username");
    await user.click(screen.getByTestId("gen-step-edit-save"));

    // 定稿
    await user.click(screen.getByTestId("gen-recorder-finalize"));
    await screen.findByTestId("gen-complete");

    // 检查自定义事件已传送到后端
    expect(capturedFinalizeBody).not.toBeNull();
    const sentEvents = (
      capturedFinalizeBody as { events?: Array<{ kind?: string; selector?: string }> } | null
    )?.events;
    expect(sentEvents).toHaveLength(2);
    expect(sentEvents?.[0]?.kind).toBe("navigate");
    expect(sentEvents?.[1]?.selector).toBe("#username");
  });

  it("recorder: continues receiving and appending new browser actions even after user edits or reorders steps", async () => {
    let pollCount = 0;
    server.use(
      http.get("*/api/v1/generators/recorder/sessions/:sessionId", () => {
        pollCount += 1;
        const events: Array<{
          kind: string;
          timestamp: string;
          url?: string;
          selector?: string;
          text?: string;
          masked?: boolean;
        }> = [
          {
            kind: "navigate",
            timestamp: "2026-06-01T10:00:00Z",
            url: "https://app.example.com/login",
          },
        ];
        if (pollCount >= 2) {
          events.push({
            kind: "click",
            timestamp: "2026-06-01T10:00:05Z",
            selector: "#submit-btn",
          });
        }
        return HttpResponse.json({
          id: "rec_stub",
          workspace_id: "ws_default",
          project_id: "prj_default",
          start_url: "https://app.example.com/login",
          status: "active",
          ws_room: "recorder:rec_stub",
          browser_url: null,
          is_headed: true,
          captured_events_count: events.length,
          captured_events: events,
          expires_at: "2099-06-01T10:30:00Z",
          created_at: "2026-06-01T10:00:00Z",
        });
      }),
    );

    const user = userEvent.setup();
    renderModal({ initialStrategy: "recorder" });

    await user.type(screen.getByTestId("gen-recorder-url"), "https://app.example.com/login");
    await user.type(screen.getByTestId("gen-recorder-name"), "Streaming Test");
    await user.click(screen.getByTestId("gen-run-btn"));

    await screen.findByTestId("gen-recorder-live-panel");
    await screen.findByTestId("gen-recorder-step-0");

    // 添加手动步骤（触发 userHasEdited = true）
    await user.click(screen.getByTestId("gen-recorder-add-step"));
    expect(screen.getByTestId("gen-recorder-customized-badge")).toHaveTextContent(
      "已自定义（实时同步中）",
    );

    await screen.findByTestId("gen-recorder-step-edit-1");
    await user.type(screen.getByTestId("gen-step-edit-selector"), "#custom-input");
    await user.click(screen.getByTestId("gen-step-edit-save"));

    // 验证步骤 1 有我们自定义的选择器
    expect(screen.getByText("#custom-input")).toBeInTheDocument();

    // 现在等待下一轮轮询，以送达浏览器在 #submit-btn 上的新点击动作
    await waitFor(
      () => {
        expect(screen.getByText("#submit-btn")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );

    // 手动步骤与来自浏览器的步骤同时存在！
    expect(screen.getByText("#custom-input")).toBeInTheDocument();
    expect(screen.getByText("#submit-btn")).toBeInTheDocument();
  });

  it("recorder: shows recovery banner when headed browser disconnects and allows re-open & resume", async () => {
    let isHeadedActive = false;
    let resumeCalls = 0;

    server.use(
      http.post("/api/v1/generators/recorder/sessions", () => {
        return HttpResponse.json({
          session_id: "rec_stub_disconnect",
          ws_room: "recorder:rec_stub_disconnect",
          browser_url: null,
          is_headed: true,
          expires_at: "2099-06-01T10:30:00Z",
        });
      }),
      http.get("/api/v1/generators/recorder/sessions/:id", () => {
        return HttpResponse.json({
          id: "rec_stub_disconnect",
          workspace_id: "ws_default",
          project_id: "prj_default",
          start_url: "https://app.example.com",
          status: "active",
          ws_room: "recorder:rec_stub_disconnect",
          browser_url: null,
          is_headed: true,
          is_headed_active: isHeadedActive,
          captured_events_count: 1,
          captured_events: [
            {
              kind: "click",
              timestamp: "2026-06-01T10:00:00Z",
              selector: "#hero-btn",
            },
          ],
          expires_at: "2099-06-01T10:30:00Z",
          started_at: "2026-06-01T10:00:00Z",
        });
      }),
      http.post("/api/v1/generators/recorder/sessions/:id/resume", () => {
        resumeCalls++;
        isHeadedActive = true;
        return HttpResponse.json({
          session_id: "rec_stub_disconnect",
          ws_room: "recorder:rec_stub_disconnect",
          browser_url: null,
          is_headed: true,
          expires_at: "2099-06-01T10:30:00Z",
        });
      }),
    );

    const user = userEvent.setup();
    renderModal({ initialStrategy: "recorder" });

    await user.type(screen.getByTestId("gen-recorder-url"), "https://app.example.com");
    await user.type(screen.getByTestId("gen-recorder-name"), "Resume Test");
    await user.click(screen.getByTestId("gen-run-btn"));

    // 因 is_headed_active 为 false，应出现恢复横幅
    const banner = await screen.findByTestId("gen-recorder-resume-banner");
    expect(banner).toBeInTheDocument();
    expect(screen.getByText(/浏览器窗口已断开 \/ 关闭/)).toBeInTheDocument();
    expect(screen.getByTestId("gen-recorder-live-panel")).not.toHaveTextContent("录制中");

    // 点击「重新打开并恢复浏览器」
    await user.click(screen.getByTestId("recorder-resume-btn"));
    expect(resumeCalls).toBe(1);

    // 恢复成功且下一次轮询返回 isHeadedActive = true 后，出现激活横幅
    await waitFor(() => {
      expect(screen.getByTestId("gen-recorder-headed-banner")).toBeInTheDocument();
      expect(screen.getByTestId("gen-recorder-live-panel")).toHaveTextContent("录制中");
    });
  });

  it("recorder: shows ready-for-review banner when closed via HUD finalize and allows resume or finalize", async () => {
    let isHeadedActive = false;
    let resumeCalls = 0;

    server.use(
      http.post("/api/v1/generators/recorder/sessions", () => {
        return HttpResponse.json({
          session_id: "rec_stub_hud_fin",
          ws_room: "recorder:rec_stub_hud_fin",
          browser_url: null,
          is_headed: true,
          expires_at: "2099-06-01T10:30:00Z",
        });
      }),
      http.get("/api/v1/generators/recorder/sessions/:id", () => {
        return HttpResponse.json({
          id: "rec_stub_hud_fin",
          workspace_id: "ws_default",
          project_id: "prj_default",
          start_url: "https://app.example.com",
          status: "active",
          ws_room: "recorder:rec_stub_hud_fin",
          browser_url: null,
          is_headed: true,
          is_headed_active: isHeadedActive,
          hud_finished: true,
          captured_events_count: 2,
          captured_events: [
            {
              kind: "click",
              timestamp: "2026-06-01T10:00:00Z",
              selector: "#hero-btn",
            },
            {
              kind: "type",
              timestamp: "2026-06-01T10:00:01Z",
              selector: "#search-input",
              text: "hello world",
            },
          ],
          expires_at: "2099-06-01T10:30:00Z",
          started_at: "2026-06-01T10:00:00Z",
        });
      }),
      http.post("/api/v1/generators/recorder/sessions/:id/resume", () => {
        resumeCalls++;
        isHeadedActive = true;
        return HttpResponse.json({
          session_id: "rec_stub_hud_fin",
          ws_room: "recorder:rec_stub_hud_fin",
          browser_url: null,
          is_headed: true,
          expires_at: "2099-06-01T10:30:00Z",
        });
      }),
    );

    const user = userEvent.setup();
    renderModal({ initialStrategy: "recorder" });

    await user.type(screen.getByTestId("gen-recorder-url"), "https://app.example.com");
    await user.type(screen.getByTestId("gen-recorder-name"), "HUD Finalize Test");
    await user.click(screen.getByTestId("gen-run-btn"));

    // 「可以复审了」横幅以翠绿色主题出现
    const banner = await screen.findByTestId("gen-recorder-resume-banner");
    expect(banner).toBeInTheDocument();
    expect(screen.getByText(/浏览器录制已完成 —— 可复核/)).toBeInTheDocument();
    const panel = screen.getByTestId("gen-recorder-live-panel");
    expect(panel).not.toHaveTextContent("录制中");
    expect(panel).toHaveTextContent("rec_stub_hud_fin");
    expect(panel).toHaveTextContent("2 个步骤");
    expect(screen.getByTestId("recorder-finalize-btn")).toBeInTheDocument();
    expect(screen.getByTestId("recorder-resume-btn")).toBeInTheDocument();

    // 点击恢复录制以重新打开浏览器
    await user.click(screen.getByTestId("recorder-resume-btn"));
    expect(resumeCalls).toBe(1);
  });

  it("recorder: renders SELECT, UPLOAD, and ASSERT steps, supports clean noise and variable parameterization", async () => {
    server.use(
      http.post("/api/v1/generators/recorder/sessions", () => {
        return HttpResponse.json({
          session_id: "rec_stub_smart",
          ws_room: "recorder:rec_stub_smart",
          browser_url: null,
          is_headed: true,
          expires_at: "2099-06-01T10:30:00Z",
        });
      }),
      http.get("/api/v1/generators/recorder/sessions/:id", () => {
        return HttpResponse.json({
          id: "rec_stub_smart",
          workspace_id: "ws-test",
          project_id: "prj_test",
          start_url: "https://app.example.com",
          status: "active",
          ws_room: "recorder:rec_stub_smart",
          browser_url: null,
          is_headed: true,
          is_headed_active: true,
          captured_events_count: 5,
          captured_events: [
            {
              kind: "select",
              timestamp: "2026-06-01T10:00:01Z",
              selector: "select#country",
              text: "ID",
              assertion: { label: "China", value: "CN" },
            },
            {
              kind: "upload",
              timestamp: "2026-06-01T10:00:02Z",
              selector: "input#avatar",
              text: "avatar.png",
              data: { file_name: "avatar.png" },
            },
            {
              kind: "assert",
              timestamp: "2026-06-01T10:00:03Z",
              selector: ".toast-success",
              text: "Profile saved",
              assertion: { expected: "Profile saved successfully" },
            },
            {
              kind: "click",
              timestamp: "2026-06-01T10:00:04.100Z",
              selector: "#submit-btn",
            },
            {
              kind: "click",
              timestamp: "2026-06-01T10:00:04.200Z",
              selector: "#submit-btn",
            },
          ],
          expires_at: "2099-06-01T10:30:00Z",
          started_at: "2026-06-01T10:00:00Z",
        });
      }),
    );

    const user = userEvent.setup();
    renderModal({ initialStrategy: "recorder" });

    await user.type(screen.getByTestId("gen-recorder-url"), "https://app.example.com");
    await user.type(screen.getByTestId("gen-recorder-name"), "Smart Actions Flow");
    await user.click(screen.getByTestId("gen-run-btn"));

    // 验证渲染智能步骤徽标
    expect(await screen.findByText("下拉")).toBeInTheDocument();
    expect(screen.getByText(/select#country → China/i)).toBeInTheDocument();

    expect(screen.getByText("上传")).toBeInTheDocument();
    expect(screen.getByText(/input#avatar ← avatar.png/i)).toBeInTheDocument();

    expect(screen.getByText("断言")).toBeInTheDocument();
    expect(screen.getByText(/Profile saved successfully/i)).toBeInTheDocument();

    // 验证「清理噪声」按钮会对快速连点去重
    const cleanBtn = screen.getByTestId("gen-recorder-clean-noise");
    expect(cleanBtn).toBeInTheDocument();
    await user.click(cleanBtn);

    // 验证「创建变量」在步骤编辑器中可用
    const editBtn = screen.getByTestId("gen-recorder-step-edit-btn-0");
    await user.click(editBtn);

    // 把类型切换为 TYPE
    await user.selectOptions(screen.getByTestId("gen-step-edit-kind"), "type");
    const inputField = screen.getByTestId("gen-step-edit-text");
    await user.clear(inputField);
    await user.type(inputField, "user@example.com");

    // 点击「设为变量」
    const makeVarBtn = screen.getByTestId("gen-step-make-variable");
    await user.click(makeVarBtn);
    expect(inputField).toHaveValue("{{email}}");
  });

  it("recorder: preserves intentional rapid clicks (>= 200ms) but debounces micro-bounce (< 200ms)", async () => {
    server.use(
      http.post("/api/v1/generators/recorder/sessions", () => {
        return HttpResponse.json({
          session_id: "rec_rapid_click_test",
          ws_room: "recorder:rec_rapid_click_test",
          browser_url: null,
          is_headed: true,
          expires_at: "2099-06-01T10:30:00Z",
        });
      }),
      http.get("/api/v1/generators/recorder/sessions/:id", () => {
        return HttpResponse.json({
          id: "rec_rapid_click_test",
          workspace_id: "ws-test",
          project_id: "prj_test",
          start_url: "https://app.example.com",
          status: "active",
          ws_room: "recorder:rec_rapid_click_test",
          browser_url: null,
          is_headed: true,
          is_headed_active: true,
          captured_events_count: 4,
          captured_events: [
            // 点击 1：初始点击
            {
              kind: "click",
              timestamp: "2026-06-01T10:00:00.000Z",
              selector: "button#increment",
            },
            // 点击 2：硬件抖动微弹（50ms）-> 应被防抖
            {
              kind: "click",
              timestamp: "2026-06-01T10:00:00.050Z",
              selector: "button#increment",
            },
            // 点击 3：有意的第 2 次点击（350ms 后）-> 必须保留
            {
              kind: "click",
              timestamp: "2026-06-01T10:00:00.400Z",
              selector: "button#increment",
            },
            // 点击 4：有意的第 3 次点击（350ms 后）-> 必须保留
            {
              kind: "click",
              timestamp: "2026-06-01T10:00:00.750Z",
              selector: "button#increment",
            },
          ],
          expires_at: "2099-06-01T10:30:00Z",
          started_at: "2026-06-01T10:00:00Z",
        });
      }),
    );

    const user = userEvent.setup();
    renderModal({ initialStrategy: "recorder" });

    await user.type(screen.getByTestId("gen-recorder-url"), "https://app.example.com");
    await user.type(screen.getByTestId("gen-recorder-name"), "Rapid Click Test");
    await user.click(screen.getByTestId("gen-run-btn"));

    // 应渲染 3 次点击：点击 1、点击 3 与点击 4（50ms 处的点击 2 被丢弃）
    await waitFor(() => {
      const stepItems = screen.getAllByText(/button#increment/i);
      expect(stepItems).toHaveLength(3);
    });
  });

  it("recorder: syncs HUD edited steps and iframe events cleanly upon HUD finalization without loss", async () => {
    interface FinalizedEvent {
      selector?: string;
      frame_selector?: string;
      text?: string;
      [key: string]: unknown;
    }
    let finalizedPayload: { events?: FinalizedEvent[]; [key: string]: unknown } | null = null;

    server.use(
      http.post("/api/v1/generators/recorder/sessions", () => {
        return HttpResponse.json({
          session_id: "rec_iframe_sync_test",
          ws_room: "recorder:rec_iframe_sync_test",
          browser_url: null,
          is_headed: true,
          expires_at: "2099-06-01T10:30:00Z",
        });
      }),
      http.get("/api/v1/generators/recorder/sessions/:id", () => {
        return HttpResponse.json({
          id: "rec_iframe_sync_test",
          workspace_id: "ws-test",
          project_id: "prj_test",
          start_url: "https://app.example.com",
          status: "active",
          hud_finished: true,
          is_headed_active: false,
          captured_events_count: 2,
          captured_events: [
            {
              kind: "click",
              timestamp: "2026-06-01T10:00:01.000Z",
              selector: "button#pay-now",
              frame_selector: "iframe#stripe-checkout",
            },
            {
              kind: "type",
              timestamp: "2026-06-01T10:00:02.000Z",
              selector: "input#custom-amount",
              text: "150000",
            },
          ],
          expires_at: "2099-06-01T10:30:00Z",
          started_at: "2026-06-01T10:00:00Z",
        });
      }),
      http.post("/api/v1/generators/recorder/sessions/:id/finalize", async ({ request }) => {
        finalizedPayload = (await request.json()) as typeof finalizedPayload;
        return HttpResponse.json({
          id: "case_iframe_finalized",
          suite_id: "s1",
          name: "HUD Finalized Case",
          source: "RECORDER",
          target_kind: "FE_WEB",
          status: "DRAFT",
          priority: "P2",
          steps: [],
          created_at: "2026-06-01T10:05:00Z",
          updated_at: "2026-06-01T10:05:00Z",
        });
      }),
    );

    const user = userEvent.setup();
    renderModal({ initialStrategy: "recorder" });

    await user.type(screen.getByTestId("gen-recorder-url"), "https://app.example.com");
    await user.type(screen.getByTestId("gen-recorder-name"), "Iframe Finalize Test");
    await user.click(screen.getByTestId("gen-run-btn"));

    // 验证出现「可以复审了」横幅
    expect(await screen.findByText(/浏览器录制已完成/)).toBeInTheDocument();

    // 验证 iframe 步骤与类型化步骤都已渲染
    expect(await screen.findByText(/button#pay-now/i)).toBeInTheDocument();
    expect(screen.getByText(/input#custom-amount/i)).toBeInTheDocument();

    // 用例定稿
    const finalizeBtn = screen.getByTestId("recorder-finalize-btn");
    await user.click(finalizeBtn);

    // 验证发送给后端的 payload 完整包含两个步骤，包括 frame_selector
    await waitFor(() => {
      expect(finalizedPayload).not.toBeNull();
      expect(finalizedPayload?.events).toHaveLength(2);
      expect(finalizedPayload?.events?.[0]?.selector).toBe("button#pay-now");
      expect(finalizedPayload?.events?.[0]?.frame_selector).toBe("iframe#stripe-checkout");
      expect(finalizedPayload?.events?.[1]?.text).toBe("150000");
    });
  });

  it("recorder: aborts and cancels active session when user clicks Cancel or closes modal", async () => {
    const cancelSpy = vi.spyOn(generatorClient, "cancelRecorderSession");
    server.use(
      http.post("/api/v1/generators/recorder/sessions", () => {
        return HttpResponse.json({
          session_id: "rec_cancel_test",
          ws_room: "recorder:rec_cancel_test",
          browser_url: null,
          is_headed: true,
          expires_at: "2099-06-01T10:30:00Z",
        });
      }),
      http.get("/api/v1/generators/recorder/sessions/:id", () => {
        return HttpResponse.json({
          id: "rec_cancel_test",
          workspace_id: "ws-test",
          project_id: "prj_test",
          start_url: "https://app.example.com",
          status: "active",
          ws_room: "recorder:rec_cancel_test",
          browser_url: null,
          is_headed: true,
          is_headed_active: true,
          captured_events_count: 0,
          captured_events: [],
          expires_at: "2099-06-01T10:30:00Z",
          started_at: "2026-06-01T10:00:00Z",
        });
      }),
      http.delete("/api/v1/generators/recorder/sessions/:id", () => {
        return HttpResponse.json({ status: "cancelled", session_id: "rec_cancel_test" });
      }),
    );

    const user = userEvent.setup();
    renderModal({ initialStrategy: "recorder" });

    await user.type(screen.getByTestId("gen-recorder-url"), "https://app.example.com");
    await user.type(screen.getByTestId("gen-recorder-name"), "Cancel Test");
    await user.click(screen.getByTestId("gen-run-btn"));

    await waitFor(() => {
      expect(screen.getByTestId("gen-cancel")).toBeInTheDocument();
    });

    // 点击取消
    await user.click(screen.getByTestId("gen-cancel"));

    expect(cancelSpy).toHaveBeenCalledWith("rec_cancel_test");
  });

  it("recorder: drops redundant navigate event immediately following a click", async () => {
    server.use(
      http.post("/api/v1/generators/recorder/sessions", () => {
        return HttpResponse.json({
          session_id: "rec_nav_dedup_test",
          ws_room: "recorder:rec_nav_dedup_test",
          browser_url: null,
          is_headed: true,
          expires_at: "2099-06-01T10:30:00Z",
        });
      }),
      http.get("/api/v1/generators/recorder/sessions/:id", () => {
        return HttpResponse.json({
          id: "rec_nav_dedup_test",
          workspace_id: "ws-test",
          project_id: "prj_test",
          start_url: "https://app.example.com",
          status: "active",
          ws_room: "recorder:rec_nav_dedup_test",
          browser_url: null,
          is_headed: true,
          is_headed_active: true,
          captured_events_count: 3,
          captured_events: [
            { kind: "navigate", url: "https://app.example.com/login", timestamp: "2026-06-01T10:00:00.000Z" },
            { kind: "click", selector: "button#submit", timestamp: "2026-06-01T10:00:01.000Z" },
            { kind: "navigate", url: "https://app.example.com/dashboard", timestamp: "2026-06-01T10:00:01.500Z" },
          ],
          expires_at: "2099-06-01T10:30:00Z",
          started_at: "2026-06-01T10:00:00Z",
        });
      }),
    );

    const user = userEvent.setup();
    renderModal({ initialStrategy: "recorder" });

    await user.type(screen.getByTestId("gen-recorder-url"), "https://app.example.com");
    await user.type(screen.getByTestId("gen-recorder-name"), "Nav Dedup Test");
    await user.click(screen.getByTestId("gen-run-btn"));

    // 应只有初始导航与 button#submit 的点击
    await waitFor(() => {
      expect(screen.getByText(/https:\/\/app.example.com\/login/i)).toBeInTheDocument();
      expect(screen.getByText(/button#submit/i)).toBeInTheDocument();
      expect(screen.queryByText(/https:\/\/app.example.com\/dashboard/i)).not.toBeInTheDocument();
    });
  });

  it("recorder: renders CAPTCHA step with badge and coalesces redundant captcha events", async () => {
    server.use(
      http.post("*/api/v1/generators/recorder/sessions", () => {
        return HttpResponse.json({
          session_id: "rec_stub_captcha",
          workspace_id: "ws_demo",
          status: "active",
          hud_finished: false,
          start_url: "https://app.example.com/login",
          browser_url: null,
          is_headed: true,
          is_headed_active: true,
          captured_events_count: 4,
          captured_events: [
            { kind: "navigate", url: "https://app.example.com/login", timestamp: "2026-06-01T10:00:00.000Z" },
            {
              kind: "solve_captcha",
              selector: "#img-captcha",
              data: { input_selector: "#captcha" },
              timestamp: "2026-06-01T10:00:01.000Z",
            },
            { kind: "click", selector: "#img-captcha", timestamp: "2026-06-01T10:00:02.000Z" },
            {
              kind: "solve_captcha",
              selector: "#img-captcha",
              data: { input_selector: "#captcha" },
              timestamp: "2026-06-01T10:00:02.500Z",
            },
          ],
          expires_at: "2099-06-01T10:30:00Z",
          started_at: "2026-06-01T10:00:00Z",
        });
      }),
      http.get("*/api/v1/generators/recorder/sessions/:id", () => {
        return HttpResponse.json({
          session_id: "rec_stub_captcha",
          workspace_id: "ws_demo",
          status: "active",
          hud_finished: false,
          start_url: "https://app.example.com/login",
          browser_url: null,
          is_headed: true,
          is_headed_active: true,
          captured_events_count: 4,
          captured_events: [
            { kind: "navigate", url: "https://app.example.com/login", timestamp: "2026-06-01T10:00:00.000Z" },
            {
              kind: "solve_captcha",
              selector: "#img-captcha",
              data: { input_selector: "#captcha" },
              timestamp: "2026-06-01T10:00:01.000Z",
            },
            { kind: "click", selector: "#img-captcha", timestamp: "2026-06-01T10:00:02.000Z" },
            {
              kind: "solve_captcha",
              selector: "#img-captcha",
              data: { input_selector: "#captcha" },
              timestamp: "2026-06-01T10:00:02.500Z",
            },
          ],
          expires_at: "2099-06-01T10:30:00Z",
          started_at: "2026-06-01T10:00:00Z",
        });
      }),
    );

    const user = userEvent.setup();
    renderModal({ initialStrategy: "recorder" });

    await user.type(screen.getByTestId("gen-recorder-url"), "https://app.example.com/login");
    await user.type(screen.getByTestId("gen-recorder-name"), "Captcha Test");
    await user.click(screen.getByTestId("gen-run-btn"));

    // 验证合并为 2 个步骤且渲染了 CAPTCHA 徽标
    await waitFor(() => {
      expect(screen.getByText("验证码")).toBeInTheDocument();
      expect(screen.getByText("#img-captcha → #captcha")).toBeInTheDocument();
      expect(screen.getByTestId("gen-recorder-step-0")).toBeInTheDocument();
      expect(screen.getByTestId("gen-recorder-step-1")).toBeInTheDocument();
      expect(screen.queryByTestId("gen-recorder-step-2")).not.toBeInTheDocument();
    });
  });
});


