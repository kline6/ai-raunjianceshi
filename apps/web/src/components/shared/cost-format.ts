/**
 * 由 {@link CostChip} 与任何未来消费者共用的数字格式化函数，
 * 需要展示 LLM token/成本用量。放在 `CostChip.tsx` 之外，以便这个
 * 组件文件保持只含组件（react-refresh 规则）。
 */

/**
 * 用单个小数位的 "k"/"M" 后缀格式化超过 1k 的 token 数。
 * `formatTokens(1000)` → `"1.0k"`，`formatTokens(4234)` → `"4.2k"`。
 */
export function formatTokens(tokens: number): string {
  if (!Number.isFinite(tokens) || tokens < 0) return "0";
  if (tokens >= 1_000_000) {
    return `${(tokens / 1_000_000).toFixed(1)}M`;
  }
  if (tokens >= 1000) {
    return `${(tokens / 1000).toFixed(1)}k`;
  }
  return tokens.toString();
}

/**
 * 把数值花费格式化为货币字符串。默认 USD，保留两位
 * $1 以上金额保留两位小数，1¢ 到 $1 之间保留三位，四位小数
 * 用于不足一美分的金额（对每次调用的成本预览有用）。
 */
export function formatCost(cost: number, currency = "USD"): string {
  const symbol = currency === "USD" ? "$" : `${currency} `;
  if (!Number.isFinite(cost) || cost < 0) return `${symbol}0.00`;
  if (cost < 0.01) return `${symbol}${cost.toFixed(4)}`;
  if (cost < 1) return `${symbol}${cost.toFixed(3)}`;
  return `${symbol}${cost.toFixed(2)}`;
}
