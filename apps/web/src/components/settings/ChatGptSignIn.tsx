import { useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";

import {
  ApiError,
  cancelChatGptLogin,
  type ChatGptCredentialMode,
  type ChatGptLoginStart,
  finishChatGptLogin,
  pollChatGptLogin,
  startChatGptLogin,
} from "@/lib/api-client";

import { UnlicensedSessionNotice } from "./UnlicensedSessionNotice";

/** 保留这句友好的措辞，但要说清实际返回了什么 —— 一个登录流程若
 *  因路由缺失而失败，读起来与凭证被拒完全一样
 *  否则。 */
function loginError(fallback: string, err: unknown): string {
  if (!(err instanceof ApiError)) return fallback;
  const detail = err.message.trim();
  return detail ? `${fallback} (${err.status}: ${detail})` : `${fallback} (${err.status})`;
}

/** 使用 ChatGPT 登录：启动流程，等待批准，然后保存。
 *
 * 传输方式由服务端决定 —— 浏览器重定向只在
 * 点击者在 API 自己的机器上 —— 因此这里渲染
 * 它交回的两个。
 */
export function ChatGptSignIn({
  workspaceId,
  onDone,
}: {
  workspaceId: string;
  onDone: () => void;
}): React.ReactElement {
  const [flow, setFlow] = useState<ChatGptLoginStart | null>(null);
  const [credentialMode, setCredentialMode] = useState<ChatGptCredentialMode>("api_key");
  const [model, setModel] = useState("");
  const [error, setError] = useState<string | null>(null);

  const startMutation = useMutation({
    mutationFn: () => startChatGptLogin(workspaceId),
    onSuccess: (started) => {
      setError(null);
      setFlow(started);
      if (started.authorizeUrl) window.open(started.authorizeUrl, "_blank", "noopener");
    },
    onError: (err) => setError(loginError("启动登录失败。", err)),
  });

  const statusQuery = useQuery({
    queryKey: ["chatgpt-login", workspaceId, flow?.flowId] as const,
    queryFn: () => (flow ? pollChatGptLogin(workspaceId, flow.flowId) : null),
    enabled: flow !== null,
    refetchInterval: (query) =>
      query.state.data?.status === "pending" ? (flow?.intervalS ?? 5) * 1000 : false,
  });

  const finishMutation = useMutation({
    mutationFn: () =>
      flow
        ? finishChatGptLogin(workspaceId, flow.flowId, { credentialMode, model })
        : Promise.reject(new Error("no sign-in in progress")),
    onSuccess: () => {
      setFlow(null);
      onDone();
    },
    onError: (err) => setError(loginError("保存登录凭据失败。", err)),
  });

  const cancel = (): void => {
    if (flow) void cancelChatGptLogin(workspaceId, flow.flowId);
    setFlow(null);
    setError(null);
  };

  const status = statusQuery.data?.status;

  return (
    <section
      className="space-y-4 rounded-lg border border-border bg-bg-elev-1 p-5"
      data-testid="chatgpt-signin"
    >
      <p className="text-[12.5px] text-fg-3">
        使用 ChatGPT 账号认证，无需密钥。Divine 会加密保存获取到的凭据并自动刷新。该登录使用 Codex CLI 的公共 OAuth 客户端，因为 OpenAI 并未为第三方应用单独发布客户端。
      </p>

      {flow === null ? (
        <button
          type="button"
          onClick={() => startMutation.mutate()}
          disabled={startMutation.isPending}
          className="inline-flex h-9 items-center justify-center rounded-md bg-accent px-4 text-[13px] font-medium text-accent-fg hover:opacity-90 disabled:opacity-60"
          data-testid="chatgpt-signin-start"
        >
          {startMutation.isPending ? "启动中…" : "使用 ChatGPT 登录"}
        </button>
      ) : null}

      {flow !== null && status !== "ready" ? (
        <div className="space-y-2 text-[13px] text-fg-1" data-testid="chatgpt-signin-pending">
          {flow.mode === "device" ? (
            <>
              <p>
                Open{" "}
                <a
                  href={flow.verificationUrl ?? "#"}
                  target="_blank"
                  rel="noreferrer"
                  className="text-accent hover:underline"
                >
                  {flow.verificationUrl}
                </a>{" "}
                并输入以下代码：
              </p>
              <p className="font-mono text-[18px] tracking-widest text-fg-1">{flow.userCode}</p>
            </>
          ) : (
            <p>请在新打开的标签页中确认登录，然后回到这里。</p>
          )}
          <p className="text-[12px] text-fg-4">
            {status === "error"
              ? (statusQuery.data?.message ?? "登录失败。")
              : "等待确认…验证码将在 15 分钟后失效。"}
          </p>
          <button
            type="button"
            onClick={cancel}
            className="text-[12.5px] text-fg-3 hover:underline"
            data-testid="chatgpt-signin-cancel"
          >
            Cancel
          </button>
        </div>
      ) : null}

      {flow !== null && status === "ready" ? (
        <div className="space-y-3" data-testid="chatgpt-signin-ready">
          <p className="text-[13px] text-accent">
            Signed in{statusQuery.data?.account ? ` as ${statusQuery.data.account}` : ""}.
          </p>

          <div className="space-y-2">
            <span className="text-[12.5px] font-medium text-fg-1">此登录用于</span>
            {(
              [
                ["api_key", "使用我账号的 API 密钥（按 API 价格计费）"],
                ["subscription", "使用我的 ChatGPT 订阅（不产生 API 计费）—— 实验性"],
              ] as const
            ).map(([value, label]) => (
              <label key={value} className="flex items-center gap-2 text-[13px] text-fg-1">
                <input
                  type="radio"
                  name="chatgpt-credential-mode"
                  value={value}
                  checked={credentialMode === value}
                  onChange={() => setCredentialMode(value)}
                  className="accent-accent"
                />
                {label}
              </label>
            ))}
          </div>

          {credentialMode === "subscription" ? (
            <UnlicensedSessionNotice what="你的 ChatGPT 订阅" />
          ) : null}

          <div className="space-y-2">
            <label htmlFor="chatgpt-model" className="text-[12.5px] font-medium text-fg-1">
              模型
            </label>
            <input
              id="chatgpt-model"
              autoComplete="off"
              value={model}
              onChange={(e) => setModel(e.target.value)}
              placeholder="gpt-5.6"
              required
              className="w-full rounded-md border border-border bg-bg-base px-3 py-2 text-[13px] text-fg-1 outline-none focus:border-accent"
            />
          </div>

          <button
            type="button"
            onClick={() => finishMutation.mutate()}
            disabled={finishMutation.isPending || !model}
            className="inline-flex h-9 items-center justify-center rounded-md bg-accent px-4 text-[13px] font-medium text-accent-fg hover:opacity-90 disabled:opacity-60"
            data-testid="chatgpt-signin-finish"
          >
            {finishMutation.isPending ? "保存中…" : "保存"}
          </button>
        </div>
      ) : null}

      {error ? (
        <p
          role="alert"
          className="rounded-md border border-red/30 bg-red/10 px-3 py-2 text-[12.5px] text-red"
        >
          {error}
        </p>
      ) : null}
    </section>
  );
}
