import { Link, useRouterState } from "@tanstack/react-router";
import {
  BarChart3,
  BookOpen,
  Bug,
  Check,
  ChevronDown,
  FileCode2,
  FlaskConical,
  Inbox,
  LayoutDashboard,
  LogOut,
  Menu,
  Network,
  Play,
  Plug,
  Plus,
  Settings,
  Shield,
  UserRound,
  type LucideIcon,
} from "lucide-react";
import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { NotificationBell } from "@/components/inbox/NotificationBell";
import type { InboxFeed } from "@/hooks/use-inbox";
import { ProjectPicker } from "@/components/shell/ProjectPicker";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { logoutAndRedirect } from "@/lib/auth-session";
import { cn } from "@/lib/utils";

export interface NavigationProps {
  workspaceName?: string;
  userName?: string;
  userRole?: string;
  unreadCount?: number;
  notificationFeed?: InboxFeed;
  activeRunsCount?: number;
  workspaces?: ReadonlyArray<{ id: string; name: string }>;
  activeWorkspaceId?: string;
  onSelectWorkspace?: (id: string) => void;
  onCreateWorkspace?: () => void;
  isSuperuser?: boolean;
}

interface Destination {
  label: string;
  slug: string;
  icon: LucideIcon;
  to: string;
  count?: number;
  live?: boolean;
}

const row =
  "flex min-h-10 w-full items-center gap-3 rounded-lg px-3 py-2 text-left text-sm font-medium text-fg-2 transition-colors hover:bg-bg-elev-2 hover:text-fg-1 focus-visible:outline-2 focus-visible:outline-accent";
const tab =
  "relative flex h-full shrink-0 items-center justify-center gap-1.5 whitespace-nowrap font-medium text-fg-2 transition-colors hover:text-accent focus-visible:outline-2 focus-visible:outline-accent focus-visible:outline-offset-[-3px] after:absolute after:inset-x-0 after:bottom-[-1px] after:h-[3px] after:rounded-t-full";
const selectedTab = "data-[status=active]:text-accent data-[status=active]:after:bg-accent";

function NavLink({
  item,
  position,
  close,
}: {
  item: Destination;
  position: "primary" | "compact" | "more";
  close?: () => void;
}): React.ReactElement {
  const Icon = item.icon;
  const primary = position === "primary";
  const prefix = position === "compact" ? "mobile-nav-" : "nav-";
  return (
    <Link
      to={item.to}
      aria-label={item.label}
      data-testid={prefix + item.slug}
      className={
        primary
          ? cn(tab, selectedTab)
          : cn(row, "data-[status=active]:bg-accent/10 data-[status=active]:text-accent")
      }
      onClick={() => close?.()}
    >
      {!primary && <Icon className="size-[17px] shrink-0" aria-hidden="true" />}
      {item.label}
      {item.live && (
        <span
          aria-label="正在执行"
          className="divine-pulse size-1.5 rounded-full bg-blue"
          data-testid={prefix + item.slug + "-live-dot"}
        />
      )}
      {item.count !== undefined && item.count > 0 && (
        <span
          className="ml-auto rounded-full bg-accent/10 px-2 text-xs tabular-nums text-accent"
          data-testid={prefix + item.slug + "-badge"}
        >
          {item.count}
        </span>
      )}
    </Link>
  );
}

