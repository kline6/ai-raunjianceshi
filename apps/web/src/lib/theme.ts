/** 与 index.html 的首屏脚本保持一致。只有明确选过深色才使用深色。 */
export type Theme = "dark" | "light";

const STORAGE_KEY = "divine.theme";
const THEME_EVENT = "divine:theme-change";

export function getTheme(): Theme {
  try {
    return globalThis.localStorage?.getItem(STORAGE_KEY) === "dark" ? "dark" : "light";
  } catch {
    return "light";
  }
}

/** 通知组件等需要跟随正在显示的主题，不能依赖可能被浏览器禁用的存储。 */
export function getAppliedTheme(): Theme {
  return document.documentElement.classList.contains("dark") ? "dark" : "light";
}

export function subscribeTheme(onChange: () => void): () => void {
  document.addEventListener(THEME_EVENT, onChange);
  return () => document.removeEventListener(THEME_EVENT, onChange);
}

export function applyTheme(theme: Theme): void {
  if (typeof document === "undefined") return;
  const root = document.documentElement;
  root.classList.toggle("dark", theme === "dark");
  root.classList.toggle("light", theme === "light");
  const meta = document.querySelector<HTMLMetaElement>('meta[name="theme-color"]');
  if (meta) meta.content = theme === "dark" ? "#0d1225" : "#f0f3fd";
  document.dispatchEvent(new Event(THEME_EVENT));
}

export function setTheme(theme: Theme): void {
  applyTheme(theme);
  try {
    globalThis.localStorage?.setItem(STORAGE_KEY, theme);
  } catch {
    // 存储被禁用时仍允许在当前页面切换。
  }
}
