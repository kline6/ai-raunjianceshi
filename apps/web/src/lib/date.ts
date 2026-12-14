import { format, formatDistanceToNow } from "date-fns";

/**
 * 把 ISO 日期时间字符串、Date 对象或时间戳安全解析为 JavaScript 的 Date。
 *
 * ECMA-262 规定，不带时区偏移的 ISO-8601 字符串（例如 "2026-09-10T10:00:00"）
 * 会被浏览器按本地时间解析。当后端给出不带显式 "Z" 标记的 UTC 时间戳时，
 * 非 UTC 时区（例如 UTC+7）的浏览器会把它误当成当地时间，
 * 导致 formatDistanceToNow 之类的相对时间计算出现偏移（Issue #176）。
 *
 * parseUtcDate 保证不带时区信息的日期时间字符串始终按 UTC 处理。
 */
export function parseUtcDate(value: string | Date | null | undefined): Date | null {
  if (value === null || value === undefined) {
    return null;
  }

  if (value instanceof Date) {
    return isNaN(value.getTime()) ? null : value;
  }

  if (typeof value !== "string") {
    return null;
  }

  const trimmed = value.trim();
  if (!trimmed) {
    return null;
  }

  // 检查字符串是否含时间部分（T，或空格后跟 HH:mm）
  const hasTime = trimmed.includes("T") || /\s\d{1,2}:\d{2}/.test(trimmed);
  // 检查字符串是否已带时区标识（Z，或 +HH:MM / -HH:MM 偏移）
  const hasOffset = /([zZ]|[+-]\d{2}(:?\d{2})?)$/.test(trimmed);

  let normalized = trimmed;
  if (hasTime && !hasOffset) {
    normalized = trimmed.replace(" ", "T") + "Z";
  }

  const parsed = new Date(normalized);
  return isNaN(parsed.getTime()) ? null : parsed;
}

/**
 * 按用户的语言与时区，把时间戳格式化成易读的本地化字符串。
 * 值为 null、undefined 或无法解析时返回 fallback（默认 "—"）。
 */
export function formatTimestamp(
  value: string | Date | null | undefined,
  fallback = "—",
): string {
  const d = parseUtcDate(value);
  if (!d) {
    return fallback;
  }
  return d.toLocaleString();
}

/**
 * 把时间戳格式化成简洁的标准格式："MMM d, yyyy · HH:mm:ss"（例如 "Sep 15, 2026 · 13:30:25"）。
 * 值为 null、undefined 或无法解析时返回 fallback（默认 "—"）。
 */
export function formatFriendlyTimestamp(
  value: string | Date | null | undefined,
  fallback = "—",
): string {
  const d = parseUtcDate(value);
  if (!d) {
    return fallback;
  }
  return format(d, "MMM d, yyyy · HH:mm:ss");
}

/**
 * 返回人可读的相对时间字符串（例如 "less than a minute ago"、"5 minutes ago"）。
 * 通过 parseUtcDate 归一化，正确处理不带时区的 UTC 时间戳。
 */
export function formatRelativeTime(
  value: string | Date | null | undefined,
  options: { addSuffix?: boolean; fallback?: string } = { addSuffix: true },
): string {
  const d = parseUtcDate(value);
  if (!d) {
    return options.fallback ?? "—";
  }
  return formatDistanceToNow(d, {
    addSuffix: options.addSuffix ?? true,
  });
}
