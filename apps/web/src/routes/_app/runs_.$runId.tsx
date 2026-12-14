import { useExecutionReady } from "@/hooks/use-feature-enabled";
import { useQuery } from "@tanstack/react-query";
import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { Minimize2, Printer, RotateCw, Square } from "lucide-react";
import { useMemo, useState } from "react";

import { PrintableRunReport } from "@/components/runs/PrintableRunReport";
import { RerunSelectionDialog } from "@/components/runs/RerunSelectionDialog";
import { RunCaseExplorer } from "@/components/runs/RunCaseExplorer";
import { RunFeedbackModal } from "@/components/runs/RunFeedbackModal";
import { RunInterruptedBanner } from "@/components/runs/RunInterruptedBanner";
import { type CaseGroup } from "@/components/runs/case-grouping";
import { getRunFeedback, setRunCaseFeedback } from "@/components/runs/run-feedback";
import { RunSummaryCard } from "@/components/runs/RunSummaryCard";
import { WakeLockIndicator } from "@/components/runs/WakeLockIndicator";
import { Button } from "@/components/ui/button";
import { usePermissions } from "@/hooks/use-permissions";
import { useRunConfirmation } from "@/hooks/use-run-confirmation";
import { useCancelRun, useRerunRun, type PlaywrightConfigInput } from "@/hooks/use-runs";
import { ApiError, fetchRun } from "@/lib/api-client";
import { cn } from "@/lib/utils";
import { toast } from "sonner";

export const Route = createFileRoute("/_app/runs_/$runId")({
  component: RunDetailPage,
  staticData: { title: "执行详情" },
});

