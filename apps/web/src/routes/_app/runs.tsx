import { useExecutionReady } from "@/hooks/use-feature-enabled";
import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import {
  AlertTriangle,
  ArrowUp,
  HelpCircle,
  ListChecks,
  Loader2,
  Maximize2,
  PlayCircle,
  RotateCw,
  Search,
  Square,
  X,
} from "lucide-react";
import { Suspense, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";

import { Gated } from "@/components/gating/Gated";
import { RerunSelectionDialog } from "@/components/runs/RerunSelectionDialog";
import { RunCaseExplorer } from "@/components/runs/RunCaseExplorer";
import { RunInterruptedBanner } from "@/components/runs/RunInterruptedBanner";
import { WakeLockIndicator } from "@/components/runs/WakeLockIndicator";
import { type CaseGroup } from "@/components/runs/case-grouping";
import { RunsSkeleton } from "@/components/runs/skeleton";
import { usePermissions } from "@/hooks/use-permissions";
import { useRunConfirmation } from "@/hooks/use-run-confirmation";
import { CostChip } from "@/components/shared/CostChip";
import { EmptyState } from "@/components/shared/EmptyState";
import { ErrorBoundary } from "@/components/shared/ErrorBoundary";
import { ProgressBar } from "@/components/shared/ProgressBar";
import { SourceDot } from "@/components/shared/SourceDot";
import { StatusBadge } from "@/components/shared/StatusBadge";
import { Button } from "@/components/ui/button";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import {
  type PlaywrightConfigInput,
  useCancelRun,
  useRerunRun,
  useRun,
  useRunsInfiniteList,
  useRunsSummary,
} from "@/hooks/use-runs";
import { ApiError } from "@/lib/api-client";
import { buildRunSegments, runToBadge } from "@/lib/badge-maps";
import { formatDuration } from "@/lib/test-case-format";
import { cn } from "@/lib/utils";
import { useActiveProject } from "@/stores/use-active-project";
interface SearchSchema {
  run?: string;
}

function SummaryBar(): React.ReactElement {
  const { data } = useRunsSummary();
  return (
    <section
      className="grid grid-cols-2 gap-x-3 gap-y-4 rounded-xl border border-border bg-bg-elev-1 p-4 sm:p-5 sm:grid-cols-3 xl:grid-cols-6"
      data-testid="runs-summary"
    >
      <Counter
        label="正在执行"
        value={data.activeNow.toString()}
        accent
        tooltip="当前正在执行步骤的测试执行。"
      />
      <Counter
        label="今日"
        value={data.today.toString()}
        tooltip="今日 00:00（UTC）以来创建的测试执行。"
      />
      <Counter
        label="通过"
        value={data.passed.toString()}
        tooltip="本工作区累计通过的测试执行（按执行计数，不按单个测试用例）。更早的执行可在执行列表中滚动查看。"
      />
      <Counter
        label="失败"
        value={data.failed.toString()}
        tooltip="本工作区累计失败或报错的测试执行。"
      />
      <Counter
        label="平均耗时"
        value={formatDuration(data.avgDurationMs)}
        tooltip="所有已完成执行的平均耗时。"
      />
      <Counter
        label="队列"
        value={data.queue.toString()}
        tooltip="已排队、等待可用执行器 worker 的执行。"
      />
    </section>
  );
}

function Counter({
  label,
  value,
  accent,
  tooltip,
}: {
  label: string;
  value: string;
  accent?: boolean;
  tooltip?: string;
}): React.ReactElement {
  const content = (
    <div className="flex flex-col gap-1 cursor-default" data-testid="runs-counter">
      <div className="flex items-center gap-1">
        <span className="text-[10.5px] uppercase tracking-wide text-fg-5">{label}</span>
        {tooltip ? (
          <HelpCircle
            className="h-3 w-3 text-fg-5 transition-colors hover:text-fg-3"
            aria-hidden="true"
          />
        ) : null}
      </div>
      <span
        className={cn(
          "font-mono text-[18px] font-semibold tabular-nums",
          accent ? "text-accent" : "text-fg-1",
        )}
      >
        {value}
      </span>
    </div>
  );

  if (!tooltip) return content;

  return (
    <TooltipProvider delayDuration={150}>
      <Tooltip>
        <TooltipTrigger asChild>{content}</TooltipTrigger>
        <TooltipContent side="top" className="max-w-xs text-[11px] leading-relaxed">
          {tooltip}
        </TooltipContent>
      </Tooltip>
    </TooltipProvider>
  );
}

function RunsList({
  selectedId,
  onSelect,
}: {
  selectedId: string | null;
  onSelect: (publicId: string) => void;
}): React.ReactElement {
  const activeProjectId = useActiveProject((s) => s.projectId);
  const { data, fetchNextPage, hasNextPage, isFetchingNextPage } = useRunsInfiniteList(10);
  const { data: summaryData } = useRunsSummary();
  const runs = useMemo(() => data.pages.flatMap((page) => page.items), [data]);
  const [searchQuery, setSearchQuery] = useState("");

  // 切换项目时重置搜索筛选
  useEffect(() => {
    setSearchQuery("");
  }, [activeProjectId]);

  const totalWorkspaceRuns = summaryData
    ? summaryData.passed + summaryData.failed + summaryData.activeNow + summaryData.queue
    : runs.length;
  const totalKnown = Math.max(runs.length, totalWorkspaceRuns);

  const filteredRuns = useMemo(() => {
    const q = searchQuery.trim();
    if (!q) return runs;
    const pattern = new RegExp(q.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "i");
    return runs.filter((r) => {
      const haystack = `${r.public_id} ${r.name} ${r.branch ?? ""} ${r.commit_sha ?? ""} ${r.status}`;
      return pattern.test(haystack);
    });
  }, [runs, searchQuery]);

  // 加载时若没有 URL 参数，自动选中第一个执行。
  // 若活动项目有 0 次执行，而 URL 中选中了某次执行，则清除它。
  useEffect(() => {
    if (runs.length === 0) {
      if (selectedId) {
        onSelect("");
      }
      return;
    }
    if (!selectedId && runs[0]) {
      onSelect(runs[0].public_id);
    }
  }, [selectedId, runs, onSelect]);

  const [showScrollTop, setShowScrollTop] = useState(false);

  useEffect(() => {
    const handleScroll = (): void => {
      const aside = document.querySelector('[data-testid="runs-left-pane"]');
      const asideScrolled = aside ? aside.scrollTop > 300 : false;
      const windowScrolled = window.scrollY > 300;
      setShowScrollTop(asideScrolled || windowScrolled);
    };

    const aside = document.querySelector('[data-testid="runs-left-pane"]');
    aside?.addEventListener("scroll", handleScroll, { passive: true });
    window.addEventListener("scroll", handleScroll, { passive: true });

    return () => {
      aside?.removeEventListener("scroll", handleScroll);
      window.removeEventListener("scroll", handleScroll);
    };
  }, []);

  const scrollToTop = (): void => {
    const aside = document.querySelector('[data-testid="runs-left-pane"]');
    if (aside) {
      aside.scrollTo({ top: 0, behavior: "smooth" });
    }
    window.scrollTo({ top: 0, behavior: "smooth" });
  };

  if (runs.length === 0) {
    return (
      <EmptyState
        icon={PlayCircle}
        title="还没有执行"
        subtitle="手动与 CI 执行会在运行时出现在这里。"
      />
    );
  }

  return (
    <div className="flex flex-col gap-2">
      {/* 搜索测试执行 */}
      <div className="relative flex items-center">
        <Search
          className="pointer-events-none absolute left-2.5 h-3.5 w-3.5 text-fg-5"
          aria-hidden="true"
        />
        <input
          type="text"
          value={searchQuery}
          onChange={(e) => setSearchQuery(e.target.value)}
          placeholder="按 ID、名称、分支、状态搜索执行…"
          aria-label="搜索测试执行"
          data-testid="runs-search-input"
          className="h-8 w-full rounded-md border border-border bg-bg-elev-2 pl-8 pr-7 text-[11.5px] text-fg-1 placeholder:text-fg-5 transition-colors focus:border-accent focus:outline-none"
        />
        {searchQuery ? (
          <button
            type="button"
            onClick={() => setSearchQuery("")}
            aria-label="清除搜索"
            data-testid="runs-search-clear"
            className="absolute right-2 rounded p-0.5 text-fg-4 hover:text-fg-1"
          >
            <X className="h-3 w-3" aria-hidden="true" />
          </button>
        ) : null}
      </div>

      {filteredRuns.length === 0 ? (
        <div
          className="rounded-md border border-border bg-bg-elev-1 p-4 text-[12px] text-fg-4"
          data-testid="runs-list-no-search-results"
        >
          未找到匹配 “{searchQuery}” 的执行。
        </div>
      ) : (
        <ul className="flex flex-col gap-1" data-testid="runs-list">
          {filteredRuns.map((r) => {
            const summary = r.summary;
            const total = summary?.total_steps ?? 0;
            const passed = summary?.passed_steps ?? 0;
            const failed = summary?.failed_steps ?? 0;
            const segments = buildRunSegments(r.status, summary);
            const badgeDesc = runToBadge(r.status, summary);
            return (
              <li key={r.id}>
                <button
                  type="button"
                  data-testid="runs-row"
                  data-public-id={r.public_id}
                  data-selected={r.public_id === selectedId ? "true" : "false"}
                  onClick={() => {
                    onSelect(r.public_id);
                  }}
                  className={cn(
                    "flex w-full flex-col gap-1 rounded-md border border-transparent px-2 py-2 text-left hover:bg-bg-elev-2",
                    r.public_id === selectedId && "border-border bg-bg-elev-2",
                  )}
                >
                  <div className="flex items-center gap-2 text-[12.5px]">
                    <SourceDot status={badgeDesc.status} />
                    <span className="truncate text-fg-1">{r.name}</span>
                  </div>
                  <div className="flex items-center justify-between gap-2 font-mono text-[10.5px] text-fg-5">
                    <span className="truncate">
                      {r.public_id} · {r.branch ?? "—"}
                      {r.commit_sha ? `@${r.commit_sha.slice(0, 7)}` : ""}
                    </span>
                    <span className="shrink-0">{formatDuration(r.duration_ms)}</span>
                  </div>
                  <div
                    className="flex items-center justify-between gap-2 font-mono text-[10.5px] text-fg-4 tabular-nums"
                    data-testid="runs-row-counts"
                  >
                    <span>
                      {total === 0 ? (
                        r.status === "QUEUED" ? (
                          <span className="text-fg-4">排队中</span>
                        ) : r.status === "RUNNING" ? (
                          <span className="text-fg-3">运行中</span>
                        ) : r.status === "ERROR" ? (
                          <span className="text-red">错误 / 已中断</span>
                        ) : (
                          <span className="text-fg-5">0 步</span>
                        )
                      ) : (
                        <>
                          {total} 步
                          {passed > 0 ? <span> · 通过 {passed}</span> : null}
                          {failed > 0 ? <span className="text-red"> · 失败 {failed}</span> : null}
                          {r.status === "RUNNING" && total > passed + failed ? (
                            <span className="text-fg-3"> · {total - (passed + failed)} 排队中</span>
                          ) : null}
                        </>
                      )}
                    </span>
                  </div>
                  <ProgressBar segments={segments} total={total > 0 ? total : 100} />
                </button>
              </li>
            );
          })}
        </ul>
      )}
      <div className="px-1 py-1 text-center font-mono text-[10.5px] text-fg-5" data-testid="runs-count">
        {searchQuery.trim()
          ? `显示 ${filteredRuns.length} / ${runs.length} 次执行`
          : totalKnown > runs.length
            ? `显示 ${runs.length} / ${totalKnown} 次执行`
            : `显示 ${runs.length} 次执行`}
      </div>
      {hasNextPage ? (
        <div className="pt-1 text-center" data-testid="runs-load-more-container">
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={isFetchingNextPage}
            onClick={() => void fetchNextPage()}
            className="h-8 w-full text-[11.5px] font-normal text-fg-3 hover:text-fg-1"
            data-testid="runs-load-more-button"
          >
            {isFetchingNextPage ? (
              <>
                <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                正在加载更多执行…
              </>
            ) : (
              "加载更多执行"
            )}
          </Button>
        </div>
      ) : null}
      {runs.length > 20 || showScrollTop ? (
        <div className="pt-1 text-center">
          <button
            type="button"
            onClick={scrollToTop}
            data-testid="runs-scroll-top-button"
            className="inline-flex items-center gap-1 text-[10.5px] font-mono text-fg-5 hover:text-fg-2 transition-colors"
          >
            <ArrowUp className="h-3 w-3" aria-hidden="true" />
            回到顶部
          </button>
        </div>
      ) : null}
    </div>
  );
}

function RunDetailPanel({
  runId,
  onNavigateToRun,
}: {
  runId: string | null;
  onNavigateToRun: (publicId: string) => void;
}): React.ReactElement {
  const activeProjectId = useActiveProject((s) => s.projectId);
  const { data: run, isLoading, isError } = useRun(runId ?? undefined);
  const { canWriteTests } = usePermissions();
  const cancelMutation = useCancelRun();
  const executionReady = useExecutionReady();
  const rerunMutation = useRerunRun();
  const [selectedCasePublicId, setSelectedCasePublicId] = useState<string | null>(null);
  const [rerunDialogOpen, setRerunDialogOpen] = useRunConfirmation(canWriteTests && executionReady);
  const [explorerGroups, setExplorerGroups] = useState<CaseGroup[]>([]);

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

  if (!runId) {
    return (
      <EmptyState
        icon={ListChecks}
        title="选择一次执行"
        subtitle="从列表中选择一次执行，以查看日志、步骤与产物。"
      />
    );
  }
  if (isLoading) return <RunsSkeleton />;
  if (isError || !run) {
    return (
      <EmptyState
        icon={AlertTriangle}
        title="执行加载失败"
        subtitle="找不到该执行，或它属于其他工作区。"
      />
    );
  }

  // 防止跨项目数据泄漏：若加载的执行属于另一个项目
  // （例如路由搜索被清空之前的旧项目选择），不要渲染它。
  if (activeProjectId && run.project_id && run.project_id !== activeProjectId) {
    return (
      <EmptyState
        icon={ListChecks}
        title="选择一次执行"
        subtitle="从列表中选择一次执行，以查看日志、步骤与产物。"
      />
    );
  }

  const isLive = run.status === "RUNNING" || run.status === "QUEUED";
  const cancelDisabled = !isLive || cancelMutation.isPending;
  // 重跑只对终态执行有意义 —— 防止重复排队。
  const rerunDisabled = !executionReady || !canWriteTests || isLive || rerunMutation.isPending;

  const dialogGroups = explorerGroups.length > 0 ? explorerGroups : fallbackGroups;
  const failedSteps = run.summary?.failed_steps ?? 0;
  const actualFailedCasesCount = dialogGroups.filter((g) => g.rollup === "fail").length;
  const abortedCasesCount = dialogGroups.filter((g) => g.rollup === "aborted").length;
  const failedCasesCount = actualFailedCasesCount + abortedCasesCount;
  const hasActualFailures = failedSteps > 0 || actualFailedCasesCount > 0;
  const hasAbortedOnly = !hasActualFailures && abortedCasesCount > 0;
  const failedCount = failedCasesCount > 0 ? failedCasesCount : failedSteps;

  const handleCancel = (): void => {
    cancelMutation.mutate(run.id);
  };

  const handleConfirmRerun = (selectedCaseIds: string[], config?: PlaywrightConfigInput): void => {
    const runConfig = config ?? run.playwrightConfig ?? undefined;
    if (rerunDisabled) return;
    rerunMutation.mutate(
      {
        runId: run.id,
        caseIds: selectedCaseIds.length > 0 ? selectedCaseIds : undefined,
        playwrightConfig: runConfig,
      },
      {
        onSuccess: (data) => {
          setRerunDialogOpen(false);
          const targetPublicId = data.publicId || data.public_id;
          if (targetPublicId) {
            onNavigateToRun(targetPublicId);
          }
        },
        onError: (err) => {
          toast.error(err.message || "触发重跑失败");
        },
      },
    );
  };

  const handleRerunCase = (caseId: string): void => {
    if (rerunDisabled) return;
    rerunMutation.mutate(
      { runId: run.id, caseIds: [caseId] },
      {
        onSuccess: (data) => {
          const targetPublicId = data.publicId || data.public_id;
          if (targetPublicId) {
            onNavigateToRun(targetPublicId);
          }
        },
        onError: (err) => {
          toast.error(err.message || "触发重跑失败");
        },
      },
    );
  };

  // VIEWER 角色不能取消 —— 后端返回 403；给出非阻塞的
  // 能力横幅，而不是吞掉错误。
  const cancelForbidden =
    cancelMutation.error instanceof ApiError && cancelMutation.error.status === 403;

  const targetCasePublicId = selectedCasePublicId ?? run.cases?.[0]?.case_public_id;

  return (
    <div key={run.id} className="flex min-w-0 flex-col gap-4" data-testid="run-detail">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-3">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          {(() => {
            const badge = runToBadge(run.status, run.summary);
            return <StatusBadge status={badge.status} label={badge.label} />;
          })()}
          <span className="truncate font-mono text-[12px] text-fg-3">{run.public_id}</span>
          <span className="font-mono text-[11px] text-fg-5">来源 {run.trigger}</span>
          <WakeLockIndicator
            isLive={isLive}
            preventSleep={
              (run.playwrightConfig as { preventSleep?: boolean; prevent_sleep?: boolean } | null | undefined)?.preventSleep ??
              (run.playwrightConfig as { preventSleep?: boolean; prevent_sleep?: boolean } | null | undefined)?.prevent_sleep ??
              false
            }
          />
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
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
              <Square className="h-3.5 w-3.5 fill-current" aria-hidden="true" />
              {cancelMutation.isPending ? "取消中…" : "取消执行"}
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
          {targetCasePublicId ? (
            <Link
              to="/cases"
              search={{ case: targetCasePublicId }}
              className="inline-flex h-8 items-center rounded-md border border-border bg-bg-elev-1 px-2.5 text-[12.5px] font-medium text-fg-2 hover:bg-bg-elev-2 hover:text-fg-1"
              data-testid="run-edit-cases-link"
            >
              {canWriteTests
                ? run.cases && run.cases.length > 1
                  ? "编辑所选用例"
                  : "编辑用例"
                : run.cases && run.cases.length > 1
                  ? "查看所选用例"
                  : "查看用例"}
            </Link>
          ) : null}
          <Link
            to="/runs/$runId"
            params={{ runId: run.public_id }}
            className="inline-flex h-8 items-center gap-1.5 rounded-md border border-border bg-bg-elev-1 px-2.5 text-[12.5px] font-medium text-fg-2 hover:bg-bg-elev-2 hover:text-fg-1"
            aria-label="打开完整详情视图"
            data-testid="run-open-full"
          >
            <Maximize2 className="h-3.5 w-3.5" aria-hidden="true" />
            完整视图
          </Link>
        </div>
      </div>

      {cancelForbidden ? (
        <div
          role="alert"
          data-testid="run-cancel-forbidden-banner"
          className="rounded-md border border-red/30 bg-red/10 px-3 py-2 text-[12px] text-red"
        >
          取消执行需要 QA 权限。请联系管理员授予。
        </div>
      ) : null}

      <RunInterruptedBanner
        onResume={() => setRerunDialogOpen(true)}
        resumeDisabled={rerunDisabled}
        status={run.status}
        errorMessage={run.errorMessage || run.error_message}
      />

      <div className="flex flex-col gap-1.5">
        <h3 className="break-words text-[18px] font-semibold leading-tight tracking-[-.01em] text-fg-1">
          {run.name}
        </h3>
        <div className="flex flex-wrap items-center gap-3 font-mono text-[11px] text-fg-4">
          <span>
            {run.branch ?? "—"}
            {run.commit_sha ? `@${run.commit_sha.slice(0, 7)}` : ""}
          </span>
          <span>env={run.env}</span>
          <span>耗时={formatDuration(run.duration_ms)}</span>
        </div>
      </div>

      {/* 用例优先的证据视图（测试用例 → 步骤 + 预览/代码/日志/
          产物），与整页执行路由共用。 */}
      <RunCaseExplorer
        runId={run.id}
        status={run.status}
        plannedCases={run.cases}
        playwrightConfig={run.playwrightConfig ?? null}
        onSelectCasePublicId={setSelectedCasePublicId}
        onGroupsChange={setExplorerGroups}
        {...(canWriteTests && executionReady ? { onRerunCase: handleRerunCase } : {})}
        isRerunning={rerunMutation.isPending}
      />

      <RerunSelectionDialog
        open={rerunDialogOpen}
        onOpenChange={setRerunDialogOpen}
        runPublicId={run.public_id}
        groups={dialogGroups}
        onConfirm={handleConfirmRerun}
        isPending={rerunMutation.isPending}
        initialSettings={run.playwrightConfig ?? null}
      />

      <footer className="flex justify-end" data-testid="run-cost-footer">
        <Gated
          feature="ai_conversation"
          fallback={<span className="font-mono text-[11px] text-fg-5">$0 · 确定性</span>}
        >
          <CostChip tokens={0} cost={0} provider="anthropic" toolCalls={0} />
        </Gated>
      </footer>
    </div>
  );
}

