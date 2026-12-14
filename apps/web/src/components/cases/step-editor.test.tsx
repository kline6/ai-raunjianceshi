/**
 * step-editor.test.tsx
 * M1-12：步骤编辑器 UI —— TDD 优先的测试套件
 *
 * 测试覆盖：
 *  1. 已有步骤只读渲染
 *  2.「+ 新步骤」按钮调用 POST /test-cases/:id/steps
 *  3. 行内字段编辑（action、code、mcp_provider、target_kind）
 *  4.「移除」按钮触发 PATCH /test-cases/:id/steps（整体替换）
 *  5. 乐观 UI：出错时回滚
 *  6.「保存」按钮通过 PATCH /test-cases/:id/steps 提交行内编辑
 */

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import React, { useCallback, useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { server } from "@/mocks/server";
import { ZERO_CAPS, resetCaps, setCaps } from "@/test/capabilities";

import { StepEditor } from "./StepEditor";
import type { DraftStep } from "./StepEditor";

// ---------------------------------------------------------------------------
// 有状态的测试包装器 —— 让编辑器用更新后的步骤重渲染，以便
// 受控输入能反映最新值。
// ---------------------------------------------------------------------------
function StepEditorStateful({
  initial,
  onCapture,
}: {
  initial: DraftStep[];
  onCapture: (steps: DraftStep[]) => void;
}): React.ReactElement {
  const [steps, setSteps] = useState<DraftStep[]>(initial);
  const handleChange = useCallback(
    (next: DraftStep[]) => {
      setSteps(next);
      onCapture(next);
    },
    [onCapture],
  );
  return <StepEditor caseId={CASE_ID} steps={steps} onStepsChange={handleChange} />;
}

const CASE_ID = "TC-101";

const STEP_1: DraftStep = {
  id: "stp_01",
  order: 1,
  action: "Navigate to /checkout",
  expected: "Checkout page loads",
  code: null,
  mcp_provider: "playwright-mcp",
  target_kind: "FE_WEB",
};

const STEP_2: DraftStep = {
  id: "stp_02",
  order: 2,
  action: "Enter expired card",
  expected: "Form shows error",
  code: "await page.fill('#card', '4000000000000002')",
  mcp_provider: "playwright-mcp",
  target_kind: "FE_WEB",
};

const FULL_CASE_RESPONSE = {
  id: `case_${CASE_ID}`,
  public_id: CASE_ID,
  name: "Checkout flow",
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
      id: "stp_01",
      case_id: `case_${CASE_ID}`,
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
      case_id: `case_${CASE_ID}`,
      order: 2,
      action: "Enter expired card",
      expected: "Form shows error",
      executable: true,
      mcp_provider: "playwright-mcp",
      target_kind: "FE_WEB",
      code: "await page.fill('#card', '4000000000000002')",
      data: null,
    },
  ],
  created_at: "2026-05-01T08:00:00Z",
  updated_at: "2026-05-25T14:30:00Z",
};

function renderEditor(
  steps: DraftStep[] = [STEP_1, STEP_2],
  onStepsChange: (steps: DraftStep[]) => void = vi.fn(),
) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });

  render(
    <QueryClientProvider client={queryClient}>
      <StepEditor
        caseId={CASE_ID}
        steps={steps}
        onStepsChange={onStepsChange}
      />
    </QueryClientProvider>,
  );

  return { queryClient, onStepsChange };
}

