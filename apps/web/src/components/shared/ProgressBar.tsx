import { cn } from "@/lib/utils";

export type ProgressBarVariant =
  | "default"
  | "warn"
  | "fail"
  | "pass"
  | "skip"
  | "error"
  | "running"
  | "neutral";

export interface ProgressBarSegment {
  /** 相对值或数量。 */
  value: number;
  variant: ProgressBarVariant;
  /** 为本段专用的可选无障碍提示或标签 */
  label?: string;
  key?: string;
}

export interface ProgressBarProps {
  /** 0..100。超出范围的值会被截断。用于单条模式。 */
  value?: number;
  variant?: ProgressBarVariant;
  /** 用于执行器条件分布的多段模式（通过、失败、跳过、错误、运行中）。 */
  segments?: ProgressBarSegment[];
  /** 可选的总量值，用于归一化各段占比（默认取各段之和或 100）。 */
  total?: number;
  /** 在轨道上方展示的可选标签。 */
  label?: string;
  className?: string;
}

const FILL_CLASSES: Record<ProgressBarVariant, string> = {
  default: "bg-chart-primary",
  pass: "bg-chart-success",
  warn: "bg-amber",
  skip: "bg-amber",
  fail: "bg-chart-danger",
  error: "bg-red",
  running: "bg-blue divine-pulse",
  neutral: "bg-fg-4",
};

function clamp(value: number): number {
  if (Number.isNaN(value)) return 0;
  if (value < 0) return 0;
  if (value > 100) return 100;
  return value;
}

/**
 * 纤细进度轨道 + 动画填充（UI_SPEC § 4.5）。同时支持单值
 * 指标（例如覆盖率）以及多段执行器状态分布
 * （通过、失败、跳过、运行中、错误）。
 */
export function ProgressBar({
  value = 0,
  variant = "default",
  segments,
  total,
  label,
  className,
}: ProgressBarProps): React.ReactElement {
  if (segments && segments.length > 0) {
    const validSegments = segments.filter((s) => s.value > 0);
    const sumValues = validSegments.reduce((acc, s) => acc + s.value, 0);
    const divisor =
      total !== undefined && total > 0 ? total : sumValues > 0 ? sumValues : 100;
    const overallPct = clamp((sumValues / divisor) * 100);

    return (
      <div
        data-testid="progress-bar"
        data-variant="segmented"
        className={cn("flex flex-col gap-1", className)}
      >
        {label ? (
          <div className="flex items-center justify-between text-[11.5px] text-fg-3">
            <span>{label}</span>
            <span className="font-mono tabular-nums text-fg-4">{Math.round(overallPct)}%</span>
          </div>
        ) : null}
        <div
          role="progressbar"
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={Math.round(overallPct)}
          aria-label={label ?? `进度 ${Math.round(overallPct).toString()}%`}
          className="flex h-1.5 w-full overflow-hidden rounded-full bg-track"
        >
          {validSegments.map((seg, idx) => {
            const segPct = Math.min(100, Math.max(0, (seg.value / divisor) * 100));
            return (
              <div
                key={seg.key ?? `${seg.variant}-${idx}`}
                data-testid="progress-bar-segment"
                data-variant={seg.variant}
                title={seg.label}
                aria-label={seg.label}
                className={cn(
                  "h-full transition-[width] duration-300",
                  FILL_CLASSES[seg.variant] ?? FILL_CLASSES.default,
                )}
                style={{ width: `${segPct}%` }}
              />
            );
          })}
        </div>
      </div>
    );
  }

  const pct = clamp(value);
  return (
    <div
      data-testid="progress-bar"
      data-variant={variant}
      className={cn("flex flex-col gap-1", className)}
    >
      {label ? (
        <div className="flex items-center justify-between text-[11.5px] text-fg-3">
          <span>{label}</span>
          <span className="font-mono tabular-nums text-fg-4">{Math.round(pct)}%</span>
        </div>
      ) : null}
      <div
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.round(pct)}
        aria-label={label ?? `进度 ${Math.round(pct).toString()}%`}
        className="h-1.5 w-full overflow-hidden rounded-full bg-track"
      >
        <div
          data-testid="progress-bar-fill"
          className={cn("h-full rounded transition-[width] duration-300", FILL_CLASSES[variant])}
          style={{ width: `${pct.toString()}%` }}
        />
      </div>
    </div>
  );
}