function RunsBody(): React.ReactElement {
  const search = Route.useSearch();
  const navigate = useNavigate({ from: Route.fullPath });
  const activeProjectId = useActiveProject((s) => s.projectId);
  const selected = search.run ?? null;
  const prevProjectRef = useRef(activeProjectId);

  // 切换到其他项目时清除 URL 中的执行选择，避免过期的执行数据
  // 上一个项目的内容不会泄漏到右栏。
  useEffect(() => {
    if (prevProjectRef.current !== activeProjectId) {
      prevProjectRef.current = activeProjectId;
      if (selected) {
        void navigate({ search: {} });
      }
    }
  }, [activeProjectId, selected, navigate]);

  return (
    <>
      <SummaryBar />
      <div className="grid min-w-0 grid-cols-1 gap-4 lg:grid-cols-[280px_minmax(0,1fr)] 2xl:grid-cols-[320px_minmax(0,1fr)]">
        <aside
          className="min-w-0 rounded-xl border border-border bg-bg-elev-1 p-2 lg:sticky lg:top-0 lg:max-h-[calc(100dvh-96px)] lg:self-start lg:overflow-y-auto"
          data-testid="runs-left-pane"
        >
          <RunsList
            selectedId={selected}
            onSelect={(publicId) => {
              void navigate({ search: publicId ? { run: publicId } : {} });
            }}
          />
        </aside>
        <section
          className="min-w-0 rounded-xl border border-border bg-bg-elev-1 p-4 sm:p-5"
          data-testid="runs-right-pane"
        >
          <RunDetailPanel
            key={selected ?? "empty"}
            runId={selected}
            onNavigateToRun={(publicId) => {
              void navigate({ search: publicId ? { run: publicId } : {} });
            }}
          />
        </section>
      </div>
    </>
  );
}

function RunsError({ reset }: { reset: () => void }): React.ReactElement {
  return (
    <EmptyState
      icon={AlertTriangle}
      title="执行加载失败"
      action={{ label: "重试", onClick: reset }}
    />
  );
}

function RunsScreen(): React.ReactElement {
  const { t } = useTranslation();
  return (
    <section className="flex flex-col gap-4" data-testid="runs-screen">
      <header>
        <h2 className="text-page-title font-extrabold leading-[1.14] tracking-[-.027em] text-fg-1">{t("runs.title")}</h2>
      </header>
      <ErrorBoundary fallback={({ reset }) => <RunsError reset={reset} />}>
        <Suspense fallback={<RunsSkeleton />}>
          <RunsBody />
        </Suspense>
      </ErrorBoundary>
    </section>
  );
}

export const Route = createFileRoute("/_app/runs")({
  component: RunsScreen,
  staticData: { title: "测试执行" },
  validateSearch: (search: Record<string, unknown>): SearchSchema => {
    const raw = search["run"];
    return typeof raw === "string" ? { run: raw } : {};
  },
});
