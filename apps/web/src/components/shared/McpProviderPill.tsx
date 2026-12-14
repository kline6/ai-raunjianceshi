import { cn } from "@/lib/utils";

export type McpHealth = "healthy" | "degraded" | "down" | "unchecked";
export type McpTransport = "stdio" | "SSE" | "WS";

export interface McpProviderPillProps {
  provider: {
    name: string;
    health: McpHealth;
    transport: McpTransport;
  };
  className?: string;
}

const HEALTH_DOT: Record<McpHealth, string> = {
  healthy: "bg-success",
  degraded: "bg-amber",
  down: "bg-red",
  unchecked: "bg-fg-4",
};

/**
 * 展示 MCP 服务商名称、健康圆点与传输方式的紧凑药丸
 * 标签（UI_SPEC § 4.13）。用于步骤编辑器、集成卡片与
 * GenerateModal 第 3 步。
 */
export function McpProviderPill({
  provider,
  className,
}: McpProviderPillProps): React.ReactElement {
  return (
    <span
      data-testid="mcp-provider-pill"
      data-health={provider.health}
      className={cn(
        "inline-flex items-center gap-1.5 rounded-md border border-border bg-bg-elev-1 px-2 py-0.5 text-[12px]",
        className,
      )}
    >
      <span
        data-testid="mcp-provider-pill-dot"
        aria-hidden="true"
        title={provider.health}
        className={cn("inline-block h-1.5 w-1.5 shrink-0 rounded-full", HEALTH_DOT[provider.health])}
      />
      <span className="text-fg-1">{provider.name}</span>
      <span className="font-mono text-[11px] text-fg-4">{provider.transport}</span>
    </span>
  );
}
