import type { StatusBadgeStatus } from "@/components/shared/StatusBadge";
import type { components } from "@/lib/api-types";

type RunStatus = components["schemas"]["RunStatus"];
type StepOutcome = components["schemas"]["StepOutcome"];
type RunSummary = components["schemas"]["RunSummary"];

/**
 * 把运行状态映射到共享状态色板。收窄后的返回类型是
 * `StatusBadgeStatus` 的子集，同时也可赋给 `SourceDotStatus`，
 * 因此调用点可以把它喂给 `<StatusBadge>` 或 `<SourceDot>`。
 */
export function statusToBadge(status: RunStatus): "pass" | "fail" | "warn" | "running" | "neutral" {
  switch (status) {
    case "PASS":
      return "pass";
    case "FAIL":
    case "ERROR":
      return "fail";
    case "RUNNING":
      return "running";
    case "CANCELLED":
      return "fail";
    case "INTERRUPTED":
      return "warn";
    default:
      return "neutral";
  }
}

export interface RunBadgeDescriptor {
  status: "pass" | "fail" | "warn" | "running" | "neutral";
  label?: string;
}

/**
 * 运行的增强徽标映射：把 100% 跳过的运行映射为 warn / SKIP。
 */
export function runToBadge(
  status: RunStatus,
  summary?: RunSummary | null,
): RunBadgeDescriptor {
  if (
    status === "PASS" &&
    summary !== undefined &&
    summary !== null &&
    summary.total_steps > 0 &&
    summary.passed_steps === 0
  ) {
    return { status: "warn", label: "SKIP" };
  }
  if (
    (status === "ERROR" || status === "PASS") &&
    summary !== undefined &&
    summary !== null &&
    summary.total_steps === 0
  ) {
    return { status: "warn", label: "NO STEPS" };
  }
  if (status === "CANCELLED") {
    return { status: "fail", label: "ABORTED" };
  }
  if (status === "INTERRUPTED") {
    return { status: "warn", label: "INTERRUPTED" };
  }
  return { status: statusToBadge(status) };
}

/** 把步骤结果映射到共享状态徽标色板。 */
export function outcomeToBadge(outcome: StepOutcome): StatusBadgeStatus {
  switch (outcome) {
    case "PASS":
      return "pass";
    case "FAIL":
    case "ERROR":
      return "fail";
    case "SKIP":
      return "warn";
    default:
      return "neutral";
  }
}

import type { ProgressBarSegment } from "@/components/shared/ProgressBar";

/**
 * 依据运行状态与摘要计数器，构建多色进度条分段。
 */
export function buildRunSegments(
  status: RunStatus,
  summary?: RunSummary | null,
): ProgressBarSegment[] {
  const total = summary?.total_steps ?? 0;
  const passed = summary?.passed_steps ?? 0;
  const failed = summary?.failed_steps ?? 0;

  // 空选择或 0 步骤的运行（例如 R-1072、R-1073）
  if (total === 0) {
    if (status === "PASS" || status === "ERROR") {
      return [{ value: 100, variant: "warn", label: "No steps defined" }];
    }
    if (status === "RUNNING") {
      return [{ value: 100, variant: "running", label: "Running" }];
    }
    if (status === "CANCELLED") {
      return [{ value: 100, variant: "fail", label: "Aborted" }];
    }
    if (status === "INTERRUPTED") {
      return [{ value: 100, variant: "warn", label: "Interrupted" }];
    }
    return [];
  }

  // 排队状态：步骤在等待执行，而不是被跳过
  if (status === "QUEUED") {
    return [{ value: total > 0 ? total : 100, variant: "neutral", label: "Queued" }];
  }

  // 执行中状态：显示已完成的通过、失败，以及当前正在运行的步骤
  if (status === "RUNNING") {
    const executed = passed + failed;
    const runningCount = Math.min(1, Math.max(0, total - executed));
    const segments: ProgressBarSegment[] = [];
    if (passed > 0) {
      segments.push({ value: passed, variant: "pass", label: `${passed} passed` });
    }
    if (failed > 0) {
      segments.push({ value: failed, variant: "fail", label: `${failed} failed` });
    }
    if (runningCount > 0) {
      segments.push({ value: runningCount, variant: "running", label: "Running" });
    }
    return segments;
  }

  // 在任何步骤能跑之前就失败 / 报错
  if ((status === "ERROR" || status === "FAIL") && passed === 0 && failed === 0) {
    return [{ value: total, variant: "error", label: "Run failed before steps completed" }];
  }

  // 已取消运行的处理
  if (status === "CANCELLED") {
    const remaining = Math.max(0, total - (passed + failed));
    if (remaining <= 0 || (passed === 0 && failed === 0)) {
      return [{ value: total > 0 ? total : 100, variant: "fail", label: "Aborted" }];
    }
    const segments: ProgressBarSegment[] = [];
    if (passed > 0) {
      segments.push({ value: passed, variant: "pass", label: `${passed} passed` });
    }
    if (failed > 0) {
      segments.push({ value: failed, variant: "fail", label: `${failed} failed` });
    }
    segments.push({ value: remaining, variant: "fail", label: `${remaining} aborted` });
    return segments;
  }

  // 被中断运行的处理
  if (status === "INTERRUPTED") {
    const remaining = Math.max(0, total - (passed + failed));
    if (remaining <= 0 || (passed === 0 && failed === 0)) {
      return [{ value: total > 0 ? total : 100, variant: "warn", label: "Interrupted" }];
    }
    const segments: ProgressBarSegment[] = [];
    if (passed > 0) {
      segments.push({ value: passed, variant: "pass", label: `${passed} passed` });
    }
    if (failed > 0) {
      segments.push({ value: failed, variant: "fail", label: `${failed} failed` });
    }
    segments.push({ value: remaining, variant: "warn", label: `${remaining} interrupted` });
    return segments;
  }

  // 全部跳过的运行
  if (status === "PASS" && passed === 0 && total > 0) {
    return [{ value: total, variant: "skip", label: `${total} skipped` }];
  }

  // 常规终态运行（PASS、FAIL、ERROR）
  const remaining = Math.max(0, total - (passed + failed));
  const segments: ProgressBarSegment[] = [];
  if (passed > 0) {
    segments.push({ value: passed, variant: "pass", label: `${passed} passed` });
  }
  if (failed > 0) {
    segments.push({
      value: failed,
      variant: status === "ERROR" ? "error" : "fail",
      label: `${failed} ${status === "ERROR" ? "errored" : "failed"}`,
    });
  }
  if (remaining > 0) {
    const isAborted = status === "FAIL" || status === "ERROR";
    segments.push({
      value: remaining,
      variant: isAborted ? "warn" : "skip",
      label: `${remaining} ${isAborted ? "aborted" : "skipped"}`,
    });
  }

  return segments;
}

