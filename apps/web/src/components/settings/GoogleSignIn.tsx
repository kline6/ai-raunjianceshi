import { useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";

import {
  ApiError,
  cancelGoogleLogin,
  fetchGoogleProjects,
  fetchGoogleLoginModels,
  finishGoogleLogin,
  type GoogleBackend,
  type GoogleLoginStart,
  pollGoogleLogin,
  startGoogleLogin,
  submitGoogleCallback,
} from "@/lib/api-client";

import { UnlicensedSessionNotice } from "./UnlicensedSessionNotice";

/** 值得提供的 Vertex 区域；其他区域通过输入填入。 */
const LOCATIONS = [
  "us-central1",
  "us-east4",
  "europe-west4",
  "asia-southeast1",
  "asia-northeast1",
] as const;

function loginError(fallback: string, err: unknown): string {
  return err instanceof ApiError && err.message ? err.message : fallback;
}

/** 使用 Google 登录，并把结果保存为 `google-vertex` 配置。
 *
 * 用哪种传输方式由服务端决定。在 API 自己的机器上，
 * 重定向落在本地回环监听上，这里就只是轮询。在其他地方它
 * 则不行，而 Google 的设备流程不适用于 `cloud-platform`
 * 作用域，因此用户粘贴浏览器最终停留的 URL。
 */
export function GoogleSignIn({
  workspaceId,
  onDone,
  variant,
}: {
  workspaceId: string;
  onDone: () => void;
  /** 带自有 OAuth 客户端的 Code Assist 产品。纯 Google 时省略。 */
  variant?: "antigravity";
}): React.ReactElement {
  const [flow, setFlow] = useState<GoogleLoginStart | null>(null);
  const [pastedUrl, setPastedUrl] = useState("");
  const [pasteAccepted, setPasteAccepted] = useState(false);
  // Antigravity 只有一个后端；只有纯 Google 提供选择。
  const [backend, setBackend] = useState<GoogleBackend>("code_assist");
  const [model, setModel] = useState("gemini-2.5-pro");
  const [project, setProject] = useState("");
  const [location, setLocation] = useState<string>(LOCATIONS[0]);
  const [error, setError] = useState<string | null>(null);

  const startMutation = useMutation({
    mutationFn: () => startGoogleLogin(workspaceId, "auto", variant),
    onSuccess: (started) => {
      setError(null);
      setPasteAccepted(false);
      setPastedUrl("");
      setFlow(started);
      if (started.authorizeUrl) window.open(started.authorizeUrl, "_blank", "noopener");
    },
    onError: (err) => setError(loginError("启动登录失败。", err)),
  });

  // 只有浏览器模式才有需要等待的监听器；粘贴模式则在
  // 用户提交，所以轮询它只会是噪声。
  const isPolling = flow !== null && flow.mode === "browser";
  const statusQuery = useQuery({
    queryKey: ["google-login", workspaceId, flow?.flowId] as const,
    queryFn: () => (flow ? pollGoogleLogin(workspaceId, flow.flowId) : null),
    enabled: isPolling,
    refetchInterval: (query) =>
      query.state.data?.status === "pending" ? (flow?.intervalS ?? 2) * 1000 : false,
  });

  const pasteMutation = useMutation({
    mutationFn: () =>
      flow
        ? submitGoogleCallback(workspaceId, flow.flowId, pastedUrl)
        : Promise.reject(new Error("no sign-in in progress")),
    onSuccess: () => {
      setError(null);
      setPasteAccepted(true);
    },
    onError: (err) => setError(loginError("该 URL 不可用。", err)),
  });

  const finishMutation = useMutation({
    mutationFn: () =>
      flow
        ? finishGoogleLogin(workspaceId, flow.flowId, {
            model,
            backend,
            ...(backend === "vertex" ? { gcpProject: project, gcpLocation: location } : {}),
          })
        : Promise.reject(new Error("no sign-in in progress")),
    onSuccess: () => {
      setFlow(null);
      onDone();
    },
    onError: (err) => setError(loginError("保存登录凭据失败。", err)),
  });

  const cancel = (): void => {
    if (flow) void cancelGoogleLogin(workspaceId, flow.flowId);
    setFlow(null);
    setPasteAccepted(false);
    setPastedUrl("");
    setError(null);
  };

  const ready = pasteAccepted || statusQuery.data?.status === "ready";
  // 只有 Vertex 需要用户提供项目；Code Assist 会自己发现。
  const needsProject = variant === undefined && backend === "vertex";
  const projectsQuery = useQuery({
    queryKey: ["google-projects", workspaceId, flow?.flowId] as const,
    queryFn: () => (flow ? fetchGoogleProjects(workspaceId, flow.flowId) : []),
    enabled: ready && needsProject && flow !== null,
    // 读不到的列表本身就是一个答案，而不是要一直追问的东西。
    retry: false,
  });
  const projects = projectsQuery.data ?? [];

  // 只有 Code Assist 系列后端会在此发布列表；Vertex 不会。
  const modelsQuery = useQuery({
    queryKey: ["google-login-models", workspaceId, flow?.flowId] as const,
    queryFn: () => (flow ? fetchGoogleLoginModels(workspaceId, flow.flowId) : []),
    enabled: ready && !needsProject && flow !== null,
    retry: false,
  });
  const models = modelsQuery.data ?? [];

  const status = pasteAccepted ? "ready" : statusQuery.data?.status;
  const email = pasteMutation.data?.email ?? statusQuery.data?.email;

  return (
    <section
      className="space-y-4 rounded-lg border border-border bg-bg-elev-1 p-5"
      data-testid="google-signin"
    >
      <p className="text-[12.5px] text-fg-3">
        使用 Google 账号认证，无需密钥。Divine 以你的身份调用 Vertex AI，加密保存凭据并自动刷新。你的 Google Cloud 项目需要启用 Vertex AI API 并开通结算。
      </p>

      {flow === null ? (
        <button
          type="button"
          onClick={() => startMutation.mutate()}
          disabled={startMutation.isPending}
          className="inline-flex h-9 items-center justify-center rounded-md bg-accent px-4 text-[13px] font-medium text-accent-fg hover:opacity-90 disabled:opacity-60"
          data-testid="google-signin-start"
        >
          {startMutation.isPending ? "启动中…" : "使用 Google 登录"}
        </button>
      ) : null}

      {flow !== null && status !== "ready" ? (
        <div className="space-y-2 text-[13px] text-fg-1" data-testid="google-signin-pending">
          {flow.mode === "paste" ? (
            <>
              <p>
                在刚打开的标签页中批准登录。浏览器最终会停留在一个无法加载的{" "}
                <code className="font-mono text-[12px] text-fg-3">127.0.0.1</code>{" "}
                页面 —— 这是正常现象。复制该页面的完整地址并粘贴到此处。
              </p>
              <input
                value={pastedUrl}
                onChange={(e) => setPastedUrl(e.target.value)}
                placeholder="http://127.0.0.1:8765/?state=…&code=…"
                aria-label="回调 URL"
                className="w-full rounded-md border border-border bg-bg-base px-3 py-2 font-mono text-[12px] text-fg-1 outline-none focus:border-accent"
                data-testid="google-signin-callback-url"
              />
              <button
                type="button"
                onClick={() => pasteMutation.mutate()}
                disabled={pasteMutation.isPending || pastedUrl.trim() === ""}
                className="inline-flex h-9 items-center justify-center rounded-md bg-accent px-4 text-[13px] font-medium text-accent-fg hover:opacity-90 disabled:opacity-60"
                data-testid="google-signin-submit-url"
              >
                {pasteMutation.isPending ? "检查中…" : "继续"}
              </button>
            </>
          ) : (
            <p>请在新打开的标签页中确认登录，然后回到这里。</p>
          )}
          <p className="text-[12px] text-fg-4">
            {status === "error"
              ? (statusQuery.data?.message ?? "登录失败。")
              : "本次登录将在 15 分钟后失效。"}
          </p>
          <button
            type="button"
            onClick={cancel}
            className="text-[12.5px] text-fg-3 hover:underline"
            data-testid="google-signin-cancel"
          >
            Cancel
          </button>
        </div>
      ) : null}

      {flow !== null && status === "ready" ? (
        <div className="space-y-3" data-testid="google-signin-ready">
          <p className="text-[13px] text-accent">Signed in{email ? ` as ${email}` : ""}.</p>

          {variant === undefined ? (
            <div className="space-y-2">
              <span className="text-[12.5px] font-medium text-fg-1">此登录用于</span>
              {(
                [
                  ["code_assist", "Code Assist 配额 —— 免费，无需 Google Cloud 项目"],
                  ["vertex", "Vertex AI —— 需要已开通计费的项目"],
                ] as const
              ).map(([value, label]) => (
                <label key={value} className="flex items-center gap-2 text-[13px] text-fg-1">
                  <input
                    type="radio"
                    name="google-backend"
                    value={value}
                    checked={backend === value}
                    onChange={() => {
                      setBackend(value);
                      setModel(value === "vertex" ? "google/gemini-2.5-pro" : "gemini-2.5-pro");
                    }}
                    className="accent-accent"
                  />
                  {label}
                </label>
              ))}
            </div>
          ) : null}

          {backend === "code_assist" ? (
            <UnlicensedSessionNotice
              what={variant ? "你的 Antigravity 账号" : "你的 Gemini Code Assist 配额"}
            />
          ) : null}

          {needsProject ? (
            <>
              <div className="space-y-2">
                <label htmlFor="google-project" className="text-[12.5px] font-medium text-fg-1">
                  Google Cloud 项目
                </label>
                {projectsQuery.isLoading ? (
                  <p className="text-[12.5px] text-fg-3">正在查询你的项目…</p>
                ) : projects.length > 0 ? (
                  <select
                    id="google-project"
                    value={project}
                    onChange={(e) => setProject(e.target.value)}
                    required
                    className="w-full rounded-md border border-border bg-bg-base px-3 py-2 text-[13px] text-fg-1 outline-none focus:border-accent"
                    data-testid="google-signin-project-select"
                  >
                    <option value="">选择项目…</option>
                    {projects.map((p) => (
                      <option key={p.projectId} value={p.projectId}>
                        {p.name === p.projectId ? p.projectId : `${p.name} (${p.projectId})`}
                      </option>
                    ))}
                  </select>
                ) : (
                  <>
                    {/* 列表可能不可读 —— Resource Manager 关闭，或没有
                    权限 —— 而登录本身仍然有效，所以要询问。 */}
                    <input
                      id="google-project"
                      autoComplete="off"
                      value={project}
                      onChange={(e) => setProject(e.target.value)}
                      placeholder="my-project-123"
                      required
                      className="w-full rounded-md border border-border bg-bg-base px-3 py-2 text-[13px] text-fg-1 outline-none focus:border-accent"
                      data-testid="google-signin-project-input"
                    />
                    <p className="text-[11.5px] text-fg-4">
                      无法读取你的项目列表。请从 Google Cloud 控制台手动输入项目 ID。
                    </p>
                  </>
                )}
              </div>

              <details className="rounded-md border border-border px-3 py-2">
                <summary className="cursor-pointer text-[12.5px] text-fg-3">高级</summary>
                <div className="mt-3 space-y-2">
                  <label htmlFor="google-location" className="text-[12.5px] font-medium text-fg-1">
                    区域
                  </label>
                  <input
                    id="google-location"
                    list="google-locations"
                    value={location}
                    onChange={(e) => setLocation(e.target.value)}
                    required
                    className="w-full rounded-md border border-border bg-bg-base px-3 py-2 text-[13px] text-fg-1 outline-none focus:border-accent"
                  />
                  <datalist id="google-locations">
                    {LOCATIONS.map((loc) => (
                      <option key={loc} value={loc} />
                    ))}
                  </datalist>
                </div>
              </details>
            </>
          ) : null}

          <div className="space-y-2">
            <label htmlFor="google-model" className="text-[12.5px] font-medium text-fg-1">
              模型
            </label>
            {models.length > 0 ? (
              <select
                id="google-model"
                value={model}
                onChange={(e) => setModel(e.target.value)}
                required
                className="w-full rounded-md border border-border bg-bg-base px-3 py-2 text-[13px] text-fg-1 outline-none focus:border-accent"
                data-testid="google-signin-model-select"
              >
                <option value="">选择模型…</option>
                {models.map((m) => (
                  <option key={m} value={m}>
                    {m}
                  </option>
                ))}
              </select>
            ) : (
              // 该列表没有文档且可能不会再返回；手动输入一个
              // 始终允许，而不是卡在它上面。
              <input
                id="google-model"
                autoComplete="off"
                value={model}
                onChange={(e) => setModel(e.target.value)}
                placeholder="gemini-2.5-pro"
                required
                className="w-full rounded-md border border-border bg-bg-base px-3 py-2 text-[13px] text-fg-1 outline-none focus:border-accent"
                data-testid="google-signin-model-input"
              />
            )}
          </div>

          <button
            type="button"
            onClick={() => finishMutation.mutate()}
            disabled={
              finishMutation.isPending || !model || (needsProject && (!project || !location))
            }
            className="inline-flex h-9 items-center justify-center rounded-md bg-accent px-4 text-[13px] font-medium text-accent-fg hover:opacity-90 disabled:opacity-60"
            data-testid="google-signin-finish"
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
