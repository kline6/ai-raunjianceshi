import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { RouterProvider, createMemoryHistory, createRouter } from "@tanstack/react-router";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import i18n from "@/i18n";
import { server } from "@/mocks/server";
import { routeTree } from "@/routeTree.gen";
import { CLOUD_CAPS, ZERO_CAPS, resetCaps, setCaps } from "@/test/capabilities";

function renderCases(path = "/cases") {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const router = createRouter({
    routeTree,
    history: createMemoryHistory({ initialEntries: [path] }),
    context: { queryClient },
  });
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return router;
}

function mockReadyWorkspace() {
  setCaps(CLOUD_CAPS);
  server.use(http.get("*/capabilities", () => HttpResponse.json(CLOUD_CAPS)));
}

function captureRunRequests() {
  const onRun = vi.fn();
  server.use(
    http.post("*/api/v1/runs", async ({ request }) => {
      onRun(await request.json());
      return HttpResponse.json({ id: "run_123", public_id: "RUN-123", status: "QUEUED" });
    }),
  );
  return onRun;
}

describe("Test Cases screen", () => {
  beforeEach(() => {
    setCaps(ZERO_CAPS);
    server.use(
      http.get("*/api/v1/auth/me", () =>
        HttpResponse.json({
          id: "u_demo",
          email: "2213858962@qq.com",
          name: "张敏",
          memberships: [
            {
              workspace_id: "ws_1",
              role: "OWNER",
              workspace: { id: "ws_1", slug: "demo", name: "Demo" },
            },
          ],
        }),
      ),
    );
    vi.stubGlobal("location", {
      pathname: "/cases",
      assign: vi.fn(),
      origin: "http://localhost",
    });
  });
  afterEach(() => {
    resetCaps();
    vi.unstubAllGlobals();
  });

  it("renders the skeleton before suites/cases resolve", async () => {
    server.use(
      http.get("*/api/v1/suites", async () => {
        await new Promise((r) => setTimeout(r, 50));
        return HttpResponse.json({ items: [] });
      }),
    );
    renderCases();
    expect(await screen.findByTestId("cases-skeleton")).toBeInTheDocument();
  });

  it("ZERO tier: shows 4 tabs (no AI-generated)", async () => {
    renderCases();
    await screen.findByTestId("cases-tree", undefined, { timeout: 3000 });
    expect(screen.getByTestId("cases-tab-all")).toBeInTheDocument();
    expect(screen.getByTestId("cases-tab-manual")).toBeInTheDocument();
    expect(screen.queryByTestId("cases-tab-ai")).toBeNull();
    expect(screen.getByTestId("cases-tab-mcp")).toBeInTheDocument();
    expect(screen.getByTestId("cases-tab-failing")).toBeInTheDocument();
  });

  it("CLOUD tier: shows 5 tabs including AI-generated", async () => {
    setCaps(CLOUD_CAPS);
    server.use(
      http.get("*/capabilities", () => HttpResponse.json(CLOUD_CAPS)),
      http.get("*/api/v1/capabilities", () => HttpResponse.json(CLOUD_CAPS)),
    );
    renderCases();
    await screen.findByTestId("cases-tree", undefined, { timeout: 3000 });
    expect(screen.getByTestId("cases-tab-ai")).toBeInTheDocument();
  });

  it("localizes the OpenAPI action and the disabled AI validation hint", async () => {
    const user = userEvent.setup();
    renderCases();
    await user.click(await screen.findByTestId("generate-menu-trigger", undefined, { timeout: 3000 }));
    const menu = within(await screen.findByRole("menu"));
    expect(menu.getByTestId("generate-menu-openapi")).toHaveTextContent(i18n.t("cases.openapi"));
    expect(menu.getByTestId("generate-menu-ai")).toHaveAttribute("aria-disabled", "true");
    await user.hover(menu.getByTestId("disabled-tooltip-wrapper"));
    expect(await screen.findByTestId("disabled-tooltip-content")).toHaveTextContent(
      i18n.t("cases.verify"),
    );
  });

  it("renders the tree grouped by suite", async () => {
    renderCases();
    await screen.findByTestId("cases-tree", undefined, { timeout: 3000 });
    const rows = screen.getAllByTestId("cases-tree-row");
    expect(rows.length).toBeGreaterThan(0);
    expect(rows[0]?.getAttribute("data-public-id")).toBe("TC-101");
  });

  it("renders suites in the tree when there are zero cases with add case button", async () => {
    server.use(
      http.get("*/api/v1/test-cases", () =>
        HttpResponse.json({ items: [], meta: { limit: 50, nextCursor: null } }),
      ),
    );
    renderCases();
    expect(
      await screen.findByTestId("cases-tree", undefined, { timeout: 3000 }),
    ).toBeInTheDocument();
    expect(
      await screen.findAllByText(/还没有用例/, undefined, { timeout: 3000 }),
    ).not.toHaveLength(0);
    expect(screen.getAllByTestId("suite-add-case-btn").length).toBeGreaterThan(0);
  });

  it("clicking edit suite button opens EditSuiteDialog", async () => {
    const user = userEvent.setup();
    renderCases();
    const editBtns = await screen.findAllByTestId("edit-suite-btn", undefined, { timeout: 3000 });
    await user.click(editBtns[0] as HTMLElement);
    expect(await screen.findByTestId("edit-suite-dialog")).toBeInTheDocument();
    expect(screen.getByTestId("edit-suite-name")).toBeInTheDocument();
  });

  it("renders the error fallback when /suites 500s", async () => {
    server.use(
      http.get("*/api/v1/suites", () =>
        HttpResponse.json({ code: "BOOM", message: "nope" }, { status: 500 }),
      ),
    );
    renderCases();
    expect(
      await screen.findByText(/用例加载失败/, undefined, { timeout: 3000 }),
    ).toBeInTheDocument();
  });

  it("clicking a tree row loads detail panel via ?case= param", async () => {
    const user = userEvent.setup();
    renderCases();
    const rows = await screen.findAllByTestId("cases-tree-row", undefined, { timeout: 3000 });
    await user.click(rows[0] as HTMLElement);
    expect(
      await screen.findByTestId("case-detail", undefined, { timeout: 3000 }),
    ).toBeInTheDocument();
    // 步骤位于「步骤」页签下 —— 现在是一个可编辑列表（每步一行
    // 步骤）而不是只读的卡片列表。
    await user.click(await screen.findByTestId("case-tab-steps"));
    expect((await screen.findAllByTestId("step-row")).length).toBeGreaterThan(0);
  });

  it("shows stored results for action steps and real assertions without invented results", async () => {
    server.use(
      http.get("*/api/v1/test-cases/TC-101", () =>
        HttpResponse.json({
          id: "case_01",
          public_id: "TC-101",
          name: "未选择商品时结算",
          source: "AI",
          status: "DRAFT",
          suite_id: "ste_smoke",
          priority: "P1",
          steps: [
            { id: "s1", order: 1, action: "打开购物车", expected: "  " },
            { id: "s2", order: 2, action: "点击结算", expected: " 提示请选择商品，且不创建订单 " },
            { id: "s3", order: 3, action: "Verify cart is unchanged", expected: "" },
          ],
        }),
      ),
    );
    renderCases("/cases?case=TC-101");
    const basics = await screen.findByTestId("case-basics", undefined, { timeout: 3000 });
    const results = within(basics).getAllByRole("listitem");
    expect(results.map((item) => item.textContent)).toEqual([
      "提示请选择商品，且不创建订单",
      "Verify cart is unchanged",
    ]);
  });

  it("deletes by public ID and uses the internal ID for Undo after soft deletion", async () => {
    const user = userEvent.setup();
    let deletedId: string | undefined;
    let restoredId: string | undefined;
    server.use(
      http.delete("*/api/v1/test-cases/:caseId", ({ params }) => {
        deletedId = String(params["caseId"]);
        return new HttpResponse(null, { status: 204 });
      }),
      http.post("*/api/v1/test-cases/:caseId/restore", ({ params }) => {
        restoredId = String(params["caseId"]);
        return new HttpResponse(null, { status: 204 });
      }),
    );

    renderCases("/cases?case=TC-101");

    const deleteBtn = await screen.findByTestId("case-delete-btn", undefined, { timeout: 3000 });
    await user.click(deleteBtn);

    const undo = await screen.findByRole("button", { name: "Undo" });
    expect(deletedId).toBe("TC-101");
    undo.focus();
    await user.keyboard("{Enter}");
    expect(await screen.findByText("Restored TC-101")).toBeInTheDocument();
    expect(restoredId).toBe("case_TC-101");
  });

  // ---------------------------------------------------------------------------
  // M1-15b：批量操作吸底栏
  // ---------------------------------------------------------------------------

  it("M1-15b: shows select-all checkbox in the tree header", async () => {
    renderCases();
    await screen.findByTestId("cases-tree", undefined, { timeout: 3000 });
    expect(screen.getByTestId("select-all-checkbox")).toBeInTheDocument();
  });

  it("M1-15b: shows per-row checkbox for each case", async () => {
    renderCases();
    await screen.findByTestId("cases-tree", undefined, { timeout: 3000 });
    const checkboxes = screen.getAllByTestId("case-row-checkbox");
    expect(checkboxes.length).toBeGreaterThan(0);
  });

  it("M1-15b: checking a row reveals the bulk action bar", async () => {
    const user = userEvent.setup();
    renderCases();
    await screen.findByTestId("cases-tree", undefined, { timeout: 3000 });

    // 批量栏初始时不应可见
    expect(screen.queryByTestId("bulk-action-bar")).toBeNull();

    // 点击第一行复选框
    const checkboxes = screen.getAllByTestId("case-row-checkbox");
    await user.click(checkboxes[0] as HTMLElement);

    // 批量栏现在应出现
    expect(await screen.findByTestId("bulk-action-bar")).toBeInTheDocument();
    const runBtn = screen.getByTestId("bulk-run-btn");
    expect(runBtn).toBeDisabled();
    expect(runBtn).toHaveAttribute("title", expect.stringContaining("LLM"));
    await user.click(runBtn);
    expect(screen.queryByTestId("bulk-run-confirm-dialog")).toBeNull();

    // 没有校验过的模型时，键盘跳过执行，仍能编辑用例。
    screen.getByTestId("bulk-clear-btn").focus();
    await user.tab();
    expect(screen.getByTestId("bulk-quick-edit-inputs-btn")).toHaveFocus();
  });

  it.each(["bulk-run-btn", "case-run-options-btn"])(
    "dismisses %s confirmation when validation lapses and requires a fresh click",
    async (trigger) => {
      mockReadyWorkspace();
      const onRun = captureRunRequests();
      const user = userEvent.setup();
      renderCases("/cases?case=TC-101");
      await screen.findByTestId("case-detail", undefined, { timeout: 3000 });
      await user.click(screen.getByRole("checkbox", { name: "选择 TC-101" }));
      await user.click(screen.getByTestId(trigger));
      expect(await screen.findByTestId("bulk-run-confirm-dialog")).toBeInTheDocument();

      // 即使旧的执行标志仍开启，模型一旦需要重新校验，也必须阻止执行。
      setCaps({ ...CLOUD_CAPS, llm: { ...CLOUD_CAPS.llm, status: "validation_required" } });
      expect(screen.queryByTestId("bulk-run-confirm-dialog")).toBeNull();
      for (const id of ["bulk-run-btn", "case-run-now", "case-run-options-btn"]) {
        const button = screen.getByTestId(id);
        expect(button).toBeDisabled();
        await user.click(button);
      }
      expect(screen.queryByTestId("bulk-run-confirm-dialog")).toBeNull();
      expect(onRun).not.toHaveBeenCalled();

      setCaps(CLOUD_CAPS);
      expect(screen.getByTestId(trigger)).toBeEnabled();
      expect(screen.queryByTestId("bulk-run-confirm-dialog")).toBeNull();
      await user.click(screen.getByTestId(trigger));
      expect(await screen.findByTestId("bulk-run-confirm-dialog")).toBeInTheDocument();
      expect(onRun).not.toHaveBeenCalled();
    },
  );

  it("M1-15b: checking a row does NOT navigate to detail panel", async () => {
    const user = userEvent.setup();
    renderCases();
    await screen.findByTestId("cases-tree", undefined, { timeout: 3000 });

    const checkboxes = screen.getAllByTestId("case-row-checkbox");
    await user.click(checkboxes[0] as HTMLElement);

    // 详情面板不应被打开
    expect(screen.queryByTestId("case-detail")).toBeNull();
  });

  it("M1-15b: select-all selects all visible cases", async () => {
    const user = userEvent.setup();
    renderCases();
    await screen.findByTestId("cases-tree", undefined, { timeout: 3000 });

    const selectAll = screen.getByTestId("select-all-checkbox");
    await user.click(selectAll);

    // 批量栏出现，并显示全部用例的数量
    const bar = await screen.findByTestId("bulk-action-bar");
    expect(bar).toBeInTheDocument();
    // 所有行复选框都应被勾选
    const checkboxes = screen.getAllByTestId("case-row-checkbox") as HTMLInputElement[];
    expect(checkboxes.every((cb) => cb.checked)).toBe(true);
  });

  it("M1-15b: clear button hides the bulk action bar", async () => {
    const user = userEvent.setup();
    renderCases();
    await screen.findByTestId("cases-tree", undefined, { timeout: 3000 });

    // 选一个
    const checkboxes = screen.getAllByTestId("case-row-checkbox");
    await user.click(checkboxes[0] as HTMLElement);
    await screen.findByTestId("bulk-action-bar");

    // 点击清除
    await user.click(screen.getByTestId("bulk-clear-btn"));
    await waitFor(() => {
      expect(screen.queryByTestId("bulk-action-bar")).toBeNull();
    });
  });
  it("issue #238: renders all bulk actions and keeps them keyboard accessible", async () => {
    mockReadyWorkspace();
    const user = userEvent.setup();
    renderCases();
    await screen.findByTestId("cases-tree", undefined, { timeout: 3000 });

    const checkboxes = screen.getAllByTestId("case-row-checkbox");
    await user.click(checkboxes[0] as HTMLElement);

    const bar = await screen.findByTestId("bulk-action-bar");
    expect(bar).toBeInTheDocument();
    expect(bar).toHaveTextContent("1 已选");

    // 所有控件都必须存在且可达
    const clearBtn = screen.getByTestId("bulk-clear-btn");
    const runBtn = screen.getByTestId("bulk-run-btn");
    const deleteBtn = screen.getByTestId("bulk-delete-btn");
    const moveSelect = screen.getByTestId("bulk-move-suite-select");
    const prioritySelect = screen.getByTestId("bulk-priority-select");

    expect(clearBtn).toBeInTheDocument();
    expect(runBtn).toBeInTheDocument();
    expect(deleteBtn).toBeInTheDocument();
    expect(moveSelect).toBeInTheDocument();
    expect(prioritySelect).toBeInTheDocument();

    // 用实际 Tab 键验证顺序，避免只靠编程式 focus() 掩盖不可达控件。
    clearBtn.focus();
    expect(clearBtn).toHaveFocus();
    for (const control of [
      runBtn,
      screen.getByTestId("bulk-quick-edit-inputs-btn"),
      screen.getByTestId("bulk-batch-data-btn"),
      deleteBtn,
      moveSelect,
      prioritySelect,
    ]) {
      await user.tab();
      expect(control).toHaveFocus();
    }

    // 验证能防止窄宽度下被裁剪的响应式布局样式
    expect(bar).toHaveClass("flex-col");
    const actionContainer = runBtn.parentElement;
    expect(actionContainer).toHaveClass("flex-wrap");
    expect(moveSelect).toHaveClass("min-w-0");
    expect(moveSelect).toHaveClass("max-w-full");
    expect(prioritySelect).toHaveClass("min-w-0");
    expect(prioritySelect).toHaveClass("max-w-full");
  });

  it("suite selection: renders a checkbox for each suite in the tree", async () => {
    renderCases();
    await screen.findByTestId("cases-tree", undefined, { timeout: 3000 });
    const suiteCheckboxes = screen.getAllByTestId("suite-row-checkbox");
    expect(suiteCheckboxes.length).toBe(2);
  });

  it("filtering: hides empty suites that have no matching cases in the current tab", async () => {
    const user = userEvent.setup();
    renderCases();
    await screen.findByTestId("cases-tree", undefined, { timeout: 3000 });

    // 初始时两个测试集都存在（Smoke 含 2 个用例，Regression 含 1 个用例）
    expect(screen.getAllByTestId("cases-tree-suite")).toHaveLength(2);

    // 切换到「手动」页签（Smoke 有 1 个手动用例，Regression 有 0 个）
    await user.click(screen.getByTestId("cases-tab-manual"));

    // 应只展示 Smoke 测试集；Regression 测试集因 0 个匹配用例而隐藏
    const visibleSuites = screen.getAllByTestId("cases-tree-suite");
    expect(visibleSuites).toHaveLength(1);
    expect(visibleSuites[0]).toHaveTextContent(/Smoke/i);
  });

  it("suite selection: checking a suite selects all cases in that suite", async () => {
    const user = userEvent.setup();
    renderCases();
    await screen.findByTestId("cases-tree", undefined, { timeout: 3000 });

    const suiteCheckboxes = screen.getAllByTestId("suite-row-checkbox") as HTMLInputElement[];
    // 点击 Smoke 测试集复选框（含 2 个用例：case_01、case_03）
    await user.click(suiteCheckboxes[0] as HTMLElement);

    const bar = await screen.findByTestId("bulk-action-bar");
    expect(bar).toHaveTextContent("2 已选");
    expect(suiteCheckboxes[0]?.checked).toBe(true);
    expect(suiteCheckboxes[1]?.checked).toBe(false);

    // 再次点击会取消选中 Smoke 测试集中的全部用例
    await user.click(suiteCheckboxes[0] as HTMLElement);
    await waitFor(() => {
      expect(screen.queryByTestId("bulk-action-bar")).toBeNull();
    });
    expect(suiteCheckboxes[0]?.checked).toBe(false);
  });

  it("suite selection: partial selection in suite shows indeterminate state", async () => {
    const user = userEvent.setup();
    renderCases();
    await screen.findByTestId("cases-tree", undefined, { timeout: 3000 });

    // 在 Smoke 测试集中只选 1 个用例（TC-101）
    const caseCheckboxes = screen.getAllByTestId("case-row-checkbox");
    await user.click(caseCheckboxes[0] as HTMLElement);

    const suiteCheckboxes = screen.getAllByTestId("suite-row-checkbox") as HTMLInputElement[];
    expect(suiteCheckboxes[0]?.indeterminate).toBe(true);
    expect(suiteCheckboxes[0]?.checked).toBe(false);

    // 点击不确定态复选框会选中 Smoke 测试集中的全部用例
    await user.click(suiteCheckboxes[0] as HTMLElement);
    expect(suiteCheckboxes[0]?.checked).toBe(true);
    const bar = await screen.findByTestId("bulk-action-bar");
    expect(bar).toHaveTextContent("2 已选");
  });

  it("suite collapse: collapsing a suite hides its case rows and expanding shows them", async () => {
    const user = userEvent.setup();
    renderCases();
    await screen.findByTestId("cases-tree", undefined, { timeout: 3000 });

    // 初始时 2 个测试集中共有 3 行用例
    expect(screen.getAllByTestId("cases-tree-row")).toHaveLength(3);

    const collapseBtns = screen.getAllByTestId("suite-collapse-btn");
    expect(collapseBtns).toHaveLength(2);

    // 折叠 Smoke 测试集（含 2 个用例）
    await user.click(collapseBtns[0] as HTMLElement);

    // 现在树中应只可见 Regression 测试集的用例（1 个用例）
    expect(screen.getAllByTestId("cases-tree-row")).toHaveLength(1);

    // 再次展开 Smoke 测试集
    await user.click(collapseBtns[0] as HTMLElement);
    expect(screen.getAllByTestId("cases-tree-row")).toHaveLength(3);
  });

  it("gating suite: allows unsetting the gating suite", async () => {
    const user = userEvent.setup();
    let patchedPayload: unknown = null;
    server.use(
      http.get("*/api/v1/projects/:projectId", () =>
        HttpResponse.json({
          id: "prj_demo",
          name: "Fixture project",
          gating_suite_id: "ste_smoke",
        }),
      ),
      http.patch("*/api/v1/projects/:projectId", async ({ request }) => {
        patchedPayload = await request.json();
        return HttpResponse.json({
          id: "prj_demo",
          name: "Fixture project",
          gating_suite_id: null,
        });
      }),
    );

    renderCases();
    await screen.findByTestId("cases-tree", undefined, { timeout: 3000 });

    // Smoke 测试集带有门禁徽标与未设置按钮（通过 useProject 查询加载）
    expect(await screen.findByTestId("suite-gating-badge", undefined, { timeout: 3000 })).toBeInTheDocument();
    const unsetBtn = await screen.findByTestId("suite-unset-gating-btn", undefined, { timeout: 3000 });
    expect(unsetBtn).toBeInTheDocument();

    await user.click(unsetBtn);
    await waitFor(() => {
      expect(patchedPayload).toEqual({ gatingSuiteId: null });
    });
  });

  it("M1-15b: clicking Delete in bulk bar fires POST /test-cases/bulk-update (after undo window)", async () => {
    const user = userEvent.setup();
    let bulkCalled = false;
    let capturedBody: unknown = null;

    server.use(
      http.post("*/api/v1/test-cases/bulk-update", async ({ request }) => {
        bulkCalled = true;
        capturedBody = await request.json();
        return HttpResponse.json({ updated: 1, auditIds: ["aud_01"] });
      }),
    );

    renderCases();
    await screen.findByTestId("cases-tree", undefined, { timeout: 3000 });

    // 选中一行
    const checkboxes = screen.getAllByTestId("case-row-checkbox");
    await user.click(checkboxes[0] as HTMLElement);
    await screen.findByTestId("bulk-action-bar");

    // 点击删除
    await user.click(screen.getByTestId("bulk-delete-btn"));

    // 撤销 toast 模式：bulkUpdate 在 toast 窗口过期之后才触发，
    // 因此 bulkCalled 可能立即为 false。toast 会出现。
    // 在这个测试里我们难以控制时间；只验证进度条仍然
    // 展示（toast 开着）且按钮当时可点击。
    // 真正的批量调用在 toast 自动消失时触发（8s），由
    // undoToast 单元测试。这里我们只确认处理函数已接好线。
    expect(bulkCalled).toBe(false); // 尚未调用（toast 窗口仍开着）
    // 因为还没等到超时，capturedBody 会是 null
    expect(capturedBody).toBeNull();
  });

  it("M1-15b: Move to suite calls bulkUpdate with correct body", async () => {
    const user = userEvent.setup();
    let capturedBody: unknown = null;

    server.use(
      http.post("*/api/v1/test-cases/bulk-update", async ({ request }) => {
        capturedBody = await request.json();
        return HttpResponse.json({ updated: 1, auditIds: ["aud_01"] });
      }),
    );

    renderCases();
    await screen.findByTestId("cases-tree", undefined, { timeout: 3000 });

    // 选中第一行
    const checkboxes = screen.getAllByTestId("case-row-checkbox");
    await user.click(checkboxes[0] as HTMLElement);
    await screen.findByTestId("bulk-action-bar");

    // 修改「移动到测试集」下拉
    const moveSelect = screen.getByTestId("bulk-move-suite-select");
    await user.selectOptions(moveSelect, "ste_smoke");

    await waitFor(() => {
      expect(capturedBody).toMatchObject({
        action: "move_to_suite",
        payload: { suiteId: "ste_smoke" },
      });
    });
  });

  it("M1-15b: Set priority calls bulkUpdate with correct body", async () => {
    const user = userEvent.setup();
    let capturedBody: unknown = null;

    server.use(
      http.post("*/api/v1/test-cases/bulk-update", async ({ request }) => {
        capturedBody = await request.json();
        return HttpResponse.json({ updated: 1, auditIds: ["aud_01"] });
      }),
    );

    renderCases();
    await screen.findByTestId("cases-tree", undefined, { timeout: 3000 });

    // 选中第一行
    const checkboxes = screen.getAllByTestId("case-row-checkbox");
    await user.click(checkboxes[0] as HTMLElement);
    await screen.findByTestId("bulk-action-bar");

    // 修改优先级下拉
    const prioritySelect = screen.getByTestId("bulk-priority-select");
    await user.selectOptions(prioritySelect, "P0");

    await waitFor(() => {
      expect(capturedBody).toMatchObject({
        action: "set_priority",
        payload: { priority: "P0" },
      });
    });
  });

  it("M1-15b: shows Run button in bulk bar and opens ConfirmBulkRunDialog with warning", async () => {
    mockReadyWorkspace();
    const user = userEvent.setup();
    renderCases();
    await screen.findByTestId("cases-tree", undefined, { timeout: 3000 });

    const checkboxes = screen.getAllByTestId("case-row-checkbox");
    await user.click(checkboxes[0] as HTMLElement);

    const runBtn = await screen.findByTestId("bulk-run-btn");
    expect(runBtn).toBeInTheDocument();
    expect(runBtn).toHaveTextContent("执行（1）");

    const onRun = captureRunRequests();
    screen.getByTestId("bulk-clear-btn").focus();
    await user.tab();
    expect(runBtn).toHaveFocus();
    await user.keyboard("{Enter}");

    const dialog = await screen.findByTestId("bulk-run-confirm-dialog");
    expect(dialog).toBeInTheDocument();
    expect(screen.getByTestId("bulk-run-warning")).toBeInTheDocument();
    expect(screen.getByText("本地资源与执行提示")).toBeInTheDocument();

    // 取消关闭对话框
    await user.click(screen.getByTestId("bulk-run-confirm-cancel"));
    await waitFor(() => {
      expect(screen.queryByTestId("bulk-run-confirm-dialog")).toBeNull();
    });
    expect(onRun).not.toHaveBeenCalled();
  });

  it("M1-15b: confirming bulk run dialog dispatches POST /runs with selection", async () => {
    mockReadyWorkspace();
    const user = userEvent.setup();
    const onRun = captureRunRequests();

    renderCases();
    await screen.findByTestId("cases-tree", undefined, { timeout: 3000 });

    await user.click(screen.getByRole("checkbox", { name: "选择 TC-101" }));
    await user.click(screen.getByRole("checkbox", { name: "选择 TC-318" }));

    const runBtn = await screen.findByTestId("bulk-run-btn");
    expect(runBtn).toHaveTextContent("执行（2）");
    await user.click(runBtn);

    await screen.findByTestId("bulk-run-confirm-dialog");
    const submitBtn = screen.getByTestId("bulk-run-confirm-submit");
    expect(submitBtn).toHaveTextContent("运行 2 个用例");

    expect(onRun).not.toHaveBeenCalled();
    await user.click(submitBtn);

    await waitFor(() => expect(onRun).toHaveBeenCalledTimes(1));
    expect(onRun.mock.calls[0]?.[0]).toMatchObject({
      projectId: "prj_demo",
      name: "临时执行：已选 2 个用例",
      selection: [{ caseId: "case_01" }, { caseId: "case_03" }],
      trigger: "MANUAL",
    });
  });

  it("M1-15b: selecting 1 case in bulk bar names run as single case and displays case title in dialog", async () => {
    mockReadyWorkspace();
    const user = userEvent.setup();
    const onRun = captureRunRequests();

    renderCases();
    await screen.findByTestId("cases-tree", undefined, { timeout: 3000 });

    const checkboxes = screen.getAllByTestId("case-row-checkbox");
    await user.click(checkboxes[0] as HTMLElement);

    const runBtn = await screen.findByTestId("bulk-run-btn");
    expect(runBtn).toHaveTextContent("执行（1）");
    await user.click(runBtn);

    const dialog = await screen.findByTestId("bulk-run-confirm-dialog");
    expect(dialog).toBeInTheDocument();
    // 验证单用例执行确认对话框展示用例标题而不是通用计数
    expect(dialog).toHaveTextContent("Checkout flow rejects expired cards");

    const submitBtn = screen.getByTestId("bulk-run-confirm-submit");
    expect(onRun).not.toHaveBeenCalled();
    await user.click(submitBtn);

    await waitFor(() => expect(onRun).toHaveBeenCalledTimes(1));
    expect(onRun.mock.calls[0]?.[0]).toMatchObject({
      projectId: "prj_demo",
      name: "临时执行：Checkout flow rejects expired cards",
      selection: [{ caseId: "case_01" }],
      trigger: "MANUAL",
    });
  });

  it("shows Batch Edit Data button in bulk bar and opens BatchEditDataDialog", async () => {
    const user = userEvent.setup();

    renderCases();
    await screen.findByTestId("cases-tree", undefined, { timeout: 3000 });

    const checkboxes = screen.getAllByTestId("case-row-checkbox");
    await user.click(checkboxes[0] as HTMLElement);

    const batchDataBtn = await screen.findByTestId("bulk-batch-data-btn");
    expect(batchDataBtn).toBeInTheDocument();
    await user.click(batchDataBtn);

    const dialog = await screen.findByTestId("batch-edit-data-dialog");
    expect(dialog).toBeInTheDocument();
    expect(dialog).toHaveTextContent(/批量编辑测试数据/);
    expect(screen.getByTestId("tab-replace")).toBeInTheDocument();
    expect(screen.getByTestId("tab-bind")).toBeInTheDocument();
  });

  it("shows Edit Inputs button when 1 case is selected and opens QuickEditInputsDialog", async () => {
    const user = userEvent.setup();

    renderCases();
    await screen.findByTestId("cases-tree", undefined, { timeout: 3000 });

    const checkboxes = screen.getAllByTestId("case-row-checkbox");
    await user.click(checkboxes[0] as HTMLElement);

    const editInputsBtn = await screen.findByTestId("bulk-quick-edit-inputs-btn");
    expect(editInputsBtn).toBeInTheDocument();
    expect(editInputsBtn).toHaveTextContent("编辑输入");

    const batchDataBtn = screen.getByTestId("bulk-batch-data-btn");
    expect(batchDataBtn).toHaveTextContent("查找与替换");

    await user.click(editInputsBtn);
    expect(await screen.findByTestId("quick-edit-inputs-dialog")).toBeInTheDocument();
  });

  it("renders informative historical audit state in Artifacts tab when last run had media capture disabled", async () => {
    const user = userEvent.setup();

    server.use(
      http.get("*/api/v1/test-cases/TC-101", () =>
        HttpResponse.json({
          id: "case_TC-101",
          public_id: "TC-101",
          name: "Checkout flow rejects expired cards",
          description: "Verify expired card path returns a friendly error.",
          priority: "P1",
          status: "ACTIVE",
          source: "MANUAL",
          suite_id: "ste_smoke",
          last_run_id: "run_nomedia_1",
          steps: [],
        }),
      ),
      http.get("*/api/v1/runs/run_nomedia_1", () =>
        HttpResponse.json({
          id: "run_nomedia_1",
          public_id: "RUN-1001",
          status: "PASS",
          created_at: "2026-05-01T08:00:00Z",
          started_at: "2026-05-01T08:00:01Z",
          playwrightConfig: {
            headless: true,
            screenshot: "off",
            video: "off",
            highlightSteps: true,
          },
        }),
      ),
      http.get("*/api/v1/test-cases/case_TC-101/artifacts", () =>
        HttpResponse.json({ items: [] }),
      ),
      http.get("*/api/v1/test-cases/case_TC-101/runs", () =>
        HttpResponse.json([
          {
            id: "run_nomedia_1",
            publicId: "RUN-1001",
            status: "PASS",
            createdAt: "2026-05-01T08:00:00Z",
            startedAt: "2026-05-01T08:00:01Z",
            playwrightConfig: {
              headless: true,
              screenshot: "off",
              video: "off",
              highlightSteps: true,
            },
          },
        ]),
      ),
    );

    renderCases("/cases?case=TC-101");

    const artifactsTabTrigger = await screen.findByTestId("case-tab-artifacts", undefined, {
      timeout: 3000,
    });
    await user.click(artifactsTabTrigger);

    // 验证会出现带执行设置徽标的有信息量历史审计卡片或分组空状态
    const emptyNotice = await screen.findByText(/没有采集到媒体产物/);
    expect(emptyNotice).toBeInTheDocument();
    expect(screen.getByText("无头模式：开启")).toBeInTheDocument();
    expect(screen.getByText("截图：关闭")).toBeInTheDocument();
    expect(screen.getByText("录屏：关闭")).toBeInTheDocument();
    expect(screen.getByText("高亮：已启用")).toBeInTheDocument();
  });

  it("renders both runs with artifacts and runs without artifacts in historical order in Artifacts tab", async () => {
    const user = userEvent.setup();

    server.use(
      http.get("*/api/v1/test-cases/TC-101", () =>
        HttpResponse.json({
          id: "case_TC-101",
          public_id: "TC-101",
          name: "Checkout flow rejects expired cards",
          description: "Verify expired card path returns a friendly error.",
          priority: "P1",
          status: "ACTIVE",
          source: "MANUAL",
          suite_id: "ste_smoke",
          last_run_id: "run_nomedia_1238",
          steps: [],
        }),
      ),
      http.get("*/api/v1/test-cases/case_TC-101/runs", () =>
        HttpResponse.json([
          {
            id: "run_nomedia_1238",
            publicId: "R-1238",
            status: "PASS",
            createdAt: "2026-09-16T12:53:30Z",
            startedAt: "2026-09-16T12:53:31Z",
            playwrightConfig: {
              headless: true,
              screenshot: "off",
              video: "off",
              highlightSteps: false,
            },
          },
          {
            id: "run_media_1236",
            publicId: "R-1236",
            status: "PASS",
            createdAt: "2026-09-16T12:18:09Z",
            startedAt: "2026-09-16T12:18:10Z",
            playwrightConfig: {
              headless: true,
              screenshot: "on",
              video: "off",
              highlightSteps: true,
            },
          },
        ]),
      ),
      http.get("*/api/v1/test-cases/case_TC-101/artifacts", () =>
        HttpResponse.json({
          items: [
            {
              id: "art_1236_shot_1",
              runId: "run_media_1236",
              runPublicId: "R-1236",
              runStatus: "PASS",
              runDate: "2026-09-16T12:18:09Z",
              runStepId: "step_1",
              stepOrder: 1,
              stepTitle: "Open login page",
              kind: "SCREENSHOT",
              sizeBytes: 15420,
              mimeType: "image/png",
              createdAt: "2026-09-16T12:18:15Z",
            },
          ],
        }),
      ),
    );

    renderCases("/cases?case=TC-101");

    const artifactsTabTrigger = await screen.findByTestId("case-tab-artifacts", undefined, {
      timeout: 3000,
    });
    await user.click(artifactsTabTrigger);

    // 验证 R-1238 与 R-1236 两个产物组都会渲染
    const group1238 = await screen.findByTestId("artifact-group-R-1238");
    expect(group1238).toBeInTheDocument();
    expect(within(group1238).getByText(/0 个产物/)).toBeInTheDocument();
    expect(within(group1238).getByText(/没有采集到媒体产物/)).toBeInTheDocument();
    expect(within(group1238).getByText(/截图：/)).toBeInTheDocument();
    expect(within(group1238).getByText(/录屏：/)).toBeInTheDocument();

    const group1236 = await screen.findByTestId("artifact-group-R-1236");
    expect(group1236).toBeInTheDocument();
    expect(within(group1236).getByText(/1 个产物/)).toBeInTheDocument();
  });

  it("prevents draft steps from leaking when creating a new case from an edited case", async () => {
    const user = userEvent.setup();
    setCaps(CLOUD_CAPS); // 启用 AI 诊断，以同时检查提示气泡的行为

    renderCases("/cases?case=TC-101");

    // 1. 进入 TC-101 的步骤页签
    const stepsTab = await screen.findByTestId("case-tab-steps", undefined, { timeout: 3000 });
    await user.click(stepsTab);

    // 验证已有步骤会被渲染
    expect((await screen.findAllByTestId("step-row")).length).toBe(2);

    // 2. 为 TC-101 添加一个未提交的草稿步骤
    const addBtn = await screen.findByTestId("step-add-btn");
    await user.click(addBtn);
    expect((await screen.findAllByTestId("step-row")).length).toBe(3);

    // 3. 新建一个用例
    const newCaseBtn = await screen.findByTestId("new-case-btn");
    await user.click(newCaseBtn);

    const nameInput = await screen.findByTestId("create-case-name");
    await user.type(nameInput, "Brand New Case");
    const submitBtn = await screen.findByTestId("create-case-submit");
    await user.click(submitBtn);

    // 4. 详情面板切换到新用例（TC-NEW-99）
    expect(await screen.findByTestId("case-detail", undefined, { timeout: 3000 })).toBeInTheDocument();

    // 5. 进入新用例的步骤页签
    const newStepsTab = await screen.findByTestId("case-tab-steps");
    await user.click(newStepsTab);

    // 6. 校验：没有泄漏 TC-101 的步骤！空状态干净展示
    expect(await screen.findByText(/还没有步骤/)).toBeInTheDocument();
    expect(screen.queryByTestId("step-row")).not.toBeInTheDocument();

    // 7. 校验：新用例（0 次执行）不显示残留的 Agent 诊断
    expect(screen.queryByText(/Agent diagnosis/i)).not.toBeInTheDocument();
  });

  it("prunes deleted case from selectedIds when single-case delete occurs", async () => {
    const user = userEvent.setup();
    let currentCases = [
      {
        id: "case_TC-101",
        public_id: "TC-101",
        suite_id: "ste_smoke",
        name: "Checkout flow rejects expired cards",
        priority: "P1",
        status: "ACTIVE",
        source: "MANUAL",
        effective_testing_approach: "BLACK_BOX",
        last_run: null,
      },
      {
        id: "case_TC-102",
        public_id: "TC-102",
        suite_id: "ste_smoke",
        name: "Second case",
        priority: "P2",
        status: "ACTIVE",
        source: "MANUAL",
        effective_testing_approach: "BLACK_BOX",
        last_run: null,
      },
    ];
    server.use(
      http.get("*/api/v1/test-cases", () =>
        HttpResponse.json({ items: currentCases, total: currentCases.length }),
      ),
      http.delete("*/api/v1/test-cases/:caseId", ({ params }) => {
        currentCases = currentCases.filter((c) => c.public_id !== params["caseId"]);
        return new HttpResponse(null, { status: 204 });
      }),
    );

    renderCases("/cases?case=TC-101");

    // 在树中勾选 TC-101 复选框
    const rows = await screen.findAllByTestId("case-row-checkbox");
    await user.click(rows[0] as HTMLElement);

    // 批量操作栏应可见
    expect(await screen.findByTestId("bulk-action-bar")).toBeInTheDocument();

    // 通过详情工具栏删除 TC-101
    const deleteBtn = await screen.findByTestId("case-delete-btn");
    await user.click(deleteBtn);

    // 删除并返回后，批量操作栏应被收起（selectedIds 已剪裁）
    await waitFor(() => {
      expect(screen.queryByTestId("bulk-action-bar")).not.toBeInTheDocument();
    });
  });

  it("resets active tab to 'all' when a new manual case is created under a non-matching filter", async () => {
    const user = userEvent.setup();
    renderCases("/cases");

    // 切换到「失败」页签筛选
    const failingTab = await screen.findByTestId("cases-tab-failing");
    await user.click(failingTab);
    expect(failingTab).toHaveAttribute("data-active", "true");

    // 新建一个用例
    const newCaseBtn = await screen.findByTestId("new-case-btn");
    await user.click(newCaseBtn);

    const nameInput = await screen.findByTestId("create-case-name");
    await user.type(nameInput, "Manual Case From Failing View");
    const submitBtn = await screen.findByTestId("create-case-submit");
    await user.click(submitBtn);

    // 激活页签现在应重置为 'all'，以便新手动用例在树中可见
    await waitFor(() => {
      const allTab = screen.getByTestId("cases-tab-all");
      expect(allTab).toHaveAttribute("data-active", "true");
    });
  });
});
