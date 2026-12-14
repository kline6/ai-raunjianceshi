import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { RerunSelectionDialog } from "@/components/runs/RerunSelectionDialog";
import type { CaseGroup } from "@/components/runs/case-grouping";

function makeGroup(overrides: Partial<CaseGroup> = {}): CaseGroup {
  return {
    caseId: "tc_1",
    casePublicId: "TC-101",
    caseName: "Login with valid credentials",
    steps: [],
    total: 3,
    passed: 3,
    failed: 0,
    rollup: "pass",
    durationMs: 1200,
    kind: "frontend",
    firstFailure: null,
    ...overrides,
  };
}

describe("<RerunSelectionDialog>", () => {
  it("defaults to selecting failed cases only when failures exist", () => {
    const groups: CaseGroup[] = [
      makeGroup({ caseId: "tc_1", casePublicId: "TC-101", rollup: "pass" }),
      makeGroup({ caseId: "tc_2", casePublicId: "TC-102", rollup: "fail", failed: 1 }),
    ];

    render(
      <RerunSelectionDialog
        open={true}
        onOpenChange={vi.fn()}
        runPublicId="RUN-1001"
        groups={groups}
        onConfirm={vi.fn()}
        isPending={false}
      />,
    );

    expect(screen.getByTestId("rerun-selection-dialog")).toBeInTheDocument();
    expect(screen.getByTestId("checkbox-case-tc_1")).not.toBeChecked();
    expect(screen.getByTestId("checkbox-case-tc_2")).toBeChecked();

    const submitBtn = screen.getByTestId("rerun-dialog-submit");
    expect(submitBtn).toHaveTextContent(/运行选中的 1 个测试用例/);
    expect(screen.getByTestId("execution-settings-container")).toBeInTheDocument();
    expect(screen.getByTestId("execution-settings-summary")).toHaveTextContent("无头 • 仅失败时");
  });

  it("defaults to selecting all cases when all passed", () => {
    const groups: CaseGroup[] = [
      makeGroup({ caseId: "tc_1", casePublicId: "TC-101", rollup: "pass" }),
      makeGroup({ caseId: "tc_2", casePublicId: "TC-102", rollup: "pass" }),
    ];

    render(
      <RerunSelectionDialog
        open={true}
        onOpenChange={vi.fn()}
        runPublicId="RUN-1002"
        groups={groups}
        onConfirm={vi.fn()}
        isPending={false}
      />,
    );

    expect(screen.getByTestId("checkbox-case-tc_1")).toBeChecked();
    expect(screen.getByTestId("checkbox-case-tc_2")).toBeChecked();

    const submitBtn = screen.getByTestId("rerun-dialog-submit");
    expect(submitBtn).toHaveTextContent(/运行全部（2）个用例/);
  });

  it("switches presets correctly between failed only, all cases, and clear", async () => {
    const user = userEvent.setup();
    const groups: CaseGroup[] = [
      makeGroup({ caseId: "tc_1", casePublicId: "TC-101", rollup: "pass" }),
      makeGroup({ caseId: "tc_2", casePublicId: "TC-102", rollup: "fail", failed: 1 }),
    ];

    render(
      <RerunSelectionDialog
        open={true}
        onOpenChange={vi.fn()}
        runPublicId="RUN-1001"
        groups={groups}
        onConfirm={vi.fn()}
        isPending={false}
      />,
    );

    // 初始：仅失败
    expect(screen.getByTestId("checkbox-case-tc_1")).not.toBeChecked();
    expect(screen.getByTestId("checkbox-case-tc_2")).toBeChecked();

    // 点击「全部用例 (2)」
    await user.click(screen.getByTestId("preset-select-all"));
    expect(screen.getByTestId("checkbox-case-tc_1")).toBeChecked();
    expect(screen.getByTestId("checkbox-case-tc_2")).toBeChecked();
    expect(screen.getByTestId("rerun-dialog-submit")).toHaveTextContent(/运行全部（2）个用例/);

    // 点击「清除」
    await user.click(screen.getByTestId("preset-clear-all"));
    expect(screen.getByTestId("checkbox-case-tc_1")).not.toBeChecked();
    expect(screen.getByTestId("checkbox-case-tc_2")).not.toBeChecked();
    expect(screen.getByTestId("rerun-dialog-submit")).toBeDisabled();

    // 点击「仅失败 (1)」
    await user.click(screen.getByTestId("preset-failed-only"));
    expect(screen.getByTestId("checkbox-case-tc_1")).not.toBeChecked();
    expect(screen.getByTestId("checkbox-case-tc_2")).toBeChecked();
  });

  it("submits selected case IDs and default execution settings on confirm", async () => {
    const user = userEvent.setup();
    const onConfirm = vi.fn();
    const groups: CaseGroup[] = [
      makeGroup({ caseId: "tc_1", casePublicId: "TC-101", rollup: "pass" }),
      makeGroup({ caseId: "tc_2", casePublicId: "TC-102", rollup: "pass" }),
    ];

    render(
      <RerunSelectionDialog
        open={true}
        onOpenChange={vi.fn()}
        runPublicId="RUN-1001"
        groups={groups}
        onConfirm={onConfirm}
        isPending={false}
      />,
    );

    // 取消勾选 tc_1
    await user.click(screen.getByTestId("checkbox-case-tc_1"));
    await user.click(screen.getByTestId("rerun-dialog-submit"));

    expect(onConfirm).toHaveBeenCalledTimes(1);
    expect(onConfirm).toHaveBeenCalledWith(["tc_2"], {
      headless: true,
      screenshot: "only-on-failure",
      video: "off",
      videoQuality: "1080p",
      highlightSteps: false,
      cleanSessionBetweenCases: true,
      preventSleep: false,
    });
  });

  it("inherits initialSettings from previous run and allows customizing before confirm", async () => {
    const user = userEvent.setup();
    const onConfirm = vi.fn();
    const groups: CaseGroup[] = [
      makeGroup({ caseId: "tc_1", casePublicId: "TC-101", rollup: "fail" }),
    ];

    render(
      <RerunSelectionDialog
        open={true}
        onOpenChange={vi.fn()}
        runPublicId="RUN-1001"
        groups={groups}
        onConfirm={onConfirm}
        isPending={false}
        initialSettings={{
          headless: false,
          screenshot: "on",
          highlightSteps: true,
        }}
      />,
    );

    // 在摘要中展示继承来的设置
    expect(screen.getByTestId("execution-settings-summary")).toHaveTextContent(
      "有头 • 每个步骤 • 高亮",
    );

    // 展开设置并把截图改回「仅失败时」
    await user.click(screen.getByTestId("toggle-execution-settings"));
    const screenshotSelect = screen.getByTestId("config-screenshot-select");
    await user.selectOptions(screenshotSelect, "only-on-failure");

    await user.click(screen.getByTestId("rerun-dialog-submit"));
    expect(onConfirm).toHaveBeenCalledWith(["tc_1"], {
      headless: false,
      screenshot: "only-on-failure",
      video: "off",
      videoQuality: "1080p",
      highlightSteps: true,
      cleanSessionBetweenCases: true,
      preventSleep: false,
    });
  });

  it("handles soft-deleted cases safely by disabling their selection", async () => {
    const user = userEvent.setup();
    const groups: CaseGroup[] = [
      makeGroup({ caseId: "tc_1", casePublicId: "TC-101", rollup: "pass" }),
      makeGroup({
        caseId: "tc_del",
        casePublicId: "TC-999",
        caseName: "Old removed test",
        rollup: "fail",
        isDeleted: true,
      }),
    ];

    render(
      <RerunSelectionDialog
        open={true}
        onOpenChange={vi.fn()}
        runPublicId="RUN-1001"
        groups={groups}
        onConfirm={vi.fn()}
        isPending={false}
      />,
    );

    expect(screen.getByTestId("rerun-case-deleted-badge")).toBeInTheDocument();
    const deletedCheckbox = screen.getByTestId("checkbox-case-tc_del");
    expect(deletedCheckbox).toBeDisabled();
    expect(deletedCheckbox).not.toBeChecked();

    // 预设只统计活动用例
    expect(screen.getByTestId("preset-select-all")).toHaveTextContent("全部用例（1）");
    await user.click(screen.getByTestId("preset-select-all"));
    expect(deletedCheckbox).not.toBeChecked();
  });

  it("allows rerun full suite when groups is empty", async () => {
    const user = userEvent.setup();
    const onConfirm = vi.fn();

    render(
      <RerunSelectionDialog
        open={true}
        onOpenChange={vi.fn()}
        runPublicId="RUN-1003"
        groups={[]}
        onConfirm={onConfirm}
        isPending={false}
      />,
    );

    expect(screen.getByTestId("rerun-no-cases")).toHaveTextContent(
      /本次执行没有记录到单个测试用例/,
    );
    expect(screen.queryByTestId("rerun-presets")).not.toBeInTheDocument();

    const submitBtn = screen.getByTestId("rerun-dialog-submit");
    expect(submitBtn).not.toBeDisabled();
    expect(submitBtn).toHaveTextContent(/重跑完整测试集/);

    await user.click(submitBtn);
    expect(onConfirm).toHaveBeenCalledWith([], expect.any(Object));
  });
});
