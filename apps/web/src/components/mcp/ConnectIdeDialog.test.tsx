import { describe, expect, it } from "vitest";

import {
  IDE_CLIENTS,
  claudeCmd,
  installCmd,
  mcpJson,
} from "@/components/mcp/connect-ide-commands";

describe("ConnectIdeDialog commands", () => {
  it("uses the npx package, not the stale python entry point", () => {
    expect(claudeCmd()).toContain("npx -y @kline/divine-mcp");
    expect(claudeCmd()).not.toContain("python -m divine_lifecycle.mcp_server");

    const json = mcpJson();
    expect(json).toContain('"command": "npx"');
    expect(json).toContain('"@kline/divine-mcp"');
    expect(json).not.toContain("divine_lifecycle.mcp_server");
  });

  it("generates per-IDE installer commands with the right --client target", () => {
    expect(installCmd(IDE_CLIENTS.claude)).toBe(
      "npx -y @kline/divine-mcp install --client claude-code",
    );
    expect(installCmd(IDE_CLIENTS.cursor)).toBe(
      "npx -y @kline/divine-mcp install --client cursor",
    );
    expect(installCmd(IDE_CLIENTS.windsurf)).toBe(
      "npx -y @kline/divine-mcp install --client windsurf",
    );
  });
});
