import type { StatusBadgeStatus } from "@/components/shared/StatusBadge";
import type { components } from "@/lib/api-types";

type RunStepPublic = components["schemas"]["RunStepPublic"];
type StepOutcome = components["schemas"]["StepOutcome"];
type ArtifactPublic = components["schemas"]["ArtifactPublic"];
type RunCaseSummary = components["schemas"]["RunCaseSummary"];
type RunStatus = components["schemas"]["RunStatus"];

/** 用例的汇总状态，由其步骤或队列状态派生。 */
export type CaseRollup = "pass" | "fail" | "running" | "skipped" | "queued" | "aborted" | "neutral";

/** 步骤的人类可读标签。绝不会是用例 id —— 回退为类型 + 相对顺序。 */
export function stepTitle(
  step: { title?: string | null; type?: string | null; step_order: number },
  relativeIndex?: number,
): string {
  const title = step.title?.trim();
  if (title) return title;
  const type = step.type?.trim() ?? "step";
  const order = relativeIndex !== undefined ? relativeIndex : step.step_order;
  return `${type} · 步骤 ${order.toString()}`;
}

/** 步骤类型（action/assertion/navigation/wait/api）的小标签。 */
export function stepTypeLabel(type: string | null | undefined): string {
  const t = type?.trim();
  if (!t) return "步骤";
  if (t === "solve_captcha") return "captcha";
  return t;
}

/** 单个测试用例在本次执行步骤 + 产物上的汇总视图。 */
export interface CaseGroup {
  caseId: string;
  casePublicId: string;
  caseName: string;
  steps: RunStepPublic[];
  total: number;
  passed: number;
  failed: number;
  rollup: CaseRollup;
  durationMs: number;
  /** 用例存在截图/视频时为 `frontend`，否则为 `api`。 */
  kind: "frontend" | "api";
  /** 用例各步骤中的第一条失败信息（若有）。 */
  firstFailure: string | null;
  /** 若该测试用例被软删除或不存在则为 true。 */
  isDeleted?: boolean;
}

/** 在运行中汇总中被视为仍在途的状态。 */
const RUNNING_OUTCOMES: ReadonlySet<StepOutcome> = new Set<StepOutcome>(["PENDING"]);

export function rollupOf(
  steps: RunStepPublic[],
  totalSteps?: number,
  runStatus?: RunStatus,
): CaseRollup {
  if (steps.length === 0) {
    if (runStatus === "CANCELLED" || runStatus === "INTERRUPTED") return "aborted";
    return totalSteps === 0 ? "skipped" : "neutral";
  }
  if (steps.some((s) => s.outcome === "FAIL" || s.outcome === "ERROR")) return "fail";
  if (steps.some((s) => RUNNING_OUTCOMES.has(s.outcome))) return "running";

  if (runStatus === "RUNNING") {
    if (totalSteps !== undefined && totalSteps > 0 && steps.length < totalSteps) {
      return "running";
    }
  }

  if (runStatus === "CANCELLED" || runStatus === "INTERRUPTED") {
    if (totalSteps === undefined || steps.length < totalSteps) {
      return "aborted";
    }
  }

  if (steps.every((s) => s.outcome === "SKIP")) return "skipped";
  if (steps.every((s) => s.outcome === "PASS" || s.outcome === "SKIP")) return "pass";
  return "neutral";
}

/**
 * 把一次执行的步骤按测试用例分组，按各自第一步的顺序排序
 * 或计划用例序列（若可用）。
 */
