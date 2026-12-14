import { ArrowDown, ArrowUp, type LucideIcon } from "lucide-react";

import { cn } from "@/lib/utils";

export interface KpiCardProps {
  label: string;
  value: string | number;
  delta?: string;
  deltaDirection?: "up" | "down";
  icon?: LucideIcon;
  className?: string;
}

/**
 * 仪表盘网格上的紧凑 KPI 磁贴。见 UI_SPEC § 3.1 与 § 4.2。
 *
 * 布局：
 *   - 主要数值采用等宽数字，支持窄屏换行。
 *   - 可选的变化行用状态色，不复用交互主色。
 */
export function KpiCard({
  label,
  value,
  delta,
  deltaDirection,
  icon: Icon,
  className,
}: KpiCardProps): React.ReactElement {
  const deltaIsUp = deltaDirection === "up";
  return (
    <div
      data-testid="kpi-card"
      className={cn(
        "flex min-w-0 flex-col gap-2.5 rounded-xl border border-border bg-card p-4",
        className,
      )}
    >
      <div className="flex items-center justify-between gap-2">
        <div
          className="text-sm font-medium text-fg-2"
          data-testid="kpi-card-label"
        >
          {label}
        </div>
        {Icon ? <Icon className="size-4 shrink-0 text-accent" aria-hidden="true" /> : null}
      </div>
      <div
        className="wrap-anywhere text-[28px] font-bold leading-tight tabular-nums text-fg-1"
        data-testid="kpi-card-value"
      >
        {value}
      </div>
      {delta ? (
        <div
          data-testid="kpi-card-delta"
          data-delta-direction={deltaDirection ?? "neutral"}
          className={cn(
            "inline-flex items-center gap-1 text-xs font-medium",
            deltaIsUp ? "text-success" : deltaDirection === "down" ? "text-red" : "text-fg-3",
          )}
        >
          {deltaIsUp ? (
            <ArrowUp className="h-3 w-3" aria-hidden="true" />
          ) : deltaDirection === "down" ? (
            <ArrowDown className="h-3 w-3" aria-hidden="true" />
          ) : null}
          <span>{delta}</span>
        </div>
      ) : null}
    </div>
  );
}
