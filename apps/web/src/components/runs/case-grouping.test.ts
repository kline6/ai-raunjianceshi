import { describe, expect, it } from "vitest";

import { groupStepsByCase, rollupOf } from "@/components/runs/case-grouping";
import type { components } from "@/lib/api-types";

type RunStepPublic = components["schemas"]["RunStepPublic"];
type RunCaseSummary = components["schemas"]["RunCaseSummary"];

function makeStep(overrides: Partial<RunStepPublic> = {}): RunStepPublic {
  return {
    id: "step_1",
    run_id: "run_1",
    case_id: "case_1",
    case_public_id: "TC-101",
    step_order: 1,
    outcome: "PASS",
    ...overrides,
  } as RunStepPublic;
}

describe("case-grouping", () => {
  describe("rollupOf", () => {
    it("returns immediate fail if any step has FAIL or ERROR", () => {
      const steps = [
        makeStep({ id: "s1", outcome: "PASS" }),
        makeStep({ id: "s2", outcome: "FAIL", error_message: "assertion failed" }),
      ];
      expect(rollupOf(steps, 3, "RUNNING")).toBe("fail");
      expect(rollupOf(steps, 2, "PASS")).toBe("fail");
    });

    it("returns running if any step is PENDING", () => {
      const steps = [
        makeStep({ id: "s1", outcome: "PASS" }),
        makeStep({ id: "s2", outcome: "PENDING" }),
      ];
      expect(rollupOf(steps, 3, "RUNNING")).toBe("running");
    });

    it("returns running when run is RUNNING and steps.length < totalSteps", () => {
      const steps = [makeStep({ id: "s1", outcome: "PASS" })];
      // 3 个步骤完成了 1 个 -> 进行中
      expect(rollupOf(steps, 3, "RUNNING")).toBe("running");
    });

    it("returns pass when run is RUNNING and steps.length >= totalSteps and all pass", () => {
      const steps = [
        makeStep({ id: "s1", outcome: "PASS" }),
        makeStep({ id: "s2", outcome: "PASS" }),
      ];
      // 2 个步骤全部完成 -> 完成且通过
      expect(rollupOf(steps, 2, "RUNNING")).toBe("pass");
    });

    it("returns pass in completed run if all steps pass", () => {
      const steps = [makeStep({ id: "s1", outcome: "PASS" })];
      expect(rollupOf(steps, 1, "PASS")).toBe("pass");
    });

    it("returns skipped if all steps are SKIP", () => {
      const steps = [makeStep({ id: "s1", outcome: "SKIP" })];
      expect(rollupOf(steps, 1, "PASS")).toBe("skipped");
    });
  });

  describe("groupStepsByCase with plannedCases", () => {
    const plannedCases: RunCaseSummary[] = [
      { case_id: "c1", case_public_id: "TC-101", case_title: "Login", total_steps: 3 },
      { case_id: "c2", case_public_id: "TC-102", case_title: "Checkout", total_steps: 2 },
      { case_id: "c3", case_public_id: "TC-103", case_title: "Logout", total_steps: 1 },
    ];

    it("marks partially executed case as aborted when run is CANCELLED", () => {
      const steps = [makeStep({ id: "s1", outcome: "PASS" })];
      // 执行被取消前 3 个步骤通过了 1 个 -> 中止，而不是通过！
      expect(rollupOf(steps, 3, "CANCELLED")).toBe("aborted");
    });

    it("marks the first case as running and subsequent cases as queued when run starts with 0 steps", () => {
      const groups = groupStepsByCase([], [], plannedCases, "RUNNING");
      expect(groups).toHaveLength(3);

      expect(groups[0]?.casePublicId).toBe("TC-101");
      expect(groups[0]?.rollup).toBe("running");
      expect(groups[0]?.total).toBe(3);

      expect(groups[1]?.casePublicId).toBe("TC-102");
      expect(groups[1]?.rollup).toBe("queued");
      expect(groups[1]?.total).toBe(2);

      expect(groups[2]?.casePublicId).toBe("TC-103");
      expect(groups[2]?.rollup).toBe("queued");
      expect(groups[2]?.total).toBe(1);
    });

    it("keeps active case running while 1 of 3 steps completed, and subsequent cases queued", () => {
      const steps = [makeStep({ id: "s1", case_id: "c1", step_order: 1, outcome: "PASS" })];
      const groups = groupStepsByCase(steps, [], plannedCases, "RUNNING");

      expect(groups[0]?.rollup).toBe("running");
      expect(groups[0]?.passed).toBe(1);
      expect(groups[0]?.total).toBe(3);

      expect(groups[1]?.rollup).toBe("queued");
      expect(groups[2]?.rollup).toBe("queued");
    });

    it("immediately marks active case as fail if a step errors and transitions next case to running", () => {
      const steps = [
        makeStep({
          id: "s1",
          case_id: "c1",
          step_order: 1,
          outcome: "FAIL",
          error_message: "Network Timeout",
        }),
      ];
      const groups = groupStepsByCase(steps, [], plannedCases, "RUNNING");

      expect(groups[0]?.rollup).toBe("fail");
      expect(groups[0]?.failed).toBe(1);
      expect(groups[0]?.firstFailure).toBe("Network Timeout");

      // 用例 1 快速失败（提前中止），因此用例 2 现在是激活中的执行用例
      expect(groups[1]?.rollup).toBe("running");
      expect(groups[2]?.rollup).toBe("queued");
    });

    it("transitions next case to running once the first case finishes all its steps", () => {
      const steps = [
        makeStep({ id: "s1", case_id: "c1", step_order: 1, outcome: "PASS" }),
        makeStep({ id: "s2", case_id: "c1", step_order: 2, outcome: "PASS" }),
        makeStep({ id: "s3", case_id: "c1", step_order: 3, outcome: "PASS" }),
      ];
      const groups = groupStepsByCase(steps, [], plannedCases, "RUNNING");

      // 用例 1 完成了全部 3 个步骤
      expect(groups[0]?.rollup).toBe("pass");
      expect(groups[0]?.passed).toBe(3);

      // 用例 2 现在正在启动
      expect(groups[1]?.rollup).toBe("running");
      expect(groups[1]?.total).toBe(2);

      // 用例 3 仍在排队
      expect(groups[2]?.rollup).toBe("queued");
    });

    it("marks unexecuted cases as aborted when run is CANCELLED", () => {
      const groups = groupStepsByCase([], [], plannedCases, "CANCELLED");
      expect(groups.every((g) => g.rollup === "aborted")).toBe(true);
    });

    it("marks unexecuted cases as aborted when run is FAIL or ERROR", () => {
      const groupsFail = groupStepsByCase([], [], plannedCases, "FAIL");
      expect(groupsFail.every((g) => g.rollup === "aborted")).toBe(true);

      const groupsError = groupStepsByCase([], [], plannedCases, "ERROR");
      expect(groupsError.every((g) => g.rollup === "aborted")).toBe(true);
    });

    it("marks unexecuted cases as skipped when run is PASS", () => {
      const groupsPass = groupStepsByCase([], [], plannedCases, "PASS");
      expect(groupsPass.every((g) => g.rollup === "skipped")).toBe(true);
    });

    it("marks empty cases (total_steps === 0) as skipped even when run is ERROR, FAIL, or CANCELLED", () => {
      const emptyPlannedCases = [
        { case_id: "c_empty", case_public_id: "TC-EMPTY", case_title: "Empty Case", total_steps: 0 },
      ];
      const groupsError = groupStepsByCase([], [], emptyPlannedCases, "ERROR");
      expect(groupsError[0]?.rollup).toBe("skipped");

      const groupsFail = groupStepsByCase([], [], emptyPlannedCases, "FAIL");
      expect(groupsFail[0]?.rollup).toBe("skipped");

      const groupsCancelled = groupStepsByCase([], [], emptyPlannedCases, "CANCELLED");
      expect(groupsCancelled[0]?.rollup).toBe("skipped");
    });

    it("marks empty case as skipped during RUNNING without blocking subsequent cases from starting", () => {
      const mixedPlannedCases = [
        { case_id: "c_empty", case_public_id: "TC-0", case_title: "Empty Case", total_steps: 0 },
        { case_id: "c_active", case_public_id: "TC-1", case_title: "Active Case", total_steps: 2 },
      ];
      const groups = groupStepsByCase([], [], mixedPlannedCases, "RUNNING");

      // 空用例被立即跳过
      expect(groups[0]?.rollup).toBe("skipped");

      // 活动用例立即开始执行
      expect(groups[1]?.rollup).toBe("running");
    });

    it("resets total to 0 and steps to [] when planned case has total_steps = 0 even if historical steps exist in DB", () => {
      const historicalSteps = [
        makeStep({ id: "s_old", case_id: "c_empty", outcome: "SKIP", step_order: 0 }),
      ];
      const emptyPlannedCases = [
        { case_id: "c_empty", case_public_id: "TC-1000", case_title: "Empty Case", total_steps: 0 },
      ];
      const groups = groupStepsByCase(historicalSteps, [], emptyPlannedCases, "PASS");
      expect(groups[0]?.total).toBe(0);
      expect(groups[0]?.steps).toEqual([]);
      expect(groups[0]?.rollup).toBe("skipped");
    });

    it("marks single-case adhoc run as aborted when run is CANCELLED even if steps passed", () => {
      const adhocPlannedCase = [
        { case_id: "c_1", case_public_id: "TC-1", case_title: "Single Case", total_steps: 2 },
      ];
      const steps = [
        makeStep({ id: "s_1", case_id: "c_1", outcome: "PASS", step_order: 0 }),
        makeStep({ id: "s_2", case_id: "c_1", outcome: "PASS", step_order: 1 }),
      ];
      const groups = groupStepsByCase(steps, [], adhocPlannedCase, "CANCELLED");
      expect(groups[0]?.rollup).toBe("aborted");
    });

    it("marks partially executed case (fewer steps than planned) as aborted when run halts or cancels", () => {
      const planned = [
        { case_id: "c_1", case_public_id: "TC-1", case_title: "Partially Run Case", total_steps: 5 },
        { case_id: "c_2", case_public_id: "TC-2", case_title: "Other Case", total_steps: 2 },
      ];
      // c_1 只跑了 5 步中的 2 步，两步都通过
      const steps = [
        makeStep({ id: "s_1", case_id: "c_1", outcome: "PASS", step_order: 0 }),
        makeStep({ id: "s_2", case_id: "c_1", outcome: "PASS", step_order: 1 }),
      ];
      const groups = groupStepsByCase(steps, [], planned, "CANCELLED");
      expect(groups[0]?.rollup).toBe("aborted");
      expect(groups[1]?.rollup).toBe("aborted");
    });

    it("allows subsequent cases to run when a prior case fails fast with fewer steps than planned", () => {
      const planned = [
        { case_id: "c_1", case_public_id: "TC-1", case_title: "Failing Case", total_steps: 3 },
        { case_id: "c_2", case_public_id: "TC-2", case_title: "Next Case", total_steps: 2 },
        { case_id: "c_3", case_public_id: "TC-3", case_title: "Queued Case", total_steps: 1 },
      ];
      // c_1 在第 1 步（共 3 步）失败，fail-fast 会提前终止 c_1
      const steps = [
        makeStep({ id: "s_1", case_id: "c_1", outcome: "FAIL", error_message: "assertion error", step_order: 0 }),
      ];
      const groups = groupStepsByCase(steps, [], planned, "RUNNING");

      expect(groups[0]?.rollup).toBe("fail");
      expect(groups[1]?.rollup).toBe("running");
      expect(groups[2]?.rollup).toBe("queued");
    });

    it("correctly preserves total steps and pass rollup for cases with mixed PASS and SKIP steps in a PASS run", () => {
      const planned = [
        { case_id: "c_1", case_public_id: "TC-1", case_title: "Mixed Steps Case", total_steps: 2 },
      ];
      const steps = [
        makeStep({ id: "s_1", case_id: "c_1", outcome: "PASS", step_order: 0 }),
        makeStep({ id: "s_2", case_id: "c_1", outcome: "SKIP", step_order: 1 }),
      ];
      const groups = groupStepsByCase(steps, [], planned, "PASS");

      expect(groups[0]?.rollup).toBe("pass");
      expect(groups[0]?.total).toBe(2);
      expect(groups[0]?.passed).toBe(1);
      expect(groups[0]?.failed).toBe(0);
    });
  });
});
