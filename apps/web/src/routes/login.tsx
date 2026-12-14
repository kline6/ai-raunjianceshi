import { createFileRoute } from "@tanstack/react-router";
import { type FormEvent, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useCapabilities } from "@/stores/use-capabilities";

interface LoginSearch {
  next?: string;
  reason?: string;
}

interface AuthorizeResponse {
  authorization_url: string;
}

/**
 * FastAPI-Users 的 Google OAuth 流程会从
 * `/auth/google/authorize`（它不会直接 302）。我们拉取它，然后
 * 对浏览器做完整重定向。Google 回调之后，API 会设置
 * 会话 cookie，并重定向到 `next`（默认 `/dashboard`）。
 *
 * 后端把 OAuth 路由挂载在应用根路径（而不是在
 * `/api/v1`）—— 已在 `packages/shared/openapi.json` 与
 * `apps/api/src/divine_api/auth/router.py`。Vite 开发代理会转发
 * `/auth/*` 转发到后端（见 `apps/web/vite.config.ts`）。
 */
function Login(): React.ReactElement {
  const { t } = useTranslation();
  const search = Route.useSearch();
  const nextPath = search.next ?? "/dashboard";
  const reason = search.reason;
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // 登录是公开路由（在 `_app` 守卫之外），因此 capabilities 不会被
  // 尚未必然加载。拉取一次，使 Google 按钮的可见性
  // 反映真实的服务端配置，而不是硬编码。
  const capabilities = useCapabilities((s) => s.capabilities);
  useEffect(() => {
    if (useCapabilities.getState().capabilities === null) {
      void useCapabilities.getState().fetch();
    }
  }, []);
  const googleEnabled = capabilities?.auth?.google_oauth_enabled === true;

  const onPasswordLogin = async (event: FormEvent<HTMLFormElement>): Promise<void> => {
    event.preventDefault();
    setSubmitting(true);
    setError(null);

    const body = new URLSearchParams();
    body.set("username", email);
    body.set("password", password);

    try {
      const res = await fetch("/auth/cookie/login", {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/x-www-form-urlencoded" },
        body,
      });
      if (!res.ok) {
        throw new Error("bad_credentials");
      }
      window.location.assign(nextPath);
    } catch {
      setError("邮箱或密码与有效的 Divine 账号不匹配。");
    } finally {
      setSubmitting(false);
    }
  };

  const onGoogle = async (): Promise<void> => {
    const url = `/auth/google/authorize?next=${encodeURIComponent(nextPath)}`;
    const res = await fetch(url, { credentials: "include" });
    if (!res.ok) {
      // 服务端没有返回授权 URL —— 给出友好的提示。
      console.error("Google authorize endpoint returned", res.status);
      return;
    }
    const data = (await res.json()) as AuthorizeResponse;
    window.location.assign(data.authorization_url);
  };

  return (
    <section className="mx-auto flex min-h-full w-full max-w-[480px] flex-col justify-center gap-6 px-4 py-10">
      <div className="space-y-3 text-center">
        <h2 className="inline-flex items-center gap-2.5 text-[32px] font-extrabold leading-tight tracking-tight text-fg-1">
          <img src="/logo.svg" alt="" className="h-10 w-auto" />
          <span className="first-letter:uppercase">divine</span>
        </h2>
        <p className="text-[15px] text-fg-2">
          登录后继续前往{" "}
          <code className="wrap-anywhere font-mono text-sm text-fg-2">{nextPath}</code>.
        </p>
      </div>

      {reason === "removed" ? (
        <div
          role="status"
          data-testid="login-reason-banner"
          className="rounded-lg border border-red/30 bg-red/10 p-3 text-center text-sm text-red"
        >
          {t("auth.reasonRemoved", "Your access to the workspace was revoked by an administrator.")}
        </div>
      ) : reason === "left" ? (
        <div
          role="status"
          data-testid="login-reason-banner"
          className="rounded-lg border border-border bg-elev-1 p-3 text-center text-sm text-fg-2"
        >
          {t("auth.reasonLeft", "You have left the workspace.")}
        </div>
      ) : null}

      <form
        onSubmit={(event) => {
          void onPasswordLogin(event);
        }}
        className="space-y-5 rounded-xl border border-border bg-card p-6 text-left sm:p-8"
      >
        <div className="space-y-2">
          <label htmlFor="email" className="block text-sm font-medium text-fg-1">
            邮箱
          </label>
          <Input
            id="email"
            name="email"
            type="email"
            autoComplete="email"
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            required
            className="h-11 md:text-form-label"
          />
        </div>

        <div className="space-y-2">
          <label htmlFor="password" className="block text-sm font-medium text-fg-1">
            密码
          </label>
          <Input
            id="password"
            name="password"
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            required
            className="h-11 md:text-form-label"
          />
        </div>

        {error ? (
          <p
            role="alert"
            className="rounded-md border border-red/30 bg-red/10 px-3 py-2 text-sm text-red"
          >
            {error}
          </p>
        ) : null}

        <Button type="submit" disabled={submitting} size="lg" className="w-full">
          {submitting ? "登录中…" : "登录"}
        </Button>
      </form>

      {googleEnabled ? (
        <div className="space-y-3 text-center">
          <div className="flex items-center gap-3 text-xs font-medium text-fg-3">
            <span className="h-px flex-1 bg-border" />
            <span>其他方式</span>
            <span className="h-px flex-1 bg-border" />
          </div>
          <Button
            type="button"
            onClick={() => {
              void onGoogle();
            }}
            variant="outline"
            className="w-full"
          >
            使用 Google 登录
          </Button>
        </div>
      ) : null}
      <p className="text-center text-xs text-fg-4">
        © 2026 Divine contributors · Apache-2.0 · open source
      </p>
    </section>
  );
}

export const Route = createFileRoute("/login")({
  validateSearch: (search: Record<string, unknown>): LoginSearch => {
    const next = search["next"];
    const reason = search["reason"];
    return {
      ...(typeof next === "string" ? { next } : {}),
      ...(typeof reason === "string" ? { reason } : {}),
    };
  },
  component: Login,
});
