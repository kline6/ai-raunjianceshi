import { createFileRoute } from "@tanstack/react-router";
import { type FormEvent, useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  ApiError,
  acceptInvitation,
  validateInvitation,
  type InvitationValidation,
} from "@/lib/api-client";

interface AcceptInviteSearch {
  token?: string;
}

function messageForInviteError(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.code === "INVITATION_EXPIRED" || error.status === 410) {
      return "该邀请链接已过期。";
    }
    if (error.code === "INVITATION_REVOKED") {
      return "该邀请链接已被撤销。";
    }
    if (error.code === "INVITATION_ACCEPTED") {
      return "该邀请链接已被接受。";
    }
    if (error.status === 403) {
      return "该邀请是发给另一个邮箱地址的。请使用被邀请的邮箱，或请管理员重新发送邀请。";
    }
  }
  return "该邀请链接无效。";
}

function AcceptInvite(): React.ReactElement {
  const search = Route.useSearch();
  const token = search.token ?? "";
  const [invite, setInvite] = useState<InvitationValidation | null>(null);
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;

    async function load(): Promise<void> {
      if (!token) {
        setError("该邀请链接无效。");
        setLoading(false);
        return;
      }

      try {
        const data = await validateInvitation(token);
        if (active) {
          setInvite(data);
          setEmail(data.email);
          setLoading(false);
        }
      } catch (err) {
        if (active) {
          setError(messageForInviteError(err));
          setLoading(false);
        }
      }
    }

    void load();

    return () => {
      active = false;
    };
  }, [token]);

  const onSubmit = async (event: FormEvent<HTMLFormElement>): Promise<void> => {
    event.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      const result = await acceptInvitation({ token, email, name, password });
      if (result.requires_login) {
        // 被邀请的邮箱已拥有一个活动账号 —— 请使用
        // 那些已有凭证，而不是表单里的密码。
        window.location.assign("/login?next=/dashboard");
      } else {
        window.location.assign("/dashboard");
      }
    } catch (err) {
      setError(messageForInviteError(err));
      setSubmitting(false);
    }
  };

  return (
    <section className="mx-auto flex min-h-full w-full max-w-lg flex-col justify-center gap-6 px-4 py-10">
      <div className="space-y-2 text-center">
        <h2 className="inline-flex items-center gap-2.5 text-[32px] font-extrabold leading-tight tracking-tight text-fg-1">
          <img src="/logo.svg" alt="" className="h-10 w-auto" />
          <span className="first-letter:uppercase">divine</span>
        </h2>
        <p className="text-[15px] text-fg-2">接受你的工作区邀请。</p>
      </div>

      <div className="rounded-xl border border-border bg-card p-6 sm:p-8">
        {loading ? <p className="text-sm text-fg-3">正在校验邀请…</p> : null}

        {!loading && error && !invite ? (
          <div role="alert" className="space-y-2">
            <h1 className="text-[18px] font-semibold text-fg-1">邀请不可用</h1>
            <p className="text-[13px] text-red">{error}</p>
          </div>
        ) : null}

        {!loading && invite ? (
          <div className="space-y-5">
            <dl className="grid gap-3 rounded-lg border border-border bg-bg-elev-2 p-4 text-sm [&_dt]:shrink-0 [&_dd]:wrap-anywhere [&_dd]:text-right">
              <div className="flex items-center justify-between gap-4">
                <dt className="text-fg-4">工作区</dt>
                <dd className="font-medium text-fg-1">{invite.workspace_name}</dd>
              </div>
              <div className="flex items-center justify-between gap-4">
                <dt className="text-fg-4">邮箱</dt>
                <dd className="font-medium text-fg-1">{invite.email}</dd>
              </div>
              <div className="flex items-center justify-between gap-4">
                <dt className="text-fg-4">角色</dt>
                <dd className="font-mono text-[12px] text-fg-1">{invite.role}</dd>
              </div>
            </dl>
            <form
              onSubmit={(event) => {
                void onSubmit(event);
              }}
              className="space-y-4"
            >
              <div className="space-y-2">
                <label htmlFor="invite-email" className="block text-sm font-medium text-fg-1">
                  邮箱
                </label>
                <Input
                  id="invite-email"
                  name="email"
                  type="email"
                  autoComplete="email"
                  value={email}
                  onChange={(event) => setEmail(event.target.value)}
                  required
                  className="h-11 md:text-form-label"
                  data-testid="accept-invite-email"
                />
                <p className="text-xs text-fg-4">
                  必须与被邀请的邮箱一致 —— 此链接仅限本人使用。
                </p>
              </div>

              <div className="space-y-2">
                <label htmlFor="name" className="block text-sm font-medium text-fg-1">
                  名称
                </label>
                <Input
                  id="name"
                  name="name"
                  type="text"
                  autoComplete="name"
                  value={name}
                  onChange={(event) => setName(event.target.value)}
                  required
                  className="h-11 md:text-form-label"
                />
              </div>

              <div className="space-y-2">
                <label htmlFor="invite-password" className="block text-sm font-medium text-fg-1">
                  密码
                </label>
                <Input
                  id="invite-password"
                  name="password"
                  type="password"
                  autoComplete="new-password"
                  value={password}
                  onChange={(event) => setPassword(event.target.value)}
                  required
                  minLength={8}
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
                {submitting ? "正在创建账号…" : "创建账号"}
              </Button>
            </form>
          </div>
        ) : null}
      </div>
    </section>
  );
}

export const Route = createFileRoute("/accept-invite")({
  validateSearch: (search: Record<string, unknown>): AcceptInviteSearch => {
    const token = search["token"];
    return typeof token === "string" ? { token } : {};
  },
  component: AcceptInvite,
});
