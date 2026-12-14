import { lazy, Suspense, useMemo } from "react";
import { useTranslation } from "react-i18next";

import { Skeleton } from "@/components/ui/skeleton";
import type { components } from "@/lib/api-types";

type PassRateSeries = components["schemas"]["PassRateSeriesOut"];

interface Props {
  data: PassRateSeries;
}

// Recharts 压缩后约 120kb；推迟到仪表盘挂载时再加载，以便
// 初始应用外壳保持轻薄。加载会回退到 Skeleton，使
// 图表卡片永不塌陷。
const ResponsiveContainer = lazy(() =>
  import("recharts").then((m) => ({ default: m.ResponsiveContainer })),
);
const LineChart = lazy(() => import("recharts").then((m) => ({ default: m.LineChart })));
const Line = lazy(() => import("recharts").then((m) => ({ default: m.Line })));
const XAxis = lazy(() => import("recharts").then((m) => ({ default: m.XAxis })));
const YAxis = lazy(() => import("recharts").then((m) => ({ default: m.YAxis })));
const Tooltip = lazy(() => import("recharts").then((m) => ({ default: m.Tooltip })));

const CHART_H = "h-[200px]";

/** 完全没有采样点 —— 提示用户去跑一次测试集。 */
function EmptyState(): React.ReactElement {
  const { t } = useTranslation();
  return (
    <div
      data-testid="pass-rate-chart-empty"
      className={`flex ${CHART_H} flex-col items-center justify-center gap-1.5 rounded-md border border-dashed border-border text-center`}
    >
      <span className="text-[12.5px] font-medium text-fg-2">{t("dashboard.chartEmpty")}</span>
      <span className="text-[11px] text-fg-4">{t("dashboard.trendHint")}</span>
    </div>
  );
}

/**
 * 恰好一个采样点：画线段需要两个点，因此渲染一条
 * 优雅的单值状态并带基线标记，而不是一张空图。
 */
function SinglePoint({ value, date }: { value: number; date: string }): React.ReactElement {
  const { t } = useTranslation();
  return (
    <div
      data-testid="pass-rate-chart-single"
      className={`relative flex ${CHART_H} flex-col justify-between rounded-md border border-border/70 bg-bg-elev-2/40 p-4`}
    >
      <div className="flex items-baseline gap-2">
        <span className="font-mono text-[34px] font-semibold leading-none tabular-nums text-accent">
          {value}
          <span className="text-[18px] text-fg-4">%</span>
        </span>
        <span className="text-[11px] text-fg-4">{date}</span>
      </div>

      {/* 带单个绘制标记的最小基线 */}
      <div className="relative mb-1 mt-4 h-px w-full bg-border">
        <span
          className="absolute -top-[3px] left-1/2 h-2 w-2 -translate-x-1/2 rounded-full bg-accent ring-4 ring-accent/15"
          aria-hidden="true"
        />
        <span className="absolute -bottom-5 left-1/2 -translate-x-1/2 font-mono text-[9.5px] text-fg-4">
          {date}
        </span>
      </div>

      <p className="text-[11px] leading-snug text-fg-4">{t("dashboard.trendSingle")}</p>
    </div>
  );
}

/**
 * 通过率折线图。渲染为 0..100 的百分比 Y 轴，用 accent
 * 线条。降级为单值状态（1 个样本）或空状态
 * （0 个采样点），确保卡片永远不会出现一块孤零零的空白图。
 */
export function PassRateChart({ data }: Props): React.ReactElement {
  const points = useMemo(
    () => (data.series ?? []).map((p) => ({ date: p.date, value: Math.round(p.passRate * 100) })),
    [data.series],
  );

  if (points.length === 0) return <EmptyState />;
  if (points.length === 1) {
    const p = points[0]!;
    return <SinglePoint value={p.value} date={p.date} />;
  }

  return (
    <div data-testid="pass-rate-chart" className={CHART_H}>
      <Suspense fallback={<Skeleton className="h-full w-full rounded-md" />}>
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={points} margin={{ top: 8, right: 8, bottom: 0, left: -8 }}>
            <XAxis
              dataKey="date"
              tick={{ fontSize: 10, fill: "var(--color-fg-3)" }}
              stroke="var(--color-border)"
            />
            <YAxis
              tick={{ fontSize: 10, fill: "var(--color-fg-3)" }}
              stroke="var(--color-border)"
              domain={[0, 100]}
              width={28}
            />
            <Tooltip
              contentStyle={{
                background: "var(--color-card)",
                border: "1px solid var(--color-border)",
                borderRadius: 8,
                fontSize: 12,
              }}
              labelStyle={{ color: "var(--color-fg-2)" }}
            />
            <Line
              type="monotone"
              dataKey="value"
              stroke="var(--color-chart-primary)"
              strokeWidth={2}
              dot={false}
              activeDot={{
                r: 3,
                fill: "var(--color-chart-primary)",
                stroke: "var(--color-card)",
                strokeWidth: 2,
              }}
            />
          </LineChart>
        </ResponsiveContainer>
      </Suspense>
    </div>
  );
}
