import { createFileRoute, useNavigate } from "@tanstack/react-router";
import { AlertTriangle, Bug, ExternalLink, Play } from "lucide-react";
import { Suspense } from "react";
import { useTranslation } from "react-i18next";

import { DefectsSkeleton } from "@/components/defects/skeleton";
import { Gated } from "@/components/gating/Gated";
import { AgentInsightCallout } from "@/components/shared/AgentInsightCallout";
import { DisabledTooltip } from "@/components/shared/DisabledTooltip";
import { EmptyState } from "@/components/shared/EmptyState";
import { ErrorBoundary } from "@/components/shared/ErrorBoundary";
import { StatusBadge } from "@/components/shared/StatusBadge";
import { Button } from "@/components/ui/button";
import { useDefects, useFetchDefectDetail } from "@/hooks/use-defects";
import type { components } from "@/lib/api-types";
import { formatRelativeTime } from "@/lib/date";
import { cn } from "@/lib/utils";
import { useCapabilities } from "@/stores/use-capabilities";

type Defect = components["schemas"]["DefectListItem"];

function severityClass(sev: Defect["severity"]): string {
  switch (sev) {
    case "CRITICAL":
      return "bg-red/15 text-red border-red/20";
    case "HIGH":
      return "bg-red/10 text-red border-red/20";
    case "MEDIUM":
      return "bg-amber/10 text-amber border-amber/20";
    default:
      return "bg-bg-elev-2 text-fg-3 border-border";
  }
}

function statusBadgeForDefect(status: Defect["status"]): "fail" | "warn" | "neutral" | "pass" {
  switch (status) {
    case "OPEN":
      return "fail";
    case "IN_PROGRESS":
      return "warn";
    case "RESOLVED":
    case "CLOSED":
      return "pass";
    default:
      return "neutral";
  }
}

// 模型已就绪并不表示每条缺陷都有有效诊断。证据不足时后端返回 MANUAL_TRIAGE。
function hasDiagnosis(defect: Defect): boolean {
  return defect.agent_diagnosis_kind !== "MANUAL_TRIAGE" && Boolean(defect.diagnosis_summary?.trim());
}

function DefectCard({ defect }: { defect: Defect }): React.ReactElement {
  const { t } = useTranslation();
  const showAgent = useCapabilities((s) => s.capabilities?.llm.status === "ready");
  const navigate = useNavigate();
  const fetchDetail = useFetchDefectDetail();

  const openRun = (runId: string): void => {
    void navigate({ to: "/runs/$runId", params: { runId } });
  };
  const handleOpenRun = (): void => {
    if (defect.run_id) return openRun(defect.run_id);
    fetchDetail.mutate(defect.id, {
      onSuccess: (detail) => {
        const runId = detail.run_id ?? detail.run_public_id;
        if (runId) openRun(runId);
      },
    });
  };
  const openRunPending = fetchDetail.isPending;
  const noLinkedRun =
    defect.run_id === null ||
    (fetchDetail.isSuccess && !fetchDetail.data.run_id && !fetchDetail.data.run_public_id);
  const confidence = defect.diagnosis_confidence;

  return (
    <article
      data-testid="defect-card"
      data-defect-id={defect.public_id}
      className="flex min-w-0 flex-col gap-3 rounded-xl border border-border bg-bg-elev-1 p-4 sm:p-5"
    >
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <span
            className={cn(
              "inline-flex items-center rounded-full border px-2 py-0.5 text-[10.5px] font-medium uppercase tracking-wide",
              severityClass(defect.severity),
            )}
            data-testid="defect-severity"
          >
            {defect.severity}
          </span>
          <StatusBadge status={statusBadgeForDefect(defect.status)} label={defect.status} />
          <span
            className="rounded-md border border-blue/20 bg-blue/10 px-2 py-0.5 font-mono text-[11px] text-blue"
            data-testid="defect-public-id"
          >
            {defect.public_id}
          </span>
          <span className="font-mono text-[10.5px] text-fg-5">
            {formatRelativeTime(defect.created_at)}
          </span>
        </div>
        <div className="flex items-center gap-1.5">
          <Button type="button" size="sm" variant="outline" disabled>
            <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
            {t("defects.viewJira")}
          </Button>
          {noLinkedRun ? (
            <DisabledTooltip reason={t("defects.noLinkedRun")}>
              <Button type="button" size="sm" disabled>
                <Play className="h-3.5 w-3.5" aria-hidden="true" />
                {t("defects.openRun")}
              </Button>
            </DisabledTooltip>
          ) : (
            <Button
              type="button"
              size="sm"
              data-testid="defect-open-run-btn"
              disabled={openRunPending}
              onClick={handleOpenRun}
            >
              <Play className="h-3.5 w-3.5" aria-hidden="true" />
              {openRunPending ? t("defects.loading") : t("defects.openRun")}
            </Button>
          )}
        </div>
      </header>

      {fetchDetail.isError && (
        <p role="alert" className="text-sm text-red">
          {t("defects.openRunError", { reason: fetchDetail.error.message })}
        </p>
      )}
      <h3 className="text-[14px] font-semibold text-fg-1">{defect.title}</h3>

      <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
        <pre
          className="overflow-auto rounded-md bg-bg-code p-3 font-mono text-[11.5px] leading-relaxed text-fg-3"
          data-testid="defect-stack"
        >
          <code className="whitespace-pre-wrap break-words">
            {defect.failure_message?.trim() || t("defects.noEvidence")}
          </code>
        </pre>
        <div className="min-w-0" data-testid="defect-diagnosis-area">
          {showAgent && hasDiagnosis(defect) ? (
            <Gated
              feature="ai_diagnose"
              fallback={<ManualTriageCard kind={defect.agent_diagnosis_kind} />}
            >
              <AgentInsightCallout
                title={t("defects.aiDiagnosis")}
                {...(confidence != null ? { confidence } : {})}
                body={
                  <>
                    <strong>{defect.agent_diagnosis_kind}</strong>
                    <p className="whitespace-pre-wrap break-words">{defect.diagnosis_summary}</p>
                  </>
                }
              />
            </Gated>
          ) : (
            <ManualTriageCard kind={defect.agent_diagnosis_kind} />
          )}
        </div>
      </div>

      <footer className="flex flex-wrap items-center gap-3 border-t border-border pt-3 font-mono text-[11px] text-fg-4">
        <span>{t("defects.component", { value: defect.component ?? "—" })}</span>
        <span>{t("defects.assignee", { value: defect.assignee_id ?? "—" })}</span>
        <span>{t("defects.updated", { time: formatRelativeTime(defect.updated_at) })}</span>
      </footer>
    </article>
  );
}

