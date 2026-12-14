import { cn } from "@/lib/utils";

export type SourceDotStatus = "pass" | "fail" | "warn" | "running" | "neutral";

export interface SourceDotProps {
  status: SourceDotStatus;
  className?: string;
  /** 可选的提示框 / 无障碍标签。 */
  title?: string;
}

const DOT_CLASSES: Record<SourceDotStatus, string> = {
  pass: "bg-success",
  fail: "bg-red",
  warn: "bg-amber",
  running: "bg-blue divine-pulse",
  neutral: "bg-fg-4",
};

/**
 * 用于测试用例树行内的小 6×6 状态圆点（UI_SPEC § 4.3）。
 */
export function SourceDot({
  status,
  className,
  title,
}: SourceDotProps): React.ReactElement {
  return (
    <span
      data-testid="source-dot"
      data-status={status}
      role={title ? "img" : undefined}
      aria-label={title}
      title={title}
      className={cn(
        "inline-block h-1.5 w-1.5 shrink-0 rounded-full",
        DOT_CLASSES[status],
        className,
      )}
    />
  );
}