export function RunDetailPage(): React.ReactElement {
  const { runId } = Route.useParams();
  const navigate = useNavigate();
  const { canWriteTests } = usePermissions();
  const executionReady = useExecutionReady();
  const rerunMutation = useRerunRun();
  const cancelMutation = useCancelRun();
  const [rerunForbidden, setRerunForbidden] = useState(false);
  const [rerunDialogOpen, setRerunDialogOpen] = useRunConfirmation(canWriteTests && executionReady);
  const [feedback, setFeedback] = useState<Record<string, string>>(() => getRunFeedback(runId));
  const [feedbackModalOpen, setFeedbackModalOpen] = useState(false);
  const [explorerGroups, setExplorerGroups] = useState<CaseGroup[]>([]);
  const [selectedCasePublicId, setSelectedCasePublicId] = useState<string | null>(null);

  const handleFeedbackChange = (caseId: string, text: string): void => {
    const updated = setRunCaseFeedback(runId, caseId, text);
    setFeedback(updated);
  };

  const handlePrint = (): void => {
    setFeedbackModalOpen(false);
    requestAnimationFrame(() => {
      setTimeout(() => {
        window.print();
      }, 100);
    });
  };

  const { data: run } = useQuery({
    queryKey: ["run", runId] as const,
    queryFn: () => fetchRun(runId),
    refetchInterval: (query) => {
      const status = query.state.data?.status;
      const terminal =
        status === "PASS" ||
        status === "FAIL" ||
        status === "ERROR" ||
        status === "CANCELLED" ||
        status === "INTERRUPTED";
      return terminal ? false : 2000;
    },
  });

  const fallbackGroups: CaseGroup[] = useMemo(() => {
    return (run?.cases ?? []).map((c) => ({
      caseId: c.case_id,
      casePublicId: c.case_public_id,
      caseName: c.case_title || c.case_public_id,
      steps: [],
      total: c.total_steps ?? 0,
      passed: 0,
      failed: 0,
      rollup: "neutral" as const,
      durationMs: 0,
      kind: "frontend" as const,
      firstFailure: null,
    }));
  }, [run?.cases]);

  // 与 /runs 侧面板同样的守卫：进行中的执行不能被重新排队。
  const isLive = run?.status === "RUNNING" || run?.status === "QUEUED";
  const cancelDisabled = run === undefined || !isLive || cancelMutation.isPending || !canWriteTests;
  const rerunDisabled = !executionReady || !canWriteTests || run === undefined || isLive || rerunMutation.isPending;

  const dialogGroups = explorerGroups.length > 0 ? explorerGroups : fallbackGroups;
  const failedSteps = run?.summary?.failed_steps ?? 0;
  const actualFailedCasesCount = dialogGroups.filter((g) => g.rollup === "fail").length;
  const abortedCasesCount = dialogGroups.filter((g) => g.rollup === "aborted").length;
  const failedCasesCount = actualFailedCasesCount + abortedCasesCount;
  const hasActualFailures = failedSteps > 0 || actualFailedCasesCount > 0;
  const hasAbortedOnly = !hasActualFailures && abortedCasesCount > 0;
  const failedCount = failedCasesCount > 0 ? failedCasesCount : failedSteps;

  const handleCancel = (): void => {
    if (run === undefined) return;
    cancelMutation.mutate(run.id);
  };

  const handleConfirmRerun = (selectedCaseIds: string[], config?: PlaywrightConfigInput): void => {
    if (run === undefined) return;
    if (rerunDisabled) return;
    rerunMutation.mutate(
      {
        runId: run.id,
        caseIds: selectedCaseIds.length > 0 ? selectedCaseIds : undefined,
        playwrightConfig: config,
      },
      {
        onSuccess: (data) => {
          setRerunDialogOpen(false);
          const targetId = data.publicId || data.public_id || data.id;
          void navigate({ to: "/runs/$runId", params: { runId: targetId } });
        },
        onError: (err) => {
          if (err instanceof ApiError && err.status === 403) {
            setRerunForbidden(true);
          } else {
            toast.error(err.message || "触发重跑失败");
          }
        },
      },
    );
  };

  const handleRerunCase = (caseId: string): void => {
    if (run === undefined) return;
    const runConfig = run.playwrightConfig ?? undefined;
    if (rerunDisabled) return;
    rerunMutation.mutate(
      { runId: run.id, caseIds: [caseId], playwrightConfig: runConfig },
      {
        onSuccess: (data) => {
          const targetId = data.publicId || data.public_id || data.id;
          void navigate({ to: "/runs/$runId", params: { runId: targetId } });
        },
        onError: (err) => {
          if (err instanceof ApiError && err.status === 403) {
            setRerunForbidden(true);
          } else {
            toast.error(err.message || "触发重跑失败");
          }
        },
      },
    );
  };

  const targetCasePublicId = selectedCasePublicId ?? run?.cases?.[0]?.case_public_id;

  return (
    <section className="flex flex-col gap-4" data-testid="run-detail-page">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <Link
            to="/runs"
            className="text-[13px] text-fg-4 hover:text-fg-2 transition-colors"
          >
            ← Runs
          </Link>
          <span className="text-fg-5">/</span>
          <span className="font-mono text-[13px] font-semibold text-fg-1">
            {run?.public_id ?? runId}
          </span>
          <WakeLockIndicator
            isLive={isLive}
            preventSleep={
              (run?.playwrightConfig as { preventSleep?: boolean; prevent_sleep?: boolean } | null | undefined)?.preventSleep ??
              (run?.playwrightConfig as { preventSleep?: boolean; prevent_sleep?: boolean } | null | undefined)?.prevent_sleep ??
              false
            }
          />
        </div>
        <div className="flex items-center gap-2">
          <Link
            to="/runs"
            search={{ run: run?.public_id ?? runId }}
            className="inline-flex h-8 items-center gap-1.5 rounded-md border border-border bg-bg-elev-1 px-2.5 text-[12.5px] font-medium text-fg-2 hover:bg-bg-elev-2 hover:text-fg-1"
            aria-label="最小化到执行列表"
            data-testid="run-minimize"
          >
            <Minimize2 className="h-3.5 w-3.5" aria-hidden="true" />
            最小化
          </Link>
          {isLive && canWriteTests ? (
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={cancelDisabled}
              onClick={handleCancel}
              className="border-red/40 text-red hover:bg-red/10"
              data-testid="run-cancel-button"
            >
              <Square className="h-3 w-3 fill-current" aria-hidden="true" />
              {cancelMutation.isPending ? "中止中…" : "中止执行"}
            </Button>
          ) : null}
          {canWriteTests ? (
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={rerunDisabled}
              title={executionReady ? undefined : "请先在设置中校验工作区 LLM"}
              onClick={() => setRerunDialogOpen(true)}
              className={cn(
                hasActualFailures && "border-red/40 text-red hover:bg-red/10",
                hasAbortedOnly && "border-amber-500/40 text-amber-500 hover:bg-amber-500/10",
              )}
              data-testid="run-rerun-button"
            >
              <RotateCw
                className={cn("mr-1.5 h-3.5 w-3.5", rerunMutation.isPending && "animate-spin")}
                aria-hidden="true"
              />
              {rerunMutation.isPending
                ? "排队中…"
                : hasActualFailures
                  ? `重跑（${failedCount} 个失败）`
                  : hasAbortedOnly
                    ? `继续（剩余 ${abortedCasesCount} 个）`
                    : "重跑"}
            </Button>
          ) : null}
          <Link
            to="/cases"
            search={targetCasePublicId ? { case: targetCasePublicId } : {}}
            className="inline-flex h-8 items-center rounded-md border border-border bg-bg-elev-1 px-2.5 text-[12.5px] font-medium text-fg-2 hover:bg-bg-elev-2 hover:text-fg-1"
            data-testid="run-edit-cases-link"
          >
            {canWriteTests
              ? run?.cases && run.cases.length > 1
                ? "编辑所选用例"
                : "编辑用例"
              : run?.cases && run.cases.length > 1
                ? "查看所选用例"
                : "查看用例"}
          </Link>
          <Link
            to="/runs/$runId/replay"
            params={{ runId }}
            className="inline-flex h-8 items-center rounded-md border border-border bg-bg-elev-1 px-2.5 text-[12.5px] text-fg-3 hover:bg-bg-elev-2 hover:text-fg-1"
            data-testid="run-replay-link"
          >
            ⏱ 时间回溯回放
          </Link>
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={run === undefined || isLive}
            onClick={() => {
              if (failedCount > 0 || hasActualFailures) {
                setFeedbackModalOpen(true);
              } else {
                handlePrint();
              }
            }}
            className="inline-flex h-8 items-center gap-1.5 rounded-md border border-border bg-bg-elev-1 px-2.5 text-[12.5px] font-medium text-fg-2 hover:bg-bg-elev-2 hover:text-fg-1"
            data-testid="run-print-button"
          >
            <Printer className="h-3.5 w-3.5" aria-hidden="true" />
            打印结果
          </Button>
        </div>
      </div>

      {rerunForbidden ? (
        <div
          role="alert"
          data-testid="run-rerun-forbidden-banner"
          className="rounded-md border border-red/30 bg-red/10 px-3 py-2 text-[12px] text-red"
        >
          重跑此执行需要 QA 权限。请联系管理员授予。
        </div>
      ) : null}

      <RunInterruptedBanner
        onResume={canWriteTests ? () => setRerunDialogOpen(true) : undefined}
        resumeDisabled={rerunDisabled}
        status={run?.status}
        errorMessage={run?.errorMessage || run?.error_message}
      />

      <RunSummaryCard
        run={run}
        groups={dialogGroups}
        feedback={feedback}
        onOpenFeedbackModal={() => setFeedbackModalOpen(true)}
      />

      {/* TEST CASE 主从视图 —— 主要的执行视图（与面板共用）。 */}
      <RunCaseExplorer
        runId={runId}
        status={run?.status}
        plannedCases={run?.cases}
        playwrightConfig={run?.playwrightConfig ?? null}
        onSelectCasePublicId={setSelectedCasePublicId}
        onGroupsChange={setExplorerGroups}
        {...(canWriteTests && executionReady ? { onRerunCase: handleRerunCase } : {})}
        isRerunning={rerunMutation.isPending}
      />

      {run ? (
        <RerunSelectionDialog
          open={rerunDialogOpen}
          onOpenChange={setRerunDialogOpen}
          runPublicId={run.public_id}
          groups={dialogGroups}
          onConfirm={handleConfirmRerun}
          isPending={rerunMutation.isPending}
          initialSettings={run.playwrightConfig ?? null}
        />
      ) : null}

      {run ? (
        <RunFeedbackModal
          open={feedbackModalOpen}
          onOpenChange={setFeedbackModalOpen}
          runPublicId={run.public_id}
          groups={dialogGroups}
          feedback={feedback}
          onFeedbackChange={handleFeedbackChange}
          onPrint={handlePrint}
        />
      ) : null}

      <PrintableRunReport
        run={run}
        groups={dialogGroups}
        feedback={feedback}
      />
    </section>
  );
}
