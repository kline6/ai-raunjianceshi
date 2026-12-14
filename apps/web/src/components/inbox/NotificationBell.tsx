import { Link } from "@tanstack/react-router";
import { Bell } from "lucide-react";
import { useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { inboxRunRef, type InboxFeed, type InboxItem } from "@/hooks/use-inbox";

function PreviewItem({
  item,
  onOpen,
}: {
  item: InboxItem;
  onOpen: () => void;
}): React.ReactElement {
  const runRef = inboxRunRef(item);
  const row =
    "block rounded-lg px-3 py-2 text-fg-1 hover:bg-bg-elev-2 focus-visible:outline-2 focus-visible:outline-accent";
  const content = (
    <>
      <span className="flex items-center gap-2 text-sm font-medium">
        {item.status === "unread" ? (
          <span className="size-1.5 shrink-0 rounded-full bg-red" aria-hidden="true" />
        ) : null}
        <span className="min-w-0 break-words">{item.title}</span>
      </span>
      <span className="mt-0.5 block break-words text-xs text-fg-3">{item.body}</span>
    </>
  );
  return (
    <li>
      {runRef ? (
        <Link
          to="/runs/$runId"
          params={{ runId: runRef }}
          aria-label={item.title}
          className={row}
          onClick={onOpen}
        >
          {content}
        </Link>
      ) : (
        <Link
          to="/inbox"
          search={{ notification: item.id }}
          aria-label={item.title}
          className={row}
          onClick={onOpen}
        >
          {content}
        </Link>
      )}
    </li>
  );
}

export function NotificationBell({
  feed,
  unreadCount,
}: {
  feed: InboxFeed | undefined;
  unreadCount: number;
}): React.ReactElement {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const navigating = useRef(false);
  const closeForNavigation = (): void => {
    navigating.current = true;
    setOpen(false);
  };
  const label = t("nav.notify");
  const unread = unreadCount > 0 ? t("inbox.previewUnread", { count: unreadCount }) : "";
  const items = feed?.items ?? [];
  const loading = feed?.isPending && feed.isFetching;
  const failed = feed?.isError;
  return (
    <Popover
      open={open}
      onOpenChange={(next) => {
        setOpen(next);
        if (next) feed?.refresh();
      }}
    >
      <PopoverTrigger asChild>
        <button
          type="button"
          aria-label={unread ? label + " · " + unread : label}
          title={label}
          data-testid="sidebar-bell"
          className="relative grid size-9 shrink-0 place-items-center rounded-full text-fg-2 transition-colors hover:bg-bg-elev-2 hover:text-accent focus-visible:outline-2 focus-visible:outline-accent data-[state=open]:bg-bg-elev-2 data-[state=open]:text-accent sm:size-10"
        >
          <Bell className="size-[21px] xl:size-6" strokeWidth={1.8} aria-hidden="true" />
          {unreadCount > 0 ? (
            <span
              aria-hidden="true"
              data-testid="sidebar-bell-unread"
              className="pointer-events-none absolute right-1.5 top-1.5 size-2 rounded-full bg-red ring-2 ring-bg-elev-1"
            />
          ) : null}
        </button>
      </PopoverTrigger>
      <PopoverContent
        align="end"
        aria-label={label}
        collisionPadding={12}
        sideOffset={9}
        data-testid="notification-preview"
        onCloseAutoFocus={(event) => {
          if (!navigating.current) return;
          // Let the destination handle focus instead of stealing it back to the bell.
          navigating.current = false;
          event.preventDefault();
        }}
        className="flex max-h-[var(--radix-popover-content-available-height)] w-[min(22rem,calc(100vw-24px))] flex-col overflow-hidden rounded-xl border-border bg-bg-elev-1 p-0 text-fg-1 shadow-lg"
      >
        <header className="flex flex-wrap items-center justify-between gap-1 border-b border-border-subtle px-3 py-2">
          <h2 className="text-sm font-semibold">{label}</h2>
          {unread ? (
            <span aria-live="polite" className="text-xs text-fg-3">
              {unread}
            </span>
          ) : null}
        </header>
        <div className="min-h-0 overflow-y-auto p-1">
          {loading ? (
            <p role="status" data-testid="notification-loading" className="p-3 text-sm text-fg-3">
              {t("inbox.previewLoading")}
            </p>
          ) : null}
          {failed ? (
            <div
              role="alert"
              className="flex items-center justify-between gap-2 p-3 text-sm text-fg-3"
            >
              {t("inbox.previewError")}
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={feed?.refresh}
                data-testid="notification-retry"
              >
                {t("inbox.previewRetry")}
              </Button>
            </div>
          ) : null}
          {!loading && !failed && items.length === 0 ? (
            <p data-testid="notification-empty" className="p-3 text-sm text-fg-3">
              {t("inbox.previewEmpty")}
            </p>
          ) : null}
          {items.length > 0 ? (
            <ul className="divide-y divide-border-subtle">
              {items.slice(0, 5).map((item) => (
                <PreviewItem
                  key={item.id}
                  item={item}
                  onOpen={() => {
                    if (item.status === "unread") feed?.markRead([item.id]);
                    closeForNavigation();
                  }}
                />
              ))}
            </ul>
          ) : null}
        </div>
        <footer className="flex flex-wrap items-center justify-between gap-1 border-t border-border-subtle px-3 py-2 text-xs">
          <Link
            to="/inbox"
            data-testid="notification-open-inbox"
            onClick={closeForNavigation}
            className="rounded text-accent hover:underline focus-visible:outline-2 focus-visible:outline-accent"
          >
            {t("inbox.previewOpen")}
          </Link>
          {feed && unreadCount > 0 ? (
            <Button
              type="button"
              size="sm"
              variant="ghost"
              data-testid="notification-mark-read"
              onClick={() =>
                feed.markRead(
                  items.filter((item) => item.status === "unread").map((item) => item.id),
                )
              }
            >
              {t("inbox.previewMarkRead")}
            </Button>
          ) : null}
        </footer>
      </PopoverContent>
    </Popover>
  );
}
