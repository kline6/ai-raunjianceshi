import * as React from "react";
import { useState, useEffect, useRef, useMemo } from "react";
import {
  ArrowRight,
  Database,
  Eye,
  EyeOff,
  FileUp,
  FolderInput,
  KeyRound,
  Loader2,
  Paperclip,
  Save,
  Search,
  SlidersHorizontal,
  Sparkles,
  X,
} from "lucide-react";
import { toast } from "sonner";
import { useQueryClient } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover";
import { Input } from "@/components/ui/input";
import { Checkbox } from "@/components/ui/checkbox";
import { VariableBadge } from "@/components/shared/VariableBadge";
import { api } from "@/lib/api-client";
import { useTestCase } from "@/hooks/use-test-cases";
import { useResolvedVariables, type ResolvedVariableItem } from "@/hooks/use-variables";
import type { DraftStep } from "@/components/cases/StepEditor";
import {
  detectInputSteps,
  applyStepInputUpdate,
  deriveSemanticVarName,
  type DetectedInputType,
} from "@/lib/step-input-detector";
import { cn } from "@/lib/utils";

export interface QuickEditInputsDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  caseId: string;
  caseName?: string | undefined;
  suiteId?: string | null | undefined;
  datasetSchema?: string[] | undefined;
  datasetRows?: Array<{ id?: string; name?: string; enabled?: boolean; values?: Record<string, unknown> }> | undefined;
  steps?: DraftStep[] | undefined;
  onStepsUpdated?: ((steps: DraftStep[]) => void) | undefined;
  canWrite?: boolean | undefined;
}

interface AvailableVar {
  key: string;
  value?: string | null;
  scope: "dataset" | "suite" | "workspace" | "env" | "unbound";
  isSecret: boolean;
  description?: string | null;
  allRowValues?: Array<{ rowName: string; value: string }> | undefined;
}

function isSecretKey(key: string): boolean {
  const lower = key.toLowerCase();
  return (
    lower.includes("pass") ||
    lower.includes("secret") ||
    lower.includes("token") ||
    lower.includes("apikey") ||
    lower.includes("api_key") ||
    lower.includes("auth") ||
    lower.includes("pwd")
  );
}

function getTypeBadge(type: DetectedInputType) {
  switch (type) {
    case "password":
      return { label: "密码", color: "bg-red/10 text-red border-red/20" };
    case "upload":
      return { label: "上传", color: "bg-emerald-500/10 text-emerald-400 border-emerald-500/20" };
    case "select":
      return { label: "下拉选择", color: "bg-amber-500/10 text-amber-400 border-amber-500/20" };
    case "url":
      return { label: "URL", color: "bg-sky-500/10 text-sky-400 border-sky-500/20" };
    case "captcha":
      return { label: "验证码", color: "bg-purple-500/10 text-purple-400 border-purple-500/20" };
    default:
      return { label: "文本输入", color: "bg-fg-4/10 text-fg-3 border-border" };
  }
}

interface VariablePickerPopoverProps {
  stepId: string;
  onSelectVariable: (varKey: string) => void;
  availableVariables: AvailableVar[];
  disabled?: boolean;
}

