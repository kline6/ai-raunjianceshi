import { cn } from "@/lib/utils";

export type StatusBadgeStatus = "pass" | "fail" | "warn" | "info" | "ai" | "running" | "neutral";

export interface StatusBadgeProps {
  status: StatusBadgeStatus;
  label?: string | undefined;
  /** 当为 false 时，省略彩色圆点前缀。默认为 true。 */
  withDot?: boolean;
  className?: string;
}

const STATUS_CLASSES: Record<StatusBadgeStatus, string> = {
  pass: "bg-success/10 text-success border border-success/20",
  fail: "bg-red/10 text-red border border-red/20",
  warn: "bg-amber/10 text-amber border border-amber/20",
  info: "bg-blue/10 text-blue border border-blue/20",
  ai: "bg-violet/10 text-violet border border-violet/20",
  running: "bg-blue/10 text-blue border border-blue/20",
  neutral: "bg-bg-elev-2 text-fg-3 border border-border",
};

const DOT_CLASSES: Record<StatusBadgeStatus, string> = {
  pass: "bg-success",
  fail: "bg-red",
  warn: "bg-amber",
  info: "bg-blue",
  ai: "bg-violet",
  running: "bg-blue",
  neutral: "bg-fg-4",
};

const DEFAULT_LABEL: Record<StatusBadgeStatus, string> = {
  pass: "通过",
  fail: "失败",
  warn: "警告",
  info: "信息",
  ai: "AI",
  running: "运行中",
  neutral: "—",
};

/**
 * 用于执行/测试状态的小药丸。内部渲染一个彩色圆点 + 标签
 * 一个带色药丸。见 UI_SPEC § 4.1。
 */
export function StatusBadge({
  status,
  label,
  withDot = true,
  className,
}: StatusBadgeProps): React.ReactElement {
  return (
    <span
      data-testid="status-badge"
      data-status={status}
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-xs font-medium",
        STATUS_CLASSES[status],
        className,
      )}
    >
      {withDot ? (
        <span
          aria-hidden="true"
          className={cn(
            "h-2 w-2 shrink-0 rounded-full",
            DOT_CLASSES[status],
            // 运行中的测试是实时的 —— 让圆点脉冲闪烁，使其读作进行中。
            status === "running" && "divine-pulse",
          )}
          data-testid="status-badge-dot"
        />
      ) : null}
      <span>{label ?? DEFAULT_LABEL[status]}</span>
    </span>
  );
}
