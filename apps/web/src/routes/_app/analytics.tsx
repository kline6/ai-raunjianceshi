import { createFileRoute } from "@tanstack/react-router";
import {
  AlertTriangle,
  ArrowDownRight,
  ArrowUpRight,
  Flame,
  Minus,
  ShieldCheck,
} from "lucide-react";
import { Suspense } from "react";
import { useTranslation } from "react-i18next";

import { AnalyticsSkeleton } from "@/components/analytics/skeleton";
import { Heatmap } from "@/components/analytics/Heatmap";
import { PassRateChart } from "@/components/dashboard/PassRateChart";
import { EmptyState } from "@/components/shared/EmptyState";
import { ErrorBoundary } from "@/components/shared/ErrorBoundary";
import { SmallGauge } from "@/components/shared/Gauge";
import { cn } from "@/lib/utils";
import { useDashboardKpis } from "@/hooks/use-dashboard";
import {
  gateLabelKey,
  useAnalyticsCoverage,
  useAnalyticsFlaky,
  useAnalyticsHeatmap,
  useAnalyticsPassRate,
  useAnalyticsReadiness,
} from "@/hooks/use-analytics";

type Trend = { dir: "up" | "down" | "flat"; text: string } | undefined;

function GaugesRow(): React.ReactElement {
  const { t } = useTranslation();
  const { data: readiness } = useAnalyticsReadiness();
  const { data: coverage } = useAnalyticsCoverage();
  const { data: kpis } = useDashboardKpis("7d");
  const { data: passRate } = useAnalyticsPassRate("7d");

  const totalCovered = coverage.bySuite?.reduce((acc, s) => acc + s.covered, 0) ?? 0;
  const totalCases = coverage.bySuite?.reduce((acc, s) => acc + s.total, 0) ?? 0;
  const coveragePct = totalCases === 0 ? 0 : Math.round((totalCovered / totalCases) * 100);

  const series = passRate.series ?? [];
  const lastPoint = series.at(-1);
  const prevPoint = series.at(-2);
  // KPI 使用整个窗口的通过数 / 终态数；日序列不含每日样本数，不能按天平均。
  const passPct = passRate.total > 0 && kpis.runCount > 0 ? Math.round(kpis.passRate * 100) : null;

  const blockerCount = readiness.blockers?.length ?? 0;
  const gate = readiness.gate_status;
  const gateLabel = t(gateLabelKey(gate));

  let passTrend: Trend;
  if (passPct !== null && lastPoint && prevPoint) {
    const delta = Math.round((lastPoint.passRate - prevPoint.passRate) * 100);
    const change = delta === 0 ? "持平" : `${delta > 0 ? "+" : ""}${delta.toString()}pp`;
    passTrend = {
      dir: delta === 0 ? "flat" : delta > 0 ? "up" : "down",
      text: `单日：${lastPoint.date.slice(5)} 较 ${prevPoint.date.slice(5)} ${change}`,
    };
  }

  return (
    <section className="grid grid-cols-1 gap-3 sm:grid-cols-3" data-testid="analytics-gauges">
      <MetricCard
        title="发布就绪度"
        value={readiness.score}
        sub={t(gate === "NOT_CONFIGURED" ? "gate.baseline" : "gate.score")}
        helper={
          blockerCount === 0
            ? gateLabel
            : t("gate.withBlockers", { label: gateLabel, total: blockerCount })
        }
        helperTone={blockerCount > 0 ? "bad" : gate === "PASS" ? "good" : "neutral"}
      />
      <MetricCard
        title="测试覆盖率"
        value={coveragePct}
        sub="已关联需求的用例"
        helper={
          totalCases === 0
            ? "尚未关联需求"
            : `已关联 ${totalCovered.toString()} / ${totalCases.toString()} 个用例`
        }
        helperTone={totalCases === 0 ? "muted" : "neutral"}
      />
      <MetricCard
        title="通过率"
        value={passPct}
        sub="最近 7 天"
        helper={passPct === null ? "暂无已完成的执行" : `计入 ${passRate.total.toString()} 次执行`}
        helperTone={passPct === null ? "muted" : "neutral"}
        trend={passTrend}
      />
    </section>
  );
}

function TrendPill({ trend }: { trend: NonNullable<Trend> }): React.ReactElement {
  const Icon = trend.dir === "up" ? ArrowUpRight : trend.dir === "down" ? ArrowDownRight : Minus;
  const tone = trend.dir === "up" ? "text-accent" : trend.dir === "down" ? "text-red" : "text-fg-4";
  return (
    <span className={cn("inline-flex items-center gap-1 text-[11px] font-medium", tone)}>
      <Icon className="h-3 w-3" />
      {trend.text}
    </span>
  );
}

function MetricCard({
  title,
  value,
  sub,
  helper,
  helperTone = "neutral",
  trend,
}: {
  title: string;
  value: number | null;
  sub: string;
  helper: string;
  helperTone?: "good" | "bad" | "muted" | "neutral";
  trend?: Trend;
}): React.ReactElement {
  const helperCls =
    helperTone === "good"
      ? "text-accent"
      : helperTone === "bad"
        ? "text-amber"
        : helperTone === "muted"
          ? "text-fg-5"
          : "text-fg-3";
  return (
    <div
      className="flex items-center gap-4 rounded-md border border-border bg-bg-elev-1 p-4 transition-colors hover:border-border-strong"
      data-testid="analytics-gauge-block"
    >
      {value === null ? (
        <span className="grid size-[90px] shrink-0 place-items-center font-mono text-xl text-fg-4">—</span>
      ) : (
        <SmallGauge value={value} />
      )}
      <div className="flex min-w-0 flex-col gap-1">
        <span className="text-[13px] font-semibold text-fg-1">{title}</span>
        <span className="text-[11.5px] text-fg-4">{sub}</span>
        <span className={cn("text-[11.5px]", helperCls)}>{helper}</span>
        {trend && <TrendPill trend={trend} />}
      </div>
    </div>
  );
}

