import { useTranslation } from "react-i18next";
import { useMatches, useNavigate } from "@tanstack/react-router";
import {
  BarChart3,
  BookOpen,
  Bug,
  FileCode2,
  HelpCircle,
  Inbox,
  LayoutDashboard,
  Network,
  PanelRight,
  Play,
  Plug,
  Search,
  type LucideIcon,
} from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { LanguageSwitcher } from "@/components/shell/LanguageSwitcher";
import { ThemeToggle } from "@/components/shell/ThemeToggle";
import { LlmStatusBadge } from "@/components/shared/LlmStatusBadge";
import { AccountMenu, Navigation, type NavigationProps } from "@/components/shell/Navigation";
import {
  CommandDialog,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
} from "@/components/ui/command";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { cn, isEditable } from "@/lib/utils";
import { useAiPanel } from "@/stores/use-ai-panel";
import { useCapabilities } from "@/stores/use-capabilities";

interface CommandTarget {
  label: string;
  to: string;
  icon: LucideIcon;
}

const COMMAND_TARGETS: ReadonlyArray<CommandTarget> = [
  { label: "dashboard.title", to: "/dashboard", icon: LayoutDashboard },
  { label: "cases.title", to: "/cases", icon: FileCode2 },
  { label: "runs.title", to: "/runs", icon: Play },
  { label: "defects.title", to: "/defects", icon: Bug },
  { label: "analytics.title", to: "/analytics", icon: BarChart3 },
  { label: "trace.title", to: "/trace", icon: Network },
  { label: "integrations.title", to: "/integrations", icon: Plug },
  { label: "nav.docs", to: "/docs", icon: BookOpen },
  { label: "inbox.title", to: "/inbox", icon: Inbox },
];

export interface TopbarProps extends NavigationProps {
  helpHref?: string;
}

/** 纯图标控件自身说明不了什么，aria-label 由
 *  屏幕阅读器但永不显示。包裹它们，使指针用户得到相同文本。 */
function IconTip({
  label,
  children,
}: {
  label: string;
  children: React.ReactElement;
}): React.ReactElement {
  return (
    <Tooltip>
      <TooltipTrigger asChild>{children}</TooltipTrigger>
      <TooltipContent>{label}</TooltipContent>
    </Tooltip>
  );
}

