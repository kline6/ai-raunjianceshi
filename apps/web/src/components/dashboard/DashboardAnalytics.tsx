import { Link } from "@tanstack/react-router";
import {
  ChartNoAxesCombined,
  ChartPie,
  ChevronRight,
  CircleCheck,
  CirclePlay,
  Layers,
  TriangleAlert,
} from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { PassRateChart } from "@/components/dashboard/PassRateChart";
import type { components } from "@/lib/api-types";
import { formatDuration } from "@/lib/test-case-format";

type Run = components["schemas"]["RunListItem"];
type Suite = components["schemas"]["CoverageSuiteRow"];

interface AnalyticsProps {
  kpis: components["schemas"]["KpisOut"];
  trends: components["schemas"]["PassRateSeriesOut"];
  suites: Suite[];
  recent: Run[];
}

function percent(rate: number): string {
  return Math.round(rate * 100) + "%";
}

// 窗口内的总执行次数包含排队、取消和中断。只有 PASS/FAIL/ERROR 才有通过率。
function BranchResults({ recent }: { recent: Run[] }) {
  const { t } = useTranslation();
  const branches = new Map<string, { passed: number; failed: number }>();
  for (const run of recent) {
    if (!run.branch || !["PASS", "FAIL", "ERROR"].includes(run.status)) continue;
    const item = branches.get(run.branch) ?? { passed: 0, failed: 0 };
    if (run.status === "PASS") item.passed++;
    else item.failed++;
    branches.set(run.branch, item);
  }
  return (
    <section className="dv-branches">
      <header className="flex flex-wrap items-baseline justify-between gap-x-2">
        <h3 className="font-semibold">{t("dashboard.branches")}</h3>
        <span className="text-sm text-fg-3">{t("dashboard.sample", { count: recent.length })}</span>
      </header>
      {branches.size ? (
        <ul className="dv-branch-list">
          {Array.from(branches, ([name, { passed, failed }]) => (
            <li key={name} className="dv-branch-item">
              <span className="truncate" title={name}>
                {name}
              </span>
              <div className="dv-bar flex bg-chart-danger" aria-hidden="true">
                <div
                  className="bg-chart-success"
                  style={{ width: percent(passed / (passed + failed)) }}
                />
              </div>
              <span className="tabular-nums text-right">
                <span className="sr-only">{t("dashboard.passed")}</span>
                <span className="text-success">{passed}</span>
                <span className="mx-1.5 text-fg-4">/</span>
                <span className="sr-only">{t("dashboard.failed")}</span>
                <span className="text-red">{failed}</span>
              </span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-base text-fg-3">
          {t(recent.length ? "dashboard.noBranch" : "dashboard.noRuns")}
        </p>
      )}
    </section>
  );
}

function resultTotals({ kpis, trends }: Pick<AnalyticsProps, "kpis" | "trends">) {
  const hasResults = kpis.runCount > 0 && trends.total > 0;
  // 两个接口独立查询。数据跨窗口变化或数量无法还原为整数时只展示占比，不拼凑计数。
  const rawPassed = trends.total * kpis.passRate;
  const passed = Math.round(rawPassed);
  const exact = trends.total <= kpis.runCount && Math.abs(rawPassed - passed) < 1e-6;
  return { hasResults, exact, passed, failed: trends.total - passed };
}

function ResultsCard({ kpis, trends, recent }: Omit<AnalyticsProps, "suites">) {
  const { t } = useTranslation();
  const [trend, setTrend] = useState(false);
  const { hasResults, exact, passed, failed } = resultTotals({ kpis, trends });
  const duration = kpis.avgDurationMs > 0 ? formatDuration(Math.round(kpis.avgDurationMs)) : "—";
  return (
    <section className="dv-panel dv-results" data-testid="dashboard-pass-rate">
      <header className="dv-panel-heading">
        <h2>
          <ChartPie aria-hidden="true" />
          {t(trend ? "dashboard.trend" : "dashboard.results")}
        </h2>
        <div className="flex items-center gap-3 text-sm text-fg-3">
          <span>
            {t("dashboard.avgDuration")} <b className="font-medium text-fg-2">{duration}</b>
          </span>
          <button
            type="button"
            className="dv-link"
            onClick={() => setTrend(!trend)}
            title={t(trend ? "dashboard.showResults" : "dashboard.trend")}
            aria-label={t(trend ? "dashboard.showResults" : "dashboard.trend")}
          >
            <ChartNoAxesCombined size={20} aria-hidden="true" />
          </button>
        </div>
      </header>
      {trend ? (
        <PassRateChart data={trends} />
      ) : (
        <div className="dv-breakdown">
          <div className="dv-donut-group">
            <div className="dv-donut">
              <svg viewBox="0 0 174 174" fill="none" strokeWidth="24" aria-hidden="true">
                <circle
                  cx="87"
                  cy="87"
                  r="75"
                  stroke={hasResults ? "var(--color-chart-danger)" : "var(--color-track)"}
                />
                {hasResults && (
                  <circle
                    cx="87"
                    cy="87"
                    r="75"
                    pathLength="100"
                    transform="rotate(-90 87 87)"
                    stroke="var(--color-chart-success)"
                    strokeDasharray={kpis.passRate * 100 + " 100"}
                  />
                )}
              </svg>
              <strong>{hasResults ? percent(kpis.passRate) : "—"}</strong>
              <span className="text-fg-2">{t("dashboard.passRate")}</span>
            </div>
            <dl className="dv-legend">
              <dt>
                <i className="bg-chart-success" />
                {t("dashboard.passed")}
              </dt>
              <dd>{hasResults ? (exact ? passed : percent(kpis.passRate)) : "—"}</dd>
              <dt>
                <i className="bg-chart-danger" />
                {t("dashboard.failed")}
              </dt>
              <dd>{hasResults ? (exact ? failed : percent(1 - kpis.passRate)) : "—"}</dd>
            </dl>
          </div>
          <BranchResults recent={recent} />
        </div>
      )}
    </section>
  );
}

function CoverageCard({ suites }: { suites: Suite[] }) {
  const { t } = useTranslation();
  return (
    <section className="dv-panel dv-coverage" data-testid="dashboard-coverage">
      <header className="dv-panel-heading">
        <h2>
          <Layers aria-hidden="true" />
          {t("dashboard.coverage")}
        </h2>
        <Link to="/cases" className="dv-link">
          {t("dashboard.viewAll")}
          <ChevronRight size={17} aria-hidden="true" />
        </Link>
      </header>
      {suites.length ? (
        <ul className="dv-coverage-list">
          {suites.map((s) => (
            <li key={s.suiteId} className="dv-coverage-item">
              <span className="truncate" title={s.name}>
                {s.name}
              </span>
              <div className="dv-bar bg-track" aria-hidden="true">
                {s.total > 0 && (
                  <div
                    className="h-full rounded-full bg-chart-primary"
                    style={{ width: s.coverage * 100 + "%" }}
                  />
                )}
              </div>
              <span className="text-fg-2">
                {s.covered}/{s.total}
              </span>
              <b
                className="text-right font-semibold"
                title={s.total === 0 ? t("dashboard.noCases") : undefined}
              >
                {s.total > 0 ? percent(s.coverage) : "—"}
              </b>
            </li>
          ))}
        </ul>
      ) : (
        <div className="dv-empty">
          <strong>{t("dashboard.noSuites")}</strong>
          <span>{t("dashboard.coverageHint")}</span>
        </div>
      )}
    </section>
  );
}

export function DashboardAnalytics({ kpis, trends, suites, recent }: AnalyticsProps) {
  const { t } = useTranslation();
  const covered = suites.reduce((sum, s) => sum + s.covered, 0);
  const total = suites.reduce((sum, s) => sum + s.total, 0);
  const branchCount = new Set(recent.map((run) => run.branch).filter(Boolean)).size;
  const { hasResults, exact, passed, failed } = resultTotals({ kpis, trends });
  const metrics = [
    {
      key: "runCount",
      icon: CirclePlay,
      value: kpis.runCount,
      tone: "accent",
      hint: branchCount
        ? t("dashboard.branchCount", { count: recent.length, branches: branchCount })
        : t("dashboard.sample", { count: recent.length }),
    },
    {
      key: "passRate",
      icon: CircleCheck,
      value: hasResults ? percent(kpis.passRate) : "—",
      tone: "success",
      hint:
        hasResults && exact
          ? t("dashboard.outcomes", { passed, failed })
          : t("dashboard.avgDuration") +
            " " +
            (kpis.avgDurationMs ? formatDuration(Math.round(kpis.avgDurationMs)) : "—"),
    },
    {
      key: "coverage",
      icon: Layers,
      value: total ? percent(covered / total) : "—",
      tone: "accent",
      hint: total ? t("dashboard.covered", { covered, total }) : t("dashboard.noCases"),
    },
    {
      key: "defectsOpen",
      icon: TriangleAlert,
      value: kpis.defectsOpen,
      tone: "amber",
      hint: t("dashboard.workspaceScope"),
    },
  ];
  return (
    <>
      <div className="dv-kpis" data-testid="dashboard-kpis">
        {metrics.map(({ key, icon: Icon, value, tone, hint }) => (
          <div
            key={key}
            className="dv-panel dv-metric"
            data-testid="kpi-card"
            title={key === "defectsOpen" ? t("dashboard.workspaceScope") : undefined}
          >
            <span className="dv-metric-icon" data-tone={tone}>
              <Icon size={32} strokeWidth={2.25} aria-hidden="true" />
            </span>
            <div className="min-w-0">
              <span data-testid="kpi-card-label">{t("dashboard." + key)}</span>
              <strong data-testid="kpi-card-value">{value}</strong>
              <small className="dv-metric-hint">{hint}</small>
            </div>
          </div>
        ))}
      </div>
      <div className="dv-columns">
        <ResultsCard kpis={kpis} trends={trends} recent={recent} />
        <CoverageCard suites={suites} />
      </div>
    </>
  );
}