describe("StepEditor", () => {
  beforeEach(() => {
    setCaps(ZERO_CAPS);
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

  // --------------------------------------------------------------------------
  // AC-1：已有步骤只读渲染
  // --------------------------------------------------------------------------
  it("renders existing steps in editable rows", () => {
    renderEditor();
    const rows = screen.getAllByTestId("step-row");
    expect(rows).toHaveLength(2);
    // 输入框中可见第一个步骤的动作
    const firstRow = rows[0] as HTMLElement;
    const actionInput = within(firstRow).getByTestId("step-action-input");
    expect(actionInput).toHaveValue("Navigate to /checkout");
  });

  it("shows code textarea when step has code", () => {
    renderEditor();
    const rows = screen.getAllByTestId("step-row");
    const secondRow = rows[1] as HTMLElement;
    const codeInput = within(secondRow).getByTestId("step-code-input");
    expect(codeInput).toHaveValue("await page.fill('#card', '4000000000000002')");
  });

  it("shows + New step button", () => {
    renderEditor();
    expect(screen.getByTestId("step-add-btn")).toBeInTheDocument();
  });

  // --------------------------------------------------------------------------
  // AC-2：「+ 新步骤」追加一行客户端草稿（不发 POST）——
  // 草稿由「保存步骤」持久化（PATCH 批量替换）。
  it("clicking + New step appends a local draft row without POST", async () => {
    const user = userEvent.setup();
    let postCalled = false;

    server.use(
      http.post("*/api/v1/test-cases/:caseId/steps", () => {
        postCalled = true;
        return HttpResponse.json({ detail: "should not be called" }, { status: 500 });
      }),
    );

    const captured: DraftStep[][] = [];
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <StepEditorStateful initial={[STEP_1, STEP_2]} onCapture={(s) => captured.push(s)} />
      </QueryClientProvider>,
    );

    await user.click(screen.getByTestId("step-add-btn"));

    // 第三条草稿行立即出现，并标记为未持久化。
    expect(screen.getAllByTestId("step-row")).toHaveLength(3);
    expect(postCalled).toBe(false);
    const last = captured.at(-1) ?? [];
    expect(last[2]?.id.startsWith("__new__")).toBe(true);
    expect(last[2]?.action).toBe("");
  });

  // --------------------------------------------------------------------------
  // AC-3：行内字段编辑更新本地状态
  // --------------------------------------------------------------------------
  it("editing action field calls onStepsChange with updated value", async () => {
    const user = userEvent.setup();
    // 使用有状态的包装器，使受控输入能正确重渲染
    const received: DraftStep[][] = [];
    const onStepsChange = (steps: DraftStep[]): void => {
      received.push(steps);
    };
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });

    const { rerender } = render(
      <QueryClientProvider client={queryClient}>
        <StepEditorStateful initial={[STEP_1]} onCapture={onStepsChange} />
      </QueryClientProvider>,
    );
    void rerender; // 我们只需要有状态的包装器

    const rows = screen.getAllByTestId("step-row");
    const actionInput = within(rows[0] as HTMLElement).getByTestId("step-action-input");

    // 输入单个字符的修改，以检查 onStepsChange 被调用
    await user.type(actionInput, "X");

    await waitFor(() => {
      expect(received.length).toBeGreaterThan(0);
      const last = received[received.length - 1];
      expect(last?.[0]?.action).toContain("X");
    });
  });

  it("changing target_kind select calls onStepsChange", async () => {
    const user = userEvent.setup();
    const onStepsChange: (steps: DraftStep[]) => void = vi.fn();
    renderEditor([STEP_1], onStepsChange);

    const rows = screen.getAllByTestId("step-row");
    const select = within(rows[0] as HTMLElement).getByTestId("step-target-kind-select");

    await user.selectOptions(select, "BE_REST");

    await waitFor(() => {
      expect(onStepsChange).toHaveBeenCalled();
      const calls = (onStepsChange as ReturnType<typeof vi.fn>).mock.calls as [DraftStep[]][];
      const lastCall = calls[calls.length - 1];
      expect(lastCall?.[0]?.[0]?.target_kind).toBe("BE_REST");
    });
  });

  // --------------------------------------------------------------------------
  // AC-4：移除按钮触发 PATCH /test-cases/:id/steps
  // --------------------------------------------------------------------------
  it("clicking Remove calls PATCH with remaining steps", async () => {
    const user = userEvent.setup();
    let patchBody: unknown = null;

    server.use(
      http.patch("*/api/v1/test-cases/:caseId/steps", async ({ request }) => {
        patchBody = await request.json();
        return HttpResponse.json({
          ...FULL_CASE_RESPONSE,
          steps: [FULL_CASE_RESPONSE.steps[1]],
        });
      }),
    );

    const onStepsChange: (steps: DraftStep[]) => void = vi.fn();
    renderEditor([STEP_1, STEP_2], onStepsChange);

    const rows = screen.getAllByTestId("step-row");
    const removeBtn = within(rows[0] as HTMLElement).getByTestId("step-remove-btn");
    await user.click(removeBtn);

    await waitFor(() => {
      expect(patchBody).toBeDefined();
      const body = patchBody as { steps: unknown[] };
      // 只剩一个步骤（STEP_2）
      expect(body.steps).toHaveLength(1);
    });
  });

  it("clicking Remove on a client-side draft does not call PATCH", async () => {
    const user = userEvent.setup();
    let patchCalled = false;

    server.use(
      http.patch("*/api/v1/test-cases/:caseId/steps", () => {
        patchCalled = true;
        return HttpResponse.json(FULL_CASE_RESPONSE);
      }),
    );

    const onStepsChange = vi.fn();
    const draftStep: DraftStep = {
      id: "__new__draft_123",
      order: 2,
      action: "New unpersisted step",
      expected: "",
      code: null,
      mcp_provider: "playwright-mcp",
      target_kind: "FE_WEB",
    };
    renderEditor([STEP_2, draftStep], onStepsChange);

    const rows = screen.getAllByTestId("step-row");
    const removeBtn = within(rows[1] as HTMLElement).getByTestId("step-remove-btn");
    await user.click(removeBtn);

    expect(onStepsChange).toHaveBeenCalledWith([{ ...STEP_2, order: 1 }]);
    expect(patchCalled).toBe(false);
  });

  it("clicking Remove syncs remaining action-only steps", async () => {
    const user = userEvent.setup();
    let patchCalled = false;

    server.use(
      http.patch("*/api/v1/test-cases/:caseId/steps", () => {
        patchCalled = true;
        return HttpResponse.json(FULL_CASE_RESPONSE);
      }),
    );

    const onStepsChange = vi.fn();
    const step3: DraftStep = {
      id: "stp_03",
      order: 3,
      action: "Third step",
      expected: "Third ok",
      code: "await page.click('#third')",
      mcp_provider: "playwright-mcp",
      target_kind: "FE_WEB",
    };
    renderEditor([STEP_2, STEP_1, step3], onStepsChange);

    // 点击步骤 3 上的移除
    const rows = screen.getAllByTestId("step-row");
    const removeBtn = within(rows[2] as HTMLElement).getByTestId("step-remove-btn");
    await user.click(removeBtn);

    // step3 被移除，剩下的纯 action 步骤仍然有效。
    expect(onStepsChange).toHaveBeenCalledWith([
      { ...STEP_2, order: 1 },
      { ...STEP_1, order: 2 },
    ]);
    expect(patchCalled).toBe(true);
  });

  // --------------------------------------------------------------------------
  // AC-5：保存按钮通过 PATCH /test-cases/:id/steps 提交
  // --------------------------------------------------------------------------
  it("Save button calls PATCH /test-cases/:id/steps with all steps", async () => {
    const user = userEvent.setup();
    let patchCalled = false;

    server.use(
      http.patch("*/api/v1/test-cases/:caseId/steps", async () => {
        patchCalled = true;
        return HttpResponse.json(FULL_CASE_RESPONSE);
      }),
    );

    renderEditor([STEP_1, STEP_2]);

    const saveBtn = screen.getByTestId("step-save-btn");
    await user.click(saveBtn);

    await waitFor(() => {
      expect(patchCalled).toBe(true);
    });
  });

  it("修改预期后保存并接收服务端步骤时保留结构化断言和显式空值", async () => {
    const user = userEvent.setup();
    const data = { total: 71487.6, unit: "万吨", seasons: [14974.6, 2851.3, 53661.7] };
    const initial = [{ ...STEP_1, data }, { ...STEP_2, data: null }];
    const edits: DraftStep[][] = [];
    const received: unknown[] = [];
    server.use(
      http.patch("*/api/v1/test-cases/:caseId/steps", async ({ request }) => {
        received.push(await request.json());
        return HttpResponse.json({
          ...FULL_CASE_RESPONSE,
          steps: initial.map((s) => ({ ...s, id: "saved-" + s.id })),
        });
      }),
    );
    render(
      <QueryClientProvider client={new QueryClient()}>
        <StepEditorStateful initial={initial} onCapture={(steps) => edits.push(steps)} />
      </QueryClientProvider>,
    );

    const input = screen.getAllByTestId("step-expected-input")[0]!;
    await user.clear(input);
    await user.type(input, "71487.6");
    await user.click(screen.getByTestId("step-save-btn"));
    await waitFor(() => expect(edits.at(-1)?.[0]?.id).toBe("saved-stp_01"));
    expect(received[0]).toMatchObject({ steps: [{ expected: "71487.6", data }, { data: null }] });
    expect(edits.at(-1)).toMatchObject([{ data }, { data: null }]);
  });

  it("Save button shows saving state while PATCH in flight", async () => {
    const user = userEvent.setup();

    server.use(
      http.patch("*/api/v1/test-cases/:caseId/steps", async () => {
        await new Promise((r) => setTimeout(r, 100));
        return HttpResponse.json(FULL_CASE_RESPONSE);
      }),
    );

    renderEditor([STEP_1, STEP_2]);

    const saveBtn = screen.getByTestId("step-save-btn");
    await user.click(saveBtn);

    // 在途期间按钮应禁用
    expect(saveBtn).toBeDisabled();

    await waitFor(() => {
      expect(saveBtn).not.toBeDisabled();
    }, { timeout: 3000 });
  });

  // --------------------------------------------------------------------------
  // AC-5：出错时乐观回滚
  // --------------------------------------------------------------------------
  it("shows error message when PATCH fails", async () => {
    const user = userEvent.setup();

    server.use(
      http.patch("*/api/v1/test-cases/:caseId/steps", () => {
        return HttpResponse.json(
          { code: "VALIDATION_ERROR", message: "Step requires code in ZERO tier" },
          { status: 422 },
        );
      }),
    );

    renderEditor([STEP_1, STEP_2]);
    const saveBtn = screen.getByTestId("step-save-btn");
    await user.click(saveBtn);

    expect(
      await screen.findByTestId("step-editor-error", undefined, { timeout: 3000 }),
    ).toBeInTheDocument();
  });

  it("renders an optional code placeholder", () => {
    renderEditor([STEP_1]);
    const codeInput = screen.getByTestId("step-code-input");
    expect(codeInput).toHaveAttribute("placeholder", "// 可选：MCP 步骤代码");
  });

  it("validates empty step action on Save and shows inline error without calling PATCH", async () => {
    const user = userEvent.setup();
    let patchCalled = false;

    server.use(
      http.patch("*/api/v1/test-cases/:caseId/steps", () => {
        patchCalled = true;
        return HttpResponse.json(FULL_CASE_RESPONSE);
      }),
    );

    renderEditor([{ ...STEP_1, action: "   ", code: null }]);
    const saveBtn = screen.getByTestId("step-save-btn");
    await user.click(saveBtn);

    expect(patchCalled).toBe(false);
    expect(screen.getByTestId("step-editor-error")).toBeInTheDocument();
    expect(screen.getByText(/步骤 #1 的动作不能为空/)).toBeInTheDocument();
  });

  // --------------------------------------------------------------------------
  // 边界：步骤列表为空时只显示添加按钮
  // --------------------------------------------------------------------------
  it("renders empty state with add button when no steps", () => {
    renderEditor([]);
    expect(screen.getByTestId("step-add-btn")).toBeInTheDocument();
    expect(screen.queryAllByTestId("step-row")).toHaveLength(0);
  });
});
