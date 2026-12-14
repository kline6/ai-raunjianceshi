export type RunFeedbackMap = Record<string, string>;

const STORAGE_PREFIX = "divine:run-feedback:";
const memoryCache = new Map<string, RunFeedbackMap>();

function getStorageKey(runId: string): string {
  return `${STORAGE_PREFIX}${runId}`;
}

export function getRunFeedback(runId: string): RunFeedbackMap {
  if (typeof window === "undefined" || !window.sessionStorage) {
    return memoryCache.get(runId) ?? {};
  }
  try {
    const raw = window.sessionStorage.getItem(getStorageKey(runId));
    if (raw) {
      const parsed = JSON.parse(raw) as RunFeedbackMap;
      memoryCache.set(runId, parsed);
      return parsed;
    }
  } catch {
    // 下面回退到 memoryCache
  }
  return memoryCache.get(runId) ?? {};
}

export function setRunCaseFeedback(
  runId: string,
  caseId: string,
  feedback: string,
): RunFeedbackMap {
  const current = getRunFeedback(runId);
  const updated: RunFeedbackMap = { ...current, [caseId]: feedback };
  memoryCache.set(runId, updated);

  if (typeof window !== "undefined" && window.sessionStorage) {
    try {
      window.sessionStorage.setItem(getStorageKey(runId), JSON.stringify(updated));
    } catch {
      // 内存缓存作为有弹性的兜底
    }
  }
  return updated;
}

export function clearRunFeedback(runId: string): void {
  memoryCache.delete(runId);
  if (typeof window !== "undefined" && window.sessionStorage) {
    try {
      window.sessionStorage.removeItem(getStorageKey(runId));
    } catch {
      // 忽略
    }
  }
}
