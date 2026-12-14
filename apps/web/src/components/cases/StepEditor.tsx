/**
 * StepEditor —— 测试用例详情面板的 M1-12 行内步骤编辑器。
 * M1-14 —— 通过 dnd-kit 的拖拽重排。
 *
 * Props：
 *   caseId       —— 测试用例的 public_id（例如 "TC-101"）
 *   steps        —— 当前草稿步骤（状态由调用方持有）
 *   onStepsChange —— 本地草稿变化时调用；调用方应
 *                   更新它自己的状态，使列表重渲染
 *
 * 用到的 API 契约：
 *   POST  /test-cases/:id/steps                —— body: StepAppend（camelCase 别名）
 *   PATCH /test-cases/:id/steps                —— body: StepReplace { steps: [...] }
 *   PATCH /test-cases/:id/steps/reorder        —— body: { stepIdsInOrder: string[] }
 *
 * 没有 LLM 时编辑仍可用；执行则单独门禁。
 */

import {
  DndContext,
  KeyboardSensor,
  PointerSensor,
  closestCenter,
  useSensor,
  useSensors,
  type DragEndEvent,
} from "@dnd-kit/core";
import {
  SortableContext,
  arrayMove,
  sortableKeyboardCoordinates,
  useSortable,
  verticalListSortingStrategy,
} from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  AlertCircle,
  Code,
  FileUp,
  GripVertical,
  Loader2,
  Paperclip,
  Plus,
  SlidersHorizontal,
  ScanText,
  Trash2,
  Wrench,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";

import { QuickEditInputsDialog } from "@/components/cases/QuickEditInputsDialog";
import { SelectorRepairDialog } from "@/components/cases/SelectorRepairDialog";
import { Gated } from "@/components/gating/Gated";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { StatusBadge } from "@/components/shared/StatusBadge";
import { api, ApiError } from "@/lib/api-client";
import { outcomeToBadge } from "@/lib/badge-maps";
import type { components } from "@/lib/api-types";
import { cn } from "@/lib/utils";

export interface StepEditorError {
  message: string;
  title?: string | undefined;
  stepIndex?: number | undefined;
  code?: string | undefined;
}

type TargetKind = components["schemas"]["TargetKind"];
type TestCaseDetail = components["schemas"]["TestCaseDetail"];
type StepOutcome = components["schemas"]["StepOutcome"];

/**
 * DraftStep 与 TestStepPublic 对应，但 `id` 可能是临时的客户端
 * 字符串，用于步骤尚未持久化之时（前缀 "__new__"）。
 */
export interface DraftStep {
  id: string;
  order: number;
  action: string;
  expected: string;
  code: string | null;
  data?: components["schemas"]["TestStepPublic"]["data"];
  mcp_provider: string;
  target_kind: TargetKind;
}

/**
 * 把 DraftStep[] 转换为后端接受的 StepCreate 载荷结构。
 * BE 对 mcp_provider 与 target_kind 使用 camelCase 别名。
 */
function toBulkPayload(steps: DraftStep[]): {
  steps: {
    action: string;
    expected: string;
    code: string | null;
    data?: components["schemas"]["StepAppend"]["data"];
    mcpProvider: string;
    targetKind: TargetKind;
    order: number;
  }[];
} {
  return {
    steps: steps.map((s, idx) => ({
      action: s.action,
      expected: s.expected,
      code: s.code ?? null,
      data: s.data ?? null,
      mcpProvider: s.mcp_provider,
      targetKind: s.target_kind,
      order: idx + 1,
    })),
  };
}

function removeAndReorder(steps: DraftStep[], stepId: string): DraftStep[] {
  const remaining = steps.filter((step) => step.id !== stepId);
  return remaining.map((step, index) => ({ ...step, order: index + 1 }));
}

const TARGET_KINDS: TargetKind[] = [
  "FE_WEB",
  "FE_MOBILE",
  "BE_REST",
  "BE_GRAPHQL",
  "BE_GRPC",
  "DATA",
  "INFRA",
  "CUSTOM",
];

/** 当步骤 id 是服务端真实持久化的 id（而非草稿）时返回 true。 */
function isPersisted(id: string): boolean {
  return !id.startsWith("__new__");
}

