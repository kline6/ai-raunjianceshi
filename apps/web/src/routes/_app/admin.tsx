import { useMutation, useQuery } from "@tanstack/react-query";
import { createFileRoute, redirect } from "@tanstack/react-router";
import { useState } from "react";

import { CopyButton } from "@/components/shared/CopyButton";
import { formatTimestamp } from "@/lib/date";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { type CurrentUser } from "@/hooks/use-current-user";
import {
  adminResetPassword,
  api,
  listMembers,
  listPasswordResetRequests,
  type WorkspaceMemberPublic,
} from "@/lib/api-client";
import { useActiveWorkspace } from "@/stores/use-active-workspace";

function AdminScreen(): React.ReactElement {
  const activeWorkspaceId = useActiveWorkspace((s) => s.workspaceId);

  // M1e API 中不存在全局「所有用户」端点；唯一可用的
  // 名册是活动工作区的成员。重置针对 `user_id`，而它
  // `WorkspaceMemberPublic` 所提供的字段。
  const usersQuery = useQuery({
    queryKey: ["admin", "members", activeWorkspaceId],
    queryFn: () => listMembers(activeWorkspaceId ?? ""),
    enabled: activeWorkspaceId !== null,
  });

  const resetRequestsQuery = useQuery({
    queryKey: ["admin", "password-reset-requests"],
    queryFn: () => listPasswordResetRequests(),
  });

  const [resetUser, setResetUser] = useState<WorkspaceMemberPublic | null>(null);
  const [tempPassword, setTempPassword] = useState<string | null>(null);

  const resetMutation = useMutation({
    mutationFn: (userId: string) => adminResetPassword(userId),
    onSuccess: (res) => {
      setTempPassword(res.temporaryPassword);
    },
  });

  const onReset = (member: WorkspaceMemberPublic): void => {
    setResetUser(member);
    setTempPassword(null);
    resetMutation.mutate(member.user_id);
  };

  const requests = resetRequestsQuery.data;

  return (
    <div className="mx-auto max-w-4xl space-y-8">
      <div className="space-y-1">
        <h1 className="text-page-title font-extrabold leading-[1.14] tracking-[-.027em] text-fg-1">管理</h1>
        <p className="text-[13px] text-fg-3">超级管理员用户与账号恢复工具。</p>
      </div>

      <section className="space-y-3">
        <h2 className="text-[15px] font-semibold text-fg-1">用户</h2>
        {usersQuery.isError ? (
          <p
            role="alert"
            className="rounded-md border border-red/30 bg-red/10 px-3 py-2 text-[12.5px] text-red"
          >
            用户列表加载失败，请重试。
          </p>
        ) : (usersQuery.data ?? []).length === 0 ? (
          <p className="text-[13px] text-fg-4">暂无可显示的用户。</p>
        ) : (
          <div className="overflow-hidden rounded-lg border border-border">
            <table className="w-full text-left text-[13px]">
              <thead className="bg-bg-elev-2 text-[11px] uppercase tracking-[0.07em] text-fg-4">
                <tr>
                  <th className="px-3 py-2 font-medium">用户</th>
                  <th className="px-3 py-2 font-medium">邮箱</th>
                  <th className="px-3 py-2 font-medium">角色</th>
                  <th className="px-3 py-2 text-right font-medium">操作</th>
                </tr>
              </thead>
              <tbody>
                {(usersQuery.data ?? []).map((u) => (
                  <tr key={u.user_id} className="border-t border-border" data-testid="user-row">
                    <td className="px-3 py-2 text-fg-1">{u.name}</td>
                    <td className="px-3 py-2 text-fg-3">{u.email}</td>
                    <td className="px-3 py-2 font-mono text-[12px] text-fg-1">{u.role}</td>
                    <td className="px-3 py-2 text-right">
                      <button
                        type="button"
                        disabled={resetMutation.isPending && resetUser?.user_id === u.user_id}
                        onClick={() => onReset(u)}
                        className="rounded-md px-2 py-1 text-[12px] font-medium text-fg-1 hover:bg-bg-elev-2 disabled:opacity-50"
                        data-testid={`reset-${u.user_id}`}
                      >
                        重置密码
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section className="space-y-3">
        <h2 className="text-[15px] font-semibold text-fg-1">密码重置申请</h2>
        {resetRequestsQuery.isError ? (
          <p
            role="alert"
            className="rounded-md border border-red/30 bg-red/10 px-3 py-2 text-[12.5px] text-red"
          >
            密码重置申请加载失败，请重试。
          </p>
        ) : requests && !requests.encryptionConfigured ? (
          <p
            className="rounded-md border border-border bg-bg-elev-1 px-3 py-2 text-[12.5px] text-fg-4"
            data-testid="encryption-not-configured"
          >
            尚未配置加密 —— 重置链接不可用。
          </p>
        ) : (requests?.items ?? []).length === 0 ? (
          <p className="text-[13px] text-fg-4">没有待处理的密码重置申请。</p>
        ) : (
          <div className="overflow-hidden rounded-lg border border-border">
            <table className="w-full text-left text-[13px]">
              <thead className="bg-bg-elev-2 text-[11px] uppercase tracking-[0.07em] text-fg-4">
                <tr>
                  <th className="px-3 py-2 font-medium">邮箱</th>
                  <th className="px-3 py-2 font-medium">申请时间</th>
                  <th className="px-3 py-2 font-medium">重置链接</th>
                </tr>
              </thead>
              <tbody>
                {(requests?.items ?? []).map((req) => (
                  <tr key={req.id} className="border-t border-border" data-testid="reset-request-row">
                    <td className="px-3 py-2 text-fg-1">{req.email}</td>
                    <td className="px-3 py-2 text-fg-3">
                      {formatTimestamp(req.created_at)}
                    </td>
                    <td className="px-3 py-2">
                      {req.resetLink ? (
                        <div className="flex items-center gap-2">
                          <code className="max-w-[260px] flex-1 truncate rounded-md border border-border bg-bg-base px-2 py-1 font-mono text-[11px] text-fg-1">
                            {req.resetLink}
                          </code>
                          <CopyButton value={req.resetLink} label="复制" />
                        </div>
                      ) : (
                        <span className="text-fg-4">—</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <Dialog
        open={resetUser !== null}
        onOpenChange={(open) => {
          if (!open) {
            setResetUser(null);
            setTempPassword(null);
          }
        }}
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>临时密码</DialogTitle>
            <DialogDescription>
              {resetUser ? `${resetUser.email} 的一次性密码。` : ""}
            </DialogDescription>
          </DialogHeader>

          {resetMutation.isPending ? (
            <p className="text-[13px] text-fg-3">生成中…</p>
          ) : resetMutation.isError ? (
            <p
              role="alert"
              className="rounded-md border border-red/30 bg-red/10 px-3 py-2 text-[12.5px] text-red"
            >
              密码重置失败，请重试。
            </p>
          ) : tempPassword ? (
            <div className="space-y-3">
              <div className="flex items-center gap-2">
                <code
                  className="flex-1 truncate rounded-md border border-border bg-bg-base px-3 py-2 font-mono text-[13px] text-fg-1"
                  data-testid="temp-password"
                >
                  {tempPassword}
                </code>
                <CopyButton value={tempPassword} label="复制" />
              </div>
              <p className="text-[12px] text-amber">
                此密码不会再次显示。请立即复制并通过安全渠道分享。
              </p>
            </div>
          ) : null}
        </DialogContent>
      </Dialog>
    </div>
  );
}

export const Route = createFileRoute("/_app/admin")({
  beforeLoad: async ({ context }) => {
    // 仅超级管理员。`_app` 父级守卫已完成用户认证
    // 并缓存 `["auth","me"]`；再读回它并把非超级用户弹回。
    const cached = context.queryClient.getQueryData<CurrentUser>(["auth", "me"]);
    const user =
      cached ??
      (await context.queryClient.ensureQueryData<CurrentUser>({
        queryKey: ["auth", "me"],
        queryFn: async () => (await api.get<CurrentUser>("/auth/me")).data,
      }));
    if (user.is_superuser !== true) {
      throw redirect({ to: "/dashboard" });
    }
  },
  component: AdminScreen,
});
