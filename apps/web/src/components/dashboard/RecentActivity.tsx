import { Link } from "@tanstack/react-router";
import { format } from "date-fns";
import { Bug, ChevronRight, GitBranch, History } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { useDefects } from "@/hooks/use-defects";
import type { components } from "@/lib/api-types";
import { formatTimestamp, parseUtcDate } from "@/lib/date";
import { formatDuration } from "@/lib/test-case-format";

type Run = components["schemas"]["RunListItem"];
type Filter = "all" | "failed" | "passed";

function result(run: Run) {
  if (run.status === "PASS") return "passed";
  if (run.status === "FAIL" || run.status === "ERROR") return "failed";
  return "other";
}

export function RecentRunsCard({ recent }: { recent: Run[] }) {
  const { t } = useTranslation();
  const [filter, setFilter] = useState<Filter>("all");
  const groups = {
    all: recent,
    failed: recent.filter((r) => result(r) === "failed"),
    passed: recent.filter((r) => result(r) === "passed"),
  };
  const rows = groups[filter];
  const hasDuration = recent.some((run) => run.duration_ms != null);
  return (
    <section className="dv-panel dv-recent" data-testid="dashboard-recent-runs">
      <header className="dv-panel-heading">
        <h2>
          <History aria-hidden="true" />
          {t("dashboard.recent")}
        </h2>
        <Link to="/runs" className="dv-link">
          {t("dashboard.viewAll")}
          <ChevronRight size={17} aria-hidden="true" />
        </Link>
      </header>
      {recent.length === 0 ? (
        <p className="dv-empty">{t("dashboard.noRuns")}</p>
      ) : (
        <>
          <div className="dv-filters" role="group" aria-label={t("dashboard.status")}>
            {(["all", "failed", "passed"] as const).map((key) => (
              <button
                type="button"
                key={key}
                aria-pressed={filter === key}
                onClick={() => setFilter(key)}
              >
                {t("dashboard." + key)} <span>{groups[key].length}</span>
              </button>
            ))}
          </div>
          <table aria-label={t("dashboard.recent")}>
            <thead>
              <tr>
                {[
                  "run",
                  "branch",
                  "status",
                  ...(hasDuration ? ["duration"] : []),
                  "date",
                  "actions",
                ].map((key) => (
                  <th key={key} scope="col" className={"dv-col-" + key}>
                    {t("dashboard." + key)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => {
                const date = parseUtcDate(r.started_at) ?? parseUtcDate(r.created_at);
                const commit = r.commit_sha ? "@" + r.commit_sha.slice(0, 7) : "";
                return (
                  <tr key={r.id} data-testid="recent-run-row">
                    <td className="dv-col-run truncate" title={r.public_id + " · " + r.name}>
                      {r.name}
                    </td>
                    <td className="dv-col-branch" title={(r.branch || "—") + commit}>
                      <span className="flex min-w-0 items-center gap-1.5">
                        {r.branch && (
                          <GitBranch size={15} className="shrink-0" aria-hidden="true" />
                        )}
                        <span className="truncate">{r.branch || "—"}</span>
                      </span>
                    </td>
                    <td className="dv-col-status">
                      <span data-result={result(r)} className="dv-chip">
                        {t("dashboard." + r.status)}
                      </span>
                    </td>
                    {hasDuration && (
                      <td className="dv-col-duration">{formatDuration(r.duration_ms)}</td>
                    )}
                    <td className="dv-col-date" title={formatTimestamp(date)}>
                      {date ? format(date, "MM-dd HH:mm") : "—"}
                    </td>
                    <td className="dv-col-actions">
                      <Link to="/runs/$runId" params={{ runId: r.id }} className="dv-link">
                        {t("dashboard.details")}
                        <span className="sr-only"> {r.name}</span>
                      </Link>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {rows.length === 0 && (
            <p role="status" className="dv-empty">
              {t("dashboard.emptyFilter")}
            </p>
          )}
        </>
      )}
    </section>
  );
}

export function PendingDefectsCard({ projectId }: { projectId: string }) {
  const { t } = useTranslation();
  const { data: open } = useDefects({ status: "OPEN", projectId });
  const { data: active } = useDefects({ status: "IN_PROGRESS", projectId });
  // 与 KPI 的未解决口径相同，取两个按创建时间倒序的队列中最新的两项。
  const items = [
    ...open.items.filter((d) => d.status === "OPEN").slice(0, 2),
    ...active.items.filter((d) => d.status === "IN_PROGRESS").slice(0, 2),
  ]
    .sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at))
    .slice(0, 2);
  return (
    <section className="dv-panel dv-defects" data-testid="dashboard-defects">
      <header className="dv-panel-heading">
        <h2>
          <Bug aria-hidden="true" />
          {t("dashboard.pendingDefects")}
        </h2>
        <Link to="/defects" className="dv-link">
          {t("dashboard.viewWorkspaceDefects")}
          <ChevronRight size={17} aria-hidden="true" />
        </Link>
      </header>
      {items.length ? (
        <ul>
          {items.map((item) => (
            <li key={item.id} className="flex items-center gap-3">
              <span className="dv-chip" data-severity={item.severity}>
                {t("dashboard." + item.severity)}
              </span>
              {item.run_id ? (
                <Link
                  className="min-w-0 flex-1 truncate hover:text-accent"
                  to="/runs/$runId"
                  params={{ runId: item.run_id }}
                  title={item.title + " · " + t("defects.openRun")}
                >
                  {item.title}
                </Link>
              ) : (
                <span className="min-w-0 flex-1 truncate" title={item.title}>
                  {item.title}
                </span>
              )}
              <span className="shrink-0 text-sm text-fg-3">{item.public_id}</span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="dv-empty">{t("defects.empty")}</p>
      )}
    </section>
  );
}