// ---------------------------------------------------------------------------
// StepEditor 组件
// ---------------------------------------------------------------------------
interface StepEditorProps {
  caseId: string;
  suiteId?: string | null;
  /** 当前步骤（允许草稿 —— id 前缀为 `__new__`）。 */
  steps: DraftStep[];
  onStepsChange: (steps: DraftStep[]) => void;
  /** 按步骤顺序记录最近一次执行结果 —— 直通给通过/失败徽标。 */
  outcomeByOrder?: Map<number, StepOutcome>;
  /** 当为 false（例如 VIEWER 角色）时，所有变更入口都被隐藏或禁用。 */
  canWrite?: boolean;
}
export function StepEditor({
  caseId,
  suiteId,
  steps,
  onStepsChange,
  outcomeByOrder,
  canWrite = true,
}: StepEditorProps): React.ReactElement {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [error, setError] = useState<StepEditorError | null>(null);
  const [repairStep, setRepairStep] = useState<DraftStep | null>(null);
  const [quickEditOpen, setQuickEditOpen] = useState(false);

  const prevCanWriteRef = useRef(canWrite);
  const lastPersistedStepsRef = useRef<DraftStep[]>(steps.filter((s) => isPersisted(s.id)));

  // 每当收到完全持久化的步骤列表时，保持 lastPersistedStepsRef 同步
  useEffect(() => {
    if (steps.every((s) => isPersisted(s.id))) {
      lastPersistedStepsRef.current = steps;
    }
  }, [steps]);

  // 若 canWrite 由 true -> false（编辑中被降级为 VIEWER）：
  useEffect(() => {
    if (prevCanWriteRef.current && !canWrite) {
      // 把步骤回退到最后持久化的状态
      onStepsChange(lastPersistedStepsRef.current);
      // 关闭已打开的弹窗并重置错误
      setRepairStep(null);
      setError(null);
      // 通知用户
      toast.warning(
        t(
          "cases.roleDemotedViewer",
          "你的角色已被改为 VIEWER，未保存的步骤草稿已丢弃。",
        ),
      );
    }
    prevCanWriteRef.current = canWrite;
  }, [canWrite, onStepsChange, t]);

  // ------------------------------------------------------------------
  // PATCH /test-cases/:id/steps —— 整体替换（保存编辑 / 移除）
  // ------------------------------------------------------------------
  const replaceStepsMutation = useMutation({
    mutationFn: async (nextSteps: DraftStep[]) => {
      const res = await api.patch<TestCaseDetail>(
        `/test-cases/${caseId}/steps`,
        toBulkPayload(nextSteps),
      );
      return res.data;
    },
    onSuccess: (detail) => {
      const serverSteps: DraftStep[] = (detail.steps ?? []).map((s) => ({
        id: s.id,
        order: s.order,
        action: s.action,
        expected: s.expected,
        code: s.code ?? null,
        data: s.data ?? null,
        mcp_provider: s.mcp_provider,
        target_kind: s.target_kind,
      }));
      onStepsChange(serverSteps);
      void queryClient.invalidateQueries({ queryKey: ["test-cases", caseId] });
      setError(null);
    },
    onError: (err: unknown) => {
      if (err instanceof ApiError) {
        const stepIndex =
          typeof err.details?.stepIndex === "number"
            ? (err.details.stepIndex as number)
            : undefined;
        const stepOrder =
          typeof err.details?.stepOrder === "number"
            ? (err.details.stepOrder as number)
            : stepIndex !== undefined
              ? stepIndex + 1
              : undefined;

        if (err.code === "MCP_PROVIDER_NOT_REGISTERED") {
          const name = typeof err.details?.name === "string" ? err.details.name : "";
          setError({
            code: err.code,
            title: "MCP 提供方未注册",
            message: `步骤 #${stepOrder ?? (stepIndex !== undefined ? stepIndex + 1 : 1)} 引用了 MCP 提供方 '${name}'，该提供方未在当前工作空间中注册。`,
            stepIndex,
          });
          return;
        }

        setError({
          code: err.code,
          title: "保存步骤失败",
          message: err.message,
          stepIndex,
        });
        return;
      }

      const msg = err instanceof Error ? err.message : "保存步骤失败";
      setError({
        title: "保存步骤失败",
        message: msg,
      });
    },
  });

  // ------------------------------------------------------------------
  // PATCH /test-cases/:id/steps/reorder —— M1-14 拖拽重排
  // ------------------------------------------------------------------
  const reorderMutation = useMutation({
    mutationFn: async (stepIdsInOrder: string[]) => {
      const res = await api.patch<TestCaseDetail>(`/test-cases/${caseId}/steps/reorder`, {
        stepIdsInOrder,
      });
      return res.data;
    },
    onSuccess: (detail) => {
      const serverSteps: DraftStep[] = (detail.steps ?? []).map((s) => ({
        id: s.id,
        order: s.order,
        action: s.action,
        expected: s.expected,
        code: s.code ?? null,
        data: s.data ?? null,
        mcp_provider: s.mcp_provider,
        target_kind: s.target_kind,
      }));
      onStepsChange(serverSteps);
      void queryClient.invalidateQueries({ queryKey: ["test-cases", caseId] });
      setError(null);
    },
    onError: (err: unknown) => {
      const msg = err instanceof Error ? err.message : "步骤重排失败";
      setError({
        title: "步骤重排失败",
        message: msg,
      });
    },
  });

  // ------------------------------------------------------------------
  // 本地字段更新 —— 不发网络请求；由调用方重新渲染
  // ------------------------------------------------------------------
  const handleFieldChange = useCallback(
    (stepId: string, field: keyof DraftStep, value: string) => {
      setError((prev) => {
        if (!prev || prev.stepIndex === undefined) return prev;
        const targetStep = steps[prev.stepIndex];
        if (targetStep && targetStep.id === stepId) {
          return null;
        }
        return prev;
      });
      const updated = steps.map((s) =>
        s.id === stepId
          ? {
              ...s,
              [field]: field === "target_kind" ? (value as TargetKind) : value,
            }
          : s,
      );
      onStepsChange(updated);
    },
    [steps, onStepsChange],
  );

  const handleUpdateStep = useCallback(
    (stepId: string, updates: Partial<DraftStep>) => {
      setError((prev) => {
        if (!prev || prev.stepIndex === undefined) return prev;
        const targetStep = steps[prev.stepIndex];
        if (targetStep && targetStep.id === stepId) {
          return null;
        }
        return prev;
      });
      const updated = steps.map((s) =>
        s.id === stepId
          ? {
              ...s,
              ...updates,
            }
          : s,
      );
      onStepsChange(updated);
    },
    [steps, onStepsChange],
  );

  // ------------------------------------------------------------------
  // 移除步骤 —— 本地更新 + 按需服务端同步
  // ------------------------------------------------------------------
  const handleRemove = useCallback(
    (stepId: string) => {
      const remaining = removeAndReorder(steps, stepId);
      // 乐观更新
      onStepsChange(remaining);

      // 调整或清除指向被移除步骤及之后任何激活中的错误
      setError((prev) => {
        if (!prev || prev.stepIndex === undefined) return null;
        const removedIndex = steps.findIndex((s) => s.id === stepId);
        if (removedIndex === prev.stepIndex) return null;
        if (removedIndex < prev.stepIndex) {
          return {
            ...prev,
            stepIndex: prev.stepIndex - 1,
          };
        }
        return prev;
      });

      // 草稿步骤只存在于客户端 —— 无需服务端变更
      if (!isPersisted(stepId)) return;

      // 若仍有未持久化的草稿步骤，则把同步推迟到「保存步骤」
      if (remaining.some((s) => !isPersisted(s.id))) return;

      replaceStepsMutation.mutate(remaining);
    },
    [steps, onStepsChange, replaceStepsMutation],
  );

  // ------------------------------------------------------------------
  // 保存 —— 通过 PATCH 提交当前草稿
  // ------------------------------------------------------------------
  const handleSave = useCallback(() => {
    setError(null);
    const emptyIndex = steps.findIndex(
      (s) => !s.action.trim() && (!s.code || !s.code.trim()),
    );
    if (emptyIndex !== -1) {
      setError({
        title: "步骤动作为空",
        message: `步骤 #${emptyIndex + 1} 的动作不能为空，请先填写动作描述再保存。`,
        stepIndex: emptyIndex,
      });
      return;
    }
    replaceStepsMutation.mutate(steps);
  }, [steps, replaceStepsMutation]);

  // ------------------------------------------------------------------
  // dnd-kit 拖拽传感器
  // ------------------------------------------------------------------
  const sensors = useSensors(
    useSensor(PointerSensor),
    useSensor(KeyboardSensor, {
      coordinateGetter: sortableKeyboardCoordinates,
    }),
  );

  // ------------------------------------------------------------------
  // 拖拽结束处理 —— M1-14；草稿也参与。服务端侧重排
  // 只重排已持久化的行：涉及草稿时，排序会落到
  // 在下一次「保存步骤」时落到服务端（批量替换）。
  // ------------------------------------------------------------------
  const handleDragEnd = useCallback(
    (event: DragEndEvent) => {
      const { active, over } = event;
      if (!over || active.id === over.id) return;

      const activeId = String(active.id);
      const overId = String(over.id);

      const oldIndex = steps.findIndex((s) => s.id === activeId);
      const newIndex = steps.findIndex((s) => s.id === overId);
      if (oldIndex === -1 || newIndex === -1) return;

      const reordered = arrayMove(steps, oldIndex, newIndex).map((s, idx) => ({
        ...s,
        order: idx + 1,
      }));

      // 乐观本地更新
      onStepsChange(reordered);

      const allPersisted = reordered.every((s) => isPersisted(s.id));
      if (!allPersisted) return;

      reorderMutation.mutate(reordered.map((s) => s.id));
    },
    [steps, onStepsChange, reorderMutation],
  );

  const saving =
    replaceStepsMutation.isPending || reorderMutation.isPending;

  const sortableIds = steps.map((s) => s.id);

  return (
    <section className="flex flex-col gap-2" data-testid="step-editor">
      <div className="flex items-center justify-between">
        <h4 className="text-[13px] font-semibold text-fg-1">步骤</h4>
        {canWrite ? (
          <div className="flex items-center gap-1.5">
            <Button
              type="button"
              size="sm"
              variant="outline"
              data-testid="quick-edit-inputs-btn"
              disabled={saving || steps.length === 0}
              onClick={() => setQuickEditOpen(true)}
              className="gap-1.5 text-fg-3 hover:text-fg-1"
            >
              <SlidersHorizontal className="h-3.5 w-3.5 text-accent" aria-hidden="true" />
              快速编辑输入
            </Button>
            <Button
              type="button"
              size="sm"
              variant="outline"
              data-testid="step-save-btn"
              disabled={saving}
              onClick={handleSave}
            >
              {replaceStepsMutation.isPending ? "保存中…" : "保存步骤"}
            </Button>
            <Button
              type="button"
              size="sm"
              data-testid="step-add-btn"
              onClick={() => {
                // 客户端草稿：在「保存步骤」之前不发 API 请求。
                // `__new__` id 前缀表示该行尚未持久化（禁用拖拽，
                // 在保存时被 PATCH 整体替换）。
                const draft: DraftStep = {
                  id: `__new__${crypto.randomUUID()}`,
                  order: steps.length + 1,
                  action: "",
                  expected: "",
                  code: null,
                  mcp_provider: "playwright-mcp",
                  target_kind: "FE_WEB",
                };
                onStepsChange([...steps, draft]);
              }}
            >
              <Plus className="h-3.5 w-3.5" aria-hidden="true" />
              新建步骤
            </Button>
          </div>
        ) : null}
      </div>

      {error ? (
        <div
          data-testid="step-editor-error"
          className="flex items-start gap-2.5 rounded-md border border-red/40 bg-red/10 p-3 text-[12px] text-red"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-red" aria-hidden="true" />
          <div className="flex flex-1 flex-col gap-0.5">
            {error.title ? (
              <span className="font-semibold text-fg-1">{error.title}</span>
            ) : null}
            <span className="leading-relaxed text-fg-2">{error.message}</span>
          </div>
        </div>
      ) : null}

      {steps.length === 0 ? (
        <div className="rounded-md border border-border bg-bg-elev-2 px-4 py-6 text-center text-[12px] text-fg-4">
          {canWrite
            ? '还没有步骤。点击「+ 新建步骤」添加一条。'
            : '该测试用例尚未定义步骤。'}
        </div>
      ) : (
        <DndContext sensors={sensors} collisionDetection={closestCenter} onDragEnd={handleDragEnd}>
          <SortableContext items={sortableIds} strategy={verticalListSortingStrategy}>
            <ol className="flex flex-col gap-2">
              {steps.map((step, idx) => (
                <StepRow
                  key={step.id}
                  step={step}
                  index={idx}
                  disabled={saving || !canWrite}
                  canWrite={canWrite}
                  hasError={error?.stepIndex === idx}
                  outcome={outcomeByOrder?.get(idx + 1)}
                  onFieldChange={handleFieldChange}
                  onUpdateStep={handleUpdateStep}
                  onRemove={handleRemove}
                  onRepair={() => {
                    setRepairStep(step);
                  }}
                />
              ))}
            </ol>
          </SortableContext>
        </DndContext>
      )}
      {repairStep ? (
        <SelectorRepairDialog
          open
          onOpenChange={(open) => {
            if (!open) setRepairStep(null);
          }}
          caseId={caseId}
          stepId={repairStep.id}
          onApplied={(code) => {
            onStepsChange(
              steps.map((step) => (step.id === repairStep.id ? { ...step, code } : step)),
            );
            void queryClient.invalidateQueries({ queryKey: ["test-cases", caseId] });
          }}
        />
      ) : null}
      {quickEditOpen ? (
        <QuickEditInputsDialog
          open={quickEditOpen}
          onOpenChange={setQuickEditOpen}
          caseId={caseId}
          suiteId={suiteId}
          steps={steps}
          onStepsUpdated={(updated) => {
            onStepsChange(updated);
          }}
          canWrite={canWrite}
        />
      ) : null}
    </section>
  );
}

