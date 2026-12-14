import { cn } from "@/lib/utils";
import type { SourceKind } from "@/lib/test-case-format";

export interface SourcePillProps {
  source: SourceKind;
  className?: string;
}

const SOURCE_CLASSES: Record<SourceKind, string> = {
  MANUAL: "bg-bg-elev-2 text-fg-3 border-border",
  AI: "bg-violet/10 text-violet border-violet/20",
  MCP: "bg-blue/10 text-blue border-blue/20",
  IMPORT: "bg-amber/10 text-amber border-amber/20",
};

/**
 * 来源标签药丸（UI_SPEC § 4.4）。用在用例树行 + 执行详情中，以
 * 标示测试用例或步骤的来源。
 */
export function SourcePill({ source, className }: SourcePillProps): React.ReactElement {
  return (
    <span
      data-testid="source-pill"
      data-source={source}
      className={cn(
        "inline-flex items-center rounded-full border px-1.5 py-0.5 font-mono text-[10px] font-medium uppercase tracking-wide",
        SOURCE_CLASSES[source],
        className,
      )}
    >
      {source}
    </span>
  );
}
