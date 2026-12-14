import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import {
  AlertCircle,
  AlertTriangle,
  CameraOff,
  ChevronLeft,
  ChevronRight,
  Download,
  Maximize2,
  Play,
  RotateCw,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";

import { StatusBadge } from "@/components/shared/StatusBadge";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { cleanErrorMessage, classifyError } from "@/lib/error-formatter";
import {
  ApiError,
  fetchRunLogs,
  fetchRunSignedUrl,
  fetchTestCaseCode,
  fetchTestCaseDescription,
  fetchTestCaseSteps,
} from "@/lib/api-client";
import { useRunArtifactUrl } from "@/hooks/use-run-artifact-url";
import type { PlaywrightConfigInput } from "@/hooks/use-runs";
import type { components } from "@/lib/api-types";
import { formatDuration } from "@/lib/test-case-format";
import { cn } from "@/lib/utils";

import { ImageLightboxModal } from "./ImageLightboxModal";
import { ScreenshotDiffViewer } from "./ScreenshotDiffViewer";
import { VideoPlayerModal } from "./VideoPlayerModal";

import { rollupLabel, rollupToBadge, type CaseGroup } from "./case-grouping";
import { StepTable, type DisplayStep, type StepDisplayOutcome } from "./StepTable";

type ArtifactPublic = components["schemas"]["ArtifactPublic"];
type RunStatus = components["schemas"]["RunStatus"];
type RunStepPublic = components["schemas"]["RunStepPublic"];

interface CaseDetailPanelProps {
  runId: string;
  group: CaseGroup;
  /** 该次执行的全部产物（内部已过滤到本用例）。 */
  artifacts: ArtifactPublic[];
  runStatus?: RunStatus | undefined;
  onRerunCase?: ((caseId: string) => void) | undefined;
  isRerunning?: boolean | undefined;
  hasMultipleCases?: boolean | undefined;
  playwrightConfig?: PlaywrightConfigInput | null | undefined;
}

/**
 * 执行中单个用例的详情视图。展示「基本信息」、
 * 描述、结果摘要、该用例的步骤（已筛选），以及一个
 * 预览 | 代码 | 日志 | 产物 页签条。后端/api 用例没有
 * 媒体能力，因此预览 + 产物会优雅降级为空状态。
 */
export function CaseDetailPanel({
  runId,
  group,
  artifacts,
  runStatus,
  onRerunCase,
  isRerunning,
  hasMultipleCases = true,
  playwrightConfig,
}: CaseDetailPanelProps): React.ReactElement {
  const stepIds = useMemo(() => new Set(group.steps.map((s) => s.id)), [group.steps]);

  // 仅由「本」用例步骤产出的产物。
  const caseArtifacts = useMemo(
    () => artifacts.filter((a) => stepIds.has(a.run_step_id)),
    [artifacts, stepIds],
  );

  const [selectedStepId, setSelectedStepId] = useState<string | null>(null);
  const [selectedShotId, setSelectedShotId] = useState<string | null>(null);
  const [stepShotUrl, setStepShotUrl] = useState<string | null>(null);

  // 用户切换到其他用例时重置临时的预览状态。
  useEffect(() => {
    setSelectedStepId(null);
    setSelectedShotId(null);
    setStepShotUrl(null);
  }, [group.caseId]);

  // 为预览页签解析该用例的 VIDEO 产物（仅前端用例）。
  const videoArtifactId = caseArtifacts.find((artifact) => artifact.kind === "VIDEO")?.id ?? null;
  const videoUrl = useRunArtifactUrl(runId, videoArtifactId);

  // 步骤变化时重置 selectedShotId
  useEffect(() => {
    setSelectedShotId(null);
  }, [selectedStepId]);

  // 解析当前选中步骤的全部截图，把「动作前」排在最前
  const currentStepShots = useMemo(() => {
    if (!selectedStepId) return [];
    const shots = caseArtifacts.filter(
      (a) => a.kind === "SCREENSHOT" && a.run_step_id === selectedStepId,
    );
    return [...shots].sort((a, b) => {
      const aPhase = a.metadata?.phase;
      const bPhase = b.metadata?.phase;
      if (aPhase === "before" && bPhase !== "before") return -1;
      if (bPhase === "before" && aPhase !== "before") return 1;
      return 0;
    });
  }, [caseArtifacts, selectedStepId]);

  const activeShot = useMemo(() => {
    if (selectedShotId) {
      const found = currentStepShots.find((s) => s.id === selectedShotId);
      if (found) return found;
    }
    return currentStepShots[0] ?? null;
  }, [currentStepShots, selectedShotId]);

  // 为单步预览解析选中步骤的 SCREENSHOT。
  useEffect(() => {
    if (!activeShot) {
      setStepShotUrl(null);
      return;
    }
    let cancelled = false;
    void fetchRunSignedUrl(runId, activeShot.id)
      .then((signed) => {
        if (!cancelled) setStepShotUrl(signed.url);
      })
      .catch(() => {
        if (!cancelled) setStepShotUrl(null);
      });
    return () => {
      cancelled = true;
    };
  }, [activeShot, runId]);

  const { data: code } = useQuery({
    queryKey: ["case-detail-code", group.caseId] as const,
    queryFn: () => fetchTestCaseCode(group.caseId),
  });
  const { data: description, error: descError } = useQuery({
    queryKey: ["case-detail-desc", group.caseId] as const,
    queryFn: () => fetchTestCaseDescription(group.caseId),
    retry: false,
  });
  const isCaseDeleted = Boolean(
    group.isDeleted ||
      (descError instanceof ApiError
        ? descError.status === 404
        : (descError as { status?: number } | null)?.status === 404),
  );

  const isLive = runStatus === "RUNNING" || runStatus === "QUEUED";
  const isCaseHalted =
    group.rollup === "fail" ||
    group.rollup === "aborted" ||
    runStatus === "CANCELLED" ||
    runStatus === "FAIL" ||
    runStatus === "ERROR";

  const shouldFetchPlanned =
    isLive || group.rollup === "aborted" || (group.steps.length < group.total && runStatus !== "PASS");

  const { data: plannedSteps } = useQuery({
    queryKey: ["case-planned-steps", group.caseId] as const,
    queryFn: () => fetchTestCaseSteps(group.caseId),
    enabled: shouldFetchPlanned && !isCaseDeleted,
  });

  const isZeroSteps =
    group.total === 0 ||
    (isLive && Array.isArray(plannedSteps) && plannedSteps.length === 0);

  const displaySteps = useMemo<DisplayStep[]>(() => {
    if (isZeroSteps) {
      return [];
    }

    // 终态执行冻结守卫：对于所有步骤都已执行并通过的正常完成执行，
    // 或执行通过时，直接使用记录下来的已执行步骤。
    if (!isLive && (runStatus === "PASS" || (group.rollup !== "aborted" && group.steps.length >= group.total && group.total > 0))) {
      return group.steps;
    }

    const sortedExec = [...group.steps].sort((a, b) => a.step_order - b.step_order);

    if (Array.isArray(plannedSteps) && plannedSteps.length > 0) {
      const sortedPlanned = [...plannedSteps]
        .sort((a, b) => a.order - b.order)
        .slice(0, group.total > 0 ? group.total : undefined);

      const result: DisplayStep[] = [];
      let activeFound = false;

      sortedPlanned.forEach((ps, idx) => {
        const exec = idx < sortedExec.length ? sortedExec[idx] : null;
        if (exec) {
          result.push({
            ...exec,
            title: exec.title || ps.action,
            type: exec.type || (ps.target_kind ? ps.target_kind.toLowerCase() : "action"),
          });
        } else {
          let outcome: StepDisplayOutcome = "QUEUED";
          let errorMessage: string | null = null;

          if (isLive) {
            if (group.rollup === "running") {
              if (!activeFound) {
                outcome = "RUNNING";
                activeFound = true;
              } else {
                outcome = "QUEUED";
              }
            } else if (group.rollup === "queued") {
              outcome = "QUEUED";
            } else if (isCaseHalted) {
              outcome = "ABORTED";
              errorMessage = "由于本次执行中前置步骤失败，该步骤已被中止。";
            } else {
              outcome = "QUEUED";
            }
          } else {
            outcome = "ABORTED";
            errorMessage =
              runStatus === "CANCELLED"
                ? "本次执行已被用户取消，该步骤未执行。"
                : "由于本次执行中前置步骤失败，该步骤已被中止。";
          }

          result.push({
            id: `planned-${ps.id}`,
            case_id: group.caseId,
            step_order: ps.order,
            title: ps.action,
            type: ps.target_kind ? ps.target_kind.toLowerCase() : "action",
            outcome,
            duration_ms: null,
            error_message: errorMessage,
            stdout: null,
            isPlannedOnly: true,
          });
        }
      });

      if (sortedExec.length > sortedPlanned.length) {
        result.push(...sortedExec.slice(sortedPlanned.length));
      }

      return result;
    }

    // 若 plannedSteps 不可用（例如用例被删除或在执行前中止），
    // 合成到 group.total 为止的未执行行。对于进行中/排队中的执行，使用 QUEUED/RUNNING
    // 而不是 ABORTED，以避免 plannedSteps 查询在途时状态闪烁。
    if (group.total > sortedExec.length) {
      const result: DisplayStep[] = [...sortedExec];
      const unexecutedCount = group.total - sortedExec.length;
      let activeFound = false;

      for (let i = 0; i < unexecutedCount; i++) {
        const stepNum = sortedExec.length + i + 1;
        let outcome: StepDisplayOutcome = "ABORTED";
        let errorMessage: string | null = null;

        if (isLive) {
          if (group.rollup === "running") {
            if (!activeFound) {
              outcome = "RUNNING";
              activeFound = true;
            } else {
              outcome = "QUEUED";
            }
          } else if (group.rollup === "queued") {
            outcome = "QUEUED";
          } else if (isCaseHalted) {
            outcome = "ABORTED";
            errorMessage = "由于本次执行中前置步骤失败，该步骤已被中止。";
          } else {
            outcome = "QUEUED";
          }
        } else {
          outcome = "ABORTED";
          errorMessage =
            runStatus === "CANCELLED"
              ? "本次执行已被用户取消，该步骤未执行。"
              : "由于本次执行中前置步骤失败，该步骤已被中止。";
        }

        result.push({
          id: `unexecuted-${group.caseId}-${stepNum}`,
          case_id: group.caseId,
          step_order: stepNum,
          title: `步骤 ${stepNum}（未执行）`,
          type: "action",
          outcome,
          duration_ms: null,
          error_message: errorMessage,
          stdout: null,
          isPlannedOnly: true,
        });
      }
      return result;
    }

    return sortedExec;
  }, [group, plannedSteps, isZeroSteps, isLive, isCaseHalted, runStatus]);

  // 用于单步采集导航的步骤截图
  const stepScreenshots = useMemo(() => {
    const stepsById = new Map(group.steps.map((s) => [s.id, s]));
    const displayIndexById = new Map(displaySteps.map((s, idx) => [s.id, idx]));

    // 按步骤对截图去重：若某步骤存在多次采集（例如步骤截图 + 失败截图），
    // 取最新一次采集，使导航器对每个录制步骤恰好有一个按钮。
    const latestShotByStepId = new Map<string, (typeof caseArtifacts)[number]>();
    for (const a of caseArtifacts) {
      if (a.kind === "SCREENSHOT") {
        const existing = latestShotByStepId.get(a.run_step_id);
        if (!existing || existing.metadata?.phase === "before") {
          latestShotByStepId.set(a.run_step_id, a);
        }
      }
    }

    return Array.from(latestShotByStepId.values())
      .map((a) => {
        const step = stepsById.get(a.run_step_id);
        const idx = displayIndexById.get(a.run_step_id);
        const groupStepIdx = group.steps.findIndex((s) => s.id === a.run_step_id);
        const order = idx !== undefined ? idx + 1 : groupStepIdx >= 0 ? groupStepIdx + 1 : 1;
        const title = step?.title ?? displaySteps[idx ?? groupStepIdx]?.title ?? `步骤 ${order}`;
        return {
          artifactId: a.id,
          stepId: a.run_step_id,
          stepOrder: order,
          title,
          outcome: step?.outcome ?? "UNKNOWN",
        };
      })
      .sort((a, b) => a.stepOrder - b.stepOrder);
  }, [caseArtifacts, group.steps, displaySteps]);

  const selectedStepLabel = useMemo(() => {
    const idx = displaySteps.findIndex((x) => x.id === selectedStepId);
    return idx >= 0 ? `步骤 ${(idx + 1).toString()}` : null;
  }, [displaySteps, selectedStepId]);


  const { data: logPage } = useQuery({
    queryKey: ["run-logs", runId] as const,
    queryFn: () => fetchRunLogs(runId),
  });
  const logItems = logPage?.items ?? [];

  const errorClassification = useMemo(
    () => (group.firstFailure ? classifyError(group.firstFailure) : null),
    [group.firstFailure],
  );

  const resultSummary =
    isZeroSteps
      ? "Empty test case — no test steps configured (skipped)."
      : group.rollup === "queued"
        ? "Queued — waiting for runner to execute this case."
        : group.rollup === "aborted"
          ? "Aborted — execution stopped before this case completed."
          : group.rollup === "skipped"
            ? "Skipped — no test steps were executed for this case."
            : errorClassification?.isEnvironmentError
              ? `Environment error: ${errorClassification.title} (${group.passed.toString()}/${group.total.toString()} steps completed)`
              : group.rollup === "fail" && group.firstFailure
                ? cleanErrorMessage(group.firstFailure)
                : `${group.passed.toString()}/${group.total.toString()} steps passed`;

  return (
    <div className="flex min-w-0 flex-col gap-4" data-testid="case-detail">
      {/* 基础 */}
      <div className="flex flex-col gap-2 border-b border-border pb-3">
        <div className="flex flex-wrap items-center gap-2">
          <StatusBadge status={rollupToBadge(group.rollup)} label={rollupLabel(group.rollup)} />
          <span className="font-mono text-[11px] text-fg-5">{group.casePublicId}</span>
          {isCaseDeleted ? (
            <span
              className="rounded bg-amber/10 px-1.5 py-0.5 text-[10.5px] font-medium text-amber"
              data-testid="case-deleted-badge"
            >
              已删除用例
            </span>
          ) : null}
          {!isLive && !isCaseDeleted && hasMultipleCases && onRerunCase ? (
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={isRerunning || group.total === 0}
              title={group.total === 0 ? "无法重跑没有步骤的测试用例" : undefined}
              onClick={() => onRerunCase(group.caseId)}
              className="h-6 gap-1 px-2 text-[11px] text-fg-3 hover:bg-bg-elev-2 hover:text-fg-1 disabled:opacity-50"
              data-testid="case-rerun-button"
            >
              <RotateCw className={cn("h-3 w-3", isRerunning && "animate-spin")} aria-hidden="true" />
              {isRerunning ? "排队中…" : "重跑用例"}
            </Button>
          ) : null}
          <span
            className="rounded bg-bg-elev-2 px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-wide text-fg-4"
            data-testid="case-kind-badge"
          >
            {group.kind}
          </span>
          <span className="ml-auto font-mono text-[11px] text-fg-4 tabular-nums">
            {formatDuration(group.durationMs)}
          </span>
        </div>
        <h3
          className="break-words text-[15px] font-semibold leading-tight tracking-[-.01em] text-fg-1"
          data-testid="case-detail-title"
        >
          {group.caseName}
        </h3>
        {description && description.trim().length > 0 ? (
          <p
            className="text-[12px] leading-relaxed text-fg-3"
            data-testid="case-detail-description"
          >
            {description}
          </p>
        ) : null}
        <p className="text-[12px] text-fg-4" data-testid="case-result-summary">
          {resultSummary}
        </p>
        {isCaseDeleted ? (
          <div
            className="flex items-center gap-2 rounded-md bg-bg-elev-2 px-3 py-2 text-[11.5px] text-fg-3 border border-border mt-1"
            data-testid="case-deleted-banner"
          >
            <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-amber" aria-hidden="true" />
            <span>
              历史快照：该测试用例已从工作区删除，下方步骤与结果反映原始执行记录。
            </span>
          </div>
        ) : null}
      </div>

      {errorClassification?.isEnvironmentError ? (
        <div
          className="flex flex-col gap-2 rounded-md border border-red/30 bg-red/[0.08] p-3.5 text-[12.5px]"
          data-testid="environment-error-callout"
        >
          <div className="flex items-center gap-2 font-medium text-red">
            <AlertTriangle className="h-4 w-4 shrink-0 text-red" aria-hidden="true" />
            <span>执行器环境问题：{errorClassification.title}</span>
          </div>
          <p className="font-mono text-[11.5px] leading-relaxed text-fg-2">
            {cleanErrorMessage(group.firstFailure)}
          </p>
          {errorClassification.hint ? (
            <p className="text-[11.5px] leading-relaxed text-fg-4">
              💡 <strong className="text-fg-3">诊断：</strong> {errorClassification.hint}
            </p>
          ) : null}
        </div>
      ) : null}

      {/* 步骤 */}
      <div className="flex flex-col gap-1.5">
        <span className="text-[10.5px] uppercase tracking-wide text-fg-5">步骤</span>
        {isZeroSteps ? (
          <div
            className="flex flex-col gap-2 rounded-md border border-amber/30 bg-amber/[0.06] p-4 text-[12.5px]"
            data-testid="step-table-empty"
          >
            <div className="flex items-center gap-2 font-medium text-amber">
              <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>未配置测试步骤</span>
            </div>
            <p className="leading-relaxed text-fg-3">
              该测试用例还没有可执行的步骤，本次执行已自动跳过。
            </p>
            <div>
              <Link
                to="/cases"
                search={{ case: group.casePublicId }}
                className="inline-flex items-center gap-1.5 font-medium text-accent underline-offset-2 hover:underline"
                data-testid="add-steps-link"
              >
                前往测试用例编辑器添加步骤 →
              </Link>
            </div>
          </div>
        ) : displaySteps.length === 0 ? (
          <div
            className="rounded-md border border-border bg-bg-elev-1 p-3 text-[12px] text-fg-4"
            data-testid="step-table-empty"
          >
            {group.rollup === "aborted"
              ? "该测试用例在执行开始前已被中止。"
              : group.rollup === "skipped"
                ? "该测试用例没有执行任何步骤。"
                : "该测试用例已排队，尚未开始执行。"}
          </div>
        ) : (
          <StepTable
            steps={displaySteps}
            selectedStepId={selectedStepId}
            onSelectStep={(stepId) => {
              setSelectedStepId((prev) => (prev === stepId ? null : stepId));
            }}
          />
        )}
      </div>

      {/* 证据页签 */}
      <CaseEvidenceTabs
        code={code ?? null}
        videoUrl={videoUrl}
        stepScreenshotUrl={stepShotUrl}
        stepLabel={selectedStepLabel}
        selectedStepId={selectedStepId}
        selectedShotId={selectedShotId}
        currentStepShots={currentStepShots}
        onSelectShot={(id) => setSelectedShotId(id)}
        stepScreenshots={stepScreenshots}
        onSelectStep={(id) => setSelectedStepId(id)}
        onClearStep={() => {
          setSelectedStepId(null);
        }}
        logs={logItems}
        artifacts={caseArtifacts}
        steps={group.steps}
        runId={runId}
        caseId={group.caseId}
        isEmptyCase={isZeroSteps}
        playwrightConfig={playwrightConfig}
      />
    </div>
  );
}

interface StepScreenshotItem {
  artifactId: string;
  stepId: string;
  stepOrder: number;
  title: string;
  outcome: string;
}

interface CaseEvidenceTabsProps {
  code: string | null | undefined;
  videoUrl: string | null;
  stepScreenshotUrl: string | null;
  stepLabel: string | null;
  selectedStepId: string | null;
  selectedShotId?: string | null | undefined;
  currentStepShots?: ArtifactPublic[] | undefined;
  onSelectShot?: ((shotId: string) => void) | undefined;
  stepScreenshots: StepScreenshotItem[];
  onSelectStep: (stepId: string) => void;
  onClearStep: () => void;
  logs: components["schemas"]["RunLogItem"][];
  artifacts: ArtifactPublic[];
  steps?: RunStepPublic[] | undefined;
  runId: string;
  caseId: string;
  isEmptyCase?: boolean | undefined;
  playwrightConfig?: PlaywrightConfigInput | null | undefined;
}

function resolveArtifactPhase(shot: ArtifactPublic, idx: number) {
  const phase = shot.metadata?.phase;
  const isBefore = phase ? phase === "before" : idx === 0;
  return {
    isBefore,
    phase: isBefore ? ("before" as const) : ("after" as const),
    label: isBefore ? "操作前（高亮）" : "操作后",
  };
}

function CaseEvidenceTabs({
  code,
  videoUrl,
  stepScreenshotUrl,
  stepLabel,
  selectedStepId,
  selectedShotId,
  currentStepShots,
  onSelectShot,
  stepScreenshots,
  onSelectStep,
  onClearStep,
  logs,
  artifacts,
  steps,
  runId,
  caseId,
  isEmptyCase,
  playwrightConfig,
}: CaseEvidenceTabsProps): React.ReactElement {
  const [tab, setTab] = useState("preview");
  const [stepLightboxOpen, setStepLightboxOpen] = useState(false);
  const [videoModalOpen, setVideoModalOpen] = useState(false);
  const hasVideo = Boolean(videoUrl) || artifacts.some((a) => a.kind === "VIDEO");
  const [previewMode, setPreviewMode] = useState<"video" | "screenshots">(() =>
    hasVideo ? "video" : "screenshots",
  );

  const lightboxPhases = useMemo(() => {
    if ((currentStepShots?.length ?? 0) <= 1) return undefined;
    return currentStepShots?.map((shot, idx) => {
      const { phase, label } = resolveArtifactPhase(shot, idx);
      return {
        id: shot.id,
        phase,
        label,
        isSelected: (selectedShotId ?? currentStepShots[0]?.id) === shot.id,
      };
    });
  }, [currentStepShots, selectedShotId]);

  const PAGE_SIZE = 10;
  const [displayedArtifactsCount, setDisplayedArtifactsCount] = useState(PAGE_SIZE);

  useEffect(() => {
    setDisplayedArtifactsCount(PAGE_SIZE);
    setPreviewMode(hasVideo ? "video" : "screenshots");
  }, [caseId, hasVideo]);

  useEffect(() => {
    if (hasVideo && stepScreenshots.length === 0) {
      setPreviewMode("video");
    } else if (!hasVideo && stepScreenshots.length > 0) {
      setPreviewMode("screenshots");
    }
  }, [hasVideo, stepScreenshots.length]);

  // 当选中某个具体步骤（例如在 StepTable 中点击）时，把 previewMode 切到 screenshots
  // 使用户立即看到所选步骤采集到的截图。
  useEffect(() => {
    if (selectedStepId) {
      setPreviewMode("screenshots");
    }
  }, [selectedStepId]);

  // 在截图模式下没有活动选择时，自动选中第一个失败项（或第一个步骤）。
  useEffect(() => {
    if (previewMode === "screenshots" && !selectedStepId && stepScreenshots.length > 0) {
      const failingShot = stepScreenshots.find(
        (s) => s.outcome === "FAIL" || s.outcome === "ERROR",
      );
      const targetShot = failingShot ?? stepScreenshots[0];
      if (targetShot) {
        onSelectStep(targetShot.stepId);
      }
    }
  }, [previewMode, selectedStepId, stepScreenshots, onSelectStep]);

  const currentStepIndex = stepScreenshots.findIndex((s) => s.stepId === selectedStepId);

  const handlePrevStep = (): void => {
    if (currentStepIndex > 0) {
      const prev = stepScreenshots[currentStepIndex - 1];
      if (prev) onSelectStep(prev.stepId);
    }
  };

  const handleNextStep = (): void => {
    if (currentStepIndex < stepScreenshots.length - 1) {
      const next = stepScreenshots[currentStepIndex + 1];
      if (next) onSelectStep(next.stepId);
    } else if (currentStepIndex === -1 && stepScreenshots.length > 0) {
      const first = stepScreenshots[0];
      if (first) onSelectStep(first.stepId);
    }
  };


  return (
    <Tabs value={tab} onValueChange={setTab} data-testid="case-evidence-tabs">
      <TabsList variant="line">
        <TabsTrigger value="preview">预览</TabsTrigger>
        <TabsTrigger value="code">代码</TabsTrigger>
        <TabsTrigger value="logs">日志</TabsTrigger>
        <TabsTrigger value="artifacts">产物</TabsTrigger>
        <TabsTrigger value="diff">差异</TabsTrigger>
      </TabsList>

      <TabsContent value="preview">
        <div className="flex flex-col gap-2 rounded-md border border-border bg-bg-elev-1 p-3">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border/50 pb-2">
            <div className="flex items-center gap-2">
              {videoUrl && stepScreenshots.length > 0 ? (
                <div
                  className="flex items-center rounded-md border border-border bg-bg-elev-2 p-0.5 text-[11px]"
                  data-testid="preview-mode-toggle"
                >
                  <button
                    type="button"
                    onClick={() => {
                      setPreviewMode("video");
                      onClearStep();
                    }}
                    className={cn(
                      "rounded px-2 py-0.5 font-medium transition-colors",
                      previewMode === "video"
                        ? "bg-bg-root text-fg-1 shadow-xs"
                        : "text-fg-4 hover:text-fg-2",
                    )}
                    data-testid="preview-mode-video"
                  >
                    视频
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setPreviewMode("screenshots");
                      const first = stepScreenshots[0];
                      if (!selectedStepId && first) {
                        onSelectStep(first.stepId);
                      }
                    }}
                    className={cn(
                      "rounded px-2 py-0.5 font-medium transition-colors",
                      previewMode === "screenshots"
                        ? "bg-bg-root text-fg-1 shadow-xs"
                        : "text-fg-4 hover:text-fg-2",
                    )}
                    data-testid="preview-mode-screenshots"
                  >
                    步骤截图（{stepScreenshots.length}）
                  </button>
                </div>
              ) : (
                <span className="font-mono text-[11px] text-fg-4">
                  {videoUrl
                    ? "视频录像"
                    : stepScreenshots.length > 0
                      ? `步骤截图（${stepScreenshots.length}）`
                      : "无预览"}
                </span>
              )}
            </div>

            <div className="flex items-center gap-1.5 font-mono text-[11px] text-fg-4">
              {previewMode === "screenshots" && stepScreenshots.length > 0 && (
                <div className="flex items-center gap-1" data-testid="step-nav-controls">
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    disabled={currentStepIndex <= 0}
                    onClick={handlePrevStep}
                    className="h-6 px-1.5 text-[11px]"
                    data-testid="step-nav-prev"
                  >
                    <ChevronLeft className="h-3 w-3" />
                    上一张
                  </Button>
                  <span className="text-[10.5px] text-fg-4 tabular-nums">
                    {currentStepIndex >= 0
                      ? `${currentStepIndex + 1}/${stepScreenshots.length}`
                      : `1/${stepScreenshots.length}`}
                  </span>
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    disabled={currentStepIndex >= stepScreenshots.length - 1}
                    onClick={handleNextStep}
                    className="h-6 px-1.5 text-[11px]"
                    data-testid="step-nav-next"
                  >
                    下一张
                    <ChevronRight className="h-3 w-3" />
                  </Button>
                </div>
              )}
            </div>
          </div>

          {/* 步骤按钮导航器 */}
          {previewMode === "screenshots" && stepScreenshots.length > 0 ? (
            <div
              className="flex flex-wrap items-center gap-1 py-1"
              data-testid="step-screenshot-navigator"
            >
              {stepScreenshots.map((shot) => {
                const isSelected = selectedStepId === shot.stepId;
                return (
                  <button
                    key={shot.artifactId}
                    type="button"
                    onClick={() => onSelectStep(shot.stepId)}
                    className={cn(
                      "flex items-center gap-1.5 rounded border px-2 py-0.5 text-[11px] font-mono transition-colors",
                      isSelected
                        ? "border-accent bg-accent/15 text-accent font-semibold"
                        : "border-border bg-bg-elev-2 text-fg-3 hover:bg-bg-elev-3 hover:text-fg-1",
                    )}
                    data-testid={`step-nav-btn-${shot.stepOrder}`}
                  >
                    <span
                      className={cn(
                        "h-1.5 w-1.5 rounded-full",
                        shot.outcome === "PASS"
                          ? "bg-green"
                          : shot.outcome === "FAIL" || shot.outcome === "ERROR"
                            ? "bg-red"
                            : "bg-fg-4",
                      )}
                      aria-hidden="true"
                    />
                    步骤 {shot.stepOrder}
                  </button>
                );
              })}
            </div>
          ) : null}

          {/* 双截图阶段导航器 */}
          {previewMode === "screenshots" && lightboxPhases && lightboxPhases.length > 1 ? (
            <div
              className="flex items-center gap-1.5 py-1 font-mono text-[11px]"
              data-testid="step-phase-navigator"
            >
              <span className="text-[10.5px] text-fg-4">采集：</span>
              {lightboxPhases.map((phaseItem) => (
                <button
                  key={phaseItem.id}
                  type="button"
                  onClick={() => onSelectShot?.(phaseItem.id)}
                  className={cn(
                    "rounded border px-2 py-0.5 text-[10.5px] transition-colors",
                    phaseItem.isSelected
                      ? "border-accent bg-accent/15 text-accent font-semibold"
                      : "border-border bg-bg-elev-2 text-fg-3 hover:bg-bg-elev-3 hover:text-fg-1",
                  )}
                  data-testid={`step-phase-btn-${phaseItem.phase}`}
                >
                  {phaseItem.label}
                </button>
              ))}
            </div>
          ) : null}

          <div className="flex h-[280px] items-center justify-center overflow-hidden rounded-md bg-bg-code text-[12px] text-fg-5">
            {previewMode === "screenshots" && stepScreenshotUrl ? (
              <button
                type="button"
                onClick={() => setStepLightboxOpen(true)}
                className="group relative flex h-full w-full items-center justify-center cursor-zoom-in focus:outline-none"
                aria-label="放大步骤截图"
                data-testid="case-preview-zoom-trigger"
              >
                <img
                  src={stepScreenshotUrl}
                  alt={stepLabel ? `${stepLabel} 截图` : "步骤截图"}
                  data-testid="case-preview-step-image"
                  className="max-h-full max-w-full object-contain transition-transform group-hover:scale-[1.01]"
                />
                <span className="pointer-events-none absolute bottom-2 right-2 flex items-center gap-1 rounded bg-bg-root/80 px-2 py-0.5 text-[11px] text-fg-2 backdrop-blur-sm opacity-0 group-hover:opacity-100 transition-opacity">
                  <Maximize2 className="h-3 w-3" />
                  点击放大（1:1 / 可平移）
                </span>
              </button>
            ) : (previewMode === "video" || stepScreenshots.length === 0) && videoUrl ? (
              <button
                type="button"
                onClick={() => setVideoModalOpen(true)}
                className="group relative flex h-full w-full items-center justify-center cursor-pointer focus:outline-none"
                aria-label="播放录像"
                data-testid="case-preview-video-trigger"
              >
                <video
                  src={videoUrl}
                  data-testid="case-preview-video"
                  className="max-h-full max-w-full object-contain pointer-events-none transition-transform group-hover:scale-[1.01]"
                  preload="metadata"
                />
                <div className="pointer-events-none absolute inset-0 flex items-center justify-center bg-black/25 group-hover:bg-black/35 transition-colors">
                  <div className="flex h-12 w-12 items-center justify-center rounded-full bg-bg-root/90 text-fg-1 shadow-lg ring-1 ring-border/50 backdrop-blur-sm transition-transform group-hover:scale-110">
                    <Play className="h-5 w-5 fill-current ml-0.5" />
                  </div>
                </div>
                <span className="pointer-events-none absolute bottom-2 right-2 flex items-center gap-1 rounded bg-bg-root/80 px-2 py-0.5 text-[11px] text-fg-2 backdrop-blur-sm opacity-0 group-hover:opacity-100 transition-opacity">
                  <Play className="h-3 w-3" />
                  点击播放视频
                </span>
              </button>
            ) : (
              <div
                className="flex flex-col items-center justify-center gap-1 text-center p-4"
                data-testid="case-preview-placeholder"
              >
                <CameraOff className="h-5 w-5 text-fg-5 mb-1" aria-hidden="true" />
                <span className="text-[12px] font-medium text-fg-3">
                  {isEmptyCase ? "无预览 — 测试用例没有步骤" : "该用例暂无可用预览"}
                </span>
                {!isEmptyCase ? (
                  <span className="text-[11px] text-fg-5 max-w-xs">
                    {playwrightConfig && (playwrightConfig.screenshot === "off" || playwrightConfig.video === "off")
                      ? "截图与视频录制已在执行设置中关闭。"
                      : "该用例未采集到预览。"}
                  </span>
                ) : null}
              </div>
            )}
          </div>
        </div>
        <ImageLightboxModal
          open={stepLightboxOpen}
          onOpenChange={setStepLightboxOpen}
          src={stepScreenshotUrl ?? ""}
          title={stepLabel ? `${stepLabel} 截图` : "步骤截图"}
          images={stepScreenshots.map((shot) => ({
            src: shot.stepId === selectedStepId ? (stepScreenshotUrl ?? "") : "",
            title: `步骤 ${shot.stepOrder}：${shot.title}`,
            subtitle: `结果：${shot.outcome}`,
          }))}
          currentIndex={currentStepIndex >= 0 ? currentStepIndex : 0}
          onNavigate={(index) => {
            const nextShot = stepScreenshots[index];
            if (nextShot) {
              onSelectStep(nextShot.stepId);
            }
          }}
          phases={lightboxPhases}
          onSelectPhase={(phaseId) => onSelectShot?.(phaseId)}
        />
        <VideoPlayerModal
          open={videoModalOpen}
          onOpenChange={setVideoModalOpen}
          src={videoUrl ?? ""}
          title="执行录像"
          subtitle="用例执行录像回放"
        />
      </TabsContent>


      <TabsContent value="code">
        <pre
          className="h-[280px] overflow-auto rounded-md border border-border bg-bg-code p-3 font-mono text-[11.5px] leading-relaxed text-fg-3"
          data-testid="case-code"
        >
          {code ?? (isEmptyCase ? "该用例未定义可执行的测试步骤。" : "无生成的源码。")}
        </pre>
      </TabsContent>

      <TabsContent value="logs">
        {logs.length === 0 ? (
          <div className="text-[12px] text-fg-4" data-testid="case-logs-empty">
            {isEmptyCase ? "未记录日志 — 该测试用例被跳过。" : "无日志。"}
          </div>
        ) : (
          <pre
            data-testid="case-logs"
            className="max-h-[320px] overflow-auto rounded-md border border-border bg-bg-code p-[14px] font-mono text-[11.5px] leading-relaxed text-fg-1"
          >
            {logs.map((item) => (
              <div key={item.seq}>{item.message}</div>
            ))}
          </pre>
        )}
      </TabsContent>

      <TabsContent value="artifacts">
        {artifacts.length === 0 ? (
          <div
            className="flex flex-col items-center justify-center rounded-md border border-dashed border-border/80 bg-bg-root/40 p-6 text-center"
            data-testid="case-artifacts-empty"
          >
            <CameraOff className="mb-2 h-6 w-6 text-fg-4/70" />
            <p className="font-medium text-[12.5px] text-fg-2">
              {isEmptyCase
                ? "未采集到产物 — 该测试用例被跳过。"
                : "该用例未采集到媒体产物"}
            </p>
            <p className="text-[11px] text-fg-4 mt-1 max-w-md">
              {isEmptyCase
                ? "该测试用例不包含可执行的步骤。"
                : playwrightConfig &&
                    (playwrightConfig.screenshot === "off" ||
                      playwrightConfig.video === "off")
                  ? "本次执行时，截图采集与视频录制已在执行设置中关闭。"
                  : "该测试用例执行期间未采集到截图或录像。"}
            </p>
            {playwrightConfig ? (
              <div className="mt-3 flex flex-wrap items-center justify-center gap-1.5 font-mono text-[10.5px]">
                <span className="rounded bg-bg-elev-2 px-2 py-0.5 text-fg-3 border border-border">
                  无头：{playwrightConfig.headless !== false ? "开" : "关"}
                </span>
                <span className="rounded bg-bg-elev-2 px-2 py-0.5 text-fg-3 border border-border">
                  截图：{" "}
                  {playwrightConfig.screenshot === "on"
                    ? "每个步骤"
                    : playwrightConfig.screenshot === "only-on-failure"
                      ? "仅失败时"
                      : "关闭"}
                </span>
                <span className="rounded bg-bg-elev-2 px-2 py-0.5 text-fg-3 border border-border">
                  视频：{" "}
                  {playwrightConfig.video === "on"
                    ? "开"
                    : playwrightConfig.video === "retain-on-failure"
                      ? "仅失败时"
                      : "关闭"}
                </span>
                {playwrightConfig.highlightSteps ||
                (playwrightConfig as { highlight_steps?: boolean }).highlight_steps ? (
                  <span className="rounded bg-bg-elev-2 px-2 py-0.5 text-accent border border-accent/30">
                    高亮：已启用
                  </span>
                ) : null}
              </div>
            ) : null}
            {!isEmptyCase ? (
              <p className="text-[10.5px] text-fg-5 mt-2.5">
                提示：启动前在执行设置中开启截图或视频，即可记录可视化步骤证据。
              </p>
            ) : null}
          </div>
        ) : (
          <div className="flex flex-col gap-2">
            <div className="flex items-center justify-between text-[11px] font-mono text-fg-4 px-0.5">
              <span data-testid="case-artifacts-count">
                正在显示 {Math.min(displayedArtifactsCount, artifacts.length)} / {artifacts.length} 个产物
              </span>
            </div>
            <ul className="flex flex-col gap-1.5" data-testid="case-artifacts">
              {artifacts.slice(0, displayedArtifactsCount).map((a) => (
                <CaseArtifactRow key={a.id} artifact={a} runId={runId} steps={steps} />
              ))}
            </ul>
            {displayedArtifactsCount < artifacts.length ? (
              <div className="flex justify-center pt-2">
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => setDisplayedArtifactsCount((prev) => prev + PAGE_SIZE)}
                  data-testid="case-artifacts-load-more"
                  className="h-7 text-xs font-normal text-fg-3 hover:text-fg-1"
                >
                  加载更多（剩余 {artifacts.length - displayedArtifactsCount}）
                </Button>
              </div>
            ) : null}
          </div>
        )}
      </TabsContent>

      {/* M12-1 —— 本用例任意两张截图的像素差异（ZERO 层级）。 */}
      <TabsContent value="diff">
        <ScreenshotDiffViewer
          runId={runId}
          caseId={caseId}
          artifacts={artifacts.filter((a) => a.kind === "SCREENSHOT")}
        />
      </TabsContent>
    </Tabs>
  );
}

