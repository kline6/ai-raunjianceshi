import { formatCost, formatTokens } from "@/components/shared/cost-format";
import { cn } from "@/lib/utils";

export interface CostChipProps {
  tokens: number;
  cost: number;
  currency?: string;
  provider?: string;
  toolCalls?: number;
  className?: string;
}

/**
 * 等宽药丸展示 token + 花费用量（UI_SPEC § 4.15）。调用方
 * 负责在 ZERO 层级隐藏该 chip（例如通过 `<Gated
 * feature="ai_conversation">`）；该组件不自行门禁，因此它
 * 可在任何关注成本的上下文中复用。
 *
 * 格式：`[provider · ]<tokens> tokens · <cost>[ · <toolCalls> tool calls]`。
 */
export function CostChip({
  tokens,
  cost,
  currency = "USD",
  provider,
  toolCalls,
  className,
}: CostChipProps): React.ReactElement {
  const parts: Array<string> = [];
  if (provider) parts.push(provider);
  parts.push(`${formatTokens(tokens)} tokens`);
  parts.push(formatCost(cost, currency));
  if (typeof toolCalls === "number") {
    parts.push(`${toolCalls.toString()} 次工具调用`);
  }

  return (
    <span
      data-testid="cost-chip"
      className={cn(
        "inline-flex items-center rounded-md border border-border bg-bg-elev-2 px-2 py-0.5 font-mono text-[11px] text-fg-3",
        className,
      )}
    >
      {parts.join(" · ")}
    </span>
  );
}
