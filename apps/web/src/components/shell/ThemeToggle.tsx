import { Moon, Sun } from "lucide-react";
import { useState } from "react";

import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { getTheme, setTheme, type Theme } from "@/lib/theme";

/**
 * 顶栏的深色/浅色切换。翻转持久化的主题（localStorage 通过
 * `@/lib/theme`），它会把设计令牌重新指向 `html.light` /
 * `html.dark`。从 `getTheme()` 种入，使其反映内联
 * 启动脚本已应用。
 */
export function ThemeToggle(): React.ReactElement {
  const [theme, setThemeState] = useState<Theme>(() => getTheme());
  const next: Theme = theme === "dark" ? "light" : "dark";

  // 提示框放在这里而不是顶栏，因为标签取决于
  // 依赖只有本组件持有的状态。依赖顶栏的 TooltipProvider。
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <button
          type="button"
          onClick={() => {
            setTheme(next);
            setThemeState(next);
          }}
          aria-label={next === "dark" ? "切换到深色主题" : "切换到浅色主题"}
          className="flex h-7 w-7 items-center justify-center rounded-md text-fg-3 hover:bg-bg-elev-2 hover:text-fg-1"
          data-testid="theme-toggle"
        >
          {theme === "dark" ? (
            <Sun className="h-4 w-4" aria-hidden="true" />
          ) : (
            <Moon className="h-4 w-4" aria-hidden="true" />
          )}
        </button>
      </TooltipTrigger>
      <TooltipContent>{next === "dark" ? "切换到深色主题" : "切换到浅色主题"}</TooltipContent>
    </Tooltip>
  );
}