function CaseArtifactRow({
  artifact,
  runId,
  steps,
}: {
  artifact: ArtifactPublic;
  runId: string;
  steps?: RunStepPublic[] | undefined;
}): React.ReactElement {
  const [url, setUrl] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const [lightboxOpen, setLightboxOpen] = useState(false);
  const [videoModalOpen, setVideoModalOpen] = useState(false);

  const handleView = (): void => {
    if (url) {
      setOpen((v) => !v);
      return;
    }
    void fetchRunSignedUrl(runId, artifact.id).then((signed) => {
      setUrl(signed.url);
      setOpen(true);
    });
  };

  const handleOpenLightbox = (): void => {
    if (url) {
      setLightboxOpen(true);
      return;
    }
    void fetchRunSignedUrl(runId, artifact.id).then((signed) => {
      setUrl(signed.url);
      setLightboxOpen(true);
    });
  };

  const handleOpenVideoModal = (): void => {
    if (url) {
      setVideoModalOpen(true);
      return;
    }
    void fetchRunSignedUrl(runId, artifact.id).then((signed) => {
      setUrl(signed.url);
      setVideoModalOpen(true);
    });
  };

  const isViewable = artifact.kind === "SCREENSHOT" || artifact.kind === "VIDEO";
  const isImage = artifact.kind === "SCREENSHOT";

  const stepIndex = steps?.findIndex((s) => s.id === artifact.run_step_id) ?? -1;
  const step = stepIndex >= 0 && steps ? steps[stepIndex] : null;
  const stepNumber = stepIndex >= 0 ? stepIndex + 1 : null;

  const artifactLabel =
    artifact.kind === "VIDEO"
      ? "执行录像"
      : step
        ? `步骤 ${stepNumber}：${step.title || "截图"}`
        : `${artifact.kind} 产物`;

  const formattedSize = artifact.size_bytes
    ? `${Math.max(1, Math.round(artifact.size_bytes / 1024)).toString()} KB`
    : null;

  return (
    <li
      className="flex flex-col gap-2 rounded-md border border-border bg-bg-elev-1 p-2.5"
      data-testid="case-artifact"
    >
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2 text-[12.5px] min-w-0 flex-1">
          <span className="shrink-0 rounded bg-bg-elev-2 px-1.5 py-0.5 font-mono text-[10.5px] uppercase tracking-wide text-fg-3">
            {artifact.kind}
          </span>
          <span className="font-medium text-fg-1 truncate" title={artifactLabel}>
            {artifactLabel}
          </span>
          {formattedSize ? (
            <span className="shrink-0 font-mono text-[11px] text-fg-4">
              ({formattedSize})
            </span>
          ) : null}
        </div>
        <div className="flex items-center gap-1.5 shrink-0">
          {isImage ? (
            <button
              type="button"
              onClick={handleOpenLightbox}
              data-testid="case-artifact-zoom-btn"
              className="inline-flex items-center gap-1.5 rounded-md border border-border bg-bg-elev-1 px-2 py-1 text-[12px] text-fg-3 hover:bg-bg-elev-2 hover:text-fg-1"
            >
              <Maximize2 className="h-3.5 w-3.5" aria-hidden="true" />
              放大
            </button>
          ) : null}
          {artifact.kind === "VIDEO" ? (
            <button
              type="button"
              onClick={handleOpenVideoModal}
              data-testid="case-artifact-video-expand-btn"
              className="inline-flex items-center gap-1.5 rounded-md border border-border bg-bg-elev-1 px-2 py-1 text-[12px] text-fg-3 hover:bg-bg-elev-2 hover:text-fg-1"
            >
              <Maximize2 className="h-3.5 w-3.5" aria-hidden="true" />
              展开
            </button>
          ) : null}
          {isViewable ? (
            <button
              type="button"
              onClick={handleView}
              data-testid="case-artifact-view"
              className="inline-flex items-center gap-1.5 rounded-md border border-border bg-bg-elev-1 px-2 py-1 text-[12px] text-fg-3 hover:bg-bg-elev-2 hover:text-fg-1"
            >
              <Download className="h-3.5 w-3.5" aria-hidden="true" />
              {open ? "收起" : "查看"}
            </button>
          ) : null}
        </div>
      </div>
      {open && url ? (
        <div className="overflow-hidden rounded-md bg-bg-code">
          {artifact.kind === "VIDEO" ? (
            <div className="group relative flex items-center justify-center">
              <video src={url} controls className="max-h-[280px] w-full" />
              <button
                type="button"
                onClick={handleOpenVideoModal}
                aria-label="放大视频弹窗"
                data-testid="case-artifact-video-inline-expand"
                className="absolute top-2 right-2 flex items-center gap-1 rounded bg-bg-root/80 px-2 py-1 text-[11px] text-fg-2 backdrop-blur-sm opacity-0 group-hover:opacity-100 transition-opacity hover:bg-bg-root hover:text-fg-1"
              >
                <Maximize2 className="h-3 w-3" />
                展开
              </button>
            </div>
          ) : (
            <button
              type="button"
              onClick={() => setLightboxOpen(true)}
              className="group relative flex w-full cursor-zoom-in items-center justify-center focus:outline-none"
              aria-label="放大产物截图"
              data-testid="case-artifact-image-zoom-trigger"
            >
              <img
                src={url}
                alt={artifactLabel}
                className="max-h-[280px] w-full object-contain transition-transform group-hover:scale-[1.01]"
              />
              <span className="pointer-events-none absolute bottom-2 right-2 flex items-center gap-1 rounded bg-bg-root/80 px-2 py-0.5 text-[11px] text-fg-2 backdrop-blur-sm opacity-0 group-hover:opacity-100 transition-opacity">
                <Maximize2 className="h-3 w-3" />
                点击放大
              </span>
            </button>
          )}
        </div>
      ) : null}
      {isImage && url ? (
        <ImageLightboxModal
          open={lightboxOpen}
          onOpenChange={setLightboxOpen}
          src={url}
          alt={artifactLabel}
          title={artifactLabel}
          subtitle={formattedSize ? `${artifact.mime_type} • ${formattedSize}` : artifact.mime_type}
        />
      ) : null}
      {artifact.kind === "VIDEO" && url ? (
        <VideoPlayerModal
          open={videoModalOpen}
          onOpenChange={setVideoModalOpen}
          src={url}
          title={artifactLabel}
          subtitle={formattedSize ? `${artifact.mime_type} • ${formattedSize}` : artifact.mime_type}
        />
      ) : null}
    </li>
  );
}
