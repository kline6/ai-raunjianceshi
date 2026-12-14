import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatRelativeTime } from "@/lib/date";
import { KeyRound, Trash2 } from "lucide-react";

import { CopyButton } from "@/components/shared/CopyButton";
import { EmptyState } from "@/components/shared/EmptyState";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { type ApiKeyItem, listApiKeys, revokeApiKey } from "@/lib/api-client";

const API_KEYS_QUERY_KEY = ["api-keys"] as const;

function KeyRow({
  item,
  onRevoke,
  revoking,
}: {
  item: ApiKeyItem;
  onRevoke: (id: string) => void;
  revoking: boolean;
}): React.ReactElement {
  return (
    <div
      data-testid="api-key-row"
      className="flex items-center justify-between gap-3 rounded-md border border-border bg-bg-elev-1 px-3 py-2.5"
    >
      <div className="flex min-w-0 items-center gap-3">
        <span className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-md bg-bg-elev-2 text-fg-4">
          <KeyRound className="h-3.5 w-3.5" aria-hidden="true" />
        </span>
        <div className="flex min-w-0 flex-col">
          <span className="truncate text-[12.5px] font-medium text-fg-1">{item.name}</span>
          <span className="font-mono text-[11px] text-fg-4">
            {item.key_prefix}
            <span className="text-fg-5">…</span>
          </span>
        </div>
      </div>
      <div className="flex shrink-0 items-center gap-4">
        <div className="hidden flex-col items-end sm:flex">
          <span className="font-mono text-[10.5px] text-fg-4">
            创建于 {formatRelativeTime(item.created_at)}
          </span>
          <span className="font-mono text-[10.5px] text-fg-5">
            {item.last_used_at
              ? `最近使用 ${formatRelativeTime(item.last_used_at)}`
              : "从未使用"}
          </span>
        </div>
        {item.key ? <CopyButton value={item.key} label={`复制密钥 ${item.name}`} /> : null}
        <Button
          type="button"
          size="sm"
          variant="ghost"
          className="text-fg-4 hover:text-red"
          disabled={revoking}
          onClick={() => {
            onRevoke(item.id);
          }}
          data-testid={`revoke-key-${item.id}`}
        >
          <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
          Revoke
        </Button>
      </div>
    </div>
  );
}

/**
 * 列出工作区的有效 API 密钥，使其在刷新后依然存在（明文只在
 * 只在创建时展示一次，但密钥记录 —— 名称、前缀、用量 ——
 * 持久化在这里）。吊销会立即移除密钥。
 */
export function ApiKeysPanel(): React.ReactElement {
  const queryClient = useQueryClient();
  const query = useQuery({
    queryKey: API_KEYS_QUERY_KEY,
    queryFn: listApiKeys,
  });

  const revokeMutation = useMutation({
    mutationFn: (id: string) => revokeApiKey(id),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: API_KEYS_QUERY_KEY });
    },
  });

  if (query.isLoading) {
    return (
      <div className="flex flex-col gap-2" data-testid="api-keys-loading">
        <Skeleton className="h-[52px] w-full" />
        <Skeleton className="h-[52px] w-full" />
      </div>
    );
  }

  const keys = query.data ?? [];

  if (keys.length === 0) {
    return (
      <EmptyState
        icon={KeyRound}
        title="还没有 API 密钥"
        subtitle="用“连接 IDE”创建一个密钥，让 AI agent 能通过 MCP 访问该工作区。"
      />
    );
  }

  return (
    <div className="flex flex-col gap-2" data-testid="api-keys-list">
      {keys.map((k) => (
        <KeyRow
          key={k.id}
          item={k}
          revoking={revokeMutation.isPending}
          onRevoke={(id) => {
            revokeMutation.mutate(id);
          }}
        />
      ))}
    </div>
  );
}

export { API_KEYS_QUERY_KEY };