// ---------------------------------------------------------------------------
// StepRow —— 单个可编辑步骤，带可选的排序拖拽手柄
// ---------------------------------------------------------------------------

interface UploadStepInfo {
  isUpload: boolean;
  files: string[];
  selector: string;
}

function parseUploadStep(code: string | null): UploadStepInfo | null {
  if (!code) return null;
  try {
    const parsed = JSON.parse(code);
    const tool = (parsed.tool || "").toLowerCase();
    const isUploadTool =
      tool === "browser_upload_file" ||
      tool === "browser.upload_file" ||
      tool === "browser_file_upload" ||
      tool === "browser.file_upload" ||
      (tool === "browser_type" &&
        (parsed.arguments?.file || parsed.arguments?.files || parsed.arguments?.paths || parsed.arguments?.path) &&
        !parsed.arguments?.text);
    if (!isUploadTool) return null;
    const files: string[] = [];
    if (Array.isArray(parsed.arguments?.files)) {
      files.push(...parsed.arguments.files.map(String));
    } else if (Array.isArray(parsed.arguments?.paths)) {
      files.push(...parsed.arguments.paths.map(String));
    } else if (parsed.arguments?.file) {
      files.push(String(parsed.arguments.file));
    } else if (parsed.arguments?.path) {
      files.push(String(parsed.arguments.path));
    }
    const selector = String(parsed.arguments?.target || parsed.arguments?.selector || "");
    return { isUpload: true, files, selector };
  } catch {
    return null;
  }
}

