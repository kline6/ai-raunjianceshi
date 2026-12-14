import { useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Check, KeyRound, Loader2 } from "lucide-react";
import { type FormEvent, useState } from "react";

import { API_KEYS_QUERY_KEY, ApiKeysPanel } from "@/components/mcp/ApiKeysPanel";
import { CopyButton } from "@/components/shared/CopyButton";
import { Button } from "@/components/ui/button";
import { type ApiKeyCreated, createApiKey } from "@/lib/api-client";

/**
 * 工作区专用的 API 密钥管理（设置 → API 密钥）。
 *
 * 密钥限定在「本」工作区，允许 AI IDE / SDK / CI 通过
 * MCP。明文 token 只在创建时展示一次；下面的列表保留
 * （名称、前缀、用量）并能在刷新后保留 —— 吊销会移除密钥。
 */
export function ApiKeysSettingsPanel({ canWrite }: { canWrite: boolean }): React.ReactElement {
  const queryClient = useQueryClient();
  const [name, setName] = useState("");
  const [creating, setCreating] = useState(false);
  const [created, setCreated] = useState<ApiKeyCreated | null>(null);
  const [error, setError] = useState<string | null>(null);

  const onSubmit = (event: FormEvent<HTMLFormElement>): void => {
    event.preventDefault();
    const trimmed = name.trim();
    if (trimmed.length === 0) {
      setError("请给密钥起个名字，方便以后辨认。");
      return;
    }
    setCreating(true);
    setError(null);
    setCreated(null);
    void createApiKey(trimmed)
      .then((key) => {
        setCreated(key);
        setName("");
        void queryClient.invalidateQueries({ queryKey: API_KEYS_QUERY_KEY });
      })
      .catch(() => {
        setError("创建密钥失败。需要具备该工作区的 QA 级访问权限。");
      })
      .finally(() => {
        setCreating(false);
      });
  };

  return (
    <div className="space-y-6">
      <section className="space-y-4 rounded-lg border border-border bg-bg-elev-1 p-5">
        <div className="space-y-1">
          <h2 className="text-[15px] font-semibold text-fg-1">API 密钥</h2>
          <p className="text-[12.5px] text-fg-3">
            仅作用于当前工作区。AI IDE、SDK 与 CI 通过 MCP 访问 Divine 时使用它；一把密钥只能解锁当前工作区。
          </p>
        </div>

        {canWrite ? (
          <form onSubmit={onSubmit} className="flex items-end gap-2">
            <div className="flex flex-1 flex-col gap-1.5">
              <label htmlFor="api-key-name" className="text-[12px] font-medium text-fg-2">
                密钥名称
              </label>
              <input
                id="api-key-name"
                value={name}
                onChange={(e) => {
                  setName(e.target.value);
                }}
                placeholder="例如 zhangmin-laptop、ci-pipeline"
                maxLength={120}
                className="h-9 w-full rounded-md border border-border bg-bg-base px-3 text-[13px] text-fg-1 outline-none focus:border-accent"
                data-testid="api-key-name-input"
              />
            </div>
            <Button
              type="submit"
              variant="default"
              disabled={creating}
              data-testid="create-api-key-settings"
            >
              {creating ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
              ) : (
                <KeyRound className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              创建密钥
            </Button>
          </form>
        ) : (
          <p className="text-[12px] text-fg-4">只有 QA、管理员和所有者可以创建或吊销密钥。</p>
        )}

        {error ? (
          <p
            role="alert"
            className="rounded-md border border-red/30 bg-red/10 px-3 py-2 text-[12.5px] text-red"
          >
            {error}
          </p>
        ) : null}

        {created ? (
          <div
            className="space-y-2 rounded-md border border-accent/30 bg-accent/[0.06] p-3"
            data-testid="api-key-created"
          >
            <div className="flex items-center justify-between gap-2">
              <span className="text-[12px] font-medium text-fg-1">
                密钥“{created.name}”已创建
              </span>
              <CopyButton value={created.key} label="复制 API 密钥" />
            </div>
            <code className="block overflow-x-auto rounded bg-bg-code px-2 py-1.5 font-mono text-[11.5px] text-fg-1">
              {created.key}
            </code>
            <div className="flex items-center justify-between gap-2">
              <p className="flex items-start gap-1.5 text-[11.5px] text-amber">
                <AlertTriangle className="mt-[1px] h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                请立即复制 —— 只显示这一次，之后无法再次获取。
              </p>
              <Button
                type="button"
                size="xs"
                variant="secondary"
                onClick={() => {
                  setCreated(null);
                }}
                data-testid="api-key-dismiss"
              >
                <Check className="h-3 w-3" aria-hidden="true" />
                Done
              </Button>
            </div>
          </div>
        ) : null}
      </section>

      {canWrite ? (
        <section className="space-y-3">
          <h3 className="text-[13px] font-semibold text-fg-1">有效密钥</h3>
          <ApiKeysPanel />
        </section>
      ) : null}
    </div>
  );
}
