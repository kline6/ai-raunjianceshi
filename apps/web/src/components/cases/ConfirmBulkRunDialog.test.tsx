import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { ConfirmBulkRunDialog } from "./ConfirmBulkRunDialog";

describe("<ConfirmBulkRunDialog>", () => {
  it("renders with default execution settings collapsed and submits them directly", async () => {
    const user = userEvent.setup();
    const onConfirm = vi.fn();
    const onOpenChange = vi.fn();

    render(
      <ConfirmBulkRunDialog
        open={true}
        onOpenChange={onOpenChange}
        count={3}
        onConfirm={onConfirm}
        isPending={false}
      />,
    );

    expect(screen.getByTestId("bulk-run-confirm-dialog")).toBeInTheDocument();
    expect(screen.getByText("运行所选的 3 条测试用例？")).toBeInTheDocument();
    expect(screen.getByTestId("execution-settings-container")).toBeInTheDocument();
    expect(screen.getByTestId("execution-settings-summary")).toHaveTextContent(
      "无头 • 仅失败时",
    );
    expect(screen.queryByTestId("execution-settings-panel")).not.toBeInTheDocument();

    // 不展开直接以默认值提交
    await user.click(screen.getByTestId("bulk-run-confirm-submit"));
    expect(onConfirm).toHaveBeenCalledWith({
      cleanSessionBetweenCases: true,
      headless: true,
      screenshot: "only-on-failure",
      video: "off",
      videoQuality: "1080p",
      highlightSteps: false,
      preventSleep: false,
    });
  });

  it("customizes execution settings when expanded and submits updated payload", async () => {
    const user = userEvent.setup();
    const onConfirm = vi.fn();

    render(
      <ConfirmBulkRunDialog
        open={true}
        onOpenChange={vi.fn()}
        count={1}
        caseTitle="Login test"
        onConfirm={onConfirm}
        isPending={false}
      />,
    );

    // 展开设置
    await user.click(screen.getByTestId("toggle-execution-settings"));
    expect(screen.getByTestId("execution-settings-panel")).toBeInTheDocument();

    // 截图选择 = 开（每个步骤）
    const screenshotSelect = screen.getByTestId("config-screenshot-select");
    await user.selectOptions(screenshotSelect, "on");

    // 视频选择 = retain-on-failure
    const videoSelect = screen.getByTestId("config-video-select");
    await user.selectOptions(videoSelect, "retain-on-failure");

    // 关闭无头模式（Headed 模式）
    const headlessToggle = screen.getByTestId("config-headless-toggle");
    await user.click(headlessToggle);

    // 打开高亮
    const highlightToggle = screen.getByTestId("config-highlight-toggle");
    await user.click(highlightToggle);

    // 提交
    await user.click(screen.getByTestId("bulk-run-confirm-submit"));
    expect(onConfirm).toHaveBeenCalledWith({
      cleanSessionBetweenCases: true,
      headless: false,
      screenshot: "on",
      video: "retain-on-failure",
      videoQuality: "1080p",
      highlightSteps: true,
      preventSleep: false,
    });
  });


  it("toggles execution settings visibility and pre-populates initialSettings", async () => {
    const user = userEvent.setup();

    render(
      <ConfirmBulkRunDialog
        open={true}
        onOpenChange={vi.fn()}
        count={2}
        onConfirm={vi.fn()}
        isPending={false}
        initialSettings={{
          headless: false,
          screenshot: "on",
          highlightSteps: true,
        }}
      />,
    );

    // 应展示自定义的预填摘要
    expect(screen.getByTestId("execution-settings-summary")).toHaveTextContent(
      "有头 • 每个步骤 • 高亮",
    );

    // 展开面板
    await user.click(screen.getByTestId("toggle-execution-settings"));
    expect(screen.getByTestId("execution-settings-panel")).toBeInTheDocument();

    const headlessToggle = screen.getByTestId("config-headless-toggle") as HTMLInputElement;
    expect(headlessToggle.checked).toBe(false);

    const highlightToggle = screen.getByTestId("config-highlight-toggle") as HTMLInputElement;
    expect(highlightToggle.checked).toBe(true);

    // 折叠面板
    await user.click(screen.getByTestId("toggle-execution-settings"));
    expect(screen.queryByTestId("execution-settings-panel")).not.toBeInTheDocument();
  });
});