interface CaptchaStepInfo {
  isCaptcha: boolean;
  imageSelector: string;
  inputSelector: string;
  forceUppercase: boolean;
  maxRetries: number;
  captchaType: string;
  refreshTarget?: string | undefined;
}

function parseCaptchaStep(code: string | null): CaptchaStepInfo | null {
  if (!code) return null;
  try {
    const parsed = JSON.parse(code);
    const tool = parsed.tool || "";
    const isCaptchaTool =
      tool === "browser_solve_captcha" ||
      tool === "browser.solve_captcha" ||
      parsed.action === "solve_captcha";
    if (!isCaptchaTool) return null;
    const args = parsed.arguments || {};
    return {
      isCaptcha: true,
      imageSelector: String(args.image_selector || args.selector || args.target || "img"),
      inputSelector: String(args.input_selector || args.value || args.input || ""),
      forceUppercase: Boolean(args.force_uppercase),
      maxRetries: typeof args.max_retries === "number" ? args.max_retries : 1,
      captchaType: String(args.captcha_type || "auto"),
      ...(args.refresh_target ? { refreshTarget: String(args.refresh_target) } : {}),
    };
  } catch {
    return null;
  }
}

interface StepRowProps {
  step: DraftStep;
  index: number;
  disabled: boolean;
  canWrite?: boolean;
  hasError?: boolean | undefined;
  outcome?: StepOutcome | undefined;
  onFieldChange: (stepId: string, field: keyof DraftStep, value: string) => void;
  onUpdateStep: (stepId: string, updates: Partial<DraftStep>) => void;
  onRemove: (stepId: string) => void;
  onRepair: () => void;
}

