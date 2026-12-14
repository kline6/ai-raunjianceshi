import { useQueryClient } from "@tanstack/react-query";
import { createFileRoute } from "@tanstack/react-router";
import { type FormEvent, useEffect, useState } from "react";

import { ApiKeysSettingsPanel } from "@/components/settings/ApiKeysSettingsPanel";
import { AutomationPanel } from "@/components/settings/AutomationPanel";
import { CostPanel } from "@/components/settings/CostPanel";
import { ExperimentsPanel } from "@/components/settings/ExperimentsPanel";
import { LlmSettingsPanel } from "@/components/settings/LlmSettingsPanel";
import { MembersPanel } from "@/components/settings/MembersPanel";
import { PromptsPanel } from "@/components/settings/PromptsPanel";
import { VariablesTable } from "@/components/settings/VariablesTable";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useCurrentUser } from "@/hooks/use-current-user";
import { ApiError, changeOwnPassword } from "@/lib/api-client";
import { useActiveWorkspace } from "@/stores/use-active-workspace";

interface SettingsSearch {
  /** 由 `_app` 的 must_change_password 守卫设置，用于强制打开账号页签。 */
  force_password?: string;
  /** 深链支持（例如引导卡片会打开 API 密钥页签）。 */
  tab?: string;
}

/** 允许查看「成员」页签的角色（OWNER + ADMIN）。 */
function canSeeMembers(role: string | undefined): boolean {
  return role === "OWNER" || role === "ADMIN";
}

function SettingsScreen(): React.ReactElement {
  const search = Route.useSearch();
  const navigate = Route.useNavigate();
  const { data: user } = useCurrentUser();
  const activeWorkspaceId = useActiveWorkspace((s) => s.workspaceId);

  const activeMembership =
    user.memberships.find((m) => m.workspace_id === activeWorkspaceId) ?? user.memberships[0];
  const role = activeMembership?.role;
  const workspaceId = activeMembership?.workspace_id ?? activeWorkspaceId;
  const workspaceName = activeMembership?.workspace.name;

  // 强制状态以服务端为准。旧链接中的提示参数不能要求用户重复修改密码。
  const forcePassword = user.must_change_password === true;
  const showMembers = canSeeMembers(role);
  // QA 及以上可创建/吊销 API 密钥；创建的密钥以 QA 身份认证，
  // 因此 VIEWER 在这里保持只读。
  const canWriteApiKeys = role === "OWNER" || role === "ADMIN" || role === "QA";
  const requestedTab = search.tab ?? "account";
  const available =
    requestedTab === "account" ||
    (requestedTab === "members" && showMembers) ||
    (workspaceId && ["llm", "automation", "variables", "api-keys"].includes(requestedTab));
  const tab = !forcePassword && available ? requestedTab : "account";

  // 清理已失效的深链时替换当前历史项，避免后退时重新出现旧的强制提示。
  useEffect(() => {
    if (requestedTab === tab && (forcePassword || search.force_password === undefined)) return;
    void navigate({
      replace: true,
      search: forcePassword ? { force_password: "1" } : tab === "account" ? {} : { tab },
    });
  }, [forcePassword, navigate, requestedTab, search.force_password, tab]);

  return (
    <div className="mx-auto max-w-3xl space-y-6">
      <div className="space-y-1">
        <h1 className="text-page-title font-extrabold leading-[1.14] tracking-[-.027em] text-fg-1">设置</h1>
        <p className="text-[13px] text-fg-3">管理你的账号与工作区成员。</p>
      </div>

      {forcePassword ? (
        <div
          role="alert"
          className="rounded-md border border-amber/30 bg-amber/10 px-4 py-3 text-[13px] text-amber"
          data-testid="force-password-banner"
        >
          继续操作前必须先修改密码。
        </div>
      ) : null}
      <Tabs
        value={tab}
        onValueChange={(value) => {
          if (!forcePassword) void navigate({ search: value === "account" ? {} : { tab: value } });
        }}
      >
        <TabsList>
          <TabsTrigger value="account">账号</TabsTrigger>
          {showMembers ? <TabsTrigger value="members" disabled={forcePassword}>成员</TabsTrigger> : null}
          {workspaceId ? <TabsTrigger value="llm" disabled={forcePassword}>LLM</TabsTrigger> : null}
          {workspaceId ? <TabsTrigger value="automation" disabled={forcePassword}>自动化</TabsTrigger> : null}
          {workspaceId ? <TabsTrigger value="variables" disabled={forcePassword}>变量与密钥</TabsTrigger> : null}
          {workspaceId ? <TabsTrigger value="api-keys" disabled={forcePassword}>API 密钥</TabsTrigger> : null}
        </TabsList>

        <TabsContent value="account" className="pt-4">
          <AccountTab />
        </TabsContent>

        {showMembers && workspaceId ? (
          <TabsContent value="members" className="pt-4">
            <MembersPanel workspaceId={workspaceId} workspaceName={workspaceName} currentRole={role} />
          </TabsContent>
        ) : null}

        {workspaceId ? (
          <TabsContent value="llm" className="space-y-8 pt-4">
            <LlmSettingsPanel workspaceId={workspaceId} canWrite={showMembers} />
            <CostPanel workspaceId={workspaceId} />
            <PromptsPanel canWrite={showMembers} />
            <ExperimentsPanel canWrite={showMembers} />
          </TabsContent>
        ) : null}

        {workspaceId ? (
          <TabsContent value="automation" className="pt-4">
            <AutomationPanel workspaceId={workspaceId} canWrite={showMembers} />
          </TabsContent>
        ) : null}

        {workspaceId ? (
          <TabsContent value="variables" className="pt-4">
            <VariablesTable scope="workspace" workspaceId={workspaceId} />
          </TabsContent>
        ) : null}

        {workspaceId ? (
          <TabsContent value="api-keys" className="pt-4">
            <ApiKeysSettingsPanel canWrite={canWriteApiKeys} />
          </TabsContent>
        ) : null}
      </Tabs>
    </div>
  );
}

