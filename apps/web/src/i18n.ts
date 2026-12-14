import i18n from "i18next";
import { initReactI18next } from "react-i18next";

import en from "./locales/en.json";
import zh from "./locales/zh.json";

/**
 * i18n 脚手架（Task 12）。M1b 在 9 个只读页面上先铺标题级翻译，把链路打通；
 * 完整文案抽取在 M4 随顶栏语言切换器一起落地。
 *
 * 资源是扁平 JSON 词典，键形如 `<screen>.title`（不是嵌套命名空间），
 * 新增文案直接追加即可，不用改代码。按 CLAUDE.md § 3.4，界面文案优先中文：
 * 浏览器语言是 `zh*` 时默认中文，否则退到英文；组件里不允许硬编码文案。
 */
export type Locale = "en" | "zh";

const STORAGE_KEY = "divine.locale";

function prefersChinese(): boolean {
  try {
    if (typeof navigator !== "undefined" && typeof navigator.language === "string") {
      return navigator.language.toLowerCase().startsWith("zh");
    }
  } catch {
    // navigator 不可访问
  }
  return false;
}

function initialLocale(): Locale {
  try {
    if (typeof localStorage !== "undefined" && typeof localStorage.getItem === "function") {
      const stored = localStorage.getItem(STORAGE_KEY);
      if (stored === "en" || stored === "zh") return stored;
    }
  } catch {
    // localStorage 不可访问或无权限
  }
  return prefersChinese() ? "zh" : "en";
}

void i18n.use(initReactI18next).init({
  resources: {
    en: { translation: en },
    zh: { translation: zh },
  },
  lng: initialLocale(),
  fallbackLng: "en",
  interpolation: { escapeValue: false },
});

/**
 * 切换当前语言（M4-12）并写入 localStorage，刷新后仍然生效。
 */
export async function setLocale(locale: Locale): Promise<void> {
  if (typeof localStorage !== "undefined") {
    localStorage.setItem(STORAGE_KEY, locale);
  }
  await i18n.changeLanguage(locale);
}

export default i18n;
