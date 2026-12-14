import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import {
  deleteLlmConfig,
  fetchLlmConfig,
  type LlmConfigWriteBody,
  type LlmTestResult,
  putLlmConfig,
  testLlmConfig,
} from "@/lib/api-client";

import { providerLabel, vendorById, vendorForProvider, vendorsInGroup } from "@/lib/llm-vendors";
import { useCapabilities } from "@/stores/use-capabilities";

import { ChatGptSignIn } from "./ChatGptSignIn";
import { GoogleSignIn } from "./GoogleSignIn";

const CUSTOM_VENDOR = "custom";

interface LlmSettingsPanelProps {
  workspaceId: string;
  /** ADMIN 及以上可写；其余人看到只读状态。 */
  canWrite: boolean;
}

export function LlmSettingsPanel({
  workspaceId,
  canWrite,
}: LlmSettingsPanelProps): React.ReactElement {
  const queryClient = useQueryClient();
  const configQuery = useQuery({
    queryKey: ["workspace", workspaceId, "llm-config"],
    queryFn: () => fetchLlmConfig(workspaceId),
  });

  // 服务商是用户选的那个；最终存储哪个 provider 键取决于
  // 它们如何向它认证（见 lib/llm-vendors）。
  const [vendorId, setVendorId] = useState("anthropic");
  const [authMethod, setAuthMethod] = useState<"api_key" | "oauth">("api_key");
  const [model, setModel] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [testResult, setTestResult] = useState<LlmTestResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [hasUnsavedChanges, setHasUnsavedChanges] = useState(false);
  const [testingTrigger, setTestingTrigger] = useState<"banner" | "form" | null>(null);

  const vendor = vendorById(vendorId);
  // 没有登录方式的服务商只有一条入口，因此单选按钮不显示，
  // 该选择永远不会指向一个不存在的流程。
  // 没有密钥路径的服务商始终处于登录流程；没有登录方式的服务商则永远不会。
  const signingIn =
    vendor?.oauth !== undefined && (vendor.oauthOnly === true || authMethod === "oauth");

  const body = (): LlmConfigWriteBody => {
    const next: LlmConfigWriteBody = {
      provider: vendor?.apiKeyProvider ?? vendorId,
      model,
      config: vendor?.needsBaseUrl && baseUrl ? { base_url: baseUrl } : {},
    };
    if (apiKey) next.apiKey = apiKey;
    return next;
  };

  const refresh = async (): Promise<void> => {
    await queryClient.invalidateQueries({ queryKey: ["workspace", workspaceId, "llm-config"] });
    // 就绪状态可能已变化 —— 重新拉取 capabilities，使门禁 UI 更新。
    await queryClient.invalidateQueries({ queryKey: ["capabilities"] });
    // 立即同步 Zustand 中的 capabilities，使 AI 面板、状态 chip 与门禁功能无需刷新即可更新
    void useCapabilities.getState().fetch();
  };

  const saveMutation = useMutation({
    mutationFn: () => putLlmConfig(workspaceId, body()),
    onSuccess: () => {
      setError(null);
      setApiKey("");
      setHasUnsavedChanges(false);
      void refresh();
    },
    onError: () => setError("保存 LLM 配置失败。请检查服务商与密钥。"),
  });

  const testMutation = useMutation({
    mutationFn: () => testLlmConfig(workspaceId),
    onSuccess: (r) => {
      setTestResult(r);
      if (r.ok) {
        setHasUnsavedChanges(false);
        void refresh();
      }
    },
    onError: () => setError("连接测试执行失败。"),
    onSettled: () => setTestingTrigger(null),
  });

  const removeMutation = useMutation({
    mutationFn: () => deleteLlmConfig(workspaceId),
    onSuccess: () => {
      setTestResult(null);
      void refresh();
    },
  });

  const active = configQuery.data;

  // 当 capabilities 被外部改变时自动同步（例如通过顶栏状态徽标）
  const llmStatus = useCapabilities((state) => state.capabilities?.llm?.status);
  useEffect(() => {
    if (llmStatus === "ready") {
      void queryClient.invalidateQueries({ queryKey: ["workspace", workspaceId, "llm-config"] });
    }
  }, [llmStatus, queryClient, workspaceId]);

  // 当活动配置加载且用户没有未保存的修改时预填表单
  useEffect(() => {
    if (active && !hasUnsavedChanges) {
      const v = vendorForProvider(active.provider);
      if (v) setVendorId(v.id);
      if (active.authMethod === "oauth" || active.authMethod === "api_key") {
        setAuthMethod(active.authMethod);
      }
      setModel(active.model ?? "");
      const base =
        typeof active.config["base_url"] === "string" ? active.config["base_url"] : "";
      setBaseUrl(base);
    }
  }, [active, hasUnsavedChanges]);

  const handleTestOrSaveAndTest = async (trigger: "banner" | "form" = "form"): Promise<void> => {
    setError(null);
    setTestingTrigger(trigger);
    if (!active || hasUnsavedChanges) {
      try {
        await saveMutation.mutateAsync();
        testMutation.mutate();
      } catch {
        // saveMutation.onError 展示面向用户的错误信息
        setTestingTrigger(null);
      }
    } else {
      testMutation.mutate();
    }
  };

  return (
    <section className="max-w-xl space-y-5" data-testid="llm-settings-panel">
      <div className="rounded-lg border border-border bg-bg-elev-1 p-5">
        <h2 className="text-[15px] font-semibold text-fg-1">LLM 服务商</h2>
        <p className="mt-1 text-[12.5px] text-fg-3">
          自带模型。保存并校验一个服务商即可解锁 MCP 执行与 AI 功能。密钥会加密保存，之后不再显示。
        </p>

        <div className="mt-4 text-[13px] text-fg-1" data-testid="llm-current-status">
          {configQuery.isLoading ? (
            <span className="text-fg-3">加载中…</span>
          ) : active ? (
            active.status === "validation_required" ? (
              <div
                className="space-y-3 rounded-md border border-amber/40 bg-amber/10 p-3.5"
                data-testid="llm-validation-warning-banner"
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="flex items-start gap-2.5">
                    <span className="mt-0.5 text-base leading-none" aria-hidden="true">
                      ⚠️
                    </span>
                    <div className="space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-[13px] font-semibold text-fg-1">
                          当前：<strong>{providerLabel(active.provider)}</strong> / {active.model}
                        </span>
                        <span className="rounded bg-amber/20 px-1.5 py-0.5 font-mono text-[11px] font-semibold text-amber uppercase tracking-wider">
                          待校验
                        </span>
                      </div>
                      <p className="text-[12px] text-fg-2">
                        配置已保存，但连接尚未验证。连接成功之前，AI 功能（助手对话、AI 生成器）保持锁定。
                      </p>
                      {active.apiKeyHint ? (
                        <span className="font-mono text-[11px] text-fg-4">{active.apiKeyHint}</span>
                      ) : null}
                      {typeof active.config["base_url"] === "string" && active.config["base_url"] ? (
                        <span className="block truncate font-mono text-[11px] text-fg-4">
                          {active.config["base_url"]}
                        </span>
                      ) : null}
                    </div>
                  </div>
                  {canWrite ? (
                    <button
                      type="button"
                      onClick={() => removeMutation.mutate()}
                      className="shrink-0 text-[12px] text-red hover:underline"
                      data-testid="llm-remove"
                    >
                      Remove
                    </button>
                  ) : null}
                </div>

                {canWrite ? (
                  <div className="flex items-center gap-3 pt-1">
                    <button
                      type="button"
                      onClick={() => void handleTestOrSaveAndTest("banner")}
                      disabled={testMutation.isPending || saveMutation.isPending}
                      className="inline-flex h-8 items-center justify-center gap-1.5 rounded-md bg-amber px-3 text-[12px] font-semibold text-black hover:bg-amber/90 disabled:opacity-60 transition-opacity"
                      data-testid="llm-verify-banner-btn"
                    >
                      {testingTrigger === "banner"
                        ? "正在校验连接…"
                        : "⚡ 立即验证连接"}
                    </button>
                    <span className="text-[11px] text-fg-3">执行一次 1 token 的快速往返测试</span>
                  </div>
                ) : null}
              </div>
            ) : (
              <div className="flex items-center justify-between rounded-md border border-accent/30 bg-accent/10 px-3 py-2">
                <span className="min-w-0">
                  Active: <strong>{providerLabel(active.provider)}</strong> / {active.model}{" "}
                  <span className="text-fg-3">({active.status.replaceAll("_", " ")})</span>
                  {active.apiKeyHint ? (
                    <span className="ml-2 font-mono text-fg-4">{active.apiKeyHint}</span>
                  ) : null}
                  {active.authMethod === "oauth" ? (
                    <span className="ml-2 text-violet" data-testid="llm-oauth-account">
                      signed in{active.oauthAccount ? ` as ${active.oauthAccount}` : ""}
                    </span>
                  ) : null}
                  {typeof active.config["base_url"] === "string" && active.config["base_url"] ? (
                    <span className="mt-0.5 block truncate font-mono text-[11px] text-fg-4">
                      {active.config["base_url"]}
                    </span>
                  ) : null}
                </span>
                {canWrite ? (
                  <button
                    type="button"
                    onClick={() => removeMutation.mutate()}
                    className="text-[12.5px] text-red hover:underline"
                    data-testid="llm-remove"
                  >
                    Remove
                  </button>
                ) : null}
              </div>
            )
          ) : (
            <span className="text-fg-3" data-testid="llm-none">
              尚未配置 LLM。手动测试管理仍然可用。
            </span>
          )}
        </div>
      </div>

      {canWrite ? (
        <div
          className="space-y-4 rounded-lg border border-border bg-bg-elev-1 p-5"
          data-testid="llm-vendor-picker"
        >
          <div className="space-y-2">
            <label htmlFor="llm-provider" className="text-[12.5px] font-medium text-fg-1">
              服务商
            </label>
            <select
              id="llm-provider"
              value={vendorId}
              onChange={(e) => {
                setVendorId(e.target.value);
                setHasUnsavedChanges(true);
                // 新服务商可能不提供登录方式；从其入口开始
                // 每个服务商都有的。
                setAuthMethod("api_key");
                setTestResult(null);
              }}
              className="w-full rounded-md border border-border bg-bg-base px-3 py-2 text-[13px] text-fg-1 outline-none focus:border-accent"
            >
              <optgroup label="托管服务商">
                {vendorsInGroup("cloud").map((v) => (
                  <option key={v.id} value={v.id}>
                    {v.label}
                  </option>
                ))}
              </optgroup>
              <optgroup label="自托管服务商">
                {vendorsInGroup("local").map((v) => (
                  <option key={v.id} value={v.id}>
                    {v.label}
                  </option>
                ))}
              </optgroup>
              <optgroup label="其他">
                {vendorsInGroup("other").map((v) => (
                  <option key={v.id} value={v.id}>
                    {v.label}
                  </option>
                ))}
              </optgroup>
            </select>
            {vendorId === CUSTOM_VENDOR ? (
              <p className="text-[11.5px] text-fg-4">
                任何兼容 OpenAI 的端点：LLM 网关/路由、LiteLLM 代理或自托管推理服务器。将 Base URL 指向其 <code>/v1</code> 根路径。
              </p>
            ) : null}
          </div>

          {vendor?.oauth && !vendor.oauthOnly ? (
            <fieldset className="flex gap-4" data-testid="llm-auth-method">
              <legend className="px-1 text-[12.5px] font-medium text-fg-1">身份认证</legend>
              {(
                [
                  // 读起来像一个动作，并让它下面的字段成为唯一
                  // 屏幕上标注为「API key」的东西。
                  ["api_key", "粘贴密钥"],
                  ["oauth", vendor.oauth.label],
                ] as const
              ).map(([value, label]) => (
                <label key={value} className="flex items-center gap-2 text-[13px] text-fg-1">
                  <input
                    type="radio"
                    name="llm-auth-method"
                    value={value}
                    checked={authMethod === value}
                    onChange={() => {
                      setAuthMethod(value);
                      setHasUnsavedChanges(true);
                    }}
                    className="accent-accent"
                  />
                  {label}
                </label>
              ))}
            </fieldset>
          ) : null}
        </div>
      ) : null}

      {canWrite && signingIn && vendor?.oauth?.flow === "chatgpt" ? (
        <ChatGptSignIn workspaceId={workspaceId} onDone={refresh} />
      ) : null}

      {canWrite && signingIn && vendor?.oauth?.flow === "google" ? (
        <GoogleSignIn workspaceId={workspaceId} onDone={refresh} />
      ) : null}

      {canWrite && signingIn && vendor?.oauth?.flow === "antigravity" ? (
        <GoogleSignIn workspaceId={workspaceId} onDone={refresh} variant="antigravity" />
      ) : null}

      {canWrite && !signingIn ? (
        <form
          className="space-y-4 rounded-lg border border-border bg-bg-elev-1 p-5"
          onSubmit={(e) => {
            e.preventDefault();
            saveMutation.mutate();
          }}
        >
          <div className="space-y-2">
            <label htmlFor="llm-model" className="text-[12.5px] font-medium text-fg-1">
              模型
            </label>
            <input
              id="llm-model"
              autoComplete="off"
              value={model}
              onChange={(e) => {
                setModel(e.target.value);
                setHasUnsavedChanges(true);
              }}
              placeholder="claude-sonnet-4-5"
              required
              className="w-full rounded-md border border-border bg-bg-base px-3 py-2 text-[13px] text-fg-1 outline-none focus:border-accent"
            />
          </div>

          {vendor?.needsBaseUrl ? (
            <div className="space-y-2">
              <label htmlFor="llm-base-url" className="text-[12.5px] font-medium text-fg-1">
                基础 URL
              </label>
              <input
                id="llm-base-url"
                value={baseUrl}
                onChange={(e) => {
                  setBaseUrl(e.target.value);
                  setHasUnsavedChanges(true);
                }}
                placeholder={
                  vendorId === CUSTOM_VENDOR
                    ? "https://your-gateway.example.com/v1"
                    : "http://localhost:11434"
                }
                required={vendorId === CUSTOM_VENDOR}
                className="w-full rounded-md border border-border bg-bg-base px-3 py-2 text-[13px] text-fg-1 outline-none focus:border-accent"
              />
            </div>
          ) : null}

          {!vendor?.keyless ? (
            <div className="space-y-2">
              <label htmlFor="llm-api-key" className="text-[12.5px] font-medium text-fg-1">
                API 密钥{vendorId === CUSTOM_VENDOR ? "（可选）" : ""}
              </label>
              <input
                id="llm-api-key"
                type="password"
                value={apiKey}
                onChange={(e) => {
                  setApiKey(e.target.value);
                  setHasUnsavedChanges(true);
                }}
                placeholder={active ? "•••••••• (rotate)" : "sk-…"}
                autoComplete="off"
                className="w-full rounded-md border border-border bg-bg-base px-3 py-2 text-[13px] text-fg-1 outline-none focus:border-accent"
              />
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

          {testResult ? (
            <div
              role="status"
              data-testid="llm-test-result"
              className={`space-y-1 rounded-md border px-3 py-2 text-[12.5px] ${
                testResult.ok
                  ? "border-accent/30 bg-accent/10 text-accent"
                  : "border-red/30 bg-red/10 text-red"
              }`}
            >
              <p>
                {testResult.ok
                  ? `成功 — ${testResult.modelEcho} (${testResult.latencyMs}ms)`
                  : `失败 — ${testResult.error?.code ?? "ERROR"}: ${testResult.error?.message ?? ""}`}
              </p>
              {!testResult.ok && testResult.error?.code === "UPSTREAM_DISCONNECTED" ? (
                <p className="text-[11px] text-fg-3">
                  提示：上游连接被关闭或重置。如果使用本地 LLM 或代理（例如端口 20128/11434），请检查代理是否正常运行且可访问。
                </p>
              ) : null}
            </div>
          ) : null}

          <div className="flex gap-2">
            <button
              type="submit"
              disabled={saveMutation.isPending || !model}
              className="inline-flex h-9 items-center justify-center rounded-md bg-accent px-4 text-[13px] font-medium text-accent-fg hover:opacity-90 disabled:opacity-60"
              data-testid="llm-save"
            >
              {saveMutation.isPending ? "保存中…" : "保存"}
            </button>
            <button
              type="button"
              onClick={() => void handleTestOrSaveAndTest("form")}
              disabled={
                testMutation.isPending ||
                saveMutation.isPending ||
                !model ||
                Boolean(vendor?.needsBaseUrl && !baseUrl)
              }
              className="inline-flex h-9 items-center justify-center rounded-md border border-border px-4 text-[13px] font-medium text-fg-1 hover:bg-bg-elev-2 disabled:opacity-60"
              data-testid="llm-test"
            >
              {testingTrigger === "form" ? "测试中…" : "测试连接"}
            </button>
          </div>
          {!active || hasUnsavedChanges ? (
            <p className="text-[11.5px] text-fg-4">
              {model
                ? "测试连接前会先保存草稿。"
                : "请先保存，再测试连接。"}
            </p>
          ) : null}
        </form>
      ) : null}
    </section>
  );
}
