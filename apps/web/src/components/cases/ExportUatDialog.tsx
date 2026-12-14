import { FileDown, FileText, Loader2 } from "lucide-react";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import type { Locale } from "@/i18n";
import { exportUatDocument } from "@/lib/api-client";
import { cn } from "@/lib/utils";

export interface ExportUatDialogProps {
  projectId: string;
  /** 要纳入文档的内部用例 ID。 */
  selectedIds: string[];
  /** 种入文档标题字段。 */
  projectName: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

const LOCALES: { value: Locale; label: string; sub: string }[] = [
  { value: "zh", label: "ZH", sub: "简体中文" },
  { value: "en", label: "EN", sub: "English" },
];

/**
 * 从手工挑选的一组测试生成带品牌样式的 UAT 验收文档
 * 用例。该弹窗渲染一个小型「文档清单」—— 标题、语言
 * 选择，以及将被绑定进 PDF 的用例实时计数 —— 然后
 * 把渲染好的文件直接流式交给浏览器下载。
 *
 * ZERO 层级：纯服务端文档渲染，无 LLM，无能力门禁。
 */
export function ExportUatDialog({
  projectId,
  selectedIds,
  projectName,
  open,
  onOpenChange,
}: ExportUatDialogProps): React.ReactElement {
  const { t, i18n } = useTranslation();
  const [title, setTitle] = useState(projectName);
  const [pdfLanguage, setPdfLanguage] = useState<Locale | null>(null);
  const locale = pdfLanguage ?? (i18n.language.startsWith("zh") ? "zh" : "en");
  const [busy, setBusy] = useState(false);

  const count = selectedIds.length;
  const empty = count === 0;
  const trimmed = title.trim();

  // 每次对话框打开时都重新种入标题，使其始终反映
  // 当前项目（该组件由调用方持久渲染）。
  useEffect(() => {
    if (open) {
      setTitle(projectName);
    } else {
      setPdfLanguage(null);
    }
  }, [open, projectName]);

  const handleExport = async (): Promise<void> => {
    if (empty || busy) return;
    setBusy(true);
    try {
      const blob = await exportUatDocument(projectId, {
        case_ids: selectedIds,
        title: trimmed || projectName,
        locale,
      });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `uat-${projectId}.pdf`;
      a.click();
      URL.revokeObjectURL(url);
      toast.success(t("uat.success", { count }));
      onOpenChange(false);
    } catch {
      toast.error(t("uat.error"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent data-testid="export-uat-dialog" className="gap-0 overflow-hidden p-0">
        {/* accent 顶部细线 —— 「文件封印」式提示 */}
        <div className="h-[3px] w-full bg-gradient-to-r from-accent/70 via-accent to-accent/40" />

        <form
          className="flex flex-col gap-5 p-6"
          onSubmit={(e) => {
            e.preventDefault();
            void handleExport();
          }}
        >
          <DialogHeader>
            <div className="flex items-center gap-2.5">
              <span
                aria-hidden="true"
                className="flex h-8 w-8 items-center justify-center rounded-md border border-border bg-bg-elev-2 text-accent"
              >
                <FileText className="h-4 w-4" />
              </span>
              <DialogTitle className="text-[16px]">{t("uat.dialog")}</DialogTitle>
            </div>
            <DialogDescription>{t("uat.description")}</DialogDescription>
          </DialogHeader>

          {/* 选中用例清单 —— 发丝线上方的等宽计数 chip */}
          <div
            data-testid="export-uat-summary"
            className={cn(
              "flex items-center justify-between rounded-lg border border-border bg-bg-elev-1 px-3.5 py-3",
              empty && "border-amber/40",
            )}
          >
            <span className="text-[12px] text-fg-3">
              {empty ? t("uat.empty") : t("uat.summary")}
            </span>
            <span
              className={cn(
                "shrink-0 rounded-md px-2 py-0.5 font-mono text-[13px] tabular-nums",
                empty ? "bg-bg-elev-2 text-fg-5" : "bg-accent/10 text-accent",
              )}
            >
              {count}
            </span>
          </div>

          <div className="flex flex-col gap-1.5">
            <Label htmlFor="export-uat-title">{t("uat.title")}</Label>
            <Input
              id="export-uat-title"
              data-testid="export-uat-title"
              value={title}
              onChange={(e) => {
                setTitle(e.target.value);
              }}
              placeholder={projectName}
              autoComplete="off"
            />
          </div>

          <fieldset className="flex flex-col gap-1.5">
            <legend className="mb-1.5 text-sm font-medium leading-none text-fg-1">
              {t("uat.language")}
            </legend>
            <div
              role="radiogroup"
              aria-label={t("uat.language")}
              data-testid="export-uat-locale"
              className="grid grid-cols-2 gap-2"
            >
              {LOCALES.map((opt) => {
                const active = locale === opt.value;
                return (
                  <button
                    key={opt.value}
                    type="button"
                    role="radio"
                    aria-checked={active}
                    data-testid={`export-uat-locale-${opt.value}`}
                    onClick={() => {
                      setPdfLanguage(opt.value);
                    }}
                    className={cn(
                      "flex items-center gap-2.5 rounded-lg border px-3 py-2.5 text-left transition-colors",
                      "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/40",
                      active
                        ? "border-accent/50 bg-accent/[0.07]"
                        : "border-border bg-bg-elev-1 hover:bg-bg-elev-2",
                    )}
                  >
                    <span
                      className={cn(
                        "font-mono text-[13px] font-semibold",
                        active ? "text-accent" : "text-fg-3",
                      )}
                    >
                      {opt.label}
                    </span>
                    <span className="text-[11.5px] text-fg-4">{opt.sub}</span>
                  </button>
                );
              })}
            </div>
          </fieldset>

          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => {
                onOpenChange(false);
              }}
            >
              {t("uat.cancel")}
            </Button>
            <Button
              type="submit"
              size="sm"
              data-testid="export-uat-submit"
              disabled={empty || busy}
            >
              {busy ? (
                <>
                  <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                  {t("uat.exporting")}
                </>
              ) : (
                <>
                  <FileDown className="h-3.5 w-3.5" aria-hidden="true" />
                  {t("uat.export")}
                </>
              )}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
