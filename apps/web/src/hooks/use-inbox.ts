import { useQuery } from "@tanstack/react-query";
import { useCallback, useSyncExternalStore } from "react";

import { api } from "@/lib/api-client";
import type { components } from "@/lib/api-types";
import { useActiveWorkspace } from "@/stores/use-active-workspace";
import { useCapabilities } from "@/stores/use-capabilities";
import { useCurrentUser } from "@/hooks/use-current-user";

export type InboxItemKind = components["schemas"]["InboxItem"]["kind"];
export type InboxItem = components["schemas"]["InboxItem"];

export interface InboxFeed {
  items: InboxItem[];
  unreadCount: number;
  isPending: boolean;
  isFetching: boolean;
  isError: boolean;
  refresh: () => void;
  markRead: (ids: string[]) => void;
}

const seenEvent = "divine:inbox-seen";
const sessionOnly = new Map<string, string>();

function readSeen(key: string): string {
  const fallback = sessionOnly.get(key);
  if (fallback !== undefined) return fallback;
  try {
    return localStorage.getItem(key) ?? "[]";
  } catch {
    return "[]";
  }
}

function decodeSeen(raw: string): string[] {
  try {
    const value: unknown = JSON.parse(raw);
    return Array.isArray(value) ? value.filter((id): id is string => typeof id === "string") : [];
  } catch {
    return [];
  }
}

function subscribeSeen(update: () => void): () => void {
  window.addEventListener(seenEvent, update);
  window.addEventListener("storage", update);
  return () => {
    window.removeEventListener(seenEvent, update);
    window.removeEventListener("storage", update);
  };
}

/** A single non-blocking feed, shared by the shell and the full inbox. Read
 * receipts are local because the endpoint returns current signals (not receipts).
 */
export function useInbox(poll = false): InboxFeed {
  const { data: user } = useCurrentUser();
  const workspaceId = useActiveWorkspace((state) => state.workspaceId);
  const llmReady = useCapabilities((s) => s.capabilities?.llm.status === "ready");
  const storageKey = "divine.inbox.seen:" + JSON.stringify([user.id, workspaceId]);
  const getSeen = useCallback(() => readSeen(storageKey), [storageKey]);
  const rawSeen = useSyncExternalStore(subscribeSeen, getSeen, () => "[]");
  const seen = new Set(decodeSeen(rawSeen));
  const { data, isPending, isFetching, isError, refetch } = useQuery({
    queryKey: ["inbox", "all", user.id, workspaceId],
    queryFn: async ({ signal }) => {
      const { data } = await api.get<components["schemas"]["InboxResponse"]>("/inbox", {
        params: { status: "all" },
        signal,
      });
      return data.items ?? [];
    },
    enabled: !user.must_change_password,
    retry: false,
    refetchInterval: poll ? 60_000 : false,
    staleTime: 10_000,
  });

  const items: InboxItem[] = (data ?? [])
    .filter((item) => item.status !== "dismissed" && (llmReady || isZeroSafeKind(item.kind)))
    .map((item) =>
      item.status === "unread" && seen.has(item.id) ? { ...item, status: "read" } : item,
    );
  return {
    items,
    unreadCount: items.filter((item) => item.status === "unread").length,
    isPending,
    isFetching,
    isError,
    refresh: () => {
      if (!user.must_change_password) void refetch({ cancelRefetch: false });
    },
    markRead: (ids) => {
      const updated = JSON.stringify(
        [...new Set([...decodeSeen(readSeen(storageKey)), ...ids])].slice(-500),
      );
      try {
        localStorage.setItem(storageKey, updated);
        sessionOnly.delete(storageKey);
      } catch {
        // The panel still works for the current tab if storage is blocked.
        sessionOnly.set(storageKey, updated);
      }
      window.dispatchEvent(new Event(seenEvent));
    },
  };
}

/** Item kinds backed by deterministic signals only — visible in ZERO. */
export function isZeroSafeKind(kind: InboxItemKind): boolean {
  switch (kind) {
    case "DEPLOY_GATE_FAIL":
    case "FLAKY_PROMOTION":
    case "MANUAL_RUN_FAIL":
    case "MCP_HEALTH":
    case "WORKSPACE_INVITE":
      return true;
    case "AGENT_GENERATION":
    case "AGENT_DIAGNOSIS":
      return false;
  }
}

/** Run cards carry a workspace-scoped public ID accepted by GET /runs/:id. */
export function inboxRunRef(item: InboxItem): string | undefined {
  return (item.kind === "DEPLOY_GATE_FAIL" || item.kind === "MANUAL_RUN_FAIL") && item.ref
    ? item.ref
    : undefined;
}
