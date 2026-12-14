import { Sparkles } from "lucide-react";
import type { ReactNode } from "react";

import { cn } from "@/lib/utils";

export type AgentConfidence = "High" | "Medium" | "Low";

export interface AgentInsightCalloutProps {
  title: string;
  body: ReactNode;
  confidence?: AgentConfidence | number;
  className?: string;
}

const CONFIDENCE_CLASSES: Record<AgentConfidence, string> = {
  High: "bg-success/10 text-success border-success/20",
  Medium: "bg-amber/10 text-amber border-amber/20",
  Low: "bg-red/10 text-red border-red/20",
};

/** 枚举值本身保持英文，只译展示标签。 */
const CONFIDENCE_LABELS: Record<AgentConfidence, string> = {
  High: "高",
  Medium: "中",
  Low: "低",
};

/**
 * 紫色调的卡片，用于在确定性内容旁行内展示 AI 注释
 * 内容（UI_SPEC § 4.8）。调用方负责用 `<Gated>` 包裹
 * 当外围上下文可能是 ZERO 层级时。
 */
export function AgentInsightCallout({
  title,
  body,
  confidence,
  className,
}: AgentInsightCalloutProps): React.ReactElement {
  return (
    <div
      data-testid="agent-insight"
      className={cn(
        "flex items-start gap-3 rounded-md border border-violet/20 bg-violet/10 p-3",
        className,
      )}
    >
      <Sparkles className="mt-0.5 h-4 w-4 shrink-0 text-violet" aria-hidden="true" />
      <div className="flex min-w-0 flex-1 flex-col gap-1">
        <div className="flex items-center justify-between gap-2">
          <div className="text-[12.5px] font-semibold text-fg-1">{title}</div>
          {confidence != null ? (
            <span
              data-testid="agent-insight-confidence"
              className={cn(
                "inline-flex shrink-0 items-center rounded-full border px-1.5 py-0.5 text-[10.5px] font-medium",
                typeof confidence === "number" ? "border-border text-fg-2" : CONFIDENCE_CLASSES[confidence],
              )}
            >
              {typeof confidence === "number" ? "置信度 " + new Intl.NumberFormat(undefined, { style: "percent", maximumFractionDigits: 2 }).format(confidence) : CONFIDENCE_LABELS[confidence]}
            </span>
          ) : null}
        </div>
        <div className="text-[12.5px] text-fg-3">{body}</div>
      </div>
    </div>
  );
}