function VariablePickerPopover({
  stepId,
  onSelectVariable,
  availableVariables,
  disabled = false,
}: VariablePickerPopoverProps) {
  const [open, setOpen] = useState(false);
  const [customKey, setCustomKey] = useState("");
  const [searchQuery, setSearchQuery] = useState("");

  const filteredVars = useMemo(() => {
    const q = searchQuery.trim();
    if (!q) return availableVariables;
    const regex = new RegExp(q.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "i");
    return availableVariables.filter((v) => regex.test(`${v.key} ${v.value ?? ""}`));
  }, [availableVariables, searchQuery]);

  const handleApplyCustom = () => {
    const clean = customKey.trim().replace(/^\{\{|\}\}$/g, "");
    if (!clean) return;
    onSelectVariable(clean);
    setCustomKey("");
    setOpen(false);
  };

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button
          type="button"
          size="xs"
          variant="outline"
          title="选择或绑定变量 {{variable_name}}"
          data-testid={`bind-var-btn-${stepId}`}
          disabled={disabled}
          className="h-8 px-2.5 font-mono text-[11px] text-purple-400 hover:text-purple-300 hover:bg-purple-500/10 border-border bg-bg-elev-2 shrink-0 gap-1"
        >
          <Sparkles className="h-3 w-3 text-purple-400" />
          {"{{x}}"}
        </Button>
      </PopoverTrigger>
      <PopoverContent
        align="end"
        className="w-80 p-3 bg-bg-elev-2 border-border shadow-xl space-y-3 z-50 text-fg-1"
      >
        <div className="flex items-center justify-between border-b border-border/60 pb-2">
          <div className="flex items-center gap-1.5 text-xs font-semibold text-fg-1">
            <KeyRound className="h-3.5 w-3.5 text-purple-400" />
            插入变量
          </div>
          <span className="text-[10.5px] text-fg-4 font-mono">
            可用 {availableVariables.length} 个
          </span>
        </div>

        {/* 自定义变量创建器 */}
        <div className="flex items-center gap-1.5">
          <Input
            value={customKey}
            onChange={(e) => setCustomKey(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                handleApplyCustom();
              }
            }}
            placeholder="自定义变量键…"
            data-testid={`custom-var-input-${stepId}`}
            className="h-7 text-xs bg-bg-elev-3 border-border font-mono placeholder:font-sans"
          />
          <Button
            type="button"
            size="xs"
            onClick={handleApplyCustom}
            disabled={!customKey.trim()}
            data-testid={`custom-var-apply-btn-${stepId}`}
            className="h-7 px-2 text-xs"
          >
            绑定
          </Button>
        </div>

        {/* 搜索已有项 */}
        {availableVariables.length > 3 ? (
          <Input
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            placeholder="搜索变量…"
            className="h-6 text-[11px] bg-bg-elev-1 border-border/80"
          />
        ) : null}

        {/* 已有变量列表 */}
        <div className="max-h-48 overflow-y-auto space-y-1.5 pt-1" data-testid={`variables-list-${stepId}`}>
          {filteredVars.length === 0 ? (
            <div className="text-center py-4 text-[11px] text-fg-4">
              {searchQuery ? "没有匹配的变量" : "暂无预定义变量"}
            </div>
          ) : (
            filteredVars.map((v) => (
              <button
                key={`${v.scope}-${v.key}`}
                type="button"
                data-testid={`var-item-${v.key}`}
                onClick={() => {
                  onSelectVariable(v.key);
                  setOpen(false);
                }}
                className="w-full text-left p-1.5 rounded hover:bg-bg-elev-3 border border-transparent hover:border-border transition-colors flex items-center justify-between gap-2 group cursor-pointer"
              >
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-1.5">
                    <span className="font-mono text-[11.5px] font-medium text-purple-300 truncate">
                      {`{{${v.key}}}`}
                    </span>
                    <span className="text-[9px] uppercase px-1 py-0.2 rounded border border-border/60 bg-bg-elev-1 text-fg-4">
                      {v.scope}
                    </span>
                    {v.allRowValues && v.allRowValues.length > 1 ? (
                      <span className="text-[9px] px-1 py-0.2 rounded bg-purple-500/20 text-purple-300 font-mono">
                        {v.allRowValues.length} 行
                      </span>
                    ) : null}
                  </div>
                  <div className="text-[10px] text-fg-4 truncate max-w-[200px]">
                    {v.isSecret ? "••••••••（密钥）" : v.value || "无值"}
                  </div>
                </div>
                <ArrowRight className="h-3 w-3 text-fg-5 group-hover:text-purple-400 shrink-0" />
              </button>
            ))
          )}
        </div>
      </PopoverContent>
    </Popover>
  );
}

