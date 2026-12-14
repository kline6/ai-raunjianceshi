import { useMutation, useQueryClient } from "@tanstack/react-query";
import { createFileRoute, useNavigate } from "@tanstack/react-router";
import {
  AlertTriangle,
  Bot,
  CalendarDays,
  Check,
  ChevronDown,
  Clock,
  Play,
  ShieldCheck,
  Sparkles,
  X,
} from "lucide-react";
import { Suspense, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";

import { DashboardAnalytics } from "@/components/dashboard/DashboardAnalytics";
import { OnboardingCard } from "@/components/dashboard/OnboardingCard";
import { QuickActions } from "@/components/dashboard/QuickActions";
import { PendingDefectsCard, RecentRunsCard } from "@/components/dashboard/RecentActivity";
import { DashboardSkeleton } from "@/components/dashboard/skeleton";
import { DisabledTooltip } from "@/components/shared/DisabledTooltip";
import { EmptyState } from "@/components/shared/EmptyState";
import { ErrorBoundary } from "@/components/shared/ErrorBoundary";
import { FirstProjectBootstrap } from "@/components/shared/FirstProjectBootstrap";
import { Gauge } from "@/components/shared/Gauge";
import { Button } from "@/components/ui/button";
import { gateLabelKey } from "@/hooks/use-analytics";
import { useCurrentUser } from "@/hooks/use-current-user";
import {
  type AgentActivityEntry,
  useAgentActivity,
  useDashboardCoverage,
  useDashboardKpis,
  useDashboardPassRate,
  useDashboardReadiness,
  useRecentRuns,
} from "@/hooks/use-dashboard";
import { useExecutionReady } from "@/hooks/use-feature-enabled";
import { usePermissions } from "@/hooks/use-permissions";
import { useProject } from "@/hooks/use-projects";
import { api, ApiError } from "@/lib/api-client";
import type { components } from "@/lib/api-types";
import { formatTimestamp } from "@/lib/date";
import { cn } from "@/lib/utils";
import { useActiveProject } from "@/stores/use-active-project";
import { useActiveWorkspace } from "@/stores/use-active-workspace";

import "@/components/dashboard/dashboard.css";

function AgentActivityCard() {
  const { t } = useTranslation();
  const ready = useExecutionReady();
  const { data } = useAgentActivity(5);
  // 当前审计接口使用 createdAt 和 resourceType，兼容旧版动态消息。
  const items: (AgentActivityEntry | components["schemas"]["AuditLogRead"])[] = data.items ?? [];
  return (
    <section className="dv-panel" data-testid="dashboard-agent-activity">
      <header className="dv-panel-heading">
        <h2>{t("dashboard.activity")}</h2>
        <Sparkles size={20} className="text-accent" aria-hidden="true" />
      </header>
      {items.length === 0 ? (
        <p className="dv-empty">
          <Bot size={30} aria-hidden="true" />
          {t(ready ? "dashboard.agentEmpty" : "dashboard.agentDisabled")}
        </p>
      ) : (
        <ul className="mt-3 grid gap-2">
          {items.map((entry) => (
            <li key={entry.id} className="break-words text-sm">
              <div>{"message" in entry ? entry.message : entry.action}</div>
              <div className="text-xs text-fg-3">
                {"createdAt" in entry
                  ? [entry.resourceType, entry.resourceId, formatTimestamp(entry.createdAt)]
                      .filter(Boolean)
                      .join(" · ")
                  : [entry.actor, entry.action, formatTimestamp(entry.at)].join(" · ")}
              </div>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

type GateProps = { readiness: ReturnType<typeof useDashboardReadiness> };

function ReadinessCard({ readiness }: GateProps): React.ReactElement {
  const { t } = useTranslation();
  const { data } = readiness;
  if (readiness.isError) {
    return (
      <EmptyState
        icon={AlertTriangle}
        title={t("gate.unknown")}
        action={{ label: t("gate.retry"), onClick: () => void readiness.refetch() }}
      />
    );
  }
  if (!data) return <p role="status">{t("gate.checking")}</p>;
  const blockers = (data.blockers ?? []).filter((b) => b.type !== "gating_suite");
  const gate = data.gate_status;
  const GateIcon =
    gate === "PASS" ? Check : gate === "RUNNING" || gate === "QUEUED" ? Clock : AlertTriangle;
  return (
    <section className="dv-panel" data-testid="dashboard-readiness">
      <header className="dv-panel-heading mb-3">
        <div>
          <h2>{t("dashboard.readiness")}</h2>
          <p className="mt-1 text-sm text-fg-3">
            {t(gate === "NOT_CONFIGURED" ? "gate.baseline" : "gate.score")}
          </p>
        </div>
        <ShieldCheck className="h-4 w-4 text-fg-4" aria-hidden="true" />
      </header>
      <div className="flex flex-wrap items-center gap-5">
        <Gauge value={data.score} label={t("dashboard.score")} />
        <ul className="min-w-32 flex-1 space-y-2 break-words text-sm">
          <li className="flex items-center gap-2 text-fg-3" aria-live="polite">
            <GateIcon
              className={cn("h-3.5 w-3.5", gate === "PASS" ? "text-success" : "text-amber")}
              aria-hidden="true"
            />
            {t(gateLabelKey(gate))}
          </li>
          {blockers.map((b, i) => (
            <li
              key={`${b.type}-${i.toString()}`}
              className="flex items-start gap-2 text-fg-3"
              data-testid="readiness-blocker"
            >
              <X className="mt-0.5 h-3.5 w-3.5 shrink-0 text-red" aria-hidden="true" />
              <div className="flex flex-col">
                <span className="text-fg-1">{b.message}</span>
                <span className="font-mono text-[10.5px] text-fg-5">{b.type}</span>
              </div>
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}

interface PeriodProps {
  days: number;
  setDays: (days: number) => void;
}

function DashboardHeader({ readiness, days, setDays }: GateProps & PeriodProps) {
  const projectId = useActiveProject((s) => s.projectId);
  const ready = useExecutionReady();
  const { data: project, isError, isLoading } = useProject(projectId);
  const { canWriteTests, role } = usePermissions();
  const gate = project?.gating_suite_id;
  const gateStatus = readiness.data?.gate_status;
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const submitting = useRef(false);
  const dispatch = useMutation({
    mutationFn: async ({
      suiteId,
      gatingProjectId,
    }: {
      suiteId: string;
      gatingProjectId: string;
    }) =>
      (
        await api.post<components["schemas"]["RunPublic"]>(`/suites/${suiteId}/run`, {
          env: "staging",
          gatingProjectId,
        })
      ).data,
    onSuccess: async (run, { gatingProjectId }) => {
      void queryClient.invalidateQueries({ queryKey: ["runs"] });
      void queryClient.invalidateQueries({ queryKey: ["analytics"] });
      if (useActiveProject.getState().projectId === gatingProjectId) {
        await navigate({ to: "/runs/$runId", params: { runId: run.id } });
      }
    },
    onError: (error, { gatingProjectId }) => {
      const code = error instanceof ApiError ? error.code : "";
      const messages: Record<string, string> = {
        GATE_CHANGED: "gate.changed",
        GATE_ALREADY_RUNNING: "gate.alreadyRunning",
        GATE_NO_STEPS: "gate.noSteps",
        LLM_NOT_READY: "cases.verify",
      };
      toast.error(t(messages[code] ?? "gate.launchError"));
      void queryClient.invalidateQueries({ queryKey: ["project", gatingProjectId] });
      void queryClient.invalidateQueries({ queryKey: ["analytics", "readiness", gatingProjectId] });
    },
    onSettled: () => {
      submitting.current = false;
    },
  });
  const disabledReason = (): string | undefined => {
    if (!projectId) return t("gate.configure");
    if (isError || readiness.isError) return t("gate.unknown");
    if (isLoading || readiness.isPending) return t("gate.checking");
    if (!gate || gateStatus === "NOT_CONFIGURED") return t("gate.configure");
    if (!role || !canWriteTests) return t("gate.noPermission");
    if (!ready) return t("cases.verify");
    if (dispatch.isPending) return t("cases.queuing");
    if (
      !gateStatus ||
      !["NOT_RUN", "PASS", "INCOMPLETE", "FAIL", "ERROR", "CANCELLED", "INTERRUPTED"].includes(
        gateStatus,
      )
    ) {
      return t(gateLabelKey(gateStatus));
    }
    return undefined;
  };
  const reason = disabledReason();
  const { data: user } = useCurrentUser();
  const workspaceId = useActiveWorkspace((s) => s.workspaceId);
  const workspace = user.memberships.find((m) => m.workspace_id === workspaceId)?.workspace.name;
  const context = [workspace, project?.name].filter(Boolean).join(" / ");
  const runButton = (
    <Button
      type="button"
      className="dv-run-suite"
      disabled={Boolean(reason)}
      title={reason ?? t("gate.run")}
      aria-label={t("gate.run")}
      aria-description={reason}
      onClick={() => {
        if (reason || !gate || !projectId || submitting.current) return;
        submitting.current = true;
        dispatch.mutate({ suiteId: gate, gatingProjectId: projectId });
      }}
    >
      <Play className="size-5" strokeWidth={2.5} aria-hidden="true" />
      {t(dispatch.isPending ? "cases.queuing" : "dashboard.runSuite")}
    </Button>
  );
  return (
    <header className="dv-heading" data-testid="dashboard-header">
      <div className="flex min-w-0 items-baseline gap-4">
        <h1>{t("dashboard.overview")}</h1>
        {context && (
          <span className="truncate text-fg-2" title={context}>
            {context}
          </span>
        )}
      </div>
      {projectId && (
        <div className="dv-controls">
          <label className="dv-period">
            <CalendarDays size={20} aria-hidden="true" />
            <select
              aria-label={t("dashboard.period")}
              value={days}
              onChange={(event) => setDays(Number(event.target.value))}
            >
              {[7, 14, 30].map((n) => (
                <option key={n} value={n}>
                  {t("dashboard.lastDays", { days: n })}
                </option>
              ))}
            </select>
            <ChevronDown size={18} aria-hidden="true" />
          </label>
          {reason ? <DisabledTooltip reason={reason}>{runButton}</DisabledTooltip> : runButton}
        </div>
      )}
    </header>
  );
}

function DashboardError({ reset }: { reset: () => void }) {
  const { t } = useTranslation();
  return (
    <EmptyState
      icon={AlertTriangle}
      title={t("dashboard.loadError")}
      subtitle={t("dashboard.loadErrorHint")}
      action={{ label: t("gate.retry"), onClick: reset }}
    />
  );
}

function PanelBoundary({ children }: { children: React.ReactNode }) {
  return (
    <ErrorBoundary fallback={({ reset }) => <DashboardError reset={reset} />}>
      {children}
    </ErrorBoundary>
  );
}

function DashboardBody({ readiness, days, projectId }: GateProps & Pick<PeriodProps, "days"> & { projectId: string }) {
  const { isOwner, isAdmin } = usePermissions();
  const canReadAudit = isOwner || isAdmin;
  const period = days + "d";
  const { data: kpis } = useDashboardKpis(period);
  const { data: trends } = useDashboardPassRate(period);
  const { data: coverage } = useDashboardCoverage();
  const { data: runs } = useRecentRuns(5);
  const recent = runs.items.slice(0, 5);

  return (
    <>
      <DashboardAnalytics
        kpis={kpis}
        trends={trends}
        suites={coverage.bySuite ?? []}
        recent={recent}
      />
      <div className="dv-columns">
        <RecentRunsCard recent={recent} />
        <div className="dv-side">
          <PanelBoundary>
            <PendingDefectsCard projectId={projectId} />
          </PanelBoundary>
          <OnboardingCard />
        </div>
      </div>
      <PanelBoundary>
        <QuickActions />
      </PanelBoundary>
      <div className={canReadAudit ? "dv-columns" : undefined}>
        <ReadinessCard readiness={readiness} />
        {canReadAudit && (
          <PanelBoundary>
            <AgentActivityCard />
          </PanelBoundary>
        )}
      </div>
    </>
  );
}

function Dashboard() {
  const projectId = useActiveProject((s) => s.projectId);
  const readiness = useDashboardReadiness();
  const [days, setDays] = useState(7);

  return (
    <section className="dv-overview" data-testid="dashboard-screen">
      <DashboardHeader readiness={readiness} days={days} setDays={setDays} />
      {/* 无项目时避免调用项目级分析接口。切换项目后重置局部筛选和弹窗。 */}
      {projectId === null ? (
        <FirstProjectBootstrap />
      ) : (
        <PanelBoundary key={projectId}>
          <Suspense fallback={<DashboardSkeleton />}>
            <DashboardBody readiness={readiness} days={days} projectId={projectId} />
          </Suspense>
        </PanelBoundary>
      )}
    </section>
  );
}

export const Route = createFileRoute("/_app/dashboard")({
  component: Dashboard,
  staticData: { title: "仪表盘" },
});
