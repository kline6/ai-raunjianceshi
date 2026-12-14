import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { StepTable } from "@/components/runs/StepTable";
import type { components } from "@/lib/api-types";

type RunStepPublic = components["schemas"]["RunStepPublic"];

function step(overrides: Partial<RunStepPublic> = {}): RunStepPublic {
  return {
    id: "rs_01",
    run_id: "run_1",
    case_id: "tc_1",
    case_public_id: "TC-1004",
    step_order: 0,
    outcome: "PASS",
    ...overrides,
  } as RunStepPublic;
}

describe("<StepTable>", () => {
  it("shows what a step's tool returned", () => {
    // 诊断类步骤（事件录制、树结构转储）会携带它的整个
    // 写进 stdout 的答案，因此只渲染错误的表格会让一个通过的
    // 步骤看起来什么也没做。
    render(<StepTable steps={[step({ stdout: '{"events": [{"result": "Ignored"}]}' })]} />);

    expect(screen.getByTestId("step-output")).toBeInTheDocument();
    expect(screen.getByText(/"result": "Ignored"/)).toBeInTheDocument();
  });

  it("renders no output block when the step returned nothing", () => {
    render(<StepTable steps={[step()]} />);
    expect(screen.queryByTestId("step-output")).not.toBeInTheDocument();
  });

  it("encapsulates step numbers to 1-indexed relative position per case", () => {
    // 该步骤的全局 step_order 是 42（来自执行中更早的用例），但在
    // 本例中它应渲染相对索引 1。
    render(
      <StepTable
        steps={[
          step({ id: "s1", step_order: 42, type: "action" }),
          step({ id: "s2", step_order: 43, type: "assertion" }),
        ]}
      />,
    );

    const rows = screen.getAllByTestId("step-row");
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent("1");
    expect(rows[0]).toHaveTextContent("action · 步骤 1");
    expect(rows[1]).toHaveTextContent("2");
    expect(rows[1]).toHaveTextContent("assertion · 步骤 2");
  });

  it("renders mixed executed and planned unexecuted steps (aborted, queued, running)", () => {
    render(
      <StepTable
        steps={[
          step({ id: "s1", step_order: 0, title: "Click Login", outcome: "PASS", duration_ms: 500 }),
          {
            id: "planned-s2",
            case_id: "tc_1",
            step_order: 1,
            title: "Wait for Dashboard",
            type: "wait",
            outcome: "ABORTED",
            duration_ms: null,
            isPlannedOnly: true,
          },
          {
            id: "planned-s3",
            case_id: "tc_1",
            step_order: 2,
            title: "Assert Header",
            type: "assertion",
            outcome: "QUEUED",
            duration_ms: null,
            isPlannedOnly: true,
          },
        ]}
      />,
    );

    const rows = screen.getAllByTestId("step-row");
    expect(rows).toHaveLength(3);
    expect(rows[0]).toHaveTextContent("PASS");
    expect(rows[0]).toHaveTextContent("500ms");
    expect(rows[1]).toHaveTextContent("Wait for Dashboard");
    expect(rows[1]).toHaveTextContent("ABORTED");
    expect(rows[1]).toHaveTextContent("—");
    expect(rows[2]).toHaveTextContent("Assert Header");
    expect(rows[2]).toHaveTextContent("QUEUED");
  });

  it("renders sanitized error message with environment error indicator for ERROR outcome", () => {
    render(
      <StepTable
        steps={[
          step({
            id: "s1",
            outcome: "ERROR",
            error_message:
              "MCP_TOOL_ERROR: ### Error\nError: Browser is already in use for /Users/test/Library/Caches/chrome, use --isolated to run multiple instances",
          }),
        ]}
      />,
    );

    const errorBlock = screen.getByTestId("step-error-message");
    expect(errorBlock).toBeInTheDocument();
    expect(errorBlock).toHaveTextContent("环境错误");
    expect(errorBlock).toHaveTextContent(
      "Browser is already in use for [browser cache], use --isolated to run multiple instances",
    );
    expect(errorBlock).not.toHaveTextContent("###");
    expect(errorBlock).not.toHaveTextContent("MCP_TOOL_ERROR");
  });

  it("renders explanation callout with Execution Aborted indicator for ABORTED outcome", () => {
    render(
      <StepTable
        steps={[
          {
            id: "planned-s2",
            case_id: "tc_1",
            step_order: 1,
            title: "Wait for Dashboard",
            type: "wait",
            outcome: "ABORTED",
            duration_ms: null,
            error_message: "Step aborted because a prior step in this test case failed.",
            isPlannedOnly: true,
          },
        ]}
      />,
    );

    const callout = screen.getByTestId("step-error-message");
    expect(callout).toBeInTheDocument();
    expect(callout).toHaveTextContent("执行已中止");
    expect(callout).toHaveTextContent(
      "Step aborted because a prior step in this test case failed.",
    );
  });
});