export function QuickEditInputsDialog({
  open,
  onOpenChange,
  caseId,
  caseName,
  suiteId: propSuiteId,
  datasetSchema: propDatasetSchema,
  datasetRows: propDatasetRows,
  steps: propSteps,
  onStepsUpdated,
  canWrite = true,
}: QuickEditInputsDialogProps): React.ReactElement {
  const queryClient = useQueryClient();

  // 打开时始终拉取用例详情，确保 dataset_schema、dataset_rows 与 suite_id 始终已加载
  const { data: fetchedCase, isLoading: isFetchingCase } = useTestCase(
    open ? caseId : undefined,
  );

  const caseData = fetchedCase as unknown as {
    suite_id?: string | null;
    suiteId?: string | null;
    dataset_schema?: string[];
    datasetSchema?: string[];
    dataset_rows?: Array<{ id?: string; name?: string; enabled?: boolean; values?: Record<string, unknown> }>;
    datasetRows?: Array<{ id?: string; name?: string; enabled?: boolean; values?: Record<string, unknown> }>;
  } | undefined;

  const effectiveSuiteId = propSuiteId ?? caseData?.suite_id ?? caseData?.suiteId ?? null;
  const { data: resolvedVars = [] } = useResolvedVariables(effectiveSuiteId);

  const [workingSteps, setWorkingSteps] = useState<DraftStep[]>([]);
  const [editedValues, setEditedValues] = useState<Record<string, string>>({});
  const [editedFiles, setEditedFiles] = useState<Record<string, string[]>>({});
  const [revealedPasswords, setRevealedPasswords] = useState<Record<string, boolean>>({});
  const [searchFilter, setSearchFilter] = useState("");
  const [saveAsDdtRow, setSaveAsDdtRow] = useState(false);
  const [ddtRowName, setDdtRowName] = useState("");
  const [isSaving, setIsSaving] = useState(false);
  const [uploadingStepId, setUploadingStepId] = useState<string | null>(null);

  const fileInputRefs = useRef<Record<string, HTMLInputElement | null>>({});

  // 每当对话框打开或源数据变化时，同步内部工作步骤
  useEffect(() => {
    if (!open) return;

    let baseSteps: DraftStep[] = [];
    if (propSteps && propSteps.length > 0) {
      baseSteps = propSteps;
    } else if (fetchedCase?.steps) {
      baseSteps = fetchedCase.steps.map((s) => ({
        id: s.id,
        order: s.order,
        action: s.action,
        expected: s.expected,
        code: s.code ?? null,
        mcp_provider: s.mcp_provider,
        target_kind: s.target_kind,
      }));
    }

    setWorkingSteps(baseSteps);

    const initialValues: Record<string, string> = {};
    const initialFiles: Record<string, string[]> = {};
    const detected = detectInputSteps(baseSteps);
    for (const d of detected) {
      initialValues[d.stepId] = d.currentValue;
      if (d.files) {
        initialFiles[d.stepId] = d.files;
      }
    }

    setEditedValues(initialValues);
    setEditedFiles(initialFiles);
    setSaveAsDdtRow(false);
    setDdtRowName("");
    setSearchFilter("");
    setRevealedPasswords({});
  }, [open, propSteps, fetchedCase]);

  // 解析数据集行
  const parsedDatasetRows = useMemo(() => {
    let rawRows: Array<{ id?: string; name?: string; enabled?: boolean; values?: Record<string, unknown> }> =
      propDatasetRows ||
      caseData?.dataset_rows ||
      caseData?.datasetRows ||
      [];
    if (typeof rawRows === "string") {
      try {
        rawRows = JSON.parse(rawRows);
      } catch {
        rawRows = [];
      }
    }
    return Array.isArray(rawRows) ? rawRows : [];
  }, [propDatasetRows, caseData?.dataset_rows, caseData?.datasetRows]);

  const [selectedRowIndex, setSelectedRowIndex] = useState<number>(0);
  const hasInitializedRowRef = useRef(false);

  useEffect(() => {
    if (!open) {
      hasInitializedRowRef.current = false;
      return;
    }

    if (!hasInitializedRowRef.current && parsedDatasetRows.length > 0) {
      const defaultIdx = parsedDatasetRows.findIndex(
        (r) =>
          Boolean((r as { is_default?: boolean; isDefault?: boolean }).is_default) ||
          Boolean((r as { is_default?: boolean; isDefault?: boolean }).isDefault),
      );
      const firstEnabled = parsedDatasetRows.findIndex((r) => r.enabled !== false);
      setSelectedRowIndex(defaultIdx !== -1 ? defaultIdx : firstEnabled !== -1 ? firstEnabled : 0);
      hasInitializedRowRef.current = true;
    }
  }, [open, parsedDatasetRows]);

  // 分层变量解析
  const availableVariables = useMemo(() => {
    const map = new Map<string, AvailableVar>();

    // 1. 工作区 / 测试集变量
    const varsList = Array.isArray(resolvedVars)
      ? resolvedVars
      : Array.isArray((resolvedVars as unknown as { items?: unknown[] })?.items)
        ? (resolvedVars as unknown as { items: ResolvedVariableItem[] }).items
        : [];
    for (const rv of varsList) {
      map.set(rv.key, {
        key: rv.key,
        value: rv.value ?? null,
        scope: rv.sourceScope || "workspace",
        isSecret: rv.isSecret,
        description: rv.description ?? null,
      });
    }

    // 用于跨所有行获取某个变量键取值的辅助函数
    const buildAllRowValues = (k: string) => {
      if (parsedDatasetRows.length <= 1) return undefined;
      return parsedDatasetRows.map((r, idx) => ({
        rowName: r.name || `场景 #${idx + 1}`,
        value:
          r.values && r.values[k] !== undefined && r.values[k] !== null
            ? String(r.values[k])
            : "",
      }));
    };

    // 2. 用例数据集的行与 schema（激活/选中行的值）
    if (parsedDatasetRows.length > 0) {
      const activeRow =
        parsedDatasetRows[selectedRowIndex] ||
        parsedDatasetRows.find((r) => r.enabled !== false) ||
        parsedDatasetRows[0];
      if (activeRow && activeRow.values && typeof activeRow.values === "object") {
        for (const [k, v] of Object.entries(activeRow.values)) {
          map.set(k, {
            key: k,
            value: v !== undefined && v !== null ? String(v) : null,
            scope: "dataset",
            isSecret: isSecretKey(k),
            description: `用例数据集行 "${activeRow.name || `场景 #${selectedRowIndex + 1}`}"`,
            allRowValues: buildAllRowValues(k),
          });
        }
      }
    }

    let schemaCols: string[] =
      propDatasetSchema ||
      caseData?.dataset_schema ||
      caseData?.datasetSchema ||
      [];
    if (typeof schemaCols === "string") {
      try {
        schemaCols = JSON.parse(schemaCols);
      } catch {
        schemaCols = [];
      }
    }

    if (Array.isArray(schemaCols)) {
      const activeRow =
        parsedDatasetRows[selectedRowIndex] ||
        parsedDatasetRows.find((r) => r.enabled !== false) ||
        parsedDatasetRows[0];
      for (const col of schemaCols) {
        if (!map.has(col)) {
          map.set(col, {
            key: col,
            value: null,
            scope: "dataset",
            isSecret: isSecretKey(col),
            description: `用例数据集列（"${activeRow?.name || "当前行"}" 中为空）`,
            allRowValues: buildAllRowValues(col),
          });
        }
      }
    }

    return Array.from(map.values());
  }, [
    resolvedVars,
    parsedDatasetRows,
    selectedRowIndex,
    propDatasetSchema,
    caseData?.dataset_schema,
    caseData?.datasetSchema,
  ]);

  const variablesMap = useMemo(() => {
    const m = new Map<string, AvailableVar>();
    for (const v of availableVariables) {
      m.set(v.key, v);
    }
    return m;
  }, [availableVariables]);

  const detectedInputs = useMemo(() => {
    return detectInputSteps(workingSteps);
  }, [workingSteps]);

  const filteredInputs = useMemo(() => {
    const q = searchFilter.trim();
    if (!q) return detectedInputs;
    const regex = new RegExp(q.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "i");
    return detectedInputs.filter((item) => {
      const editedVal = editedValues[item.stepId] ?? "";
      return regex.test(
        `${item.order} ${item.label} ${item.selector} ${item.originalAction} ${editedVal}`,
      );
    });
  }, [detectedInputs, searchFilter, editedValues]);

  const modifiedCount = useMemo(() => {
    let count = 0;
    for (const item of detectedInputs) {
      const editedVal = editedValues[item.stepId];
      if (editedVal !== undefined && editedVal !== item.currentValue) {
        count++;
      }
    }
    return count;
  }, [detectedInputs, editedValues]);

  const handleValueChange = (stepId: string, val: string) => {
    setEditedValues((prev) => ({ ...prev, [stepId]: val }));
  };

  const handleToggleRevealPassword = (stepId: string) => {
    setRevealedPasswords((prev) => ({ ...prev, [stepId]: !prev[stepId] }));
  };

  const handleInsertVariable = (stepId: string, varKey: string) => {
    const cleanKey = varKey.replace(/^\{\{|\}\}$/g, "").trim();
    setEditedValues((prev) => ({ ...prev, [stepId]: `{{${cleanKey}}}` }));
  };

  const handleFileUpload = async (stepId: string, files: FileList | null) => {
    if (!files || files.length === 0) return;
    setUploadingStepId(stepId);

    try {
      const filesArray = Array.from(files);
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

      const uploadedPaths = res.data.fixturePaths;
      setEditedFiles((prev) => ({ ...prev, [stepId]: uploadedPaths }));
      setEditedValues((prev) => ({ ...prev, [stepId]: uploadedPaths.join(", ") }));

      toast.success(
        res.data.fileNames.length > 1
          ? `已成功附加 ${res.data.fileNames.length} 个文件。`
          : `已成功附加文件 '${res.data.fileNames[0]}'。`,
      );
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : "上传文件失败";
      toast.error(msg);
    } finally {
      setUploadingStepId(null);
      const inputRef = fileInputRefs.current[stepId];
      if (inputRef) inputRef.value = "";
    }
  };

  const handleSave = async () => {
    if (!canWrite) return;
    setIsSaving(true);

    try {
      // 1. 准备步骤与 DDT 数据集
      let updatedList = [...workingSteps];
      const rowValues: Record<string, string> = {};
      const schemaCols = new Set<string>();
      const existingSchema = caseData?.dataset_schema || caseData?.datasetSchema || [];
      const existingRows = parsedDatasetRows;

      if (saveAsDdtRow) {
        detectedInputs.forEach((inputItem) => {
          const rawVal = editedValues[inputItem.stepId] ?? inputItem.currentValue;
          let varKey = deriveSemanticVarName(
            { ...inputItem, currentValue: rawVal },
            Array.from(new Set([...existingSchema, ...schemaCols]))
          );
          if (schemaCols.has(varKey)) {
            varKey = `${varKey}_step_${inputItem.order}`;
          }
          schemaCols.add(varKey);
          rowValues[varKey] = rawVal;

          const stepIdx = updatedList.findIndex((s) => s.id === inputItem.stepId);
          if (stepIdx !== -1 && updatedList[stepIdx]) {
            const tag = `{{${varKey}}}`;
            updatedList[stepIdx] = applyStepInputUpdate(updatedList[stepIdx]!, tag);
          }
        });
      } else {
        for (const inputItem of detectedInputs) {
          const newVal = editedValues[inputItem.stepId] ?? inputItem.currentValue;
          const newFiles = editedFiles[inputItem.stepId];
          const stepIdx = updatedList.findIndex((s) => s.id === inputItem.stepId);
          if (stepIdx !== -1 && updatedList[stepIdx]) {
            updatedList[stepIdx] = applyStepInputUpdate(updatedList[stepIdx]!, newVal, newFiles);
          }
        }
      }

      // 2. 将步骤提交到服务端
      const payload = {
        steps: updatedList.map((s, idx) => ({
          action: s.action,
          expected: s.expected,
          code: s.code ?? null,
          mcpProvider: s.mcp_provider,
          targetKind: s.target_kind,
          order: idx + 1,
        })),
      };

      await api.patch(`/test-cases/${caseId}/steps`, payload);

      // 3. 持久化数据集行选择，或保存新的 DDT 场景
      if (saveAsDdtRow) {
        const updatedSchema = Array.from(new Set([...existingSchema, ...schemaCols]));
        const updatedExisting = existingRows.map((r) => ({
          ...r,
          is_default: false,
          isDefault: false,
        }));
        const newRow = {
          id: `row-${Date.now()}`,
          name: ddtRowName.trim() || `场景 ${existingRows.length + 1}`,
          enabled: true,
          is_default: true,
          isDefault: true,
          values: rowValues,
        };

        await api.patch(`/test-cases/${caseId}`, {
          datasetSchema: updatedSchema,
          datasetRows: [...updatedExisting, newRow],
        });
      } else if (parsedDatasetRows.length > 0) {
        const updatedRows = parsedDatasetRows.map((r, idx) => ({
          ...r,
          is_default: idx === selectedRowIndex,
          isDefault: idx === selectedRowIndex,
        }));
        await api.patch(`/test-cases/${caseId}`, {
          datasetRows: updatedRows,
        });
      }

      // 若有回调则通知调用方
      onStepsUpdated?.(updatedList);

      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["test-cases", caseId] }),
        queryClient.invalidateQueries({ queryKey: ["test-cases"] }),
      ]);

      toast.success(
        saveAsDdtRow
          ? "已保存输入并创建新的测试数据场景。"
          : "测试用例输入已更新。",
      );
      onOpenChange(false);
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : "保存输入失败";
      toast.error(msg);
    } finally {
      setIsSaving(false);
    }
  };

  const displayName = caseName || fetchedCase?.name || caseId;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        data-testid="quick-edit-inputs-dialog"
        className="max-h-[88vh] flex flex-col sm:max-w-3xl overflow-hidden p-0 border border-border bg-bg-elev-1 shadow-2xl"
      >
        <DialogHeader className="p-5 pb-3 border-b border-border bg-bg-elev-1 shrink-0">
          <div className="flex items-center gap-2.5 pr-10">
            <DialogTitle className="flex items-center gap-2 text-[15px] font-semibold text-fg-1">
              <SlidersHorizontal className="h-4 w-4 text-accent" />
              快速编辑输入
            </DialogTitle>
            <span className="rounded border border-border bg-bg-elev-2 px-2 py-0.5 font-mono text-[11px] font-normal text-fg-3">
              {caseId}
            </span>
          </div>
          <DialogDescription className="text-xs text-fg-4">
            检测并更新{" "}
            <span className="font-medium text-fg-2">{displayName}</span> 中的交互数据（文本、凭据、下拉框、上传），无需滚动
            全部步骤。
          </DialogDescription>
        </DialogHeader>

        {/* 主体内容 */}
        <div className="flex-1 overflow-y-auto p-5 space-y-4 bg-bg-base/70">
          {/* 识别到 >2 个步骤时的搜索 / 筛选头部 */}
          {detectedInputs.length > 2 ? (
            <div className="relative">
              <Search className="absolute left-2.5 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-fg-4" />
              <Input
                data-testid="filter-inputs-field"
                value={searchFilter}
                onChange={(e) => setSearchFilter(e.target.value)}
                placeholder="按选择器、步骤编号或值筛选输入项…"
                className="h-8 pl-8 pr-8 text-xs bg-bg-elev-2 border-border text-fg-1 placeholder:text-fg-4 focus-visible:border-accent/60"
              />
              {searchFilter ? (
                <button
                  type="button"
                  onClick={() => setSearchFilter("")}
                  className="absolute right-2.5 top-1/2 -translate-y-1/2 text-fg-4 hover:text-fg-2"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              ) : null}
            </div>
          ) : null}

          {/* 激活场景行选择器（存在多行 DDT 时） */}
          {parsedDatasetRows.length > 1 ? (
            <div
              data-testid="ddt-scenario-banner"
              className="flex flex-wrap items-center justify-between gap-2.5 px-3.5 py-2.5 rounded-lg border border-purple-500/30 bg-purple-500/[0.08]"
            >
              <div className="flex items-center gap-2.5 min-w-0">
                <Database className="h-4 w-4 text-purple-400 shrink-0" />
                <div className="flex flex-col min-w-0">
                  <div className="flex items-center gap-1.5 text-xs font-semibold text-fg-1">
                    <span>当前场景：</span>
                    <span className="text-purple-300 font-mono truncate max-w-[200px]">
                      {parsedDatasetRows[selectedRowIndex]?.name || `场景 #${selectedRowIndex + 1}`}
                    </span>
                  </div>
                  <span className="text-[10.5px] text-fg-4">
                    像 <code className="text-purple-300 font-mono">{"{{...}}"}</code> 这样的变量预览取自此场景
                  </span>
                </div>
              </div>
              <div className="flex items-center gap-2 shrink-0">
                <span className="text-[11px] text-fg-4 font-medium">切换行：</span>
                <select
                  data-testid="ddt-scenario-select"
                  value={selectedRowIndex}
                  onChange={(e) => setSelectedRowIndex(Number(e.target.value))}
                  className="h-7 text-xs bg-bg-elev-3 border border-border text-fg-1 rounded px-2 font-medium focus:outline-none focus:ring-1 focus:ring-purple-400 cursor-pointer"
                >
                  {parsedDatasetRows.map((r, idx) => (
                    <option key={r.id || idx} value={idx}>
                      {r.name || `场景 #${idx + 1}`}（第 {idx + 1} / {parsedDatasetRows.length} 行）
                    </option>
                  ))}
                </select>
              </div>
            </div>
          ) : null}

          {isFetchingCase && !workingSteps.length ? (
            <div className="flex flex-col items-center justify-center py-12 text-center text-fg-4">
              <Loader2 className="h-6 w-6 animate-spin text-accent mb-2" />
              <p className="text-xs">正在加载测试用例步骤…</p>
            </div>
          ) : detectedInputs.length === 0 ? (
            <div
              data-testid="no-inputs-detected"
              className="flex flex-col items-center justify-center py-12 text-center rounded-lg border border-dashed border-border bg-bg-elev-1/50 p-6"
            >
              <FolderInput className="h-8 w-8 text-fg-5 mb-2" />
              <h5 className="text-sm font-medium text-fg-2">未检测到可编辑的输入步骤</h5>
              <p className="text-xs text-fg-4 max-w-sm mt-1">
                包含输入（`browser_type`）、下拉选择、文件上传或页面跳转的步骤会
                自动出现在这里，便于快速编辑。
              </p>
            </div>
          ) : (
            <div className="space-y-3" data-testid="detected-inputs-list">
              <div className="flex items-center justify-between text-[11px] text-fg-4 px-1">
                <span>
                  显示 <strong className="text-fg-2">{filteredInputs.length}</strong> /{" "}
                  <strong className="text-fg-2">{detectedInputs.length}</strong> 个输入步骤

                </span>
                <span className="flex items-center gap-1">
                  <Sparkles className="h-3 w-3 text-purple-400" />
                  悬停变量徽标可预览原始值
                </span>
              </div>

              {filteredInputs.map((item) => {
                const badge = getTypeBadge(item.type);
                const isPassword = item.isPassword;
                const isRevealed = revealedPasswords[item.stepId];
                const currentVal = editedValues[item.stepId] ?? item.currentValue;
                const isUploading = uploadingStepId === item.stepId;
                const fileList = editedFiles[item.stepId] || item.files || [];

                // 在当前值中识别变量绑定
                const varMatches = Array.from(
                  currentVal.matchAll(/\{\{([a-zA-Z0-9_.-]+)\}\}/g),
                )
                  .map((m) => m[1])
                  .filter((k): k is string => Boolean(k));
                const hasVariable = varMatches.length > 0;

                return (
                  <div
                    key={item.stepId}
                    data-testid={`input-step-row-${item.stepId}`}
                    className={cn(
                      "rounded-lg border p-4 space-y-3 transition-all",
                      hasVariable
                        ? "border-purple-500/40 bg-purple-500/[0.04] shadow-[0_0_12px_rgba(168,85,247,0.06)]"
                        : "border-border bg-bg-elev-1 shadow-xs hover:border-border-strong",
                    )}
                  >
                    {/* 表头：步骤顺序、类型徽标、选择器标签 */}
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-2 min-w-0">
                        <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-bg-elev-2 font-mono text-[10.5px] font-medium text-fg-3 border border-border/40">
                          {item.order}
                        </span>
                        <span
                          className={cn(
                            "rounded border px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-wide",
                            badge.color,
                          )}
                        >
                          {badge.label}
                        </span>
                        <span
                          className="truncate text-[12px] font-medium text-fg-1"
                          title={item.selector}
                        >
                          {item.label}
                        </span>
                      </div>
                      <span className="shrink-0 text-[10.5px] text-fg-5 font-mono max-w-[150px] truncate" title={item.selector}>
                        {item.selector}
                      </span>
                    </div>

                    {/* 动作描述上下文 */}
                    <p className="text-[11px] text-fg-4 italic truncate">&ldquo;{item.originalAction}&rdquo;</p>

                    {/* 基于类型的智能输入控件 */}
                    {item.type === "upload" ? (
                      <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-border bg-bg-elev-2 p-2">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <Paperclip className="h-3.5 w-3.5 text-accent" />
                          {fileList.length > 0 ? (
                            fileList.map((fPath, i) => (
                              <span
                                key={`${fPath}-${i}`}
                                className="inline-flex items-center gap-1 rounded bg-bg-elev-3 px-2 py-0.5 font-mono text-[11px] text-fg-2 border border-border"
                                title={fPath}
                              >
                                {fPath.split("/").pop() || fPath}
                              </span>
                            ))
                          ) : (
                            <span className="text-[11px] italic text-fg-5">尚未附加文件</span>
                          )}
                        </div>

                        <div>
                          <input
                            ref={(el) => {
                              fileInputRefs.current[item.stepId] = el;
                            }}
                            type="file"
                            multiple
                            className="hidden"
                            data-testid={`upload-input-${item.stepId}`}
                            onChange={(e) => void handleFileUpload(item.stepId, e.target.files)}
                            disabled={!canWrite || isUploading}
                          />
                          <Button
                            type="button"
                            size="xs"
                            variant="outline"
                            data-testid={`change-files-btn-${item.stepId}`}
                            disabled={!canWrite || isUploading}
                            onClick={() => fileInputRefs.current[item.stepId]?.click()}
                            className="h-6 gap-1 text-[11px]"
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
                    ) : (
                      <div className="space-y-1.5">
                        <div className="flex items-center gap-2">
                          <div className="relative flex-1">
                            <Input
                              data-testid={`input-field-${item.stepId}`}
                              type={isPassword && !isRevealed ? "password" : "text"}
                              value={currentVal}
                              disabled={!canWrite}
                              onChange={(e) => handleValueChange(item.stepId, e.target.value)}
                              placeholder={
                                item.type === "url"
                                  ? "https://..."
                                  : isPassword
                                    ? "请输入密码"
                                    : "请输入值"
                              }
                              className={cn(
                                "h-8 text-[12.5px] bg-bg-elev-2 border-border text-fg-1 transition-all",
                                isPassword && "pr-8",
                                hasVariable &&
                                  "border-purple-500/50 bg-purple-500/[0.08] text-purple-200 focus-visible:border-purple-500 focus-visible:ring-purple-500/20 font-mono",
                              )}
                            />
                            {isPassword ? (
                              <button
                                type="button"
                                tabIndex={-1}
                                onClick={() => handleToggleRevealPassword(item.stepId)}
                                className="absolute right-2 top-1/2 -translate-y-1/2 text-fg-4 hover:text-fg-2 transition-colors cursor-pointer"
                                title={isRevealed ? "隐藏密码" : "显示密码"}
                                data-testid={`toggle-password-${item.stepId}`}
                              >
                                {isRevealed ? (
                                  <EyeOff className="h-3.5 w-3.5" />
                                ) : (
                                  <Eye className="h-3.5 w-3.5" />
                                )}
                              </button>
                            ) : null}
                          </div>

                          <VariablePickerPopover
                            stepId={item.stepId}
                            onSelectVariable={(varKey) => handleInsertVariable(item.stepId, varKey)}
                            availableVariables={availableVariables}
                            disabled={!canWrite}
                          />
                        </div>

                        {/* 带交互式悬停预览的变量徽标 */}
                        {hasVariable ? (
                          <div
                            className="flex flex-wrap items-center gap-1.5 pt-1 border-t border-border/30"
                            data-testid={`bound-variable-badges-${item.stepId}`}
                          >
                            <span className="text-[10px] font-semibold uppercase tracking-wider text-purple-400 select-none">
                              已绑定：
                            </span>
                            {varMatches.map((varKey) => {
                              const resolved = variablesMap.get(varKey);
                              const isSecret = resolved ? resolved.isSecret : isSecretKey(varKey);
                              const scope = resolved ? resolved.scope : "unbound";
                              const val = resolved?.value ?? null;
                              const desc =
                                resolved?.description ??
                                (scope === "unbound"
                                  ? "自定义变量占位符（尚未在测试数据、测试集或工作区中定义）"
                                  : null);
                              return (
                                <VariableBadge
                                  key={varKey}
                                  variableKey={varKey}
                                  scope={scope}
                                  value={val}
                                  isSecret={isSecret}
                                  description={desc}
                                  allRowValues={resolved?.allRowValues}
                                />
                              );
                            })}
                          </div>
                        ) : null}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}

          {/* 可选：保存为 DDT 场景行 */}
          {detectedInputs.length > 0 && canWrite ? (
            <div className="rounded-lg border border-accent/20 bg-accent/[0.03] p-3.5 space-y-2.5 bg-bg-elev-1">
              <div className="flex items-center space-x-2">
                <Checkbox
                  id="save-as-ddt"
                  data-testid="save-as-ddt-checkbox"
                  checked={saveAsDdtRow}
                  onCheckedChange={(checked) => setSaveAsDdtRow(Boolean(checked))}
                />
                <label
                  htmlFor="save-as-ddt"
                  className="text-xs font-medium text-fg-2 cursor-pointer select-none"
                >
                  保存为新的测试数据场景（DDT 行）
                </label>
              </div>

              {saveAsDdtRow ? (
                <div className="pl-6 space-y-2">
                  <Input
                    data-testid="ddt-row-name-input"
                    placeholder="场景名称（例如：无效登录、测试用户 #2）"
                    value={ddtRowName}
                    onChange={(e) => setDdtRowName(e.target.value)}
                    className="h-7 text-xs bg-bg-elev-2 border-border"
                  />
                  <div className="rounded border border-border/60 bg-bg-elev-2/40 p-2 space-y-1">
                    <p className="text-[10.5px] font-medium text-fg-3">
                      将绑定的语义变量列：
                    </p>
                    <div className="flex flex-wrap gap-1.5 pt-0.5">
                      {(() => {
                        const previewCols = new Set<string>();
                        const baseSchema = caseData?.dataset_schema || caseData?.datasetSchema || [];
                        return detectedInputs.map((item) => {
                          const currentVal = editedValues[item.stepId] ?? item.currentValue;
                          let varKey = deriveSemanticVarName(
                            { ...item, currentValue: currentVal },
                            Array.from(new Set([...baseSchema, ...previewCols]))
                          );
                          if (previewCols.has(varKey)) {
                            varKey = `${varKey}_step_${item.order}`;
                          }
                          previewCols.add(varKey);
                          return (
                            <span
                              key={item.stepId}
                              className="inline-flex items-center gap-1 rounded bg-purple-500/10 border border-purple-500/20 px-1.5 py-0.5 text-[10.5px] font-mono text-purple-300"
                            >
                              {item.label}: <strong className="text-accent">{`{{${varKey}}}`}</strong>
                            </span>
                          );
                        });
                      })()}
                    </div>
                  </div>
                  <p className="text-[11px] text-fg-4">
                    将在 <strong>测试数据</strong> 页新增一行，并把步骤绑定到这些语义变量。
                  </p>
                </div>
              ) : null}
            </div>
          ) : null}
        </div>

        <DialogFooter className="p-4 border-t border-border bg-bg-elev-1 shrink-0 flex items-center justify-between sm:justify-between">
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => onOpenChange(false)}
            disabled={isSaving}
          >
            取消
          </Button>

          <Button
            type="button"
            size="sm"
            data-testid="quick-edit-apply-btn"
            disabled={!canWrite || isSaving || detectedInputs.length === 0}
            onClick={() => void handleSave()}
            className="gap-1.5"
          >
            {isSaving ? (
              <>
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                应用中…
              </>
            ) : (
              <>
                <Save className="h-3.5 w-3.5" />
                {modifiedCount > 0
                  ? `应用修改（已改 ${modifiedCount} 项）`
                  : "应用修改"}
              </>
            )}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
