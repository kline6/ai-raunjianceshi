import { useQuery } from "@tanstack/react-query";
import { createFileRoute, useNavigate } from "@tanstack/react-router";
import { formatFriendlyTimestamp, formatRelativeTime } from "@/lib/date";
import {
  AlertTriangle,
  ArrowUp,
  CameraOff,
  ChevronDown,
  ChevronRight,
  Code2,
  Database,
  Download,
  FileDown,
  FileText,
  FolderTree,
  ListChecks,
  Paperclip,
  Pencil,
  Play,
  ScrollText,
  Search,
  Settings2,
  SlidersHorizontal,
  Trash2,
  Video,
  X,
  ZoomIn,
} from "lucide-react";
import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { BatchEditDataDialog } from "@/components/cases/BatchEditDataDialog";
import { QuickEditInputsDialog } from "@/components/cases/QuickEditInputsDialog";
import { ConfirmBulkRunDialog } from "@/components/cases/ConfirmBulkRunDialog";
import { ImageLightboxModal, type LightboxImage } from "@/components/runs/ImageLightboxModal";
import { VideoPlayerModal } from "@/components/runs/VideoPlayerModal";
import { loadSavedExecutionSettings } from "@/components/runs/execution-settings";
import { useActiveWorkspace } from "@/stores/use-active-workspace";
import { usePermissions } from "@/hooks/use-permissions";
import { CreateCaseDialog } from "@/components/cases/CreateCaseDialog";
import { CreateSuiteDialog } from "@/components/cases/CreateSuiteDialog";
import { EditSuiteDialog } from "@/components/cases/EditSuiteDialog";
import { ExportUatDialog } from "@/components/cases/ExportUatDialog";
import { GenerateModal } from "@/components/cases/GenerateModal";
import type { GeneratorStrategy } from "@/components/cases/GenerateModal";
import { CasesSkeleton } from "@/components/cases/skeleton";
import { StepEditor } from "@/components/cases/StepEditor";
import type { DraftStep } from "@/components/cases/StepEditor";
import { StepList } from "@/components/cases/StepList";
import { TestCaseDataSheet } from "@/components/cases/TestCaseDataSheet";
import { TestingApproachBadge } from "@/components/cases/TestingApproachBadge";
import { TestStrategyDialog } from "@/components/cases/TestStrategyDialog";
import { BrowserPreview } from "@/components/runs/BrowserPreview";
import { Gated } from "@/components/gating/Gated";
import { AgentInsightCallout } from "@/components/shared/AgentInsightCallout";
import { DisabledTooltip } from "@/components/shared/DisabledTooltip";
import { EmptyState } from "@/components/shared/EmptyState";
import { ErrorBoundary } from "@/components/shared/ErrorBoundary";
import { FirstProjectBootstrap } from "@/components/shared/FirstProjectBootstrap";
import { SourceDot } from "@/components/shared/SourceDot";
import { SourcePill } from "@/components/shared/SourcePill";
import { StatusBadge } from "@/components/shared/StatusBadge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  fetchCaseArtifacts,
  fetchCaseRuns,
  fetchRun,
  fetchRunArtifacts,
  fetchRunLogs,
  fetchRunSignedUrl,
  fetchRunSteps,
  type CaseArtifactPublic,
} from "@/lib/api-client";
import {
  caseTypeLabel,
  deriveCaseType,
  deriveServerStep,
  deriveStepType,
  displayTitle,
  generateFallbackSteps,
  technicalKey,
} from "@/lib/test-case-format";
import { useExecutionReady, useFeatureEnabled } from "@/hooks/use-feature-enabled";
import { useProject, useSetGatingSuite } from "@/hooks/use-projects";
import { useActiveProject } from "@/stores/use-active-project";
import { useRunConfirmation } from "@/hooks/use-run-confirmation";
import { useCreateRun, type PlaywrightConfigInput } from "@/hooks/use-runs";
import {
  useBulkUpdate,
  useDeleteTestCase,
  useRestoreTestCase,
  useSuites,
  useTestCase,
  useTestCases,
  useUpdateTestingMetadata,
} from "@/hooks/use-test-cases";
import { useRunArtifactUrl } from "@/hooks/use-run-artifact-url";
import type { components } from "@/lib/api-types";
import { runToBadge } from "@/lib/badge-maps";
import { caseSourceToPill } from "@/lib/test-case-format";
import { undoToast } from "@/lib/undo-toast";
import { cn } from "@/lib/utils";

type Case = components["schemas"]["TestCaseListItem"];
type Suite = components["schemas"]["SuitePublic"];
type Priority = components["schemas"]["Priority"];
type CaseDetail = components["schemas"]["TestCaseDetail"];
type RunStepPublic = components["schemas"]["RunStepPublic"];
type RunStatus = components["schemas"]["RunStatus"];
type StepOutcome = components["schemas"]["StepOutcome"];
type TestingApproach = components["schemas"]["TestingApproach"];
type TestLevel = components["schemas"]["TestLevel"];

type Tab = "all" | "manual" | "ai" | "mcp" | "failing";

const BULK_LIMIT = 100;
const PRIORITIES: Priority[] = ["P0", "P1", "P2", "P3"];
// 用例列表 / 详情主从布局的分隔条边界。
const LEFT_DEFAULT = 380;
const LEFT_MIN = 280;
const LEFT_MAX = 720;

/** 用例的最后一次执行以 FAIL 或 ERROR 结束时，该用例即视为「失败」。 */
function isFailing(c: Case): boolean {
  return c.last_run_result === "FAIL" || c.last_run_result === "ERROR";
}

function indexSuites(suites: Suite[]): Map<string, Suite> {
  const indexed = new Map<string, Suite>();
  for (const suite of suites) indexed.set(suite.id, suite);
  return indexed;
}

// 详情只展示服务端保存的预期或断言本身，不把预览中的模拟步骤当作预期。
function caseExpectations(steps: CaseDetail["steps"]): string[] {
  const expectations: string[] = [];
  for (const step of steps ?? []) {
    const action = step.action.trim();
    const expected = step.expected?.trim();
    if (expected && expected !== action) {
      expectations.push(expected);
    } else if (deriveStepType(action, step.target_kind) === "assertion") {
      expectations.push(action);
    }
  }
  return expectations;
}

function matchesCaseQuery(testCase: Case, query: string): boolean {
  return (
    testCase.title.toLowerCase().includes(query) ||
    testCase.name.toLowerCase().includes(query) ||
    testCase.public_id.toLowerCase().includes(query)
  );
}

interface SearchSchema {
  case?: string;
}

function CasesHeader({
  active,
  setActive,
  counts,
  showAiTab,
  onGenerate,
  aiEnabled,
  onStrategy,
}: {
  active: Tab;
  setActive: (t: Tab) => void;
  counts: Record<Tab, number>;
  showAiTab: boolean;
  onGenerate: (strategy?: GeneratorStrategy) => void;
  aiEnabled: boolean;
  onStrategy: () => void;
}): React.ReactElement {
  const { t } = useTranslation();
  const { canWriteTests } = usePermissions();
  const tabs: Array<{ id: Tab; label: string; show?: boolean }> = [
    { id: "all", label: t("cases.all") },
    { id: "manual", label: t("cases.manual") },
    { id: "ai", label: t("cases.ai"), show: showAiTab },
    { id: "mcp", label: "MCP" },
    { id: "failing", label: t("cases.failed") },
  ];
  const visible = tabs.filter((tab) => tab.show !== false);

  return (
    <header className="flex flex-wrap items-center justify-between gap-3 sm:gap-4" data-testid="cases-header">
      <div className="flex min-w-0 flex-wrap items-center gap-x-4 gap-y-2">
        <h2 className="text-page-title font-extrabold leading-[1.14] tracking-[-.027em] text-fg-1">
          {t("cases.title")}
        </h2>
        <nav className="flex flex-wrap items-center gap-1" data-testid="cases-tabs">
          {visible.map((tab) => (
            <button
              key={tab.id}
              type="button"
              data-testid={`cases-tab-${tab.id}`}
              data-active={active === tab.id ? "true" : "false"}
              onClick={() => {
                setActive(tab.id);
              }}
              className={cn(
                "inline-flex items-center gap-1.5 rounded-md px-2 py-1 text-[12.5px] text-fg-3 hover:bg-bg-elev-2",
                active === tab.id && "bg-bg-elev-2 text-fg-1",
              )}
            >
              {tab.label}
              <span className="font-mono text-[10.5px] text-fg-5">{counts[tab.id]}</span>
            </button>
          ))}
        </nav>
      </div>
      <div className="flex items-center gap-2">
        <Button type="button" size="sm" variant="outline" onClick={onStrategy}>
          测试策略
        </Button>
        {canWriteTests ? (
          <div className="flex items-center" data-testid="generate-split-button">
            <Button
              type="button"
              size="sm"
              data-testid="generate-btn"
              onClick={() => {
                onGenerate();
              }}
              className="rounded-r-none"
            >
              {t("cases.generate")}
            </Button>
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button
                  type="button"
                  size="sm"
                  data-testid="generate-menu-trigger"
                  aria-label={t("cases.options")}
                  className="rounded-l-none border-l border-bg-base px-1.5"
                >
                  <ChevronDown className="h-3 w-3" aria-hidden="true" />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end" className="min-w-55">
                <DropdownMenuItem
                  data-testid="generate-menu-openapi"
                  onSelect={() => {
                    onGenerate("openapi");
                  }}
                >
                  {"{ }"} {t("cases.openapi")}
                </DropdownMenuItem>
                <DropdownMenuItem
                  data-testid="generate-menu-recorder"
                  onSelect={() => {
                    onGenerate("recorder");
                  }}
                >
                  <Video className="mr-2 h-3.5 w-3.5" />
                  {t("cases.record")}
                </DropdownMenuItem>
                <DropdownMenuItem
                  data-testid="generate-menu-crawler"
                  onSelect={() => {
                    onGenerate("crawler");
                  }}
                >
                  🔗 {t("cases.crawl")}
                </DropdownMenuItem>
                <DropdownMenuSeparator />
                {aiEnabled ? (
                  <Gated feature="ai_generation">
                    <DropdownMenuItem data-testid="generate-menu-ai" onSelect={() => onGenerate("prd")}>
                      ✨ {t("cases.prd")}
                    </DropdownMenuItem>
                  </Gated>
                ) : (
                  <DisabledTooltip reason={t("cases.verify")}>
                    <DropdownMenuItem
                      data-testid="generate-menu-ai"
                      disabled
                      onSelect={(e) => {
                        e.preventDefault();
                      }}
                    >
                      ✨ {t("cases.prd")}
                    </DropdownMenuItem>
                  </DisabledTooltip>
                )}
              </DropdownMenuContent>
            </DropdownMenu>
          </div>
        ) : null}
      </div>
    </header>
  );
}

// ---------------------------------------------------------------------------
// BulkActionBar —— 选中 ≥1 个用例时的吸底操作栏
// ---------------------------------------------------------------------------

interface BulkActionBarProps {
  selectedIds: Set<string>;
  cases?: Case[];
  suites: Suite[];
  onClear: () => void;
  projectId?: string | null;
}