function AccountTab(): React.ReactElement {
  const queryClient = useQueryClient();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState(false);

  const onSubmit = async (event: FormEvent<HTMLFormElement>): Promise<void> => {
    event.preventDefault();
    setError(null);
    setSuccess(false);

    if (next.length < 8) {
      setError("新密码至少需要 8 个字符。");
      return;
    }
    if (next !== confirm) {
      setError("新密码与确认密码不一致。");
      return;
    }

    setSubmitting(true);
    try {
      await changeOwnPassword({ current_password: current, new_password: next });
      // 重新拉取当前用户，以便清除 `must_change_password` 并
      // `_app` 守卫不再强制用户进入这个页面。
      await queryClient.invalidateQueries({ queryKey: ["auth", "me"] });
      setCurrent("");
      setNext("");
      setConfirm("");
      setSuccess(true);
    } catch (err) {
      if (err instanceof ApiError && (err.status === 400 || err.status === 401)) {
        setError("当前密码不正确。");
      } else {
        setError("密码修改失败，请重试。");
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <section className="max-w-md space-y-4 rounded-lg border border-border bg-bg-elev-1 p-5">
      <h2 className="text-[15px] font-semibold text-fg-1">修改密码</h2>
      <form
        onSubmit={(event) => {
          void onSubmit(event);
        }}
        className="space-y-4"
      >
        <div className="space-y-2">
          <label htmlFor="current-password" className="text-[12.5px] font-medium text-fg-1">
            当前密码
          </label>
          <input
            id="current-password"
            name="current_password"
            type="password"
            autoComplete="current-password"
            required
            value={current}
            onChange={(e) => setCurrent(e.target.value)}
            className="w-full rounded-md border border-border bg-bg-base px-3 py-2 text-[13px] text-fg-1 outline-none focus:border-accent"
          />
        </div>

        <div className="space-y-2">
          <label htmlFor="new-password" className="text-[12.5px] font-medium text-fg-1">
            新密码
          </label>
          <input
            id="new-password"
            name="new_password"
            type="password"
            autoComplete="new-password"
            required
            minLength={8}
            value={next}
            onChange={(e) => setNext(e.target.value)}
            className="w-full rounded-md border border-border bg-bg-base px-3 py-2 text-[13px] text-fg-1 outline-none focus:border-accent"
          />
        </div>

        <div className="space-y-2">
          <label htmlFor="confirm-password" className="text-[12.5px] font-medium text-fg-1">
            确认新密码
          </label>
          <input
            id="confirm-password"
            name="confirm_password"
            type="password"
            autoComplete="new-password"
            required
            minLength={8}
            value={confirm}
            onChange={(e) => setConfirm(e.target.value)}
            className="w-full rounded-md border border-border bg-bg-base px-3 py-2 text-[13px] text-fg-1 outline-none focus:border-accent"
          />
        </div>

        {error ? (
          <p
            role="alert"
            className="rounded-md border border-red/30 bg-red/10 px-3 py-2 text-[12.5px] text-red"
          >
            {error}
          </p>
        ) : null}

        {success ? (
          <p
            role="status"
            className="rounded-md border border-accent/30 bg-accent/10 px-3 py-2 text-[12.5px] text-accent"
          >
            密码已修改。
          </p>
        ) : null}

        <button
          type="submit"
          disabled={submitting}
          className="inline-flex h-9 w-full items-center justify-center rounded-md bg-accent px-4 text-[13px] font-medium text-accent-fg hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-60"
          data-testid="change-password-submit"
        >
          {submitting ? "修改中…" : "修改密码"}
        </button>
      </form>
    </section>
  );
}

export const Route = createFileRoute("/_app/settings")({
  validateSearch: (search: Record<string, unknown>): SettingsSearch => {
    const force = search["force_password"];
    const tab = search["tab"];
    return {
      ...(typeof force === "string" ? { force_password: force } : {}),
      ...(typeof tab === "string" ? { tab } : {}),
    };
  },
  component: SettingsScreen,
});
