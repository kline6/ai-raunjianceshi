export function safeSourceUrl(value: string | null | undefined): string | undefined {
  if (!value || value.length > 500 || !/^https?:\/\//i.test(value)) return undefined;
  try {
    const url = new URL(value);
    if (url.username || url.password) return undefined;
    return url.href;
  } catch {
    return undefined;
  }
}