/** One set of destinations, shared between the tab bar and the compact menu. */
export function Navigation({
  context,
  tools,
}: {
  context: NavigationProps;
  tools: (dismiss: () => void) => ReactNode;
}): React.ReactElement {
  const { t, i18n } = useTranslation();
  const zh = i18n.language.startsWith("zh");
  const path = useRouterState({ select: (state) => state.location.pathname });
  const [open, setOpen] = useState(false);
  const close = (): void => setOpen(false);
  const role = context.userRole?.trim().toUpperCase();
  const canManage = role === "OWNER" || role === "ADMIN";
  const main: Destination[] = [
    { label: zh ? "概览" : "Overview", to: "/dashboard", slug: "dashboard", icon: LayoutDashboard },
    { label: t("cases.title"), to: "/cases", slug: "test-cases", icon: FileCode2 },
    {
      label: t("runs.title"),
      to: "/runs",
      slug: "test-runs",
      icon: Play,
      live: (context.activeRunsCount ?? 0) > 0,
    },
    { label: t("defects.title"), to: "/defects", slug: "defects", icon: Bug },
    { label: t("analytics.title"), to: "/analytics", slug: "analytics", icon: BarChart3 },
  ];
  const more: Destination[] = [
    {
      label: t("inbox.title"),
      to: "/inbox",
      slug: "inbox",
      icon: Inbox,
      count: context.unreadCount ?? 0,
    },
    { label: t("trace.title"), to: "/trace", slug: "trace", icon: Network },
    ...(canManage ? [{ label: t("nav.eval"), to: "/eval", slug: "eval", icon: FlaskConical }] : []),
    { label: t("integrations.title"), to: "/integrations", slug: "integrations", icon: Plug },
    { label: t("nav.docs"), to: "/docs", slug: "docs", icon: BookOpen },
    { label: t("nav.settings"), to: "/settings", slug: "settings", icon: Settings },
    ...(context.isSuperuser
      ? [{ label: t("nav.admin"), to: "/admin", slug: "admin", icon: Shield }]
      : []),
  ];
  const showProjects = Boolean(context.activeWorkspaceId || context.workspaceName);
  const moreActive = more.some((item) => item.to === path);
  const moreLabel = zh ? "更多" : "More";
  return (
    <>
      <Link
        to="/dashboard"
        aria-label="divine"
        data-testid="shell-brand"
        className="flex shrink-0 items-center gap-2 text-fg-1"
      >
        <img src="/logo.svg" alt="" className="size-8 md:size-9" />
        <span className="hidden text-[28px] font-bold leading-none tracking-[-0.045em] min-[510px]:inline lg:text-[length:calc(1.625rem*var(--ui-type-scale))] xl:text-[length:calc(1.75rem*var(--ui-type-scale))]">
          divine
        </span>
      </Link>
      {showProjects && <ProjectPicker canManage={canManage} />}
      <nav
        aria-label={t("nav.main")}
        data-testid="shell-nav"
        className="order-last flex h-full shrink-0 items-center text-nav-label lg:order-none lg:ml-[clamp(20px,2.6vw,48px)] lg:gap-[clamp(18px,2.1vw,38px)]"
      >
        <div className="hidden lg:contents">
          {main.map((item) => (
            <NavLink key={item.to} item={item} position="primary" />
          ))}
        </div>
        <Popover open={open} onOpenChange={setOpen}>
          <PopoverTrigger asChild>
            <button
              type="button"
              data-testid="topbar-more"
              aria-label={moreLabel + " · " + t("nav.main")}
              className={cn(
                tab,
                "group w-9 data-[state=open]:text-accent lg:w-auto",
                moreActive && "text-accent after:bg-accent",
              )}
            >
              <Menu className="size-[21px] lg:hidden" aria-hidden="true" />
              <span className="hidden lg:inline">{moreLabel}</span>
              <ChevronDown
                className="hidden size-4 transition-transform group-data-[state=open]:rotate-180 lg:block"
                aria-hidden="true"
              />
            </button>
          </PopoverTrigger>
          <PopoverContent
            align="end"
            aria-label={t("nav.main")}
            collisionPadding={12}
            sideOffset={8}
            className="max-h-[var(--radix-popover-content-available-height)] w-[min(18rem,calc(100vw-24px))] overflow-y-auto rounded-xl border-border bg-bg-elev-1 p-2 text-fg-1 shadow-lg"
          >
            <div className="mb-1 border-b border-border-subtle pb-1 lg:hidden">
              {main.map((item) => (
                <NavLink key={item.to} item={item} position="compact" close={close} />
              ))}
            </div>
            {more.map((item) => (
              <NavLink key={item.to} item={item} position="more" close={close} />
            ))}
            {tools(close)}
          </PopoverContent>
        </Popover>
      </nav>
    </>
  );
}

function initials(name: string): string {
  const words = name.trim().split(/\s+/u);
  if (words.length < 2) return Array.from(name.trim()).slice(0, 2).join("").toUpperCase();
  return [words[0], words.at(-1)]
    .map((word) => Array.from(word ?? "")[0] ?? "")
    .join("")
    .toUpperCase();
}