export function groupStepsByCase(
  steps: RunStepPublic[],
  artifacts: ArtifactPublic[],
  plannedCases?: RunCaseSummary[],
  runStatus?: RunStatus,
): CaseGroup[] {
  const byCase = new Map<string, RunStepPublic[]>();
  const firstIndex = new Map<string, number>();
  steps.forEach((s, i) => {
    const list = byCase.get(s.case_id);
    if (list) {
      list.push(s);
    } else {
      byCase.set(s.case_id, [s]);
      firstIndex.set(s.case_id, i);
    }
  });

  // 用例的任一步骤产出了截图/视频时，该用例即为「前端」类。
  const mediaStepIds = new Set(
    artifacts
      .filter((a) => a.kind === "SCREENSHOT" || a.kind === "VIDEO")
      .map((a) => a.run_step_id),
  );

  const groups: CaseGroup[] = [];
  for (const [caseId, caseSteps] of byCase) {
    const ordered = [...caseSteps].sort((a, b) => a.step_order - b.step_order);
    const passed = ordered.filter((s) => s.outcome === "PASS").length;
    const failed = ordered.filter((s) => s.outcome === "FAIL" || s.outcome === "ERROR").length;
    const durationMs = ordered.reduce((sum, s) => sum + (s.duration_ms ?? 0), 0);
    const hasMedia = ordered.some((s) => mediaStepIds.has(s.id));
    const failing = ordered.find((s) => s.outcome === "FAIL" || s.outcome === "ERROR");
    const first = ordered[0];
    groups.push({
      caseId,
      casePublicId: first?.case_public_id ?? caseId,
      caseName:
        first?.case_title?.trim() ||
        (first?.case_name?.trim() ?? first?.case_public_id ?? "Untitled case"),
      steps: ordered,
      total: ordered.length,
      passed,
      failed,
      rollup:
        runStatus === "CANCELLED" || runStatus === "INTERRUPTED"
          ? "aborted"
          : rollupOf(ordered, undefined, runStatus),
      durationMs,
      kind: hasMedia ? "frontend" : "api",
      firstFailure: failing?.error_message?.trim() ?? null,
    });
  }

  // 若提供了 plannedCases，确保每个计划用例都在列表中体现。
  if (plannedCases && plannedCases.length > 0) {
    const groupsByCaseId = new Map(groups.map((g) => [g.caseId, g]));
    const result: CaseGroup[] = [];

    // 辅助函数：用例是跑完了全部计划步骤，还是提前中止？
    const isFinished = (
      existingGroup: CaseGroup | undefined,
      totalSteps: number,
    ): boolean => {
      if (!existingGroup || existingGroup.steps.length === 0) return false;
      if (existingGroup.steps.some((s) => s.outcome === "FAIL" || s.outcome === "ERROR")) {
        return true;
      }
      if (totalSteps > 0) {
        return existingGroup.steps.length >= totalSteps;
      }
      if (runStatus === "RUNNING") {
        return !existingGroup.steps.some((s) => RUNNING_OUTCOMES.has(s.outcome));
      }
      return true;
    };

    let allPriorFinished = true;

    for (const pc of plannedCases) {
      const existing = groupsByCaseId.get(pc.case_id);
      const totalSteps =
        pc.total_steps !== undefined
          ? pc.total_steps
          : (pc as { totalSteps?: number }).totalSteps !== undefined
            ? (pc as { totalSteps?: number }).totalSteps!
            : (existing?.steps.length ?? 0);
      const targetTotal = totalSteps;

      if (existing) {
        if (targetTotal === 0) {
          result.push({
            ...existing,
            casePublicId: pc.case_public_id || existing.casePublicId,
            caseName: pc.case_title || existing.caseName,
            steps: [],
            total: 0,
            passed: 0,
            failed: 0,
            rollup: "skipped",
          });
          continue;
        }

        const finished = isFinished(existing, targetTotal);
        const hasFailedStep = existing.steps.some(
          (s) => s.outcome === "FAIL" || s.outcome === "ERROR",
        );
        let rollup: CaseRollup;
        if (hasFailedStep) {
          rollup = "fail";
        } else if (
          ((runStatus === "CANCELLED" || runStatus === "INTERRUPTED") && (plannedCases.length === 1 || !finished)) ||
          (!finished && runStatus !== "RUNNING" && runStatus !== "PASS")
        ) {
          rollup = "aborted";
        } else {
          rollup = rollupOf(existing.steps, targetTotal, runStatus);
        }

        if (!finished) {
          allPriorFinished = false;
        }

        result.push({
          ...existing,
          casePublicId: pc.case_public_id || existing.casePublicId,
          caseName: pc.case_title || existing.caseName,
          total: targetTotal,
          rollup,
        });
      } else {
        let rollup: CaseRollup = "queued";
        const hasExplicitZeroSteps = pc.total_steps === 0;

        if (runStatus === "QUEUED") {
          rollup = "queued";
        } else if (hasExplicitZeroSteps) {
          rollup = "skipped";
        } else if (
          runStatus === "CANCELLED" ||
          runStatus === "INTERRUPTED" ||
          runStatus === "FAIL" ||
          runStatus === "ERROR"
        ) {
          rollup = "aborted";
        } else if (runStatus === "PASS") {
          rollup = "skipped";
        } else if (runStatus === "RUNNING") {
          if (allPriorFinished) {
            rollup = "running";
            allPriorFinished = false;
          } else {
            rollup = "queued";
          }
        } else {
          rollup = "queued";
        }

        result.push({
          caseId: pc.case_id,
          casePublicId: pc.case_public_id,
          caseName: pc.case_title || pc.case_public_id,
          steps: [],
          total: targetTotal,
          passed: 0,
          failed: 0,
          rollup,
          durationMs: 0,
          kind: "frontend",
          firstFailure: null,
        });
      }
    }

    return result;
  }

  groups.sort((a, b) => (firstIndex.get(a.caseId) ?? 0) - (firstIndex.get(b.caseId) ?? 0));
  return groups;
}

export function rollupLabel(rollup: CaseRollup): string {
  switch (rollup) {
    case "pass":
      return "PASS";
    case "fail":
      return "FAIL";
    case "running":
      return "RUNNING";
    case "skipped":
      return "SKIP";
    case "queued":
      return "QUEUED";
    case "aborted":
      return "ABORTED";
    default:
      return "PENDING";
  }
}

export function rollupToBadge(rollup: CaseRollup): StatusBadgeStatus {
  switch (rollup) {
    case "pass":
      return "pass";
    case "fail":
      return "fail";
    case "running":
      return "running";
    case "skipped":
      return "warn";
    case "queued":
      return "neutral";
    case "aborted":
      return "fail";
    default:
      return "neutral";
  }
}