/** One header for every signed-in route, including the compact navigation menu. */
export function Topbar({ helpHref = "/docs", ...context }: TopbarProps = {}): React.ReactElement {
  const { t, i18n } = useTranslation();
  const zh = i18n.language.startsWith("zh");
  const [commandOpen, setCommandOpen] = useState(false);
  const navigate = useNavigate();

  const llmReady = useCapabilities((s) => s.capabilities?.llm?.status === "ready");
  const hasAiConversation = useCapabilities(
    (s) => s.capabilities?.features?.ai_conversation === true,
  );
  const isAiPanelOpen = useAiPanel((s) => s.isOpen);
  const toggleAiPanel = useAiPanel((s) => s.toggle);

  // 从每个在自身配置中声明了标题的路由匹配构建面包屑。
  // `staticData`。根路由与 `_app` 无路径布局是刻意
  // 被排除 —— 它们不携带标题。
  const breadcrumbs = useMatches({
    select: (matches) =>
      matches
        .map((m) => m.staticData.title)
        .filter((t): t is string => typeof t === "string" && t.length > 0),
  });

  // 全局快捷键：
  // ⌘K / Ctrl+K 用于命令面板
  // ⌘J / Ctrl+J 或 ⌘Shift+L / Ctrl+Shift+L 用于切换 AI 聊天面板
  useEffect(() => {
    const onKey = (e: KeyboardEvent): void => {
      if (e.defaultPrevented) return;
      if (e.key === "k" && (e.metaKey || e.ctrlKey)) {
        e.preventDefault();
        setCommandOpen((prev) => !prev);
        return;
      }
      const isCmdJ = (e.metaKey || e.ctrlKey) && !e.shiftKey && (e.key === "j" || e.key === "J");
      const isCmdShiftL =
        (e.metaKey || e.ctrlKey) && e.shiftKey && (e.key === "l" || e.key === "L");
      if ((isCmdJ || isCmdShiftL) && !isEditable(e.target)) {
        if (llmReady && hasAiConversation) {
          e.preventDefault();
          useAiPanel.getState().toggle();
        }
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [llmReady, hasAiConversation]);

  const runCommand = useCallback(
    (to: string) => {
      setCommandOpen(false);
      void navigate({ to });
    },
    [navigate],
  );

  return (
    <TooltipProvider delayDuration={150}>
      <header
        className="flex h-[59px] shrink-0 items-center gap-1 border-b border-border bg-bg-elev-1 px-3 sm:gap-2 sm:px-6 lg:h-[54px] lg:gap-0 lg:px-7"
        data-testid="topbar"
      >
        <Navigation
          context={context}
          tools={(dismiss) => (
            <div className="mt-1 space-y-1 border-t border-border-subtle p-2">
              <div className="flex items-center justify-between gap-2">
                <LanguageSwitcher />
                <div className="flex items-center gap-1">
                  <ThemeToggle />
                  <IconTip label={zh ? "帮助与文档" : "Help and documentation"}>
                    <a
                      href={helpHref}
                      target="_blank"
                      rel="noopener noreferrer"
                      aria-label={zh ? "帮助" : "Help"}
                      className="grid size-8 place-items-center rounded-md text-fg-3 hover:bg-bg-elev-2 hover:text-fg-1"
                      data-testid="topbar-help-link"
                    >
                      <HelpCircle className="size-4" aria-hidden="true" />
                    </a>
                  </IconTip>
                </div>
              </div>
              <div className="flex items-center justify-between gap-2 pt-1">
                <div className="min-w-0 [&_button]:max-w-full [&_button]:break-all">
                  <LlmStatusBadge />
                </div>
                {llmReady && hasAiConversation ? (
                  <button
                    type="button"
                    title={(zh ? "切换 AI 对话" : "Toggle chat") + " (Ctrl/⌘ J)"}
                    onClick={() => {
                      dismiss();
                      toggleAiPanel();
                    }}
                    aria-label={
                      isAiPanelOpen
                        ? zh
                          ? "收起 AI 对话"
                          : "Close AI chat"
                        : zh
                          ? "打开 AI 对话"
                          : "Open AI chat"
                    }
                    data-testid="topbar-ai-panel-toggle"
                    className={cn(
                      "inline-flex min-h-8 shrink-0 items-center gap-1.5 rounded-md px-2 text-xs font-medium text-fg-2 hover:bg-bg-elev-2",
                      isAiPanelOpen && "bg-bg-elev-2 text-accent",
                    )}
                  >
                    <PanelRight className="size-4" aria-hidden="true" />
                    {zh ? "AI 对话" : "AI chat"}
                  </button>
                ) : null}
              </div>
            </div>
          )}
        />
        <div className="sr-only">
          <Breadcrumbs segments={breadcrumbs} />
        </div>
        <div className="ml-auto flex shrink-0 items-center gap-0.5 sm:gap-3 xl:gap-[18px]">
          <IconTip label={zh ? "搜索 (Ctrl/⌘ K)" : "Search (Ctrl/⌘ K)"}>
            <button
              type="button"
              onClick={() => setCommandOpen(true)}
              aria-label={zh ? "搜索" : "Search"}
              aria-keyshortcuts="Control+k Meta+k"
              className="grid size-9 shrink-0 place-items-center rounded-full text-fg-2 transition-colors hover:bg-bg-elev-2 hover:text-accent sm:size-10"
              data-testid="topbar-search-trigger"
            >
              <Search className="size-[21px] xl:size-6" strokeWidth={1.9} aria-hidden="true" />
            </button>
          </IconTip>
          <AccountMenu {...context} />
        </div>

        <CommandDialog
          open={commandOpen}
          onOpenChange={setCommandOpen}
          title={t("nav.command")}
          description={t("nav.jump")}
        >
          <CommandInput placeholder={t("nav.input")} />
          <CommandList data-testid="topbar-command-list">
            <CommandEmpty>{t("nav.empty")}</CommandEmpty>
            <CommandGroup heading={t("nav.navigation")}>
              {COMMAND_TARGETS.map((target) => {
                const Icon = target.icon;
                const label = t("nav.go", { page: t(target.label) });
                return (
                  <CommandItem
                    key={target.to}
                    value={label}
                    onSelect={() => runCommand(target.to)}
                    data-testid={`command-item-${target.to.replace(/\//g, "")}`}
                  >
                    <Icon className="h-4 w-4" aria-hidden="true" />
                    <span>{label}</span>
                  </CommandItem>
                );
              })}
            </CommandGroup>
          </CommandList>
        </CommandDialog>
      </header>
    </TooltipProvider>
  );
}

const breadcrumbKeys: Record<string, string> = {
  仪表盘: "dashboard.title",
  收件箱: "inbox.title",
  测试用例: "cases.title",
  测试执行: "runs.title",
  缺陷: "defects.title",
  分析: "analytics.title",
  可追溯性: "trace.title",
  集成: "integrations.title",
  个人资料: "profile.title",
  文档: "nav.docs",
  设置: "nav.settings",
  管理: "nav.admin",
  评测: "nav.eval",
};

function Breadcrumbs({ segments }: { segments: ReadonlyArray<string> }): React.ReactElement {
  const { t } = useTranslation();
  if (segments.length === 0) {
    return <div data-testid="topbar-breadcrumbs" className="text-[13px] text-fg-3" />;
  }
  return (
    <ol
      className="flex min-w-0 items-center gap-1.5 overflow-hidden whitespace-nowrap text-[13px]"
      aria-label={t("nav.breadcrumb")}
      data-testid="topbar-breadcrumbs"
    >
      {segments.map((seg, idx) => {
        const last = idx === segments.length - 1;
        return (
          <li key={`${seg}-${idx.toString()}`} className="flex min-w-0 items-center gap-1.5">
            {idx > 0 ? (
              <span className="text-fg-5" aria-hidden="true">
                ›
              </span>
            ) : null}
            <span className={cn("truncate", last ? "font-medium text-fg-1" : "text-fg-3")}>
              {t(breadcrumbKeys[seg] ?? seg, { defaultValue: seg })}
            </span>
          </li>
        );
      })}
    </ol>
  );
}