export function AccountMenu({
  userName = "",
  userRole,
  unreadCount = 0,
  notificationFeed,
  workspaces = [],
  activeWorkspaceId,
  workspaceName,
  onSelectWorkspace,
  onCreateWorkspace,
}: NavigationProps): React.ReactElement {
  const { t, i18n } = useTranslation();
  const zh = i18n.language.startsWith("zh");
  const [open, setOpen] = useState(false);
  const close = (): void => setOpen(false);
  return (
    <>
      <NotificationBell unreadCount={unreadCount} feed={notificationFeed} />
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger asChild>
          <button
            type="button"
            className="grid size-8 shrink-0 place-items-center rounded-full bg-[#e6e5ff] text-sm font-semibold text-[#4c3ec7] outline-offset-4 transition-shadow hover:ring-4 hover:ring-accent/10 sm:size-9 xl:size-10 xl:text-[16px]"
            data-testid="workspace-picker"
            aria-label={[userName, t("nav.workspace"), workspaceName].filter(Boolean).join(" · ")}
            title={userName || t("profile.title")}
          >
            {initials(userName) || <UserRound className="size-4" aria-hidden="true" />}
          </button>
        </PopoverTrigger>
        <PopoverContent
          align="end"
          collisionPadding={12}
          sideOffset={14}
          aria-label={t("nav.workspace")}
          className="max-h-[var(--radix-popover-content-available-height)] w-[min(18rem,calc(100vw-24px))] overflow-y-auto rounded-xl border-border bg-bg-elev-1 p-2 text-fg-1 shadow-lg"
        >
          <Link
            to="/profile"
            onClick={close}
            className={row}
            data-testid="user-avatar-link"
            aria-label={t("profile.title")}
          >
            <UserRound className="size-[17px] shrink-0" aria-hidden="true" />
            <span className="min-w-0 flex-1 truncate">{userName || t("profile.title")}</span>
            {userRole && (
              <span
                className="rounded-md bg-accent/10 px-2 py-0.5 text-[11px] font-semibold text-accent"
                data-testid="user-role-pill"
              >
                {userRole}
              </span>
            )}
          </Link>
          <div className="my-1 border-y border-border-subtle py-1">
            <p className="px-3 pb-1 pt-2 text-xs font-medium text-fg-3">{t("nav.workspace")}</p>
            <ul data-testid="workspace-picker-list">
              {workspaces.map((ws) => {
                const active = activeWorkspaceId
                  ? ws.id === activeWorkspaceId
                  : ws.name === workspaceName;
                return (
                  <li key={ws.id}>
                    <button
                      type="button"
                      data-testid="workspace-picker-item"
                      data-active={active}
                      className={cn(row, active && "text-accent")}
                      onClick={() => {
                        close();
                        if (!active) onSelectWorkspace?.(ws.id);
                      }}
                    >
                      <span className="min-w-0 flex-1 truncate">{ws.name}</span>
                      {active && <Check className="size-4" aria-hidden="true" />}
                    </button>
                  </li>
                );
              })}
            </ul>
            {onCreateWorkspace && (
              <button
                type="button"
                className={row}
                data-testid="workspace-picker-create"
                onClick={() => {
                  close();
                  onCreateWorkspace();
                }}
              >
                <Plus className="size-[17px]" aria-hidden="true" />
                {zh ? "新建工作区" : "New workspace"}
              </button>
            )}
          </div>
          <Link to="/settings" className={row} data-testid="user-settings-link" onClick={close}>
            <Settings className="size-[17px]" aria-hidden="true" />
            {t("nav.settings")}
          </Link>
          <button
            type="button"
            className={cn(row, "hover:text-red")}
            data-testid="user-logout-button"
            onClick={() => {
              close();
              void logoutAndRedirect();
            }}
          >
            <LogOut className="size-[17px]" aria-hidden="true" />
            {t("nav.signOut")}
          </button>
          <div className="mt-1 border-t border-border-subtle px-3 pb-1 pt-2 text-[10.5px] text-fg-4">
            © 2026 Divine contributors · Apache-2.0
          </div>
        </PopoverContent>
      </Popover>
    </>
  );
}
