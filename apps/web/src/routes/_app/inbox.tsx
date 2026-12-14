import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { formatRelativeTime } from "@/lib/date";
import {
  AlertTriangle,
  Bot,
  Inbox as InboxIcon,
  PlugZap,
  ShieldAlert,
  Sparkles,
  TriangleAlert,
  UserPlus,
  type LucideIcon,
} from "lucide-react";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { Gated } from "@/components/gating/Gated";
import { InboxSkeleton } from "@/components/inbox/skeleton";
import { EmptyState } from "@/components/shared/EmptyState";
import { Button } from "@/components/ui/button";
import { approveInvitation, declineInvitation } from "@/lib/api-client";
import { broadcastWorkspaceSwitch } from "@/lib/auth-session";
import {
  inboxRunRef,
  useInbox,
  type InboxItem,
  type InboxItemKind,
} from "@/hooks/use-inbox";
import { useActiveWorkspace } from "@/stores/use-active-workspace";
import { useActiveProject } from "@/stores/use-active-project";

function kindMeta(kind: InboxItemKind): { icon: LucideIcon; tone: string; label: string } {
  switch (kind) {
    case "DEPLOY_GATE_FAIL":
      return { icon: ShieldAlert, tone: "text-red", label: "门禁" };
    case "FLAKY_PROMOTION":
      return { icon: TriangleAlert, tone: "text-amber", label: "不稳定" };
    case "MANUAL_RUN_FAIL":
      return { icon: AlertTriangle, tone: "text-red", label: "执行" };
    case "MCP_HEALTH":
      return { icon: PlugZap, tone: "text-amber", label: "MCP" };
    case "AGENT_GENERATION":
      return { icon: Bot, tone: "text-violet", label: "AI 代理" };
    case "AGENT_DIAGNOSIS":
      return { icon: Sparkles, tone: "text-violet", label: "AI 代理" };
    case "WORKSPACE_INVITE":
      return { icon: UserPlus, tone: "text-accent", label: "邀请" };
  }
}

/** Accepting or declining is independent of this device’s read status. */
function InviteActions({
  invitationId,
  targetWorkspaceId,
}: {
  invitationId: string;
  targetWorkspaceId?: string | null | undefined;
}): React.ReactElement {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [error, setError] = useState<string | null>(null);

  const invalidate = async (): Promise<void> => {
    await queryClient.invalidateQueries({ queryKey: ["inbox"] });
    // 批准/拒绝会改变调用者自身的成员关系集合，因此还要一并刷新
    // `/auth/me`，使工作区切换器能带上刚加入的
    // 工作区而无需手动刷新（与 `useCreateWorkspace` 一致）。
    await queryClient.invalidateQueries({ queryKey: ["auth", "me"] });
  };

  const approve = useMutation({
    mutationFn: () => approveInvitation(invitationId),
    onSuccess: async () => {
      await invalidate();
      if (targetWorkspaceId) {
        useActiveWorkspace.getState().setWorkspaceId(targetWorkspaceId);
        useActiveProject.getState().setProjectId(null);
        broadcastWorkspaceSwitch(targetWorkspaceId);
        toast.success("已加入工作区，并已切换到你的新工作区。");
        navigate({ to: "/dashboard" });
      } else {
        toast.success("邀请已接受。");
      }
    },
    onError: () => setError(t("inbox.approveError")),
  });
  const decline = useMutation({
    mutationFn: () => declineInvitation(invitationId),
    onSuccess: invalidate,
    onError: () => setError(t("inbox.declineError")),
  });

  const pending = approve.isPending || decline.isPending;

  return (
    <div className="flex flex-col items-end gap-1">
      <div className="flex items-center gap-1.5">
        <Button
          type="button"
          size="sm"
          variant="outline"
          disabled={pending}
          onClick={() => approve.mutate()}
          data-testid="inbox-invite-approve"
        >
          {t("inbox.approve")}
        </Button>
        <Button
          type="button"
          size="sm"
          variant="ghost"
          disabled={pending}
          onClick={() => decline.mutate()}
          data-testid="inbox-invite-decline"
        >
          {t("inbox.decline")}
        </Button>
      </div>
      {error ? <p className="text-[11px] text-red">{error}</p> : null}
    </div>
  );
}