function StepRow({
  step,
  index,
  disabled,
  canWrite = true,
  hasError,
  outcome,
  onFieldChange,
  onUpdateStep,
  onRemove,
  onRepair,
}: StepRowProps): React.ReactElement {
  const uploadInfo = parseUploadStep(step.code);
  const captchaInfo = parseCaptchaStep(step.code);
  const [isUploading, setIsUploading] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const handleFilesSelected = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const selectedFiles = e.target.files;
    if (!selectedFiles || selectedFiles.length === 0) return;
    setIsUploading(true);

    try {
      const filesArray = Array.from(selectedFiles);
      const readPromises = filesArray.map((f) => {
        return new Promise<{ fileName: string; base64: string }>((resolve, reject) => {
          const reader = new FileReader();
          reader.onload = (evt) => {
            resolve({
              fileName: f.name,
              base64: typeof evt.target?.result === "string" ? evt.target.result : "",
            });
          };
          reader.onerror = reject;
          reader.readAsDataURL(f);
        });
      });

      const payloadFiles = await Promise.all(readPromises);
      const res = await api.post<{ fixturePaths: string[]; fileNames: string[] }>(
        "/fixtures/upload",
        { files: payloadFiles },
      );

      const targetSelector = uploadInfo?.selector || "[data-testid=\"file-input\"]";
      const newFixturePaths = res.data.fixturePaths;
      const newFileNames = res.data.fileNames;

      const newCode = JSON.stringify(
        {
          tool: "browser_upload_file",
          arguments: {
            target: targetSelector,
            selector: targetSelector,
            file: newFixturePaths[0],
            files: newFixturePaths,
          },
        },
        null,
        2,
      );

      const newAction =
        newFileNames.length > 1
          ? `上传 ${newFileNames.length} 个文件（${newFileNames.join(", ")}）到 ${targetSelector}`
          : `上传文件 '${newFileNames[0]}' 到 ${targetSelector}`;

      const newExpected =
        newFileNames.length > 1
          ? `${newFileNames.length} 个文件已挂载`
          : `文件 '${newFileNames[0]}' 已挂载`;

      onUpdateStep(step.id, {
        code: newCode,
        action: newAction,
        expected: newExpected,
      });

      toast.success(
        newFileNames.length > 1
          ? `已成功挂载 ${newFileNames.length} 个文件`
          : `文件 '${newFileNames[0]}' 挂载成功`,
      );
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : "上传素材文件失败";
      toast.error(msg);
    } finally {
      setIsUploading(false);
      if (fileInputRef.current) {
        fileInputRef.current.value = "";
      }
    }
  };

  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({
    id: step.id,
    disabled: disabled || !canWrite,
  });

  const style: React.CSSProperties = {
    transform: CSS.Transform.toString(transform),
    transition,
    opacity: isDragging ? 0.5 : undefined,
  };

  return (
    <li
      ref={setNodeRef}
      style={style}
      data-testid="step-row"
      className={cn(
        "rounded-md border p-3 transition-colors",
        hasError
          ? "border-red/60 bg-red/[0.04] ring-1 ring-red/30"
          : "border-border bg-bg-elev-1",
      )}
    >
      {/* 表头行：拖拽手柄 + 顺序徽标 + 动作输入 + 结果 + 移除 */}
      <div className="mb-2 flex items-center gap-2">
        {canWrite ? (
          <button
            type="button"
            data-testid="step-drag-handle"
            className={cn(
              "shrink-0 cursor-grab text-fg-4 hover:text-fg-3 active:cursor-grabbing",
              disabled && "pointer-events-none opacity-50",
            )}
            aria-label="拖动调整顺序"
            {...attributes}
            {...listeners}
          >
            <GripVertical className="h-3.5 w-3.5" aria-hidden="true" />
          </button>
        ) : null}
        <span className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-bg-elev-2 font-mono text-[10.5px] text-fg-4">
          {index + 1}
        </span>
        {!isPersisted(step.id) ? (
          <span
            className="shrink-0 rounded-full border border-accent/40 bg-accent/10 px-1.5 py-0.5 font-mono text-[9.5px] uppercase tracking-wide text-accent"
            data-testid="step-draft-badge"
          >
            新
          </span>
        ) : null}
        {outcome ? (
          <StatusBadge status={outcomeToBadge(outcome)} label={outcome} />
        ) : null}
        <Input
          data-testid="step-action-input"
          className={cn(
            "h-7 flex-1 border-border bg-bg-elev-2 font-sans text-[12.5px] text-fg-1 placeholder:text-fg-5",
            "focus-visible:border-accent/60 focus-visible:ring-accent/20",
          )}
          placeholder="动作描述"
          value={step.action}
          disabled={disabled}
          onChange={(e) => {
            onFieldChange(step.id, "action", e.target.value);
          }}
        />
        {canWrite ? (
          <Button
            type="button"
            size="icon-xs"
            variant="ghost"
            data-testid="step-remove-btn"
            disabled={disabled}
            className="shrink-0 text-fg-4 hover:text-red"
            onClick={() => {
              onRemove(step.id);
            }}
            aria-label="移除步骤"
          >
            <Trash2 className="h-3 w-3" aria-hidden="true" />
          </Button>
        ) : null}
        {canWrite && step.target_kind === "FE_WEB" && step.code ? (
          <Gated feature="autonomy_assist">
            <Button
              type="button"
              size="icon-xs"
              variant="ghost"
              disabled={disabled}
              className="shrink-0 text-violet hover:text-fg-1"
              onClick={onRepair}
              aria-label="修复变更的选择器"
            >
              <Wrench className="h-3 w-3" aria-hidden="true" />
            </Button>
          </Gated>
        ) : null}
      </div>

      {/* 预期（目前是只读标签 —— M1-13 中可编辑） */}
      <div className="mb-2 flex items-center gap-2">
        <span className="w-[52px] shrink-0 text-[10.5px] text-fg-5">预期</span>
        <Input
          data-testid="step-expected-input"
          className={cn(
            "h-7 flex-1 border-border bg-bg-elev-2 font-sans text-[12px] text-fg-3 placeholder:text-fg-5",
            "focus-visible:border-accent/60 focus-visible:ring-accent/20",
          )}
          placeholder="预期结果"
          value={step.expected}
          disabled={disabled}
          onChange={(e) => {
            onFieldChange(step.id, "expected", e.target.value);
          }}
        />
      </div>

      {/* 服务商 + 目标类型行 */}
      <div className="mb-2 flex items-center gap-2">
        <span className="w-[52px] shrink-0 text-[10.5px] text-fg-5">提供方</span>
        <Input
          data-testid="step-provider-input"
          className={cn(
            "h-7 flex-1 border-border bg-bg-elev-2 font-mono text-[11px] text-fg-3 placeholder:text-fg-5",
            "focus-visible:border-accent/60 focus-visible:ring-accent/20",
          )}
          placeholder="playwright-mcp"
          value={step.mcp_provider}
          disabled={disabled}
          onChange={(e) => {
            onFieldChange(step.id, "mcp_provider", e.target.value);
          }}
        />
        <select
          data-testid="step-target-kind-select"
          value={step.target_kind}
          disabled={disabled}
          onChange={(e) => {
            onFieldChange(step.id, "target_kind", e.target.value);
          }}
          className={cn(
            "h-7 rounded-md border border-border bg-bg-elev-2 px-2 font-mono text-[11px] text-fg-3",
            "focus:outline-none focus:ring-1 focus:ring-accent/40",
            "disabled:cursor-not-allowed disabled:opacity-50",
          )}
        >
          {TARGET_KINDS.map((k) => (
            <option key={k} value={k}>
              {k}
            </option>
          ))}
        </select>
      </div>

      {/* 文件上传附件栏（用于文件上传步骤） */}
      {uploadInfo ? (
        <div
          data-testid="step-upload-attachment-bar"
          className="mb-2 flex flex-wrap items-center justify-between gap-2 rounded-md border border-accent/20 bg-accent/[0.04] p-2"
        >
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="flex items-center gap-1 text-[11px] font-medium text-fg-3">
              <Paperclip className="h-3 w-3 text-accent" />
              已挂载文件：
            </span>
            {uploadInfo.files.length > 0 ? (
              uploadInfo.files.map((filePath, i) => {
                const fileName = filePath.split("/").pop() || filePath;
                return (
                  <span
                    key={`${filePath}-${i}`}
                    className="inline-flex items-center gap-1 rounded border border-border bg-bg-elev-2 px-1.5 py-0.5 font-mono text-[10.5px] text-fg-2"
                    title={filePath}
                  >
                    {fileName}
                  </span>
                );
              })
            ) : (
              <span className="text-[10.5px] italic text-fg-5">尚未挂载文件</span>
            )}
          </div>

          <div className="flex items-center gap-1.5">
            <input
              ref={fileInputRef}
              type="file"
              multiple
              className="hidden"
              data-testid="step-file-upload-input"
              onChange={(e) => {
                void handleFilesSelected(e);
              }}
              disabled={disabled || !canWrite || isUploading}
            />
            <Button
              type="button"
              size="xs"
              variant="outline"
              disabled={disabled || !canWrite || isUploading}
              onClick={() => {
                fileInputRef.current?.click();
              }}
              className="h-6 gap-1 border-border/80 bg-bg-elev-2 px-2 text-[11px] font-medium text-fg-2 hover:bg-bg-elev-3 hover:text-fg-1"
              data-testid="step-change-file-btn"
            >
              {isUploading ? (
                <>
                  <Loader2 className="h-3 w-3 animate-spin text-accent" />
                  上传中…
                </>
              ) : (
                <>
                  <FileUp className="h-3 w-3 text-accent" />
                  更换文件
                </>
              )}
            </Button>
          </div>
        </div>
      ) : null}

      {/* CAPTCHA 配置栏（用于 solve_captcha 步骤） */}
      {captchaInfo ? (
        <div
          data-testid="step-captcha-config-bar"
          className="mb-2 flex flex-col gap-2 rounded-md border border-purple-500/30 bg-purple-500/[0.04] p-2.5"
        >
          <div className="flex items-center gap-1.5 text-[11px] font-semibold text-purple-400">
            <ScanText className="h-3.5 w-3.5 text-purple-400" />
            <span>CAPTCHA 视觉 OCR 配置</span>
          </div>

          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            <div className="flex flex-col gap-1">
              <span className="text-[10px] text-fg-5">图片选择器（验证码）</span>
              <Input
                data-testid="step-captcha-image-input"
                className="h-7 border-border bg-bg-elev-2 font-mono text-[11px] text-fg-2"
                placeholder="img#captcha-img 或 canvas"
                value={captchaInfo.imageSelector}
                disabled={disabled || !canWrite}
                onChange={(e) => {
                  const updatedCode = JSON.stringify(
                    {
                      tool: "browser_solve_captcha",
                      arguments: {
                        image_selector: e.target.value,
                        input_selector: captchaInfo.inputSelector,
                        captcha_type: captchaInfo.captchaType,
                        force_uppercase: captchaInfo.forceUppercase,
                        max_retries: captchaInfo.maxRetries,
                        ...(captchaInfo.refreshTarget ? { refresh_target: captchaInfo.refreshTarget } : {}),
                      },
                    },
                    null,
                    2,
                  );
                  onFieldChange(step.id, "code", updatedCode);
                }}
              />
            </div>

            <div className="flex flex-col gap-1">
              <span className="text-[10px] text-fg-5">目标输入框</span>
              <Input
                data-testid="step-captcha-target-input"
                className="h-7 border-border bg-bg-elev-2 font-mono text-[11px] text-fg-2"
                placeholder="input#captcha-input"
                value={captchaInfo.inputSelector}
                disabled={disabled || !canWrite}
                onChange={(e) => {
                  const updatedCode = JSON.stringify(
                    {
                      tool: "browser_solve_captcha",
                      arguments: {
                        image_selector: captchaInfo.imageSelector,
                        input_selector: e.target.value,
                        captcha_type: captchaInfo.captchaType,
                        force_uppercase: captchaInfo.forceUppercase,
                        max_retries: captchaInfo.maxRetries,
                        ...(captchaInfo.refreshTarget ? { refresh_target: captchaInfo.refreshTarget } : {}),
                      },
                    },
                    null,
                    2,
                  );
                  onFieldChange(step.id, "code", updatedCode);
                }}
              />
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-purple-500/20 pt-1.5">
            <label className="flex cursor-pointer items-center gap-1.5 text-[11px] text-fg-3">
              <input
                type="checkbox"
                data-testid="step-captcha-force-uppercase"
                checked={captchaInfo.forceUppercase}
                disabled={disabled || !canWrite}
                onChange={(e) => {
                  const updatedCode = JSON.stringify(
                    {
                      tool: "browser_solve_captcha",
                      arguments: {
                        image_selector: captchaInfo.imageSelector,
                        input_selector: captchaInfo.inputSelector,
                        captcha_type: captchaInfo.captchaType,
                        force_uppercase: e.target.checked,
                        max_retries: captchaInfo.maxRetries,
                        ...(captchaInfo.refreshTarget ? { refresh_target: captchaInfo.refreshTarget } : {}),
                      },
                    },
                    null,
                    2,
                  );
                  onFieldChange(step.id, "code", updatedCode);
                }}
                className="rounded border-border text-accent focus:ring-accent"
              />
              <span>强制大写（例如 PRINGSEWU）</span>
            </label>

            <div className="flex items-center gap-3">
              <div className="flex items-center gap-1.5 text-[11px] text-fg-4">
                <span>类型：</span>
                <select
                  data-testid="step-captcha-type-select"
                  value={captchaInfo.captchaType}
                  disabled={disabled || !canWrite}
                  onChange={(e) => {
                    const updatedCode = JSON.stringify(
                      {
                        tool: "browser_solve_captcha",
                        arguments: {
                          image_selector: captchaInfo.imageSelector,
                          input_selector: captchaInfo.inputSelector,
                          captcha_type: e.target.value,
                          force_uppercase: captchaInfo.forceUppercase,
                          max_retries: captchaInfo.maxRetries,
                          ...(captchaInfo.refreshTarget ? { refresh_target: captchaInfo.refreshTarget } : {}),
                        },
                      },
                      null,
                      2,
                    );
                    onFieldChange(step.id, "code", updatedCode);
                  }}
                  className="h-6 rounded border border-border bg-bg-elev-2 px-1.5 font-mono text-[10.5px] text-fg-2"
                >
                  <option value="auto">自动（文本 / 清晰单词 / 算术）</option>
                  <option value="alphanumeric">字母数字文本</option>
                  <option value="math">算术运算（例如 7+5=12）</option>
                  <option value="numeric">仅数字</option>
                </select>
              </div>

              <div className="flex items-center gap-1.5 text-[11px] text-fg-4">
                <span>最大重试次数：</span>
                <select
                  data-testid="step-captcha-max-retries"
                  value={captchaInfo.maxRetries}
                  disabled={disabled || !canWrite}
                  onChange={(e) => {
                    const updatedCode = JSON.stringify(
                      {
                        tool: "browser_solve_captcha",
                        arguments: {
                          image_selector: captchaInfo.imageSelector,
                          input_selector: captchaInfo.inputSelector,
                          captcha_type: captchaInfo.captchaType,
                          force_uppercase: captchaInfo.forceUppercase,
                          max_retries: Number(e.target.value),
                          ...(captchaInfo.refreshTarget ? { refresh_target: captchaInfo.refreshTarget } : {}),
                        },
                      },
                      null,
                      2,
                    );
                    onFieldChange(step.id, "code", updatedCode);
                  }}
                  className="h-6 rounded border border-border bg-bg-elev-2 px-1.5 font-mono text-[10.5px] text-fg-2"
                >
                  <option value="1">1 次尝试</option>
                  <option value="2">2 次尝试</option>
                  <option value="3">3 次尝试</option>
                </select>
              </div>
            </div>
          </div>
        </div>
      ) : null}

      {/* 代码文本域 */}
      <div className="flex flex-col gap-1.5">
        <div className="flex items-start gap-2">
          <Code
            className={cn(
              "mt-1.5 h-3 w-3 shrink-0",
              hasError ? "text-red" : "text-fg-5",
            )}
            aria-hidden="true"
          />
          <div className="flex flex-1 flex-col gap-1">
            <textarea
              data-testid="step-code-input"
              className={cn(
                "w-full resize-y rounded-md border p-2",
                "font-mono text-[11px]",
                "focus:outline-none focus:ring-1",
                "disabled:cursor-not-allowed disabled:opacity-50",
                "min-h-[56px]",
                hasError
                  ? "border-red/70 bg-red/[0.06] text-fg-1 placeholder:text-red/60 focus:ring-red/50"
                  : "border-border bg-bg-code text-fg-3 placeholder:text-fg-5 focus:ring-accent/40",
              )}
              placeholder="// 可选：MCP 步骤代码"
              value={step.code ?? ""}
              disabled={disabled}
              onChange={(e) => {
                onFieldChange(step.id, "code", e.target.value);
              }}
            />
          </div>
        </div>
      </div>
    </li>
  );
}
