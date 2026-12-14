import { Sparkles } from "lucide-react";

import { StatusBadge } from "@/components/shared/StatusBadge";
import type { components } from "@/lib/api-types";
import { outcomeToBadge } from "@/lib/badge-maps";
import type { DerivedStep, StepType } from "@/lib/test-case-format";
import { stepTypeLabel } from "@/lib/test-case-format";
import { cn } from "@/lib/utils";

type StepOutcome = components["schemas"]["StepOutcome"];

const TYPE_BADGE: Record<StepType, string> = {
  navigation: "bg-blue/10 text-blue border-blue/20",
  action: "bg-bg-elev-2 text-fg-3 border-border",
  assertion: "bg-accent/10 text-accent border-accent/20",
  wait: "bg-amber/10 text-amber border-amber/20",
  api: "bg-violet/10 text-violet border-violet/20",
};

export interface StepListProps {
  steps: DerivedStep[];
  /** 当因为用例没有步骤而合成步骤时为 true。 */
  isFallback?: boolean;
  /** 每步的执行结果，按 1 起的步骤顺序为键（来自最近一次执行）。 */
  outcomeByOrder?: Map<number, StepOutcome>;
  /** 每步的累计起始偏移（毫秒），按 1 起的顺序为键。 */
  offsetByOrder?: Map<number, number>;
  selectedOrder?: number | null;
  onSelectStep?: (order: number) => void;
}

/** 证据时间轴中步骤起始偏移的 mm:ss.d 标签。 */
function formatOffset(ms: number): string {
  const totalSec = ms / 1000;
  const m = Math.floor(totalSec / 60);
  const s = Math.floor(totalSec % 60);
  const d = Math.floor((totalSec % 1) * 10);
  return `${m.toString().padStart(2, "0")}:${s.toString().padStart(2, "0")}.${d.toString()}`;
}

/**
 * 用例步骤的 QA 可读列表。每个步骤展示类型徽标、
 * 指令、预期结果，以及（存在执行时）其结果。绝不
 * 渲染出裸的 TC id 或空步骤 —— 父级保证存在一个非空
 * 列表（真实或回退）。
 */
export function StepList({
  steps,
  isFallback = false,
  outcomeByOrder,
  offsetByOrder,
  selectedOrder,
  onSelectStep,
}: StepListProps): React.ReactElement {
  return (
    <div className="flex flex-col gap-2" data-testid="case-step-list">
      {isFallback ? (
        <div
          className="flex items-center gap-2 rounded-md border border-amber/20 bg-amber/[0.06] px-3 py-2 text-[11.5px] text-amber"
          data-testid="step-fallback-note"
        >
          <Sparkles className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          生成的兜底步骤 —— 该用例尚未提供真实的 MCP 步骤。
        </div>
      ) : null}

      <ol className="flex flex-col gap-2">
        {steps.map((step) => {
          const outcome = outcomeByOrder?.get(step.order);
          const offset = offsetByOrder?.get(step.order);
          const selectable = Boolean(onSelectStep);
          const selected = selectedOrder === step.order;
          return (
            <li key={step.id}>
              <button
                type="button"
                data-testid="case-step"
                data-step-order={step.order}
                data-step-type={step.type}
                data-selected={selected ? "true" : undefined}
                disabled={!selectable}
                onClick={selectable ? () => onSelectStep?.(step.order) : undefined}
                className={cn(
                  "w-full rounded-md border border-border bg-bg-elev-1 p-3 text-left",
                  selectable && "transition-colors hover:bg-bg-elev-2",
                  selected && "border-accent/40 bg-accent/[0.06]",
                  !selectable && "cursor-default",
                )}
              >
                <div className="flex items-center gap-2">
                  <span className="font-mono text-[11px] text-fg-4">步骤 {step.order}</span>
                  {offset !== undefined ? (
                    <span
                      className="font-mono text-[10.5px] text-fg-5 tabular-nums"
                      data-testid="case-step-offset"
                    >
                      {formatOffset(offset)}
                    </span>
                  ) : null}
                  <span className="min-w-0 flex-1 truncate text-[12.5px] font-medium text-fg-1">
                    {step.title}
                  </span>
                  <span
                    className={cn(
                      "shrink-0 rounded-full border px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-wide",
                      TYPE_BADGE[step.type],
                    )}
                    data-testid="case-step-type"
                  >
                    {stepTypeLabel(step.type)}
                  </span>
                  {outcome ? (
                    <StatusBadge status={outcomeToBadge(outcome)} label={outcome} />
                  ) : null}
                </div>

                <dl className="mt-2 grid grid-cols-1 gap-1.5 text-[12px] sm:grid-cols-[84px_1fr]">
                  <dt className="text-[10.5px] uppercase tracking-wide text-fg-5">指令</dt>
                  <dd className="text-fg-2">{step.instruction}</dd>
                  <dt className="text-[10.5px] uppercase tracking-wide text-fg-5">预期</dt>
                  <dd className="text-fg-3">{step.expected}</dd>
                </dl>
              </button>
            </li>
          );
        })}
      </ol>
    </div>
  );
}