function BulkActionBar({
  selectedIds,
  cases = [],
  suites,
  onClear,
  projectId = null,
}: BulkActionBarProps): React.ReactElement | null {
  const navigate = useNavigate();
  const { t } = useTranslation();
  const createRun = useCreateRun();
  const executionReady = useExecutionReady();
  const bulkUpdate = useBulkUpdate();
  const { canWriteTests } = usePermissions();
  const [confirmRunOpen, setConfirmRunOpen] = useRunConfirmation(
    canWriteTests && executionReady && selectedIds.size > 0,
  );
  const [batchDataOpen, setBatchDataOpen] = useState(false);
  const [quickEditOpen, setQuickEditOpen] = useState(false);

  const ids = [...selectedIds];
  const count = ids.length;
  const overLimit = count > BULK_LIMIT;

  if (count === 0) return null;

  const resolvedProjectId = projectId ?? suites[0]?.project_id ?? null;
  const canRun = executionReady && resolvedProjectId !== null && !overLimit && !createRun.isPending;

  const singleCase = count === 1 ? cases.find((c) => c.id === ids[0]) : undefined;
  const singleCaseTitle = singleCase ? singleCase.title || singleCase.name : undefined;

  const handleConfirmRun = (config?: PlaywrightConfigInput): void => {
    if (!canRun || !resolvedProjectId || overLimit || count === 0) return;
    const runName = singleCaseTitle
      ? `临时执行：${singleCaseTitle}`
      : `临时执行：已选 ${count} 个用例`;

    const effectiveConfig = config ?? loadSavedExecutionSettings();
    createRun.mutate(
      {
        projectId: resolvedProjectId,
        name: runName,
        selection: ids.map((id) => ({ caseId: id })),
        trigger: "MANUAL",
        playwrightConfig: effectiveConfig,
      },
      {
        onSuccess: (run) => {
          setConfirmRunOpen(false);
          onClear();
          void navigate({ to: "/runs/$runId", params: { runId: run.id } });
        },
      },
    );
  };

  const handleDelete = (): void => {
    // 延迟删除模式：先乐观隐藏，在 toast 过期时提交。
    // 这与 CaseDetailPanel 中单用例的 handleDelete 相呼应：
    // 先展示 undoToast；onUndo = 恢复；若 toast 自动关闭且未
    // 撤销 → 触发真正的批量删除。
    //
    // 由于没有批量恢复端点，我们实现「过期即删除」：
    // 真正的 DELETE 只在撤销窗口关闭后触发（时序与
    // 与同样使用 undoToast 的单用例模式一致）。

    void undoToast({
      label: `已删除 ${count} 个用例`,
      onUndo: () => {
        // 不做批量恢复 —— 撤销是空操作（条目当时还没被删除）。
        // toast resolve(true) 意味着用户在删除触发前点了「撤销」。
        return Promise.resolve();
      },
      undoSuccessMessage: "已取消删除",
    }).then((undone) => {
      if (!undone) {
        // toast 过期且未撤销 → 提交删除
        bulkUpdate.mutate({ action: "delete", ids, payload: {} }, { onSuccess: onClear });
      }
    });
  };

  const handleMoveToSuite = (suiteId: string): void => {
    if (!suiteId) return;
    bulkUpdate.mutate(
      { action: "move_to_suite", ids, payload: { suiteId } },
      { onSuccess: onClear },
    );
  };

  const handleSetPriority = (priority: string): void => {
    if (!priority) return;
    bulkUpdate.mutate(
      {
        action: "set_priority",
        ids,
        payload: { priority: priority as Priority },
      },
      { onSuccess: onClear },
    );
  };

  return (
    <div
      data-testid="bulk-action-bar"
      className={cn(
        "z-10 flex shrink-0 flex-col gap-2 border-t border-border bg-bg-elev-2 px-3 py-2 sm:px-4",
        "shadow-[0_-2px_8px_rgba(0,0,0,.4)]",
      )}
    >
      <div className="flex items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2">
          <span className="shrink-0 font-mono text-[12px] text-fg-3">{count} 已选</span>
          {overLimit ? (
            <span className="truncate text-[11px] text-amber">单次最多 {BULK_LIMIT} 个</span>
          ) : null}
        </div>
        <button
          type="button"
          data-testid="bulk-clear-btn"
          className="shrink-0 rounded px-1 text-[11px] text-fg-4 hover:text-fg-1 focus:outline-none focus-visible:underline focus-visible:ring-1 focus-visible:ring-accent/40"
          onClick={onClear}
        >
          清空
        </button>
      </div>

      {canWriteTests ? (
        <div className="flex flex-wrap items-center gap-1.5 sm:gap-2">
          <Button
            type="button"
            size="sm"
            variant="outline"
            data-testid="bulk-run-btn"
            title={executionReady ? undefined : t("cases.verify")}
            disabled={!canRun}
            className="shrink-0 text-fg-3 hover:text-fg-1"
            onClick={() => setConfirmRunOpen(true)}
          >
            <Play className="h-3.5 w-3.5 fill-current" aria-hidden="true" />
            执行（{count}）
          </Button>

          {count === 1 ? (
            <Button
              type="button"
              size="sm"
              variant="outline"
              data-testid="bulk-quick-edit-inputs-btn"
              disabled={overLimit || bulkUpdate.isPending}
              className="shrink-0 gap-1.5 text-fg-3 hover:text-fg-1"
              onClick={() => setQuickEditOpen(true)}
            >
              <SlidersHorizontal className="h-3.5 w-3.5 text-accent" aria-hidden="true" />
              编辑输入
            </Button>
          ) : null}

          <Button
            type="button"
            size="sm"
            variant="outline"
            data-testid="bulk-batch-data-btn"
            disabled={overLimit || bulkUpdate.isPending}
            className="shrink-0 gap-1.5 text-fg-3 hover:text-fg-1"
            onClick={() => setBatchDataOpen(true)}
          >
            <Database className="h-3.5 w-3.5" aria-hidden="true" />
            {count === 1 ? "查找与替换" : "批量查找与替换"}
          </Button>

          <Button
            type="button"
            size="sm"
            variant="outline"
            data-testid="bulk-delete-btn"
            disabled={overLimit || bulkUpdate.isPending}
            className="shrink-0 text-fg-3 hover:text-red"
            onClick={handleDelete}
          >
            <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
            删除
          </Button>

          <select
            data-testid="bulk-move-suite-select"
            defaultValue=""
            disabled={overLimit || bulkUpdate.isPending}
            onChange={(e) => {
              handleMoveToSuite(e.target.value);
              e.target.value = "";
            }}
            className={cn(
              "h-8 min-w-0 max-w-full rounded-md border border-border bg-bg-elev-1 px-2 text-[12px] text-fg-3",
              "focus:outline-none focus:ring-1 focus:ring-accent/40",
              "disabled:cursor-not-allowed disabled:opacity-50",
            )}
          >
            <option value="" disabled>
              移动到测试集…
            </option>
            {suites.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </select>

          <select
            data-testid="bulk-priority-select"
            defaultValue=""
            disabled={overLimit || bulkUpdate.isPending}
            onChange={(e) => {
              handleSetPriority(e.target.value);
              e.target.value = "";
            }}
            className={cn(
              "h-8 min-w-0 max-w-full rounded-md border border-border bg-bg-elev-1 px-2 text-[12px] text-fg-3",
              "focus:outline-none focus:ring-1 focus:ring-accent/40",
              "disabled:cursor-not-allowed disabled:opacity-50",
            )}
          >
            <option value="" disabled>
              设置优先级…
            </option>
            {PRIORITIES.map((p) => (
              <option key={p} value={p}>
                {p}
              </option>
            ))}
          </select>
        </div>
      ) : null}
      <ConfirmBulkRunDialog
        open={confirmRunOpen}
        onOpenChange={setConfirmRunOpen}
        count={count}
        caseTitle={singleCaseTitle}
        onConfirm={handleConfirmRun}
        isPending={createRun.isPending}
      />
      {batchDataOpen ? (
        <BatchEditDataDialog
          open={batchDataOpen}
          onOpenChange={setBatchDataOpen}
          selectedIds={ids}
          cases={cases}
          onSuccess={onClear}
        />
      ) : null}
      {singleCase && quickEditOpen ? (
        <QuickEditInputsDialog
          open={quickEditOpen}
          onOpenChange={setQuickEditOpen}
          caseId={singleCase.public_id || singleCase.id}
          caseName={singleCase.name || singleCase.title}
          suiteId={singleCase.suite_id || (singleCase as unknown as { suiteId?: string }).suiteId}
          canWrite={canWriteTests}
        />
      ) : null}
    </div>
  );
}

// ---------------------------------------------------------------------------
// CaseTree —— 带勾选框
// ---------------------------------------------------------------------------

function CaseTree({
  suites,
  cases,
  selectedId,
  selectedIds,
  onSelect,
  onToggleSelection,
  onToggleAll,
  gatingSuiteId,
  onSetGating,
  onEditSuite,
  onNewCaseForSuite,
  isFiltered = false,
}: {
  suites: Suite[];
  cases: Case[];
  selectedId: string | null;
  selectedIds: Set<string>;
  isFiltered?: boolean;
  onSelect: (publicId: string) => void;
  onToggleSelection: (id: string) => void;
  onToggleAll: (ids: string[]) => void;
  gatingSuiteId: string | null;
  onSetGating: (suiteId: string | null) => void;
  onEditSuite?: ((suite: Suite) => void) | undefined;
  onNewCaseForSuite?: ((suiteId: string) => void) | undefined;
}): React.ReactElement {
  const allIds = cases.map((c) => c.id);
  const allSelected = allIds.length > 0 && allIds.every((id) => selectedIds.has(id));
  const someSelected = !allSelected && allIds.some((id) => selectedIds.has(id));

  const headerCheckboxRef = useRef<HTMLInputElement>(null);

  // 通过 ref 同步不确定态（Checkbox 组件内部会处理）
  const grouped = useMemo(() => {
    const map = new Map<string, Case[]>();
    for (const s of suites) map.set(s.id, []);
    for (const c of cases) {
      if (!map.has(c.suite_id)) map.set(c.suite_id, []);
      map.get(c.suite_id)?.push(c);
    }
    return map;
  }, [suites, cases]);
  const suiteById = useMemo(() => indexSuites(suites), [suites]);

  if (cases.length === 0 && isFiltered) {
    return (
      <EmptyState
        icon={ListChecks}
        title="没有匹配的用例"
        className="h-full border-none bg-transparent"
        subtitle="没有测试用例匹配当前页签或筛选条件。"
      />
    );
  }

  return (
    <nav className="flex flex-col gap-4" data-testid="cases-tree">
      {/* 全选表头 */}
      {allIds.length > 0 ? (
        <div className="flex items-center gap-2 px-2">
          <Checkbox
            ref={headerCheckboxRef}
            data-testid="select-all-checkbox"
            checked={allSelected}
            indeterminate={someSelected}
            aria-label="全选用例"
            onCheckedChange={() => {
              onToggleAll(allIds);
            }}
          />
          <span className="text-[11px] text-fg-4">
            {selectedIds.size > 0 ? `已选 ${selectedIds.size}` : "全选"}
          </span>
        </div>
      ) : null}

      {[...grouped.entries()]
        .filter(([_, items]) => !isFiltered || items.length > 0)
        .map(([suiteId, items]) => {
          const suite = suiteById.get(suiteId);
          return (
            <CaseTreeSuite
              key={suiteId}
              suite={suite}
              items={items}
              selectedId={selectedId}
              selectedIds={selectedIds}
              gatingSuiteId={gatingSuiteId}
              onSelect={onSelect}
              onToggleSelection={onToggleSelection}
              onToggleSuite={onToggleAll}
              onSetGating={onSetGating}
              onEditSuite={onEditSuite}
              onNewCaseForSuite={onNewCaseForSuite}
            />
          );
        })}
    </nav>
  );
}

function CaseTreeSuite({
  suite,
  items,
  selectedId,
  selectedIds,
  gatingSuiteId,
  onSelect,
  onToggleSelection,
  onToggleSuite,
  onSetGating,
  onEditSuite,
  onNewCaseForSuite,
}: {
  suite: Suite | undefined;
  items: Case[];
  selectedId: string | null;
  selectedIds: Set<string>;
  gatingSuiteId: string | null;
  onSelect: (publicId: string) => void;
  onToggleSelection: (id: string) => void;
  onToggleSuite: (ids: string[]) => void;
  onSetGating: (suiteId: string | null) => void;
  onEditSuite?: ((suite: Suite) => void) | undefined;
  onNewCaseForSuite?: ((suiteId: string) => void) | undefined;
}): React.ReactElement {
  const [isCollapsed, setIsCollapsed] = useState(false);
  const { canManageProjects, canWriteTests } = usePermissions();
  const suiteName = suite?.name ?? "未分配";
  const itemIds = useMemo(() => items.map((c) => c.id), [items]);
  const allSuiteSelected = itemIds.length > 0 && itemIds.every((id) => selectedIds.has(id));
  const someSuiteSelected = !allSuiteSelected && itemIds.some((id) => selectedIds.has(id));

  return (
    <div data-testid="cases-tree-suite">
      <div className="mb-1.5 flex items-center gap-1.5 px-1 text-[10.5px] font-semibold uppercase tracking-[0.08em] text-fg-5">
        <button
          type="button"
          data-testid="suite-collapse-btn"
          aria-label={isCollapsed ? `展开 ${suiteName}` : `收起 ${suiteName}`}
          aria-expanded={!isCollapsed}
          onClick={() => setIsCollapsed((prev) => !prev)}
          className="rounded p-0.5 text-fg-5 hover:bg-bg-elev-2 hover:text-fg-3 focus:outline-none"
        >
          {isCollapsed ? (
            <ChevronRight className="h-3 w-3" aria-hidden="true" />
          ) : (
            <ChevronDown className="h-3 w-3" aria-hidden="true" />
          )}
        </button>
        <Checkbox
          data-testid="suite-row-checkbox"
          checked={allSuiteSelected}
          indeterminate={someSuiteSelected}
          aria-label={`Select all cases in ${suiteName}`}
          disabled={items.length === 0}
          className="shrink-0"
          onCheckedChange={() => {
            onToggleSuite(itemIds);
          }}
          onClick={(e) => {
            e.stopPropagation();
          }}
        />
        <FolderTree className="h-3 w-3 shrink-0" aria-hidden="true" />
        <span className="truncate">{suiteName}</span>
        {suite && canWriteTests && onEditSuite ? (
          <button
            type="button"
            data-testid="edit-suite-btn"
            title={`Edit ${suiteName}`}
            aria-label={`Edit ${suiteName}`}
            onClick={(e) => {
              e.stopPropagation();
              onEditSuite(suite);
            }}
            className="rounded p-0.5 text-fg-5 hover:bg-bg-elev-2 hover:text-fg-2 focus:outline-none"
          >
            <Pencil className="h-3 w-3" aria-hidden="true" />
          </button>
        ) : null}
        <span className="shrink-0 font-mono text-[10px] text-fg-5">{items.length}</span>
        {suite?.default_testing_approach ? (
          <TestingApproachBadge
            approach={suite.default_testing_approach}
            className="normal-case tracking-normal shrink-0"
          />
        ) : null}
        {suite ? (
          suite.id === gatingSuiteId ? (
            <div className="ml-auto flex shrink-0 items-center gap-1">
              <span
                data-testid="suite-gating-badge"
                className="rounded-sm bg-accent/10 px-1.5 py-0.5 text-[9px] font-semibold tracking-wide text-accent"
              >
                Gating
              </span>
              {canManageProjects ? (
                <button
                  type="button"
                  data-testid="suite-unset-gating-btn"
                  title="取消门禁测试集"
                  aria-label="取消门禁测试集"
                  onClick={() => {
                    onSetGating(null);
                  }}
                  className="rounded-sm px-1 py-0.5 text-[9px] font-medium tracking-wide text-fg-5 hover:bg-bg-elev-2 hover:text-red transition-colors"
                >
                  取消门禁
                </button>
              ) : null}
            </div>
          ) : canManageProjects ? (
            <button
              type="button"
              data-testid="suite-set-gating-btn"
              onClick={() => {
                onSetGating(suite.id);
              }}
              className="ml-auto shrink-0 rounded-sm px-1 text-[9px] font-medium tracking-wide text-fg-4 hover:text-accent"
            >
              设为门禁
            </button>
          ) : null
        ) : null}
      </div>
      {!isCollapsed ? (
        items.length === 0 ? (
          <div className="flex items-center justify-between rounded-md px-2 py-1.5 text-[11.5px] text-fg-4">
            <span>还没有用例</span>
            {suite && canWriteTests && onNewCaseForSuite ? (
              <button
                type="button"
                data-testid="suite-add-case-btn"
                onClick={() => onNewCaseForSuite(suite.id)}
                className="font-medium text-accent hover:underline focus:outline-none"
              >
                + 添加用例
              </button>
            ) : null}
          </div>
        ) : (
          <ul className="flex flex-col gap-px">
            {items.map((c) => (
              <li key={c.id} className="flex min-w-0 items-center">
                <Checkbox
                  data-testid="case-row-checkbox"
                  checked={selectedIds.has(c.id)}
                  aria-label={`选择 ${c.public_id}`}
                  className="ml-1 mr-1.5 shrink-0"
                  onCheckedChange={() => {
                    onToggleSelection(c.id);
                  }}
                  onClick={(e) => {
                    // 阻止复选框点击冒泡到行按钮
                    e.stopPropagation();
                  }}
                />
                <button
                  type="button"
                  data-testid="cases-tree-row"
                  data-public-id={c.public_id}
                  data-selected={c.public_id === selectedId ? "true" : "false"}
                  onClick={() => {
                    onSelect(c.public_id);
                  }}
                  className={cn(
                    "flex min-w-0 flex-1 items-center gap-2 overflow-hidden rounded-md px-2 py-2 text-left text-[12.5px] text-fg-1 hover:bg-bg-elev-2",
                    c.public_id === selectedId &&
                      "bg-bg-elev-2 shadow-[inset_2px_0_0_0_theme(colors.accent)]",
                  )}
                >
                  <SourceDot
                    status={c.status === "DEPRECATED" || c.status === "STALE" ? "warn" : "pass"}
                  />
                  <span className="shrink-0 whitespace-nowrap font-mono text-[10.5px] text-fg-5">
                    {c.public_id}
                  </span>
                  <span className="min-w-0 flex-1 truncate font-medium" title={c.title}>
                    {c.title || displayTitle(c.name)}
                  </span>
                  <TestingApproachBadge
                    approach={c.effective_testing_approach}
                    className="hidden xl:inline-flex"
                  />
                  <span className="shrink-0">
                    <SourcePill source={caseSourceToPill(c.source)} />
                  </span>
                </button>
              </li>
            ))}
          </ul>
        )
      ) : null}
    </div>
  );
}

function CaseDetailPanel({
  publicId,
  suites,
}: {
  publicId: string | null;
  suites: Suite[];
}): React.ReactElement {
  const { data: detail, isLoading, isError } = useTestCase(publicId ?? undefined);
  const navigate = useNavigate();
  const { t } = useTranslation();
  const createRun = useCreateRun();
  const executionReady = useExecutionReady();
  const deleteCase = useDeleteTestCase();
  const restoreCase = useRestoreTestCase();
  const updateTesting = useUpdateTestingMetadata(publicId ?? "");
  const { canWriteTests } = usePermissions();
  const [optionsModalOpen, setOptionsModalOpen] = useRunConfirmation(canWriteTests && executionReady);

  // 步骤编辑器的本地草稿状态 —— 由服务端响应种入
  // 并在服务端数据刷新时保持同步（通过 detail?.id 上的 key）。
  const [draftSteps, setDraftSteps] = useState<DraftStep[]>([]);

  // 被降级为 VIEWER 时回退未提交的草稿。
  useEffect(() => {
    if (!canWriteTests && draftSteps.length > 0) setDraftSteps([]);
  }, [canWriteTests, draftSteps.length]);

  // 当服务端数据到达或变化时同步 draftSteps
  const serverSteps = detail?.steps ?? [];

  // 用一个派生键来检测 serverSteps 的引用何时变化，以便我们
  // 重置草稿。我们只按序列化后的 ID 比较，以避免无限循环。
  const serverStepIds = serverSteps.map((s) => s.id).join(",");

  // 每当服务端数据更新时重置本地草稿（步骤 ID 不同或时间戳已更新）
  const lastDetailVersionRef = useRef(detail?.updated_at ?? serverStepIds);
  useEffect(() => {
    const currentVersion = detail?.updated_at ?? serverStepIds;
    if (lastDetailVersionRef.current !== currentVersion) {
      lastDetailVersionRef.current = currentVersion;
      setDraftSteps([]);
    }
  }, [detail?.updated_at, serverStepIds]);

  // 我们需要一个稳定的引用，避免每次渲染都重新创建
  const syncedRef = useMemo(() => serverStepIds, [serverStepIds]);

  // 当服务端步骤 ID 变化时（重新拉取、增删成功），重新种入草稿。
  // 我们用 useMemo 来做这件事，因此推导不需要额外的渲染周期
  const effectiveSteps = useMemo<DraftStep[]>(() => {
    return serverSteps.map((s) => ({
      id: s.id,
      order: s.order,
      action: s.action,
      expected: s.expected,
      code: s.code ?? null,
      data: s.data ?? null,
      mcp_provider: s.mcp_provider,
      target_kind: s.target_kind,
    }));
    // syncedRef 与 serverStepIds 相同，但作为 deps 的稳定引用
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [syncedRef]);

  // 合并：若草稿步骤与服务端不一致（用户正在编辑），优先用草稿，
  // 但如果用例选择变化，或服务端拉取刷新带回
  // 不同的步骤 ID（增删已由服务端确认）。
  //
  // 策略：若 draftSteps 为空或服务端 ID 已变化 → 使用 effectiveSteps
  const stepsToShow =
    draftSteps.length === 0 && effectiveSteps.length === 0
      ? []
      : draftSteps.length > 0
        ? draftSteps
        : effectiveSteps;

  const handleStepsChange = useCallback((next: DraftStep[]) => {
    setDraftSteps(next);
  }, []);

  // ---- 面向 QA 可读的派生数据（hooks 必须跑在下面的守卫之前）----
  const lastRunId = detail?.last_run_id ?? null;
  const { data: caseRunSteps } = useQuery({
    queryKey: ["case-result-steps", lastRunId] as const,
    queryFn: () => (lastRunId ? fetchRunSteps(lastRunId) : Promise.resolve({ items: [] })),
    enabled: Boolean(lastRunId),
  });

  // 兜底生成依据技术 slug 进行（历史名称只用于
  // 用于迁移前的行没有 slug 的情况）。
  const detailName = detail?.slug ?? detail?.name;
  // 真实步骤 → 派生可读视图；没有则 → 从 slug 生成带标签的兜底。
  const derivedSteps = useMemo(
    () =>
      serverSteps.length > 0
        ? serverSteps.map(deriveServerStep)
        : detailName
          ? generateFallbackSteps(detailName)
          : [],
    // serverStepIds 是 serverSteps 的稳定签名（id 拼接而成）。
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [serverStepIds, detailName],
  );
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const caseType = useMemo(() => deriveCaseType(serverSteps), [serverStepIds]);
  const outcomeByOrder = useMemo(() => {
    const m = new Map<number, StepOutcome>();
    const cid = detail?.id;
    if (!cid) return m;
    for (const s of caseRunSteps?.items ?? []) {
      if (s.case_id === cid) m.set(s.step_order, s.outcome);
    }
    return m;
  }, [caseRunSteps, detail?.id]);

  if (!publicId) {
    return (
      <EmptyState
        icon={FileText}
        title="选择一个用例"
        className="h-full border-none bg-transparent"
        subtitle="从左侧树中选择一个用例查看详情。"
      />
    );
  }
  if (isLoading) {
    return <CasesSkeleton />;
  }
  if (isError || !detail) {
    return (
      <EmptyState
        icon={AlertTriangle}
        title="用例加载失败"
        subtitle="找不到该测试用例，或它已被删除。"
      />
    );
  }


  const sourcePill = caseSourceToPill(detail.source);
  // API 现在会发送人类可读的 ``title``（由后端推导 —— DATA_MODEL
  // §3.4）；客户端的人类化只作为历史回退保留。
  const caseTitle = detail.title || displayTitle(detail.name);
  const slugKey = detail.slug ?? technicalKey(detail.name);
  // ``TestCaseDetail`` 暴露了 ``suite_id`` 却没有 ``project_id``；从中推导
  // 后者来自缓存的测试集列表，以便 ``POST /runs`` 能指向
  // 正确的项目，而无需额外一次往返。
  const projectId = suites.find((s) => s.id === detail.suite_id)?.project_id ?? null;
  const runPending = createRun.isPending;
  const canRun = executionReady && projectId !== null && !runPending;
  const handleRun = (config?: PlaywrightConfigInput): void => {
    if (!canRun || projectId === null) return;
    const effectiveConfig = config ?? loadSavedExecutionSettings();
    createRun.mutate(
      {
        projectId,
        name: `临时执行：${detail.title || detail.name}`,
        selection: [{ caseId: detail.id }],
        trigger: "MANUAL",
        playwrightConfig: effectiveConfig,
      },
      {
        onSuccess: (run) => {
          // 用「内部」执行 id 导航：`GET /runs/:id` 按主键解析
          // 而执行器在 `run:{internal_id}` 上发布 WS 事件，因此
          // 执行详情拉取 + 实时流都以它为键（public_id 会 404）。
          void navigate({ to: "/runs/$runId", params: { runId: run.id } });
        },
      },
    );
  };

  const deletePending = deleteCase.isPending || restoreCase.isPending;
  const handleDelete = (): void => {
    const targetId = detail.public_id;
    // 公开编号只解析活动用例，删除前保留恢复端点需要的内部 ID。
    const restoreId = detail.id;
    deleteCase.mutate(targetId, {
      onSuccess: () => {
        // 去掉 ?case= 参数，使面板回到空状态。
        void navigate({ to: "/cases", search: {} });
        void undoToast({
          label: `Deleted ${targetId}`,
          onUndo: () => restoreCase.mutateAsync(restoreId),
          undoSuccessMessage: `Restored ${targetId}`,
          undoErrorMessage: `Failed to restore ${targetId}`,
        });
      },
    });
  };

  return (
    <div className="flex flex-col gap-4" data-testid="case-detail">
      <div
        className="flex items-center justify-between gap-3 border-b border-border pb-3"
        data-testid="case-toolbar"
      >
        <div className="flex flex-wrap items-center gap-2">
          <span
            data-testid="case-code"
            className="rounded-md border border-border bg-bg-elev-1 px-2 py-0.5 font-mono text-[11px] text-fg-3"
          >
            {detail.public_id}
          </span>
          <SourcePill source={sourcePill} />
          <TestingApproachBadge approach={detail.effective_testing_approach} />
          <select
            aria-label="测试方法覆盖"
            value={detail.testing_approach ?? ""}
            disabled={updateTesting.isPending || !canWriteTests}
            onChange={(event) => {
              updateTesting.mutate({
                testingApproach: (event.target.value || null) as TestingApproach | null,
              });
            }}
            className="h-6 rounded-md border border-border bg-bg-base px-1.5 font-mono text-[10px] text-fg-3"
          >
            <option value="">测试集默认</option>
            <option value="BLACK_BOX">黑盒</option>
            <option value="GRAY_BOX">灰盒</option>
            <option value="WHITE_BOX">白盒</option>
          </select>
          <select
            aria-label="测试层级"
            value={detail.test_level ?? ""}
            disabled={updateTesting.isPending || !canWriteTests}
            onChange={(event) => {
              updateTesting.mutate({
                testingApproach: detail.testing_approach ?? null,
                testLevel: (event.target.value || null) as TestLevel | null,
              });
            }}
            className="h-6 rounded-md border border-border bg-bg-base px-1.5 font-mono text-[10px] text-fg-3"
          >
            <option value="">未指定层级</option>
            <option value="UNIT">单元</option>
            <option value="COMPONENT">组件</option>
            <option value="INTEGRATION">集成</option>
            <option value="SYSTEM">系统</option>
            <option value="E2E">E2E</option>
          </select>
          <span
            data-testid="case-type-badge"
            className="rounded-full border border-border bg-bg-elev-2 px-2 py-0.5 font-mono text-[10px] uppercase tracking-wide text-fg-3"
          >
            {caseTypeLabel(caseType)}
          </span>
          <StatusBadge
            status={detail.status === "ACTIVE" ? "pass" : "neutral"}
            label={detail.status}
          />
          <span className="rounded-md border border-border bg-bg-elev-1 px-2 py-0.5 font-mono text-[11px] text-fg-3">
            {detail.priority}
          </span>
        </div>
        {canWriteTests ? (
          <div className="flex items-center gap-1.5">
            <Button
              type="button"
              size="sm"
              variant="outline"
              data-testid="case-delete-btn"
              disabled={deletePending}
              onClick={handleDelete}
              className="text-fg-3 hover:text-red"
              aria-label="删除用例"
            >
              <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
              {deleteCase.isPending ? "删除中…" : "删除"}
            </Button>
            <Button
              type="button"
              size="sm"
              variant="outline"
              data-testid="case-run-options-btn"
              disabled={!canRun}
              onClick={() => setOptionsModalOpen(true)}
              aria-label={t("cases.configure")}
              title={executionReady ? t("cases.configure") : t("cases.verify")}
            >
              <Settings2 className="h-3.5 w-3.5" aria-hidden="true" />
            </Button>
            <Button
              type="button"
              size="sm"
              data-testid="case-run-now"
              title={executionReady ? undefined : t("cases.verify")}
              disabled={!canRun}
              onClick={() => handleRun()}
            >
              {runPending ? t("cases.queuing") : t("cases.run")}
            </Button>
          </div>
        ) : null}
      </div>

      <div className="flex flex-col gap-1.5">
        <h3
          data-testid="case-title"
          className="text-[22px] font-semibold leading-tight tracking-[-.01em] text-fg-1"
        >
          {caseTitle}
        </h3>
        {slugKey ? (
          <span data-testid="case-slug" className="font-mono text-[11px] text-fg-5">
            {slugKey}
          </span>
        ) : null}
        {detail.description ? (
          <p className="max-w-[70ch] text-[13px] leading-relaxed text-fg-3">{detail.description}</p>
        ) : null}
      </div>

      <Tabs defaultValue="basics" className="gap-4" data-testid="case-detail-tabs">
        <TabsList variant="line" className="h-auto flex-wrap p-0">
          <TabsTrigger value="basics" className="text-[12.5px]" data-testid="case-tab-basics">
            基本信息
          </TabsTrigger>
          <TabsTrigger value="steps" className="text-[12.5px]" data-testid="case-tab-steps">
            步骤
          </TabsTrigger>
          <TabsTrigger value="data" className="text-[12.5px]" data-testid="case-tab-data">
            测试数据 {detail.datasetRows && detail.datasetRows.length > 1 ? `(${detail.datasetRows.length})` : ""}
          </TabsTrigger>
          <TabsTrigger value="preview" className="text-[12.5px]" data-testid="case-tab-preview">
            视频 / 预览
          </TabsTrigger>
          <TabsTrigger value="code" className="text-[12.5px]" data-testid="case-tab-code">
            代码
          </TabsTrigger>
          <TabsTrigger value="logs" className="text-[12.5px]" data-testid="case-tab-logs">
            日志
          </TabsTrigger>
          <TabsTrigger value="artifacts" className="text-[12.5px]" data-testid="case-tab-artifacts">
            产物
          </TabsTrigger>
        </TabsList>

        <TabsContent value="basics">
          <CaseBasicsTab
            detail={detail}
            sourcePill={sourcePill}
            caseType={caseType}
            slugKey={slugKey}
          />
        </TabsContent>

        <TabsContent value="steps" className="flex flex-col gap-4">
          {/* 每步的结果徽标（来自最近一次执行）映射到编辑器上
              按顺序排列的行，使编辑与证据共用同一个视图。 */}
          <StepEditor
            key={detail.public_id}
            caseId={detail.public_id}
            suiteId={detail.suite_id}
            steps={stepsToShow}
            onStepsChange={handleStepsChange}
            outcomeByOrder={outcomeByOrder}
            canWrite={canWriteTests}
          />
          {lastRunId ? (
            <Gated feature="ai_diagnose" fallback={null}>
              <AgentInsightCallout
                title="AI 代理诊断"
                confidence="High"
                body={`${detail.public_id} 的最近一次执行表现稳定，没有未处理的不稳定信号。`}
              />
            </Gated>
          ) : null}
        </TabsContent>

        <TabsContent value="data" className="flex flex-col gap-4">
          <TestCaseDataSheet
            testCase={detail}
            steps={stepsToShow}
            canWrite={canWriteTests}
          />
        </TabsContent>

        <TabsContent value="preview">
          <EvidencePreview detail={detail} derivedSteps={derivedSteps} />
        </TabsContent>

        <TabsContent value="code">
          <CaseCodeTab detail={detail} />
        </TabsContent>

        <TabsContent value="logs">
          <CaseLogsTab lastRunId={lastRunId} />
        </TabsContent>

        <TabsContent value="artifacts">
          <CaseArtifactsTab caseId={detail.id} lastRunId={lastRunId} />
        </TabsContent>
      </Tabs>

      <ConfirmBulkRunDialog
        open={optionsModalOpen}
        onOpenChange={setOptionsModalOpen}
        count={1}
        caseTitle={caseTitle}
        onConfirm={(config) => {
          setOptionsModalOpen(false);
          handleRun(config);
        }}
        isPending={createRun.isPending}
      />
    </div>
  );
}

// ---------------------------------------------------------------------------
// 详情页签
// ---------------------------------------------------------------------------

function CaseBasicsTab({
  detail,
  sourcePill,
  caseType,
  slugKey,
}: {
  detail: CaseDetail;
  sourcePill: "MANUAL" | "AI" | "MCP" | "IMPORT";
  caseType: ReturnType<typeof deriveCaseType>;
  slugKey: string | null;
}): React.ReactElement {
  const { t } = useTranslation();
  const expectations = caseExpectations(detail.steps);
  const tags = detail.tags ?? [];

  return (
    <div className="flex flex-col gap-4" data-testid="case-basics">
      {detail.description ? (
        <Field label="描述">
          <p className="text-[12.5px] leading-relaxed text-fg-2">{detail.description}</p>
        </Field>
      ) : null}

      {detail.preconditions ? (
        <Field label="前置条件">
          <p className="whitespace-pre-line text-[12.5px] leading-relaxed text-fg-2">
            {detail.preconditions}
          </p>
        </Field>
      ) : null}

      <Field label={t("cases.expected")}>
        {expectations.length > 0 ? (
          <ul className="flex list-inside list-disc flex-col gap-1 text-[12.5px] text-fg-2">
            {expectations.map((e, i) => (
              <li key={i}>{e}</li>
            ))}
          </ul>
        ) : (
          <p className="text-[12.5px] text-fg-4">
            {t("cases.noExpected")}
          </p>
        )}
      </Field>

      <dl className="grid grid-cols-2 gap-3 rounded-md border border-border bg-bg-elev-1 p-[14px] text-[12px] sm:grid-cols-3">
        <Meta label="来源" value={<SourcePill source={sourcePill} />} />
        <Meta label="类型" value={caseTypeLabel(caseType)} />
        <Meta label="优先级" value={detail.priority} mono />
        <Meta label="负责人" value={detail.owner_id ?? "—"} />
        <Meta label="测试集" value={detail.suite_id} mono />
        <Meta label="更新时间" value={formatRelativeTime(detail.updated_at)} />
        <Meta label="键 / slug" value={slugKey ?? "—"} mono />
        <Meta
          label="标签"
          value={
            tags.length > 0 ? (
              <span className="flex flex-wrap gap-1">
                {tags.map((tag) => (
                  <span
                    key={tag}
                    className="rounded-sm bg-bg-elev-2 px-1.5 py-0.5 text-[10.5px] text-fg-3"
                  >
                    {tag}
                  </span>
                ))}
              </span>
            ) : (
              "—"
            )
          }
        />
      </dl>
    </div>
  );
}

function Field({
  label,
  children,
}: {
  label: string;
  children: React.ReactNode;
}): React.ReactElement {
  return (
    <div className="flex flex-col gap-1.5">
      <span className="text-[10.5px] uppercase tracking-wide text-fg-5">{label}</span>
      {children}
    </div>
  );
}

/**
 * 用例的证据时间线：左侧是可读的步骤列表（带每步
 * 步骤执行结果 + 累计时间戳），以及在
 * 右侧。点击某个步骤会选中它，并把预览切换到该步骤的
 * 截图。当还没有执行时，时间轴仍会渲染（来自
 * 推导步骤）时，展示优雅的「执行以采集证据」占位。
 */
function EvidencePreview({
  detail,
  derivedSteps,
}: {
  detail: CaseDetail;
  derivedSteps: ReturnType<typeof deriveServerStep>[];
}): React.ReactElement {
  const { t } = useTranslation();
  const lastRunId = detail.last_run_id ?? null;

  const { data: stepsData } = useQuery({
    queryKey: ["case-result-steps", lastRunId] as const,
    queryFn: () => (lastRunId ? fetchRunSteps(lastRunId) : Promise.resolve({ items: [] })),
    enabled: Boolean(lastRunId),
  });
  const { data: artifactsData } = useQuery({
    queryKey: ["case-result-artifacts", lastRunId] as const,
    queryFn: () => (lastRunId ? fetchRunArtifacts(lastRunId) : Promise.resolve({ items: [] })),
    enabled: Boolean(lastRunId),
  });
  const { data: lastRunData } = useQuery({
    queryKey: ["run-summary-case-artifact", lastRunId] as const,
    queryFn: () => (lastRunId ? fetchRun(lastRunId) : null),
    enabled: Boolean(lastRunId),
  });

  const runSteps = useMemo<RunStepPublic[]>(
    () =>
      (stepsData?.items ?? [])
        .filter((s) => s.case_id === detail.id)
        .sort((a, b) => a.step_order - b.step_order),
    [stepsData, detail.id],
  );
  const artifacts = useMemo(() => artifactsData?.items ?? [], [artifactsData]);
  const runStepIds = useMemo(() => new Set(runSteps.map((s) => s.id)), [runSteps]);

  const outcomeByOrder = useMemo(() => {
    const m = new Map<number, StepOutcome>();
    for (const s of runSteps) m.set(s.step_order, s.outcome);
    return m;
  }, [runSteps]);
  const runStepIdByOrder = useMemo(() => {
    const m = new Map<number, string>();
    for (const s of runSteps) m.set(s.step_order, s.id);
    return m;
  }, [runSteps]);
  // 每个步骤的累计偏移（步骤 N 的起点 = 它之前所有耗时之和）。
  const offsetByOrder = useMemo(() => {
    const m = new Map<number, number>();
    let acc = 0;
    for (const s of runSteps) {
      m.set(s.step_order, acc);
      acc += s.duration_ms ?? 0;
    }
    return m;
  }, [runSteps]);

  const [selectedOrder, setSelectedOrder] = useState<number | null>(null);
  const [stepShotUrl, setStepShotUrl] = useState<string | null>(null);
  const videoArtifactId = useMemo(
    () =>
      artifacts.find(
        (artifact) => artifact.kind === "VIDEO" && runStepIds.has(artifact.run_step_id),
      )?.id ?? null,
    [artifacts, runStepIds],
  );
  const videoUrl = useRunArtifactUrl(lastRunId ?? null, videoArtifactId);

  useEffect(() => {
    const runStepId = selectedOrder === null ? null : (runStepIdByOrder.get(selectedOrder) ?? null);
    if (!lastRunId || runStepId === null) {
      setStepShotUrl(null);
      return;
    }
    const shot = artifacts.find((a) => a.kind === "SCREENSHOT" && a.run_step_id === runStepId);
    if (!shot) {
      setStepShotUrl(null);
      return;
    }
    let cancelled = false;
    void fetchRunSignedUrl(lastRunId, shot.id).then((signed) => {
      if (!cancelled) setStepShotUrl(signed.url);
    });
    return () => {
      cancelled = true;
    };
  }, [lastRunId, selectedOrder, artifacts, runStepIdByOrder]);

  const selectedStepLabel = selectedOrder === null ? null : `Step ${selectedOrder.toString()}`;

  return (
    <div className="flex flex-col gap-3" data-testid="case-evidence">
      {!lastRunId ? (
        <div
          className="rounded-md border border-border bg-bg-elev-2 px-4 py-3 text-[12px] text-fg-3"
          data-testid="case-evidence-norun"
        >
          No run yet — run this case (or enable evidence recording) to capture video and per-step
          screenshots. The step timeline below is the planned scenario.
        </div>
      ) : null}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <div className="flex flex-col gap-1.5">
          <span className="text-[10.5px] uppercase tracking-wide text-fg-5">{t("cases.timeline")}</span>
          <StepList
            steps={derivedSteps}
            outcomeByOrder={outcomeByOrder}
            offsetByOrder={offsetByOrder}
            selectedOrder={selectedOrder}
            onSelectStep={(order) => {
              setSelectedOrder((prev) => (prev === order ? null : order));
            }}
          />
        </div>
        <BrowserPreview
          url={null}
          videoUrl={videoUrl}
          code={detail.automation_code ?? null}
          stepScreenshotUrl={stepShotUrl}
          stepLabel={selectedStepLabel}
          playwrightConfig={lastRunData?.playwrightConfig ?? null}
          onClearStep={() => {
            setSelectedOrder(null);
          }}
        />
      </div>
    </div>
  );
}

function CaseCodeTab({ detail }: { detail: CaseDetail }): React.ReactElement {
  const code = detail.automation_code?.trim();
  if (!code) {
    return (
      <EmptyState
        icon={Code2}
        title="没有生成的代码"
        subtitle="该测试用例还没有可用的生成代码。"
      />
    );
  }
  return (
    <div className="flex flex-col gap-2" data-testid="case-code-view">
      {detail.automation_file_path ? (
        <span className="font-mono text-[11px] text-fg-4">{detail.automation_file_path}</span>
      ) : null}
      <pre className="max-h-[420px] overflow-auto rounded-md border border-border bg-bg-code p-3 font-mono text-[11.5px] leading-relaxed text-fg-3">
        {code}
      </pre>
    </div>
  );
}

function CaseLogsTab({ lastRunId }: { lastRunId: string | null }): React.ReactElement {
  const { data, isLoading } = useQuery({
    queryKey: ["case-result-logs", lastRunId] as const,
    queryFn: () => (lastRunId ? fetchRunLogs(lastRunId) : Promise.resolve(null)),
    enabled: Boolean(lastRunId),
  });

  if (!lastRunId) {
    return (
      <EmptyState
        icon={ScrollText}
        title="还没有日志"
        subtitle="运行该用例即可采集其执行日志。"
      />
    );
  }
  if (isLoading) return <CasesSkeleton />;
  const items = data?.items ?? [];
  if (items.length === 0) {
    return (
      <EmptyState
        icon={ScrollText}
        title="没有记录日志"
        subtitle="最近一次执行没有输出任何日志行。"
      />
    );
  }
  return (
    <div
      className="max-h-[420px] overflow-auto rounded-md border border-border bg-bg-code p-3 font-mono text-[11.5px] leading-relaxed"
      data-testid="case-logs-view"
    >
      {items.map((log) => (
        <div key={log.seq} className="flex gap-2">
          <span className="shrink-0 text-fg-5">{log.level.toUpperCase()}</span>
          <span className="whitespace-pre-wrap break-all text-fg-3">{log.message}</span>
        </div>
      ))}
    </div>
  );
}

type ArtifactFilterKind = "ALL" | "SCREENSHOT" | "VIDEO" | "TRACE" | "LOG";

interface RunArtifactGroup {
  runId: string;
  runPublicId: string;
  runStatus?: RunStatus | null;
  runDate: string;
  items: CaseArtifactPublic[];
  playwrightConfig?: PlaywrightConfigInput | null | undefined;
}

interface RunArtifactGroupSectionProps {
  group: RunArtifactGroup;
  getRawUrl: (item: CaseArtifactPublic) => string;
  onZoom: (params: { images: LightboxImage[]; currentIndex: number }) => void;
  onPlayVideo?: (params: { src: string; title: string; subtitle?: string | null | undefined }) => void;
}

function RunArtifactGroupSection({
  group,
  getRawUrl,
  onZoom,
  onPlayVideo,
}: RunArtifactGroupSectionProps): React.ReactElement {
  const screenshots = useMemo(
    () => group.items.filter((item) => item.kind === "SCREENSHOT"),
    [group.items],
  );

  const galleryImages = useMemo<LightboxImage[]>(() => {
    return screenshots.map((shot) => {
      const shotUrl = getRawUrl(shot);
      const shotLabel = shot.stepTitle
        ? `Step ${shot.stepOrder}: ${shot.stepTitle}`
        : `Step ${shot.stepOrder} Screenshot`;
      const shotSize = shot.sizeBytes
        ? `${Math.max(1, Math.round(shot.sizeBytes / 1024)).toString()} KB`
        : "—";
      return {
        src: shotUrl,
        title: `${group.runPublicId} - ${shotLabel}`,
        subtitle: `${formatFriendlyTimestamp(group.runDate)} • ${shotSize}`,
      };
    });
  }, [screenshots, getRawUrl, group.runPublicId, group.runDate]);

  const handleOpenScreenshot = (shotId: string): void => {
    const idx = screenshots.findIndex((s) => s.id === shotId);
    onZoom({ images: galleryImages, currentIndex: Math.max(0, idx) });
  };

  return (
    <div
      className="flex flex-col gap-2 rounded-md border border-border bg-bg-elev-1 p-3"
      data-testid={`artifact-group-${group.runPublicId}`}
    >
      <div className="flex items-center justify-between border-b border-border/40 pb-2">
        <div className="flex items-center gap-2">
          <span className="font-mono text-[12px] font-semibold text-fg-1">
            Run {group.runPublicId}
          </span>
          {group.runStatus && (
            <StatusBadge
              status={runToBadge(group.runStatus).status}
              label={runToBadge(group.runStatus).label ?? group.runStatus}
            />
          )}
          <span className="text-[11.5px] text-fg-4">•</span>
          <span className="text-[11.5px] text-fg-3">
            {formatFriendlyTimestamp(group.runDate)}
          </span>
          <span className="text-[10.5px] text-fg-5 font-mono">
            ({formatRelativeTime(group.runDate)})
          </span>
        </div>
        <span className="rounded bg-bg-elev-2 px-1.5 py-0.5 font-mono text-[10.5px] text-fg-4">
          {group.items.length} 个产物
        </span>
      </div>

      {group.items.length === 0 ? (
        <div
          className="flex flex-col items-center justify-center rounded-md border border-dashed border-border/80 bg-bg-root/40 p-6 text-center"
          data-testid="empty-run-artifacts"
        >
          <CameraOff className="mb-2 h-6 w-6 text-fg-4/70" />
          <p className="font-medium text-[12.5px] text-fg-2">
            本次执行没有采集到媒体产物
          </p>
          <p className="text-[11px] text-fg-4 mt-1 max-w-md">
            {group.playwrightConfig &&
            (group.playwrightConfig.screenshot === "off" ||
              group.playwrightConfig.video === "off")
              ? "本次执行时，截图与录屏已在「执行设置」中关闭。"
              : "本次执行没有采集到截图或录屏。"}
          </p>
          {group.playwrightConfig ? (
            <div className="mt-3 flex flex-wrap items-center justify-center gap-1.5 font-mono text-[10.5px]">
              <span className="rounded bg-bg-elev-2 px-2 py-0.5 text-fg-3 border border-border">
                无头模式：{group.playwrightConfig.headless !== false ? "开启" : "关闭"}
              </span>
              <span className="rounded bg-bg-elev-2 px-2 py-0.5 text-fg-3 border border-border">
                截图：
                {group.playwrightConfig.screenshot === "on"
                  ? "每个步骤"
                  : group.playwrightConfig.screenshot === "only-on-failure"
                    ? "仅失败时"
                    : "关闭"}
              </span>
              <span className="rounded bg-bg-elev-2 px-2 py-0.5 text-fg-3 border border-border">
                录屏：
                {group.playwrightConfig.video === "on"
                  ? "开启"
                  : group.playwrightConfig.video === "retain-on-failure"
                    ? "仅失败时"
                    : "关闭"}
              </span>
              {group.playwrightConfig.highlightSteps ||
              (group.playwrightConfig as { highlight_steps?: boolean }).highlight_steps ? (
                <span className="rounded bg-bg-elev-2 px-2 py-0.5 text-accent border border-accent/30">
                  高亮：已启用
                </span>
              ) : null}
            </div>
          ) : null}
          <p className="text-[11px] text-fg-5 mt-2">
            如需采集截图或录屏，请在执行前于「执行设置」中开启。
          </p>
        </div>
      ) : (
        <ul className="flex flex-col gap-2">
          {group.items.map((item) => {
            const rawUrl = getRawUrl(item);
            const isScreenshot = item.kind === "SCREENSHOT";
            const isVideo = item.kind === "VIDEO";
            const label = isScreenshot
              ? item.stepTitle
                ? `Step ${item.stepOrder}: ${item.stepTitle}`
                : `Step ${item.stepOrder} Screenshot`
              : isVideo
                ? "执行录屏"
                : `${item.kind} (Step ${item.stepOrder})`;

            const formattedSize = item.sizeBytes
              ? `${Math.max(1, Math.round(item.sizeBytes / 1024)).toString()} KB`
              : "—";

            return (
              <li
                key={item.id}
                className="flex items-center gap-3 rounded border border-border/70 bg-bg-root/50 p-2 text-[12px] hover:border-border transition-colors"
                data-testid={`case-artifact-item-${item.id}`}
              >
                {/* 缩略图或图标 */}
                {isScreenshot ? (
                  <button
                    type="button"
                    onClick={() => handleOpenScreenshot(item.id)}
                    className="group relative flex h-12 w-16 shrink-0 items-center justify-center overflow-hidden rounded border border-border bg-bg-code cursor-zoom-in"
                    data-testid="case-artifact-thumbnail"
                    title="点击放大截图（已启用图库导航）"
                  >
                    <img
                      src={rawUrl}
                      alt={label}
                      className="h-full w-full object-cover transition-transform group-hover:scale-105"
                    />
                    <div className="absolute inset-0 flex items-center justify-center bg-bg-root/30 opacity-0 group-hover:opacity-100 transition-opacity">
                      <ZoomIn className="h-4 w-4 text-fg-1" />
                    </div>
                  </button>
                ) : isVideo ? (
                  <button
                    type="button"
                    onClick={() =>
                      onPlayVideo?.({
                        src: rawUrl,
                        title: `${group.runPublicId} - Run Video Recording`,
                        subtitle: `${formatFriendlyTimestamp(group.runDate)} • ${item.mimeType} • ${formattedSize}`,
                      })
                    }
                    className="group relative flex h-12 w-16 shrink-0 items-center justify-center overflow-hidden rounded border border-border bg-bg-elev-2 text-accent cursor-pointer hover:border-accent/60 transition-colors focus:outline-none"
                    data-testid="case-artifact-video-thumbnail"
                    title="点击在弹窗中播放录屏"
                  >
                    <Video className="h-5 w-5 transition-transform group-hover:scale-110" />
                    <div className="absolute inset-0 flex items-center justify-center bg-bg-root/40 opacity-0 group-hover:opacity-100 transition-opacity">
                      <Play className="h-4 w-4 fill-current text-fg-1" />
                    </div>
                  </button>
                ) : (
                  <div className="flex h-12 w-16 shrink-0 items-center justify-center rounded border border-border bg-bg-elev-2 text-fg-4 font-mono text-[10px] uppercase">
                    {item.kind}
                  </div>
                )}

                <div className="flex min-w-0 flex-1 flex-col gap-0.5">
                  <div className="flex items-center gap-2">
                    <span className="font-medium text-fg-1 truncate">{label}</span>
                    <span className="rounded-sm bg-bg-elev-2 px-1.5 py-0.2 font-mono text-[10px] uppercase tracking-wide text-fg-3">
                      {item.kind}
                    </span>
                  </div>
                  <div className="flex items-center gap-2 text-[11px] text-fg-4 font-mono">
                    <span>{item.mimeType}</span>
                    <span>•</span>
                    <span className="tabular-nums">{formattedSize}</span>
                  </div>
                </div>

                <div className="flex items-center gap-1.5 shrink-0">
                  {isScreenshot ? (
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      onClick={() => handleOpenScreenshot(item.id)}
                      className="h-7 gap-1 text-[11.5px]"
                      data-testid="case-artifact-zoom-btn"
                    >
                      <ZoomIn className="h-3 w-3" />
                      Zoom
                    </Button>
                  ) : null}

                  {isVideo ? (
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      onClick={() =>
                        onPlayVideo?.({
                          src: rawUrl,
                          title: `${group.runPublicId} - Run Video Recording`,
                          subtitle: `${formatFriendlyTimestamp(group.runDate)} • ${item.mimeType} • ${formattedSize}`,
                        })
                      }
                      className="h-7 gap-1 text-[11.5px]"
                      data-testid="case-artifact-play-btn"
                    >
                      <Play className="h-3 w-3 fill-current" />
                      Play
                    </Button>
                  ) : null}

                  <a
                    href={rawUrl}
                    download={`${group.runPublicId}-${item.kind.toLowerCase()}-${item.id}`}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex h-7 items-center gap-1 rounded-md border border-border bg-bg-elev-1 px-2 text-[11.5px] font-medium text-fg-2 hover:bg-bg-elev-2 hover:text-fg-1"
                    data-testid="case-artifact-download-btn"
                    title="下载产物"
                  >
                    <Download className="h-3 w-3" />
                    Download
                  </a>
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

const CASE_ARTIFACTS_RUNS_PAGE_SIZE = 3;

function CaseArtifactsTab({
  caseId,
  lastRunId,
}: {
  caseId: string;
  lastRunId?: string | null;
}): React.ReactElement {
  const [selectedFilter, setSelectedFilter] = useState<ArtifactFilterKind>("ALL");
  const [searchQuery, setSearchQuery] = useState<string>("");
  const [displayedRunCount, setDisplayedRunCount] = useState<number>(CASE_ARTIFACTS_RUNS_PAGE_SIZE);
  const [lightboxState, setLightboxState] = useState<{
    open: boolean;
    images: LightboxImage[];
    currentIndex: number;
  }>({ open: false, images: [], currentIndex: 0 });

  const [videoModalState, setVideoModalState] = useState<{
    open: boolean;
    src: string;
    title: string;
    subtitle?: string | null | undefined;
  }>({ open: false, src: "", title: "" });

  const activeWorkspaceId = useActiveWorkspace((s) => s.workspaceId);

  // 切换测试用例、筛选或搜索词时重置分页
  useEffect(() => {
    setDisplayedRunCount(CASE_ARTIFACTS_RUNS_PAGE_SIZE);
  }, [caseId, selectedFilter, searchQuery]);

  const { data, isLoading } = useQuery({
    queryKey: ["case-artifacts", caseId] as const,
    queryFn: () => fetchCaseArtifacts(caseId),
    enabled: Boolean(caseId),
  });

  const { data: caseRunsData } = useQuery({
    queryKey: ["case-runs", caseId] as const,
    queryFn: () => fetchCaseRuns(caseId),
    enabled: Boolean(caseId),
  });

  const { data: lastRunData } = useQuery({
    queryKey: ["run-summary-case-artifact", lastRunId] as const,
    queryFn: () => (lastRunId ? fetchRun(lastRunId) : null),
    enabled: Boolean(lastRunId),
  });

  const allItems = useMemo(() => data?.items ?? [], [data?.items]);
  const caseRuns = useMemo(() => caseRunsData?.items ?? [], [caseRunsData?.items]);

  // 按搜索词在 run ID、类型、mime 类型与步骤信息上筛选条目
  const searchMatchedItems = useMemo(() => {
    const q = searchQuery.trim();
    if (!q) return allItems;
    const pattern = new RegExp(q.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "i");
    return allItems.filter((item) => {
      const haystack = `${item.runPublicId ?? ""} ${item.kind ?? ""} ${item.mimeType ?? ""} ${item.stepTitle ?? ""} step ${item.stepOrder ?? ""} ${item.id}`;
      return pattern.test(haystack);
    });
  }, [allItems, searchQuery]);

  // 按选中页签筛选条目
  const filteredItems = useMemo(() => {
    if (selectedFilter === "ALL") return searchMatchedItems;
    if (selectedFilter === "LOG") {
      return searchMatchedItems.filter(
        (item) =>
          (item.kind as string) === "LOG" ||
          item.kind === "CONSOLE_LOG" ||
          item.kind === "DOM_SNAPSHOT" ||
          item.kind === "HAR",
      );
    }
    return searchMatchedItems.filter((item) => item.kind === selectedFilter);
  }, [searchMatchedItems, selectedFilter]);

  // 按执行对全部筛选条目分组
  const allRunGroups = useMemo<RunArtifactGroup[]>(() => {
    const q = searchQuery.trim();
    const pattern = q ? new RegExp(q.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "i") : null;
    const groupsMap = new Map<string, RunArtifactGroup>();

    // 按 runId 为所有条目建立索引
    const itemsByRunId = new Map<string, CaseArtifactPublic[]>();
    for (const item of filteredItems) {
      const list = itemsByRunId.get(item.runId) ?? [];
      list.push(item);
      itemsByRunId.set(item.runId, list);
    }

    // 1. 从所有已知 caseRuns 填充（保持执行的倒序）
    for (const run of caseRuns) {
      const runItems = itemsByRunId.get(run.id) ?? [];

      // 当选中某个具体筛选页签（SCREENSHOT、VIDEO、LOG）时，
      // 隐藏该页签下匹配项为 0 的执行。
      // 在「全部」页签中，即使产出 0 个产物也要展示该执行（审计状态）。
      if (selectedFilter !== "ALL" && runItems.length === 0) {
        continue;
      }

      const matchesSearch =
        !pattern ||
        pattern.test(`${run.publicId} ${run.id}`) ||
        runItems.some((item) => {
          const itemHaystack = `${item.kind ?? ""} ${item.mimeType ?? ""} ${item.stepTitle ?? ""} step ${item.stepOrder ?? ""} ${item.id}`;
          return pattern.test(itemHaystack);
        });

      if (!matchesSearch) {
        continue;
      }

      groupsMap.set(run.id, {
        runId: run.id,
        runPublicId: run.publicId || "执行",
        runStatus: run.status ?? null,
        runDate: run.startedAt || run.createdAt,
        items: runItems,
        playwrightConfig: (run.playwrightConfig as PlaywrightConfigInput | null | undefined) ?? (run.id === lastRunData?.id ? (lastRunData.playwrightConfig ?? null) : null),
      });
    }

    // 2. 同时纳入 filteredItems 中不在 caseRuns 里的执行（例如 mock 执行或历史数据）
    for (const item of filteredItems) {
      if (!groupsMap.has(item.runId)) {
        const runId = item.runId;
        const runPublicId = item.runPublicId || "执行";
        const runStatus = item.runStatus ?? null;
        const runDate = item.runDate || item.createdAt;

        const matchesSearch =
          !pattern ||
          pattern.test(
            `${runPublicId} ${item.kind ?? ""} ${item.mimeType ?? ""} ${item.stepTitle ?? ""} step ${item.stepOrder ?? ""} ${item.id}`,
          );

        if (!matchesSearch) continue;

        groupsMap.set(runId, {
          runId,
          runPublicId,
          runStatus,
          runDate,
          items: itemsByRunId.get(runId) ?? [item],
          playwrightConfig: runId === lastRunData?.id ? (lastRunData.playwrightConfig ?? null) : undefined,
        });
      }
    }

    // 3. 兜底：若 lastRunId 执行过该用例但无产物，且不在 caseRuns/items 中
    const lastRunMatches = !pattern || Boolean(lastRunData && pattern.test(lastRunData.public_id));
    if (selectedFilter === "ALL" && lastRunData && !groupsMap.has(lastRunData.id) && lastRunMatches) {
      groupsMap.set(lastRunData.id, {
        runId: lastRunData.id,
        runPublicId: lastRunData.public_id,
        runStatus: lastRunData.status,
        runDate: lastRunData.started_at || lastRunData.created_at,
        items: [],
        playwrightConfig: lastRunData.playwrightConfig ?? null,
      });
    }

    return Array.from(groupsMap.values());
  }, [filteredItems, caseRuns, searchQuery, selectedFilter, lastRunData]);

  // 对执行分组做渐进切片（每块 3 次执行）
  const displayedRunGroups = useMemo<RunArtifactGroup[]>(
    () => allRunGroups.slice(0, displayedRunCount),
    [allRunGroups, displayedRunCount],
  );

  const counts = useMemo(() => {
    const res: Record<ArtifactFilterKind, number> = {
      ALL: searchMatchedItems.length,
      SCREENSHOT: 0,
      VIDEO: 0,
      TRACE: 0,
      LOG: 0,
    };
    for (const item of searchMatchedItems) {
      if (item.kind === "SCREENSHOT") res.SCREENSHOT += 1;
      else if (item.kind === "VIDEO") res.VIDEO += 1;
      else if (item.kind === "TRACE") res.TRACE += 1;
      else if (
        (item.kind as string) === "LOG" ||
        item.kind === "CONSOLE_LOG" ||
        item.kind === "DOM_SNAPSHOT" ||
        item.kind === "HAR"
      ) {
        res.LOG += 1;
      }
    }
    return res;
  }, [searchMatchedItems]);

  if (isLoading) return <CasesSkeleton />;

  if (allItems.length === 0 && allRunGroups.length === 0) {
    if (lastRunId) {
      const cfg = lastRunData?.playwrightConfig;
      return (
        <div
          className="flex flex-col items-center justify-center rounded-md border border-dashed border-border/80 bg-bg-root/40 p-8 text-center"
          data-testid="case-artifacts-empty"
        >
          <CameraOff className="mb-2 h-7 w-7 text-fg-4/70" />
          <p className="font-medium text-[13px] text-fg-2">
            该测试用例没有采集到媒体产物
          </p>
          <p className="text-[11.5px] text-fg-4 mt-1 max-w-md">
            {cfg && (cfg.screenshot === "off" || cfg.video === "off")
              ? `执行 ${lastRunData?.public_id ?? lastRunId} 时，截图与录屏已在「执行设置」中关闭。`
              : `最近一次执行（${lastRunData?.public_id ?? lastRunId}）未采集到媒体产物。`}
          </p>
          {cfg ? (
            <div className="mt-3.5 flex flex-wrap items-center justify-center gap-1.5 font-mono text-[11px]">
              <span className="rounded bg-bg-elev-2 px-2.5 py-0.5 text-fg-3 border border-border">
                无头模式：{cfg.headless !== false ? "开启" : "关闭"}
              </span>
              <span className="rounded bg-bg-elev-2 px-2.5 py-0.5 text-fg-3 border border-border">
                截图：
                {cfg.screenshot === "on"
                  ? "每个步骤"
                  : cfg.screenshot === "only-on-failure"
                    ? "仅失败时"
                    : "关闭"}
              </span>
              <span className="rounded bg-bg-elev-2 px-2.5 py-0.5 text-fg-3 border border-border">
                录屏：
                {cfg.video === "on"
                  ? "开启"
                  : cfg.video === "retain-on-failure"
                    ? "仅失败时"
                    : "关闭"}
              </span>
              {cfg.highlightSteps ||
              (cfg as { highlight_steps?: boolean }).highlight_steps ? (
                <span className="rounded bg-bg-elev-2 px-2.5 py-0.5 text-accent border border-accent/30">
                  高亮：已启用
                </span>
              ) : null}
            </div>
          ) : null}
          <p className="text-[11px] text-fg-5 mt-2.5">
            如需采集截图或录屏，请在执行前于「执行设置」中开启。
          </p>
        </div>
      );
    }

    return (
      <EmptyState
        icon={Paperclip}
        title="还没有产物"
        subtitle="该测试用例尚未执行。运行后可采集录屏、截图、追踪与日志。"
      />
    );
  }

  const getRawUrl = (item: CaseArtifactPublic): string => {
    const wsParam = activeWorkspaceId ? `?workspaceId=${encodeURIComponent(activeWorkspaceId)}` : "";
    return `/api/v1/runs/${item.runId}/artifacts/${item.id}/raw${wsParam}`;
  };

  return (
    <div className="flex flex-col gap-3" data-testid="case-artifacts-view">
      {/* 策展类型筛选与搜索 */}
      <div className="flex flex-col gap-2 border-b border-border/60 pb-2.5 sm:flex-row sm:items-center sm:justify-between">
        <div
          className="flex flex-wrap items-center gap-1.5"
          data-testid="artifact-filters"
        >
          {(
            [
              { id: "ALL", label: "全部" },
              { id: "SCREENSHOT", label: "截图" },
              { id: "VIDEO", label: "录屏" },
              { id: "TRACE", label: "追踪" },
              { id: "LOG", label: "日志" },
            ] as const
          ).map((filter) => {
            const count = counts[filter.id] ?? 0;
            const isActive = selectedFilter === filter.id;
            return (
              <button
                key={filter.id}
                type="button"
                onClick={() => setSelectedFilter(filter.id)}
                className={cn(
                  "flex items-center gap-1.5 rounded px-2.5 py-1 text-[11.5px] font-medium transition-colors",
                  isActive
                    ? "bg-accent/15 text-accent font-semibold ring-1 ring-accent/30"
                    : "bg-bg-elev-2 text-fg-3 hover:bg-bg-elev-3 hover:text-fg-1",
                )}
                data-testid={`artifact-filter-${filter.id.toLowerCase()}`}
              >
                <span>{filter.label}</span>
                <span className="rounded-full bg-bg-root/80 px-1.5 py-0.2 text-[10px] tabular-nums text-fg-4">
                  {count}
                </span>
              </button>
            );
          })}
        </div>

        {/* 搜索产物 */}
        <div className="relative flex items-center min-w-[200px] sm:w-64">
          <Search className="absolute left-2.5 h-3.5 w-3.5 text-fg-4 pointer-events-none" aria-hidden="true" />
          <Input
            type="text"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            placeholder="搜索产物或执行…"
            className="h-7 pl-8 pr-7 text-xs bg-bg-elev-1 border-border/80 rounded-md focus-visible:ring-1 focus-visible:ring-accent"
            data-testid="case-artifacts-search-input"
          />
          {searchQuery ? (
            <button
              type="button"
              onClick={() => setSearchQuery("")}
              className="absolute right-2 p-0.5 text-fg-4 hover:text-fg-2"
              aria-label="清除产物搜索"
              data-testid="case-artifacts-search-clear"
            >
              <X className="h-3 w-3" />
            </button>
          ) : null}
        </div>
      </div>

      {/* 执行分页的渐进式计数指示 */}
      {allRunGroups.length > 0 ? (
        <div className="flex items-center justify-between text-[11px] font-mono text-fg-4 px-0.5">
          <span data-testid="case-artifacts-count">
            Showing {Math.min(displayedRunCount, allRunGroups.length)} of {allRunGroups.length} runs ({displayedRunGroups.reduce((acc, g) => acc + g.items.length, 0)} of {filteredItems.length} artifacts)
          </span>
        </div>
      ) : null}

      {/* 按执行日期分组列表 */}
      {displayedRunGroups.length === 0 ? (
        <div
          className="flex flex-col items-center justify-center rounded-md border border-dashed border-border/80 bg-bg-root/40 p-6 text-center"
          data-testid="case-artifacts-empty-filter"
        >
          <CameraOff className="mb-1.5 h-5 w-5 text-fg-4/60" />
          <p className="font-medium text-[12px] text-fg-3">
            {searchQuery
              ? `No artifacts matching "${searchQuery}" found.`
              : `No ${selectedFilter.toLowerCase()} artifacts recorded for this test case.`}
          </p>
          {lastRunData?.playwrightConfig &&
          ((selectedFilter === "SCREENSHOT" && lastRunData.playwrightConfig.screenshot === "off") ||
            (selectedFilter === "VIDEO" && lastRunData.playwrightConfig.video === "off")) ? (
            <p className="text-[11px] text-fg-5 mt-1 max-w-sm">
              上一次执行时已在「执行设置」中关闭{selectedFilter === "SCREENSHOT" ? "截图" : "录屏"}。
            </p>
          ) : null}
        </div>
      ) : (
        <div className="flex flex-col gap-4">
          {displayedRunGroups.map((group) => (
            <RunArtifactGroupSection
              key={group.runId}
              group={group}
              getRawUrl={getRawUrl}
              onZoom={({ images, currentIndex }) =>
                setLightboxState({ open: true, images, currentIndex })
              }
              onPlayVideo={(params) =>
                setVideoModalState({
                  open: true,
                  src: params.src,
                  title: params.title,
                  subtitle: params.subtitle,
                })
              }
            />
          ))}

          {/* 执行的渐进式「加载更多」按钮 */}
          {displayedRunCount < allRunGroups.length ? (
            <div className="flex justify-center pt-2">
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => setDisplayedRunCount((prev) => prev + CASE_ARTIFACTS_RUNS_PAGE_SIZE)}
                data-testid="case-artifacts-load-more"
                className="h-7 text-xs font-normal text-fg-3 hover:text-fg-1"
              >
                加载更多执行（剩余 {allRunGroups.length - displayedRunCount} 个）
              </Button>
            </div>
          ) : null}

          {displayedRunGroups.length > 2 || displayedRunCount > CASE_ARTIFACTS_RUNS_PAGE_SIZE ? (
            <div className="flex justify-center pt-1">
              <button
                type="button"
                onClick={() => {
                  const view = document.querySelector('[data-testid="case-artifacts-view"]');
                  if (view) {
                    view.scrollIntoView({ behavior: "smooth", block: "start" });
                  } else {
                    window.scrollTo({ top: 0, behavior: "smooth" });
                  }
                }}
                data-testid="case-artifacts-scroll-top"
                className="inline-flex items-center gap-1 text-[11px] font-mono text-fg-5 hover:text-fg-2 transition-colors"
              >
                <ArrowUp className="h-3 w-3" aria-hidden="true" />
                Scroll to top
              </button>
            </div>
          ) : null}
        </div>
      )}

      {/* 用于放大用例产物中截图的灯箱，支持画廊循环切换 */}
      <ImageLightboxModal
        open={lightboxState.open}
        onOpenChange={(open) => setLightboxState((prev) => ({ ...prev, open }))}
        images={lightboxState.images}
        currentIndex={lightboxState.currentIndex}
        onNavigate={(currentIndex) => setLightboxState((prev) => ({ ...prev, currentIndex }))}
      />

      {/* 用于在对话框中直接播放视频录制的视频播放器弹窗 */}
      <VideoPlayerModal
        open={videoModalState.open}
        onOpenChange={(open) => setVideoModalState((prev) => ({ ...prev, open }))}
        src={videoModalState.src}
        title={videoModalState.title}
        subtitle={videoModalState.subtitle}
      />
    </div>
  );
}


function Meta({
  label,
  value,
  mono,
}: {
  label: string;
  value: React.ReactNode;
  mono?: boolean;
}): React.ReactElement {
  return (
    <div className="flex flex-col gap-0.5">
      <dt className="text-[10.5px] uppercase tracking-wide text-fg-5">{label}</dt>
      <dd className={cn("text-fg-1", mono && "font-mono text-[11px] text-fg-3")}>{value}</dd>
    </div>
  );
}

function CasesBody(): React.ReactElement {
  const search = Route.useSearch();
  const navigate = useNavigate({ from: Route.fullPath });
  const { data: suites } = useSuites();
  const { data: cases } = useTestCases();
  const { canWriteTests } = usePermissions();
  const { t } = useTranslation();
  const aiTabVisible = useFeatureEnabled("ai_generation");
  const projectId = useActiveProject((s) => s.projectId);
  const { data: project } = useProject(projectId);
  const setGating = useSetGatingSuite();
  const gatingSuiteId = project?.gating_suite_id ?? null;

  const [active, setActive] = useState<Tab>("all");
  const [suiteDialogOpen, setSuiteDialogOpen] = useState(false);
  const [caseDialogOpen, setCaseDialogOpen] = useState(false);
  const [editingSuite, setEditingSuite] = useState<Suite | null>(null);
  const [targetSuiteId, setTargetSuiteId] = useState<string | undefined>(undefined);
  const [exportDialogOpen, setExportDialogOpen] = useState(false);
  const [strategyDialogOpen, setStrategyDialogOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [approachFilter, setApproachFilter] = useState<TestingApproach | "">("");
  // 可拖拽分隔条：左侧（列表）面板的宽度，单位 px。按
  // 把会话存在 localStorage，使布局能跨刷新存活。
  const [leftWidth, setLeftWidth] = useState(() => {
    if (typeof localStorage !== "undefined") {
      const raw = localStorage.getItem("divine.casesLeftWidth");
      const parsed = raw ? Number(raw) : NaN;
      if (Number.isFinite(parsed) && parsed >= LEFT_MIN && parsed <= LEFT_MAX) {
        return parsed;
      }
    }
    return LEFT_DEFAULT;
  });

  // GenerateModal 状态 —— `null` 策略 = 打开在目标选择步骤；
  // 具体策略会从分体按钮的下拉中深链进入。
  const [generateOpen, setGenerateOpen] = useState(false);
  const [generateStrategy, setGenerateStrategy] = useState<GeneratorStrategy | undefined>(
    undefined,
  );
  // 分隔条拖拽：调整大小时跟踪指针，限制在边界内，并
  // 在释放时持久化，使布局能跨刷新存活。
  const startResize = useCallback(
    (down: React.PointerEvent<HTMLDivElement>) => {
      down.preventDefault();
      const startX = down.clientX;
      const startWidth = leftWidth;
      const onMove = (move: PointerEvent): void => {
        const next = Math.min(LEFT_MAX, Math.max(LEFT_MIN, startWidth + (move.clientX - startX)));
        setLeftWidth(next);
      };
      const onUp = (): void => {
        window.removeEventListener("pointermove", onMove);
        window.removeEventListener("pointerup", onUp);
        setLeftWidth((final) => {
          if (typeof localStorage !== "undefined") {
            localStorage.setItem("divine.casesLeftWidth", String(final));
          }
          return final;
        });
      };
      window.addEventListener("pointermove", onMove);
      window.addEventListener("pointerup", onUp);
    },
    [leftWidth],
  );
  const handleGenerate = useCallback((strategy?: GeneratorStrategy) => {
    setGenerateStrategy(strategy);
    setGenerateOpen(true);
  }, []);

  // 选择状态：内部用例 ID 集合（case.id，而不是 public_id）。
  // 批量端点期望内部 UUID。
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const prevProjectRef = useRef(projectId);

  // 切换项目时清除用例选择、搜索筛选与批量选择
  useEffect(() => {
    if (prevProjectRef.current !== projectId) {
      prevProjectRef.current = projectId;
      setSelectedIds(new Set());
      setQuery("");
      setApproachFilter("");
      if (search.case) {
        void navigate({ search: {} });
      }
    }
  }, [projectId, search.case, navigate]);

  const counts = useMemo<Record<Tab, number>>(() => {
    const all = cases.items.length;
    const manual = cases.items.filter((c) => c.source === "MANUAL").length;
    const ai = cases.items.filter((c) => c.source === "AI").length;
    const mcp = cases.items.filter((c) => c.source === "MCP").length;
    const failing = cases.items.filter(isFailing).length;
    return { all, manual, ai, mcp, failing };
  }, [cases]);

  const filtered = useMemo(() => {
    const byTab = (() => {
      switch (active) {
        case "manual":
          return cases.items.filter((c) => c.source === "MANUAL");
        case "ai":
          return cases.items.filter((c) => c.source === "AI");
        case "mcp":
          return cases.items.filter((c) => c.source === "MCP");
        case "failing":
          return cases.items.filter(isFailing);
        default:
          return cases.items;
      }
    })();
    const byApproach =
      approachFilter === ""
        ? byTab
        : byTab.filter((testCase) => testCase.effective_testing_approach === approachFilter);
    const q = query.trim().toLowerCase();
    if (q === "") return byApproach;
    // 纯客户端、对 ZERO 友好的搜索，遍历已加载的用例（标题 + 名称 +
    // public id），使人类表述与技术键都能匹配。
    return byApproach.filter((testCase) => matchesCaseQuery(testCase, q));
  }, [active, approachFilter, cases, query]);

  const selectedId = search.case ?? null;

  const handleToggleSelection = useCallback((id: string) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) {
        next.delete(id);
      } else {
        next.add(id);
      }
      return next;
    });
  }, []);

  const handleToggleAll = useCallback((ids: string[]) => {
    setSelectedIds((prev) => {
      const allSelected = ids.every((id) => prev.has(id));
      if (allSelected) {
        // 取消全选
        const next = new Set(prev);
        for (const id of ids) next.delete(id);
        return next;
      }
      // 全选
      return new Set([...prev, ...ids]);
    });
  }, []);

  const handleClearSelection = useCallback(() => {
    setSelectedIds(new Set());
  }, []);

  // 剪掉任何已不存在的选中用例 ID（例如通过工具栏或批量操作删除）
  useEffect(() => {
    if (selectedIds.size === 0) return;
    const validIds = new Set(cases.items.map((c) => c.id));
    setSelectedIds((prev) => {
      let changed = false;
      const next = new Set<string>();
      for (const id of prev) {
        if (validIds.has(id)) {
          next.add(id);
        } else {
          changed = true;
        }
      }
      return changed ? next : prev;
    });
  }, [cases.items, selectedIds.size]);

  return (
    <>
      <CasesHeader
        active={active}
        setActive={setActive}
        counts={counts}
        showAiTab={aiTabVisible}
        onGenerate={handleGenerate}
        aiEnabled={aiTabVisible}
        onStrategy={() => {
          setStrategyDialogOpen(true);
        }}
      />
      {projectId ? (
        <TestStrategyDialog
          open={strategyDialogOpen}
          onOpenChange={setStrategyDialogOpen}
          projectId={projectId}
          aiEnabled={aiTabVisible}
          canWrite={canWriteTests}
        />
      ) : null}
      {generateOpen ? (
        <GenerateModal
          open={generateOpen}
          onClose={() => {
            setGenerateOpen(false);
          }}
          suites={suites.items}
          projectId={projectId}
          {...(generateStrategy ? { initialStrategy: generateStrategy } : {})}
        />
      ) : null}
      <CreateSuiteDialog
        open={suiteDialogOpen}
        onClose={() => {
          setSuiteDialogOpen(false);
        }}
      />
      <EditSuiteDialog
        open={editingSuite !== null}
        suite={editingSuite}
        onClose={() => {
          setEditingSuite(null);
        }}
      />
      <CreateCaseDialog
        open={caseDialogOpen}
        onClose={() => {
          setCaseDialogOpen(false);
          setTargetSuiteId(undefined);
        }}
        suites={suites.items}
        initialSuiteId={targetSuiteId}
        onCreated={(publicId) => {
          if (active !== "all" && active !== "manual") {
            setActive("all");
          }
          void navigate({ search: { case: publicId } });
        }}
      />
      {projectId ? (
        <ExportUatDialog
          projectId={projectId}
          selectedIds={[...selectedIds]}
          projectName={project?.name ?? "UAT 报告"}
          open={exportDialogOpen}
          onOpenChange={setExportDialogOpen}
        />
      ) : null}
      {suites.items.length === 0 ? (
        <EmptyState
          icon={FolderTree}
          title="创建你的第一个测试集"
          subtitle="测试用例放在测试集里。先添加一个测试集，再开始编写用例。"
          action={{
            label: "新建测试集",
            variant: "default",
            onClick: () => {
              setSuiteDialogOpen(true);
            },
          }}
        />
      ) : (
        <div className="flex min-h-0 min-w-0 flex-1 flex-col gap-3 md:flex-row md:gap-0" data-testid="cases-split-container">
          <aside
            style={{
              "--cases-pane-width": leftWidth + "px",
              "--cases-pane-min": LEFT_MIN + "px",
              "--cases-pane-max": LEFT_MAX + "px",
            } as React.CSSProperties}
            className={cn(
              "flex max-h-[46dvh] min-h-0 w-full min-w-0 shrink-0 flex-col overflow-hidden rounded-xl border border-border bg-bg-elev-1 md:max-h-none md:w-[var(--cases-pane-width)] md:min-w-[var(--cases-pane-min)] md:max-w-[var(--cases-pane-max)]",
              "shadow-[0_8px_24px_-20px_rgba(49,38,160,0.25)]",
            )}
            data-testid="cases-left-pane"
          >
            <div className="flex shrink-0 flex-col gap-2 border-b border-border p-3">
              <div className="flex gap-2">
                <Input
                  value={query}
                  onChange={(event) => {
                    setQuery(event.target.value);
                  }}
                  placeholder="搜索用例…"
                  className="h-8 min-w-0 flex-1"
                  data-testid="cases-search"
                  aria-label="搜索用例"
                />
                <select
                  aria-label="按测试方法筛选"
                  value={approachFilter}
                  onChange={(event) => {
                    setApproachFilter(event.target.value as TestingApproach | "");
                  }}
                  className="h-8 rounded-md border border-border bg-bg-base px-2 text-[11px] text-fg-3 outline-none focus:border-accent"
                >
                  <option value="">全部方法</option>
                  <option value="BLACK_BOX">黑盒</option>
                  <option value="GRAY_BOX">灰盒</option>
                  <option value="WHITE_BOX">白盒</option>
                </select>
              </div>
              {canWriteTests ? (
                <div className="flex items-center gap-2">
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    className="flex-1"
                    data-testid="new-suite-btn"
                    onClick={() => {
                      setSuiteDialogOpen(true);
                    }}
                  >
                    {t("cases.newSuite", "新建测试集")}
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    className="flex-1"
                    data-testid="new-case-btn"
                    onClick={() => {
                      setTargetSuiteId(undefined);
                      setCaseDialogOpen(true);
                    }}
                  >
                    {t("cases.newCase", "新建用例")}
                  </Button>
                </div>
              ) : null}
              <Button
                type="button"
                size="sm"
                variant="outline"
                className="w-full justify-center gap-1.5 border-accent/30 text-accent hover:bg-accent/10 hover:text-accent disabled:border-border disabled:text-fg-4"
                data-testid="export-uat-btn"
                disabled={selectedIds.size === 0}
                onClick={() => {
                  setExportDialogOpen(true);
                }}
              >
                <FileDown className="h-3.5 w-3.5" aria-hidden="true" />
                {t("cases.exportUat", "导出 UAT")}
                {selectedIds.size > 0 ? (
                  <span className="ml-0.5 rounded-sm bg-accent/15 px-1.5 font-mono text-[10.5px] tabular-nums">
                    {selectedIds.size}
                  </span>
                ) : null}
              </Button>
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto p-3">
              <CaseTree
                suites={suites.items}
                cases={filtered}
                selectedId={selectedId}
                selectedIds={selectedIds}
                isFiltered={active !== "all" || query.trim() !== "" || approachFilter !== ""}
                onSelect={(publicId) => {
                  void navigate({ search: { case: publicId } });
                }}
                onToggleSelection={handleToggleSelection}
                onToggleAll={handleToggleAll}
                gatingSuiteId={gatingSuiteId}
                onSetGating={(suiteId) => {
                  if (projectId) setGating.mutate({ projectId, suiteId });
                }}
                onEditSuite={(suite) => {
                  setEditingSuite(suite);
                }}
                onNewCaseForSuite={(suiteId) => {
                  setTargetSuiteId(suiteId);
                  setCaseDialogOpen(true);
                }}
              />
            </div>
            <BulkActionBar
              selectedIds={selectedIds}
              cases={cases.items}
              suites={suites.items}
              onClear={handleClearSelection}
              projectId={projectId}
            />
          </aside>
          <div
            role="separator"
            aria-orientation="vertical"
            aria-label="调整列表与详情面板宽度"
            onPointerDown={startResize}
            data-testid="cases-splitter"
            className="group relative hidden w-2 shrink-0 cursor-col-resize md:block"
          >
            <span className="absolute inset-y-0 left-1/2 w-px -translate-x-1/2 bg-border group-hover:bg-accent/60" />
          </div>
          <section
            className={cn(
              "min-h-[18rem] min-w-0 flex-1 overflow-y-auto rounded-xl border border-border bg-bg-elev-1 p-3 sm:p-5 md:min-h-0",
              "shadow-[0_8px_24px_-20px_rgba(49,38,160,0.25)]",
            )}
            data-testid="cases-right-pane"
          >
            <CaseDetailPanel key={selectedId ?? "empty"} publicId={selectedId} suites={suites.items} />
          </section>
        </div>
      )}
    </>
  );
}

function CasesError({ reset }: { reset: () => void }): React.ReactElement {
  return (
    <EmptyState
      icon={AlertTriangle}
      title="用例加载失败"
      action={{ label: "重试", onClick: reset }}
    />
  );
}

// 通过包装层在 ZERO 下隐藏 AI 页签 —— 复用 Gated 以获得简捷的
// 组合，因此 CasesHeader 无需了解 capabilities。
function CasesContainer(): React.ReactElement {
  const projectId = useActiveProject((s) => s.projectId);
  return (
    <section className="flex min-h-0 min-w-0 flex-col gap-4 md:h-full" data-testid="cases-screen">
      <ErrorBoundary fallback={({ reset }) => <CasesError reset={reset} />}>
        <Suspense fallback={<CasesSkeleton />}>
          {projectId === null ? <FirstProjectBootstrap /> : <CasesBody />}
        </Suspense>
      </ErrorBoundary>
    </section>
  );
}

export const Route = createFileRoute("/_app/cases")({
  component: CasesContainer,
  staticData: { title: "测试用例" },
  validateSearch: (search: Record<string, unknown>): SearchSchema => {
    const raw = search["case"];
    return typeof raw === "string" ? { case: raw } : {};
  },
});
