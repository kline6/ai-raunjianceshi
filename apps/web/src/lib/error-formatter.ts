/**
 * 用于清洗并归类 MCP 与执行器错误消息、以便面向用户展示的工具函数。
 */

export interface ErrorClassification {
  isEnvironmentError: boolean;
  title: string;
  hint: string;
}

const INFRA_PATTERNS = [
  {
    regex: /browser is already in use/i,
    title: "Browser Profile Locked",
    hint: "Another process is holding the browser profile lock. Running in isolated mode or restarting the runner resolves this.",
  },
  {
    regex: /target (?:page, context or )?browser has been closed|target closed/i,
    title: "Browser Target Disconnected",
    hint: "The browser window or tab unexpectedly closed during test execution.",
  },
  {
    regex: /connection refused|econnrefused/i,
    title: "Service Connection Refused",
    hint: "The target service or MCP provider is offline or unreachable on the configured port.",
  },
  {
    regex: /auto-disabled \(down past threshold\)/i,
    title: "MCP Provider Auto-Disabled",
    hint: "The provider health monitor detected persistent downtime and temporarily unrouted calls.",
  },
  {
    regex: /mcp_tool_timeout/i,
    title: "MCP Execution Timeout",
    hint: "The MCP tool call exceeded its operational timeout budget.",
  },
];

/**
 * 从错误消息中剥离原始 markdown 残留、重复前缀，以及机器本地路径。
 */
export function cleanErrorMessage(raw: string | null | undefined): string {
  if (!raw) return "";

  let msg = raw.trim();

  // 剥掉 MCP_TOOL_FAILED: 或 MCP_TOOL_ERROR: 这类信封前缀
  msg = msg.replace(/^(?:MCP_TOOL_(?:FAILED|ERROR):\s*)+/gi, "");

  // 剥掉 ### Error 这类 markdown 标题
  msg = msg.replace(/^#+\s*Error\s*/gi, "");

  // 剥掉多余的 "Error: " 前缀
  msg = msg.replace(/^Error:\s*/gi, "");

  // 匿名化/缩短嘈杂的本地缓存目录路径
  // 例如 /Users/.../Library/Caches/ms-playwright-mcp/mcp-chrome-for-testing-...
  msg = msg.replace(
    /(?:\/[a-zA-Z0-9._-]+)+\/Library\/Caches\/[a-zA-Z0-9._\/-]+/g,
    "[browser cache]",
  );

  return msg.trim();
}

/**
 * 把错误消息归类为环境/基础设施故障，或测试断言失败。
 */
export function classifyError(raw: string | null | undefined): ErrorClassification {
  if (!raw) {
    return {
      isEnvironmentError: false,
      title: "Error",
      hint: "",
    };
  }

  const cleaned = cleanErrorMessage(raw);
  for (const pat of INFRA_PATTERNS) {
    if (pat.regex.test(raw) || pat.regex.test(cleaned)) {
      return {
        isEnvironmentError: true,
        title: pat.title,
        hint: pat.hint,
      };
    }
  }

  return {
    isEnvironmentError: false,
    title: "Test Step Failed",
    hint: "",
  };
}
