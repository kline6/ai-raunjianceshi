import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { CaseList } from "@/components/runs/CaseList";
import type { CaseGroup } from "@/components/runs/case-grouping";

function makeGroup(overrides: Partial<CaseGroup> = {}): CaseGroup {
  return {
    caseId: "tc_1",
    casePublicId: "TC-101",
    caseName: "Login Flow",
    steps: [],
    total: 3,
    passed: 3,
    failed: 0,
    rollup: "pass",
    durationMs: 1000,
    kind: "frontend",
    firstFailure: null,
    ...overrides,
  };
}

describe("<CaseList>", () => {
  it("renders empty state when there are no test cases", () => {
    render(<CaseList groups={[]} selectedCaseId={null} onSelectCase={vi.fn()} />);
    expect(screen.getByTestId("case-list-empty")).toBeInTheDocument();
  });

  it("does not show filter pills when all test cases passed", () => {
    const groups: CaseGroup[] = [
      makeGroup({ caseId: "tc_1", casePublicId: "TC-101", rollup: "pass" }),
      makeGroup({ caseId: "tc_2", casePublicId: "TC-102", rollup: "pass" }),
    ];

    render(<CaseList groups={groups} selectedCaseId="tc_1" onSelectCase={vi.fn()} />);
    expect(screen.queryByTestId("case-list-filters")).not.toBeInTheDocument();
    expect(screen.getAllByTestId("case-row")).toHaveLength(2);
  });

  it("shows filter pills and filters to failed cases when clicked", async () => {
    const user = userEvent.setup();
    const groups: CaseGroup[] = [
      makeGroup({ caseId: "tc_1", casePublicId: "TC-101", caseName: "Passed Auth", rollup: "pass" }),
      makeGroup({ caseId: "tc_2", casePublicId: "TC-102", caseName: "Failed Payment", rollup: "fail", failed: 1 }),
      makeGroup({ caseId: "tc_3", casePublicId: "TC-103", caseName: "Aborted Review", rollup: "aborted" }),
    ];

    render(<CaseList groups={groups} selectedCaseId="tc_1" onSelectCase={vi.fn()} />);

    expect(screen.getByTestId("case-list-filters")).toBeInTheDocument();
    expect(screen.getByTestId("case-filter-all")).toHaveTextContent("全部 (3)");
    expect(screen.getByTestId("case-filter-failed")).toHaveTextContent("失败 (2)");

    // 初始：所有行可见
    expect(screen.getAllByTestId("case-row")).toHaveLength(3);

    // 仅筛选失败项
    await user.click(screen.getByTestId("case-filter-failed"));
    const failedRows = screen.getAllByTestId("case-row");
    expect(failedRows).toHaveLength(2);
    expect(screen.queryByText("Passed Auth")).not.toBeInTheDocument();
    expect(screen.getByText("Failed Payment")).toBeInTheDocument();
    expect(screen.getByText("Aborted Review")).toBeInTheDocument();

    // 切回全部
    await user.click(screen.getByTestId("case-filter-all"));
    expect(screen.getAllByTestId("case-row")).toHaveLength(3);
  });

  it("renders aborted count in subtitle when a case fails with unexecuted steps", () => {
    const groups: CaseGroup[] = [
      makeGroup({
        caseId: "tc_fail",
        casePublicId: "TC-102",
        caseName: "Payment flow",
        total: 8,
        passed: 1,
        failed: 1,
        rollup: "fail",
      }),
    ];

    render(<CaseList groups={groups} selectedCaseId="tc_fail" onSelectCase={vi.fn()} />);

    expect(screen.getByTestId("case-row-counts")).toHaveTextContent(
      "8 个步骤 · 1 通过 · 1 失败 · 6 已中止",
    );
  });

  it("automatically resets filter to 'all' when switching to groups with 0 failures", async () => {
    const user = userEvent.setup();
    const failingGroups: CaseGroup[] = [
      makeGroup({ caseId: "tc_1", casePublicId: "TC-101", caseName: "Passing", rollup: "pass" }),
      makeGroup({ caseId: "tc_2", casePublicId: "TC-102", caseName: "Failing", rollup: "fail", failed: 1 }),
    ];

    const { rerender } = render(
      <CaseList groups={failingGroups} selectedCaseId="tc_1" onSelectCase={vi.fn()} />,
    );

    // 仅筛选失败项
    await user.click(screen.getByTestId("case-filter-failed"));
    expect(screen.getAllByTestId("case-row")).toHaveLength(1);

    // 切换到全部通过的执行
    const passingGroups: CaseGroup[] = [
      makeGroup({ caseId: "tc_3", casePublicId: "TC-103", caseName: "Run B Case 1", rollup: "pass" }),
      makeGroup({ caseId: "tc_4", casePublicId: "TC-104", caseName: "Run B Case 2", rollup: "pass" }),
    ];
    rerender(
      <CaseList groups={passingGroups} selectedCaseId="tc_3" onSelectCase={vi.fn()} />,
    );

    // 筛选器已隐藏，且两个用例都可见（筛选已重置为 'all'）
    expect(screen.queryByTestId("case-list-filters")).not.toBeInTheDocument();
    expect(screen.getAllByTestId("case-row")).toHaveLength(2);
    expect(screen.getByText("Run B Case 1")).toBeInTheDocument();
    expect(screen.getByText("Run B Case 2")).toBeInTheDocument();
  });

  it("filters test cases in real-time by search query (id and name) and supports clearing", async () => {
    const user = userEvent.setup();
    const groups: CaseGroup[] = [
      makeGroup({ caseId: "tc_1", casePublicId: "TC-1001", caseName: "Login Authentication" }),
      makeGroup({ caseId: "tc_2", casePublicId: "TC-1002", caseName: "File Upload Flow" }),
      makeGroup({ caseId: "tc_3", casePublicId: "TC-2001", caseName: "Checkout Payment" }),
    ];

    render(<CaseList groups={groups} selectedCaseId="tc_1" onSelectCase={vi.fn()} />);

    const searchInput = screen.getByTestId("case-list-search-input");
    expect(searchInput).toBeInTheDocument();
    expect(screen.getAllByTestId("case-row")).toHaveLength(3);

    // 按 public ID 搜索
    await user.type(searchInput, "2001");
    expect(screen.getAllByTestId("case-row")).toHaveLength(1);
    expect(screen.getByText("Checkout Payment")).toBeInTheDocument();
    expect(screen.queryByText("Login Authentication")).not.toBeInTheDocument();

    // 通过清除按钮清除搜索
    const clearBtn = screen.getByTestId("case-list-search-clear");
    await user.click(clearBtn);
    expect(screen.getAllByTestId("case-row")).toHaveLength(3);

    // 按用例名称搜索
    await user.type(searchInput, "upload");
    expect(screen.getAllByTestId("case-row")).toHaveLength(1);
    expect(screen.getByText("File Upload Flow")).toBeInTheDocument();

    // 搜索无匹配结果
    await user.clear(searchInput);
    await user.type(searchInput, "nonexistent-xyz");
    expect(screen.queryAllByTestId("case-row")).toHaveLength(0);
    expect(screen.getByTestId("case-list-no-search-results")).toHaveTextContent(
      /没有匹配 .nonexistent-xyz. 的测试用例/,
    );
  });

  it("renders active step as 'running' and remaining unexecuted steps as 'queued' during live runs", () => {
    const runningGroups: CaseGroup[] = [
      makeGroup({
        caseId: "tc_live",
        casePublicId: "TC-201",
        caseName: "Live In-Progress Case",
        total: 4,
        passed: 1,
        failed: 0,
        rollup: "running",
      }),
    ];

    render(
      <CaseList
        groups={runningGroups}
        selectedCaseId="tc_live"
        onSelectCase={vi.fn()}
        runStatus="RUNNING"
      />,
    );

    const counts = screen.getByTestId("case-row-counts");
    expect(counts).toHaveTextContent("4 个步骤 · 1 通过 · 1 运行中 · 2 排队中");
    expect(counts).not.toHaveTextContent("已跳过");
  });

  it("renders running case with 0 passed steps as '1 running · N queued'", () => {
    const startingGroups: CaseGroup[] = [
      makeGroup({
        caseId: "tc_starting",
        casePublicId: "TC-203",
        caseName: "Starting Case",
        total: 3,
        passed: 0,
        failed: 0,
        rollup: "running",
      }),
    ];

    render(
      <CaseList
        groups={startingGroups}
        selectedCaseId="tc_starting"
        onSelectCase={vi.fn()}
        runStatus="RUNNING"
      />,
    );

    const counts = screen.getByTestId("case-row-counts");
    expect(counts).toHaveTextContent("3 个步骤 · 1 运行中 · 2 排队中");
    expect(counts).not.toHaveTextContent("已跳过");
  });

  it("renders pending cases with 0 executed steps as 'Queued' during live runs", () => {
    const queuedGroups: CaseGroup[] = [
      makeGroup({
        caseId: "tc_queued",
        casePublicId: "TC-202",
        caseName: "Queued Waiting Case",
        total: 5,
        passed: 0,
        failed: 0,
        rollup: "queued",
      }),
    ];

    render(
      <CaseList
        groups={queuedGroups}
        selectedCaseId="tc_queued"
        onSelectCase={vi.fn()}
        runStatus="RUNNING"
      />,
    );

    const counts = screen.getByTestId("case-row-counts");
    expect(counts).toHaveTextContent("5 个步骤 · 排队中");
    expect(counts).not.toHaveTextContent("已跳过");
  });
});