function ManualTriageCard({
  kind,
}: {
  kind: components["schemas"]["DiagnosisKind"];
}): React.ReactElement {
  const { t } = useTranslation();
  return (
    <div
      data-testid="defect-manual-triage"
      className="flex h-full flex-col items-start justify-center gap-1 rounded-md border border-border bg-bg-elev-2 p-3 text-fg-3"
    >
      <div className="text-[12.5px] font-semibold text-fg-1">{t("defects.triage")}</div>
      <p className="text-[12px]">
        <span className="font-mono text-fg-4">{kind}</span> · {t("defects.reviewRun")}
      </p>
    </div>
  );
}

function DefectsList(): React.ReactElement {
  const { t } = useTranslation();
  const { data } = useDefects({ status: "OPEN" });
  const items = data.items;

  if (items.length === 0) {
    return (
      <EmptyState
        icon={Bug}
        title={t("defects.empty")}
        subtitle={t("defects.emptyHint")}
      />
    );
  }

  return (
    <div className="flex flex-col gap-3.5" data-testid="defects-list">
      {items.map((d) => (
        <DefectCard key={d.id} defect={d} />
      ))}
    </div>
  );
}

function DefectsHeader(): React.ReactElement {
  const { t } = useTranslation();
  return (
    <header className="flex flex-wrap items-center justify-between gap-2" data-testid="defects-header">
      <div className="flex items-center gap-2.5">
        <h2 className="text-page-title font-extrabold leading-[1.14] tracking-[-.027em] text-fg-1">
          {t("defects.title")}
        </h2>
        <Suspense fallback={null}>
          <OpenCountBadge />
        </Suspense>
      </div>
      <Gated feature="ai_diagnose" fallback={null}>
        <Suspense fallback={null}>
          <AutoFiledBadge />
        </Suspense>
      </Gated>
    </header>
  );
}

function OpenCountBadge(): React.ReactElement | null {
  const { t } = useTranslation();
  const { data } = useDefects({ status: "OPEN" });
  if (data.items.length === 0) return null;
  return (
    <span
      data-testid="defects-open-count"
      className="inline-flex items-center rounded-full bg-red/15 px-2 py-0.5 text-[11px] font-medium text-red"
    >
      {t("defects.openCount", { total: data.items.length, more: data.meta.nextCursor ? "+" : "" })}
    </span>
  );
}

function AutoFiledBadge(): React.ReactElement | null {
  const { t } = useTranslation();
  const { data } = useDefects({ status: "OPEN" });
  const total = data.items.filter(
    (item) => item.created_by === "system" && hasDiagnosis(item),
  ).length;
  if (!total) return null;
  return (
    <span
      data-testid="defects-auto-filed"
      className="inline-flex items-center rounded-full border border-violet/30 bg-violet/10 px-2 py-0.5 text-[11px] font-medium text-violet"
    >
      {t("defects.autoFiled", { total })}
    </span>
  );
}

function DefectsError({ reset }: { reset: () => void }): React.ReactElement {
  const { t } = useTranslation();
  return (
    <EmptyState
      icon={AlertTriangle}
      title={t("defects.loadError")}
      action={{ label: t("defects.retry"), onClick: reset }}
    />
  );
}

function Defects(): React.ReactElement {
  return (
    <section className="flex flex-col gap-4" data-testid="defects-screen">
      <ErrorBoundary fallback={({ reset }) => <DefectsError reset={reset} />}>
        <DefectsHeader />
        <Suspense fallback={<DefectsSkeleton />}>
          <DefectsList />
        </Suspense>
      </ErrorBoundary>
    </section>
  );
}

export const Route = createFileRoute("/_app/defects")({
  component: Defects,
  staticData: { title: "缺陷" },
});
