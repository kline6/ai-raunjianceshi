import { AlertTriangle, Loader2, Play } from "lucide-react";
import * as React from "react";
import { useState } from "react";

import { ExecutionSettingsPanel } from "@/components/runs/ExecutionSettingsPanel";
import {
  extractExecutionConfig,
  loadSavedExecutionSettings,
  normalizeExecutionSettings,
  saveExecutionSettings,
  type ExecutionSettings,
} from "@/components/runs/execution-settings";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import type { PlaywrightConfigInput } from "@/hooks/use-runs";

export interface ConfirmBulkRunDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  count: number;
  caseTitle?: string | undefined;
  onConfirm: (config?: PlaywrightConfigInput) => void;
  isPending: boolean;
  initialSettings?: (PlaywrightConfigInput & { highlight_steps?: boolean }) | null;
}

/**
 * 从 BulkActionBar 批量执行所选测试用例的确认对话框。
 *
 * 确认用户意图，说明这是顺序执行，并提供非侵入式的
 * 执行设置（无头模式、截图采集与步骤元素高亮）
 * 它们默认折叠以实现零摩擦。
 */
export function ConfirmBulkRunDialog({
  open,
  onOpenChange,
  count,
  caseTitle,
  onConfirm,
  isPending,
  initialSettings,
}: ConfirmBulkRunDialogProps): React.ReactElement {
  const [executionSettings, setExecutionSettings] = useState<ExecutionSettings>(() =>
    initialSettings ? normalizeExecutionSettings(initialSettings) : loadSavedExecutionSettings(),
  );

  const handleSubmit = (): void => {
    saveExecutionSettings(executionSettings);
    onConfirm(extractExecutionConfig(executionSettings));
  };



  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent data-testid="bulk-run-confirm-dialog" className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Play className="h-4 w-4 fill-current text-accent" aria-hidden="true" />
            {count === 1 && caseTitle
              ? `运行「${caseTitle}」？`
              : `运行所选的 ${count} 条测试用例？`}
          </DialogTitle>
          <DialogDescription>
            {count === 1 && caseTitle
              ? `即将为「${caseTitle}」启动一次自动化测试执行。`
              : `即将为所选的 ${count} 条测试用例启动一次自动化测试执行。`}
          </DialogDescription>
        </DialogHeader>

        <div className="flex flex-col gap-3 py-1">
          <div
            data-testid="bulk-run-warning"
            className="flex items-start gap-3 rounded-md border border-amber/30 bg-amber/10 p-3 text-[12.5px] text-fg-2"
          >
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber" aria-hidden="true" />
            <div className="flex flex-col gap-1">
              <span className="font-medium text-fg-1">本地资源与执行提示</span>
              <p className="leading-relaxed text-fg-3">
                自动化测试会启动浏览器会话，消耗 CPU 与内存。在本地模式下，
                测试用例会<strong className="font-medium text-fg-2">顺序执行</strong>，
                选择较多时可能需要数分钟。
              </p>
            </div>
          </div>

          <div className="flex items-center justify-between rounded-md border border-border bg-bg-elev-1 px-3 py-2 text-[12px]">
            <span className="text-fg-3">已选用例</span>
            <span
              className="max-w-[240px] truncate font-mono font-medium text-fg-1"
              title={caseTitle ?? undefined}
            >
              {count === 1 && caseTitle ? caseTitle : count}
            </span>
          </div>

          {/* 可折叠的执行设置 */}
          <ExecutionSettingsPanel
            value={executionSettings}
            onChange={setExecutionSettings}
          />
        </div>

        <DialogFooter className="gap-2 sm:gap-0">
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => onOpenChange(false)}
            disabled={isPending}
            data-testid="bulk-run-confirm-cancel"
          >
            取消
          </Button>
          <Button
            type="button"
            size="sm"
            onClick={handleSubmit}
            disabled={isPending}
            data-testid="bulk-run-confirm-submit"
            className="gap-1.5"
          >
            {isPending ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
            ) : (
              <Play className="h-3.5 w-3.5 fill-current" aria-hidden="true" />
            )}
            {isPending ? "正在启动…" : `运行 ${count} 个用例`}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
