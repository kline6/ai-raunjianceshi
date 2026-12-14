/**
 * 供「接入 IDE」对话框使用的命令字符串，存放在组件文件之外，以便
 * 它们能被单元测试与导入，而不触发 react-refresh 的
 * 「只导出组件」规则。
 */
export const NPM_PKG = "@kline/divine-mcp";
export const SERVER_CMD = `npx -y ${NPM_PKG}`;
export const START_PROMPT = "Hey, generate and run tests for this project with Divine.";
export const KEY_PLACEHOLDER = "<your-api-key>";

/** 页签 id → 安装器的 `--client` 目标（与 npx 安装器一致）。 */
export const IDE_CLIENTS = {
  claude: "claude-code",
  cursor: "cursor",
  windsurf: "windsurf",
} as const;
export type IdeTab = keyof typeof IDE_CLIENTS;

export function apiUrl(): string {
  if (typeof window !== "undefined" && window.location?.origin) return window.location.origin;
  return "http://localhost:4000";
}

/** 一条命令安装：npx 安装器会替你写入 IDE 的 MCP 配置。 */
export function installCmd(client: string): string {
  return `npx -y ${NPM_PKG} install --client ${client}`;
}

export function claudeCmd(): string {
  return [
    "claude mcp add divine \\",
    `  --env DIVINE_API_KEY=${KEY_PLACEHOLDER} \\`,
    `  --env DIVINE_API_URL=${apiUrl()} \\`,
    `  -- npx -y ${NPM_PKG}`,
  ].join("\n");
}

export function mcpJson(): string {
  return `{
  "mcpServers": {
    "divine": {
      "command": "npx",
      "args": ["-y", "${NPM_PKG}"],
      "env": {
        "DIVINE_API_KEY": "${KEY_PLACEHOLDER}",
        "DIVINE_API_URL": "${apiUrl()}"
      }
    }
  }
}`;
}
