import { AlertCircle, AlertTriangle } from "lucide-react";
import type { ReactElement } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

interface RunInterruptedBannerProps {
  status?: string | undefined;
  errorMessage?: string | null | undefined;
  onResume?: (() => void) | undefined;
  resumeDisabled: boolean;
}

export function RunInterruptedBanner({
  status,
  errorMessage,
  onResume,
  resumeDisabled,
}: RunInterruptedBannerProps): ReactElement | null {
  const { t } = useTranslation();
  const interrupted = status === "INTERRUPTED";
  if (!interrupted && status !== "ERROR" && !errorMessage) return null;

  const Icon = interrupted ? AlertCircle : AlertTriangle;
  return (
    <div
      role="alert"
      data-testid="run-interrupted-banner"
      className={cn(
        "flex flex-col gap-2 rounded-md border px-3 py-2.5 text-[12px] sm:flex-row sm:items-center sm:justify-between",
        interrupted ? "border-amber-500/30 bg-amber-500/10 text-amber-500" : "border-red/30 bg-red/10 text-red",
      )}
    >
      <div className="flex min-w-0 items-start gap-2.5">
        <Icon className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
        <div className="flex min-w-0 flex-col gap-0.5">
          <strong className="font-semibold">{t(interrupted ? "runs.interrupted" : "runs.error")}</strong>
          <span className={cn("break-words", errorMessage && "font-mono text-[11px]")}>
            {errorMessage || t(interrupted ? "runs.interruptedHint" : "runs.errorHint")}
          </span>
        </div>
      </div>
      {interrupted && onResume ? (
        <Button
          type="button"
          size="sm"
          variant="outline"
          disabled={resumeDisabled}
          className="shrink-0 border-amber-500/40 text-amber-500 hover:bg-amber-500/20"
          onClick={onResume}
        >
          {t("runs.resume")}
        </Button>
      ) : null}
    </div>
  );
}
