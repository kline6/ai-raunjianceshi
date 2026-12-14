import { Languages } from "lucide-react";
import { useTranslation } from "react-i18next";

import { setLocale, type Locale } from "@/i18n";

const LOCALES: { value: Locale; label: string }[] = [
  { value: "zh", label: "中文" },
  { value: "en", label: "EN" },
];

/**
 * 顶栏语言切换器（M4-12）。在中文和英文之间切换，并通过 {@link setLocale}
 * 写入 localStorage，刷新后仍然生效。切换会重渲染所有 `useTranslation` 消费者。
 */
export function LanguageSwitcher(): React.ReactElement {
  const { i18n } = useTranslation();
  const current = (i18n.language.startsWith("zh") ? "zh" : "en") as Locale;

  return (
    <div
      className="inline-flex items-center gap-0.5 rounded-md border border-border bg-bg-elev-1 p-0.5"
      role="group"
      aria-label="语言"
      data-testid="language-switcher"
    >
      <Languages className="ml-1 mr-0.5 h-3.5 w-3.5 text-fg-4" aria-hidden="true" />
      {LOCALES.map((loc) => (
        <button
          key={loc.value}
          type="button"
          onClick={() => void setLocale(loc.value)}
          aria-pressed={current === loc.value}
          className={
            current === loc.value
              ? "rounded px-1.5 py-0.5 text-[11px] font-medium bg-bg-elev-2 text-fg-1"
              : "rounded px-1.5 py-0.5 text-[11px] text-fg-4 hover:text-fg-1"
          }
        >
          {loc.label}
        </button>
      ))}
    </div>
  );
}