function TrendCard(): React.ReactElement {
  const { data } = useAnalyticsPassRate("14d");
  const total = data.total;
  return (
    <section
      className="flex min-w-0 flex-col rounded-xl border border-border bg-bg-elev-1 p-4 sm:p-5"
      data-testid="analytics-trend"
    >
      <header className="mb-3 flex items-start justify-between">
        <div>
          <h3 className="text-[13px] font-semibold text-fg-1">通过率趋势</h3>
          <p className="text-[11.5px] text-fg-4">按日统计，最近 14 天</p>
        </div>
        <span className="font-mono text-[11px] text-fg-4">{total.toString()} 次执行</span>
      </header>
      <PassRateChart data={data} />
    </section>
  );
}

function FlakyCard(): React.ReactElement {
  const { data } = useAnalyticsFlaky(5);
  const empty = data.items.length === 0;
  return (
    <section
      className="flex min-w-0 flex-col rounded-xl border border-border bg-bg-elev-1 p-4 sm:p-5"
      data-testid="analytics-flaky"
    >
      <header className="mb-3 flex items-center justify-between">
        <div>
          <h3 className="text-[13px] font-semibold text-fg-1">不稳定用例排行</h3>
          <p className="text-[11.5px] text-fg-4">通过/失败结果不一致的历史</p>
        </div>
        <Flame className="h-3.5 w-3.5 text-amber" aria-hidden="true" />
      </header>
      {empty ? (
        <div
          className="flex flex-1 flex-col items-center justify-center gap-2 rounded-md border border-dashed border-border py-6 text-center"
          data-testid="analytics-flaky-empty"
        >
          <span className="flex h-9 w-9 items-center justify-center rounded-full bg-accent/10">
            <ShieldCheck className="h-4 w-4 text-accent" aria-hidden="true" />
          </span>
          <span className="text-[13px] font-medium text-fg-1">无不稳定用例</span>
          <span className="max-w-[240px] text-[11.5px] leading-snug text-fg-4">
            所选时间段内没有测试用例出现不一致的结果。
          </span>
          <span className="mt-0.5 inline-flex items-center rounded-full border border-accent/30 bg-accent/10 px-2 py-0.5 text-[10px] font-medium uppercase tracking-wide text-accent">
            稳定
          </span>
        </div>
      ) : (
        <ul className="flex flex-col gap-1">
          {data.items.map((it) => {
            const pct = Math.round(it.flakeRate * 100);
            const tone = pct >= 15 ? "text-red" : pct >= 8 ? "text-amber" : "text-fg-1";
            return (
              <li
                key={it.caseId}
                className="flex items-center gap-3 rounded-md px-2 py-1.5 text-[12.5px] transition-colors hover:bg-bg-elev-2"
                data-testid="analytics-flaky-row"
              >
                <span className="font-mono text-[11px] text-fg-3">{it.publicId}</span>
                <div className="h-1 flex-1 overflow-hidden rounded-full bg-bg-elev-3">
                  <span
                    className={cn("block h-full rounded-full", pct >= 15 ? "bg-red" : "bg-amber")}
                    style={{ width: `${Math.min(pct, 100).toString()}%` }}
                  />
                </div>
                <span className="font-mono tabular-nums">
                  <span className={tone}>{pct}%</span>{" "}
                  <span className="text-fg-5">/ {it.sampleSize}</span>
                </span>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

function HeatmapCard(): React.ReactElement {
  const { data } = useAnalyticsHeatmap(14);
  return (
    <section
      className="min-w-0 rounded-xl border border-border bg-bg-elev-1 p-4 sm:p-5"
      data-testid="analytics-heatmap-card"
    >
      <header className="mb-4 flex items-center justify-between">
        <div>
          <h3 className="text-[13px] font-semibold text-fg-1">执行热力图</h3>
          <p className="text-[11.5px] text-fg-4">按小时统计的执行 · 最近 14 天（04:00–23:00）</p>
        </div>
      </header>
      <Heatmap cells={data.cells} />
    </section>
  );
}

function AnalyticsBody(): React.ReactElement {
  return (
    <div className="flex flex-col gap-4">
      <GaugesRow />
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <TrendCard />
        <FlakyCard />
      </div>
      <HeatmapCard />
    </div>
  );
}

function AnalyticsError({ reset }: { reset: () => void }): React.ReactElement {
  return (
    <EmptyState
      icon={AlertTriangle}
      title="分析数据加载失败"
      action={{ label: "重试", onClick: reset }}
    />
  );
}

function Analytics(): React.ReactElement {
  const { t } = useTranslation();
  return (
    <section className="flex flex-col gap-4" data-testid="analytics-screen">
      <header>
        <h2 className="text-page-title font-extrabold leading-[1.14] tracking-[-.027em] text-fg-1">
          {t("analytics.title")}
        </h2>
      </header>
      <ErrorBoundary fallback={({ reset }) => <AnalyticsError reset={reset} />}>
        <Suspense fallback={<AnalyticsSkeleton />}>
          <AnalyticsBody />
        </Suspense>
      </ErrorBoundary>
    </section>
  );
}

export const Route = createFileRoute("/_app/analytics")({
  component: Analytics,
  staticData: { title: "分析" },
});
