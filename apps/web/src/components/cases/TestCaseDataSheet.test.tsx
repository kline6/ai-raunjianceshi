import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import { TestCaseDataSheet } from "./TestCaseDataSheet";

const mockReplaceStepsMutate = vi.fn().mockResolvedValue({});
vi.mock("@/hooks/use-test-cases", () => ({
  useUpdateTestCase: () => ({
    mutateAsync: vi.fn(),
    isPending: false,
  }),
  useReplaceSteps: () => ({
    mutateAsync: mockReplaceStepsMutate,
    isPending: false,
  }),
}));

const mockCase = {
  id: "c1",
  public_id: "TC-101",
  name: "Login test",
  dataset_schema: ["base_url", "user_role"],
  dataset_rows: [
    {
      id: "r1",
      name: "Admin Role",
      enabled: true,
      values: { base_url: "https://admin.test", user_role: "admin" },
    },
  ],
} as unknown as Parameters<typeof TestCaseDataSheet>[0]["testCase"];

function renderWithClient(ui: React.ReactElement) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(<QueryClientProvider client={queryClient}>{ui}</QueryClientProvider>);
}

describe("<TestCaseDataSheet>", () => {
  it("renders data matrix columns and rows", () => {
    renderWithClient(
      <TestCaseDataSheet
        testCase={mockCase}
        steps={[{ action: "Type {{password}} into #pass" }]}
      />
    );

    expect(screen.getByText("用例内测试数据矩阵（DDT）")).toBeInTheDocument();
    expect(screen.getByText("{{base_url}}")).toBeInTheDocument();
    expect(screen.getByText("{{user_role}}")).toBeInTheDocument();
    // 从步骤自动识别
    expect(screen.getByText("{{password}}")).toBeInTheDocument();
    expect(screen.getByDisplayValue("Admin Role")).toBeInTheDocument();
    expect(screen.getByDisplayValue("https://admin.test")).toBeInTheDocument();
  });

  it("adds a new dataset matrix row on button click", async () => {
    const user = userEvent.setup();
    renderWithClient(
      <TestCaseDataSheet
        testCase={mockCase}
        steps={[]}
      />
    );
    const addBtn = screen.getAllByRole("button", { name: /新增场景/ })[0]!;
    await user.click(addBtn);
    expect(screen.getByDisplayValue("数据集矩阵 #2")).toBeInTheDocument();
  });

  it("renames a variable column, preserves cell values, and auto-updates referencing steps", async () => {
    const user = userEvent.setup();
    const caseWithSteps = {
      ...mockCase,
      steps: [
        {
          id: "step-1",
          order: 1,
          action: "Navigate to {{base_url}}/login",
          expected: "",
          code: JSON.stringify({ tool: "browser_navigate", arguments: { url: "{{base_url}}/login" } }),
        },
      ],
    } as unknown as Parameters<typeof TestCaseDataSheet>[0]["testCase"];

    renderWithClient(
      <TestCaseDataSheet
        testCase={caseWithSteps}
        steps={[]}
        canWrite={true}
      />
    );

    // 找到 base_url 的重命名按钮
    const renameBtn = screen.getByTitle("重命名 base_url 变量");
    await user.click(renameBtn);

    const renameInput = screen.getByDisplayValue("base_url");
    await user.clear(renameInput);
    await user.type(renameInput, "root_domain{enter}");

    expect(screen.getByText("{{root_domain}}")).toBeInTheDocument();
    expect(screen.queryByText("{{base_url}}")).not.toBeInTheDocument();
    expect(screen.getByDisplayValue("https://admin.test")).toBeInTheDocument();

    // 验证自动更新步骤的调用
    expect(mockReplaceStepsMutate).toHaveBeenCalled();
    const firstCall = mockReplaceStepsMutate.mock.calls[0] as [{ steps: Array<{ action: string; code: string }> }] | undefined;
    expect(firstCall?.[0]?.steps?.[0]?.action).toBe("Navigate to {{root_domain}}/login");
    expect(firstCall?.[0]?.steps?.[0]?.code).toContain("{{root_domain}}/login");
  });

  it("重命名仅在预期中引用的列时也保留所有步骤的结构化数据", async () => {
    const user = userEvent.setup();
    const total = { total: 71487.6, nested: { unit: "万吨", precision: 1 } };
    const source = { source: "国家统计局表1", rows: ["夏粮", "早稻", "秋粮"] };
    const steps = [
      { action: "读取表1", expected: "全年产量为 71487.6 万吨", data: total },
      { action: "核对分项", expected: "产量 {{total}} 万吨", data: source },
    ];
    const testCase = {
      ...mockCase,
      dataset_schema: ["total"],
      dataset_rows: [{ id: "r1", name: "全年粮食", values: { total: "71487.6" } }],
      steps,
    } as unknown as Parameters<typeof TestCaseDataSheet>[0]["testCase"];

    renderWithClient(<TestCaseDataSheet testCase={testCase} steps={steps} />);
    await user.click(screen.getByTitle("重命名 total 变量"));
    const input = screen.getByDisplayValue("total");
    await user.clear(input);
    await user.type(input, "harvest{enter}");

    expect(screen.getByDisplayValue("71487.6")).toBeInTheDocument();
    expect(mockReplaceStepsMutate).toHaveBeenLastCalledWith({
      steps: [
        expect.objectContaining({ expected: "全年产量为 71487.6 万吨", data: total }),
        expect.objectContaining({ expected: "产量 {{harvest}} 万吨", data: source }),
      ],
    });
  });

  it("toggles between compact matrix and classic table views", async () => {
    const user = userEvent.setup();
    renderWithClient(
      <TestCaseDataSheet
        testCase={mockCase}
        steps={[]}
        canWrite={true}
      />
    );

    // 默认为紧凑矩阵
    expect(screen.getByRole("button", { name: /紧凑矩阵/ })).toBeInTheDocument();
    expect(screen.getByText("参数与变量")).toBeInTheDocument();

    // 切换到经典表格
    await user.click(screen.getByRole("button", { name: /紧凑矩阵/ }));
    expect(screen.getByRole("button", { name: /经典表格/ })).toBeInTheDocument();
    expect(screen.getByText("场景 / 角色名称")).toBeInTheDocument();
  });

  it("permanently deletes a variable column without resurrection from steps", async () => {
    const user = userEvent.setup();
    const { rerender } = renderWithClient(
      <TestCaseDataSheet
        testCase={mockCase}
        steps={[{ action: "Navigate to {{base_url}}" }]}
        canWrite={true}
      />
    );

    expect(screen.getByText("{{base_url}}")).toBeInTheDocument();

    // 删除 base_url
    const deleteBtn = screen.getByTitle("移除 base_url 列");
    await user.click(deleteBtn);
    // 已从表中删除
    expect(screen.queryByTitle("移除 base_url 列")).not.toBeInTheDocument();
    expect(screen.getByTitle("点击把 {{base_url}} 列加入该数据集")).toBeInTheDocument();

    // 模拟保存修改
    await user.click(screen.getByRole("button", { name: /保存修改/ }));

    // 用更新后的 testCase 模拟服务端重渲染
    rerender(
      <TestCaseDataSheet
        testCase={{ ...mockCase, dataset_schema: ["user_role"] } as unknown as Parameters<typeof TestCaseDataSheet>[0]["testCase"]}
        steps={[{ action: "Navigate to {{base_url}}" }]}
        canWrite={true}
      />
    );

    // base_url 列不得在表中复活
    expect(screen.queryByTitle("移除 base_url 列")).not.toBeInTheDocument();
    expect(screen.getByTitle("移除 user_role 列")).toBeInTheDocument();
  });
});