function NotificationCard({
  item,
  selected,
  onReview,
}: {
  item: InboxItem;
  selected: boolean;
  onReview: () => void;
}): React.ReactElement {
  const { t } = useTranslation();
  const meta = kindMeta(item.kind);
  const runRef = inboxRunRef(item);
  const Icon = meta.icon;
  return (
    <article
      id={"inbox-card-" + item.id}
      data-testid="inbox-card"
      data-selected={selected || undefined}
      tabIndex={selected ? -1 : undefined}
      data-kind={item.kind}
      data-read={item.status === "read" ? "true" : "false"}
      className="flex min-w-0 items-start gap-3 rounded-xl border border-border bg-bg-elev-1 p-4 data-[selected=true]:border-accent sm:p-5"
    >
      <span
        className={`mt-0.5 inline-flex h-7 w-7 items-center justify-center rounded-full bg-bg-elev-2 ${meta.tone}`}
        aria-hidden="true"
      >
        <Icon className="h-3.5 w-3.5" />
      </span>
      <div className="flex min-w-0 flex-1 flex-col gap-1">
        <div className="flex items-center justify-between gap-2">
          <h3 className="text-[13px] font-semibold text-fg-1">{item.title}</h3>
          <span className="font-mono text-[10.5px] text-fg-5">
            {formatRelativeTime(item.createdAt)}
          </span>
        </div>
        <p className="text-[12.5px] text-fg-3">{item.body}</p>
        {item.expiresAt ? (
          <p className="font-mono text-[10.5px] text-fg-5" data-testid="inbox-invite-expiry">
            {t("inbox.expires", { time: formatRelativeTime(item.expiresAt) })}
          </p>
        ) : null}
        <div className="mt-1 flex items-center justify-between">
          <span className="font-mono text-[10.5px] text-fg-5">
            {meta.label}
            {item.ref && item.kind !== "WORKSPACE_INVITE" ? ` · ${item.ref}` : ""}
          </span>
          {item.kind === "WORKSPACE_INVITE" ? (
            <InviteActions invitationId={item.id} targetWorkspaceId={item.ref} />
          ) : runRef ? (
            <Button asChild size="sm" variant="outline">
              <Link to="/runs/$runId" params={{ runId: runRef }} onClick={onReview}>
                {t("inbox.reviewRun")}
              </Link>
            </Button>
          ) : null}
        </div>
      </div>
    </article>
  );
}

function Inbox(): React.ReactElement {
  const { t } = useTranslation();
  const { notification } = Route.useSearch();
  const feed = useInbox();
  const hasFocusedCard = feed.items.some((item) => item.id === notification);

  useEffect(() => {
    if (!notification || !hasFocusedCard) return;
    const target = document.getElementById("inbox-card-" + notification);
    target?.focus({ preventScroll: true });
    target?.scrollIntoView?.({ block: "nearest" });
  }, [hasFocusedCard, notification]);

  return (
    <section className="flex flex-col gap-4" data-testid="inbox-screen">
      <header className="flex flex-wrap items-center justify-between gap-3" data-testid="inbox-header">
        <div className="flex items-center gap-2.5">
          <h2 className="text-page-title font-extrabold leading-[1.14] tracking-[-.027em] text-fg-1">
            {t("inbox.title")}
          </h2>
          {feed.unreadCount > 0 ? (
            <span data-testid="inbox-unread" className="inline-flex items-center rounded-full bg-accent/15 px-2 py-0.5 text-[11px] font-medium text-accent">
              {t("inbox.previewUnread", { count: feed.unreadCount })}
            </span>
          ) : null}
        </div>
      </header>
      {feed.isPending ? <InboxSkeleton /> : null}
      {feed.isError ? (
        <EmptyState icon={AlertTriangle} title={t("inbox.previewError")}
          action={{ label: t("inbox.previewRetry"), onClick: feed.refresh }} />
      ) : null}
      {!feed.isPending && !feed.isError && feed.items.length === 0 ? (
        <EmptyState icon={InboxIcon} title={t("inbox.previewEmpty")} />
      ) : null}
      {feed.items.length > 0 ? (
        <div className="flex flex-col gap-[14px]" data-testid="inbox-list">
          {feed.items.map((item) => {
            const card = (
              <NotificationCard
                key={item.id}
                item={item}
                selected={item.id === notification}
                onReview={() => feed.markRead([item.id])}
              />
            );
            return item.kind === "AGENT_DIAGNOSIS" || item.kind === "AGENT_GENERATION" ? (
              <Gated key={item.id} feature="ai_panel" fallback={null}>{card}</Gated>
            ) : card;
          })}
        </div>
      ) : null}
    </section>
  );
}

export const Route = createFileRoute("/_app/inbox")({
  component: Inbox,
  validateSearch: (search: Record<string, unknown>): { notification?: string } =>
    typeof search["notification"] === "string" ? { notification: search["notification"] } : {},
  staticData: { title: "收件箱" },
});
