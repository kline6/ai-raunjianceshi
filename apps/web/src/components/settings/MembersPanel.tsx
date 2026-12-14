import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";

import { CopyButton } from "@/components/shared/CopyButton";
import { X } from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { usePermissions } from "@/hooks/use-permissions";
import type { CurrentUser } from "@/hooks/use-current-user";
import { broadcastWorkspaceSwitch, logoutAndRedirect } from "@/lib/auth-session";
import { useWorkspaceStream } from "@/lib/ws-client";
import { useActiveProject } from "@/stores/use-active-project";
import { useActiveWorkspace } from "@/stores/use-active-workspace";
import { useCapabilities } from "@/stores/use-capabilities";
import {
  ApiError,
  api,
  changeWorkspaceMemberRole,
  createInvitation,
  type InvitationOut,
  type InvitationStatus,
  invitationStatus,
  listInvitations,
  listMembers,
  lookupInviteEmail,
  removeWorkspaceMember,
  resendInvitation,
  revokeInvitation,
  updateInvitationRole,
  type Role,
  type WorkspaceMemberPublic,
} from "@/lib/api-client";

/** 在途邮箱与既有条目比对前的防抖延迟
 * 账号（M1e-9 自动补全 chip）—— 足够长，可跳过输入中途的请求。 */
const EMAIL_LOOKUP_DEBOUNCE_MS = 400;

/** 邀请创建仅限 ADMIN/QA/VIEWER —— OWNER 仍是单独的操作。 */
const INVITE_ROLES: Role[] = ["ADMIN", "QA", "VIEWER"];
const ROLE_OPTIONS = INVITE_ROLES.map((r) => (
  <option key={r} value={r}>
    {r}
  </option>
));

/** 允许管理邀请的角色（OWNER + ADMIN）。 */
function canManageInvites(role: string | undefined): boolean {
  return role === "OWNER" || role === "ADMIN";
}

const STATUS_STYLE: Record<InvitationStatus, string> = {
  pending: "text-amber",
  accepted: "text-accent",
  revoked: "text-fg-4",
  declined: "text-fg-4",
  expired: "text-red",
};

const STATUS_KEY: Record<InvitationStatus, string> = {
  pending: "members.statusPending",
  accepted: "members.statusAccepted",
  revoked: "members.statusRevoked",
  declined: "members.statusDeclined",
  expired: "members.statusExpired",
};

interface MembersPanelProps {
  workspaceId: string;
  workspaceName?: string | undefined;
  /** 当前用户在该工作区中的角色；用于控制「邀请」入口是否可用。 */
  currentRole: string | undefined;
}

export function MembersPanel({
  workspaceId,
  workspaceName,
  currentRole,
}: MembersPanelProps): React.ReactElement {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const permissions = usePermissions(currentRole);
  const { isOwner, canManageMembers, userId: currentUserId } = permissions;
  const isAdmin = canManageInvites(currentRole);

  const membersQuery = useQuery({
    queryKey: ["workspace", workspaceId, "members"],
    queryFn: () => listMembers(workspaceId),
    staleTime: 5_000,
    refetchInterval: 10_000,
  });

  const invitesQuery = useQuery({
    queryKey: ["workspace", workspaceId, "invitations"],
    queryFn: () => listInvitations(workspaceId),
    enabled: isAdmin,
    staleTime: 5_000,
    refetchInterval: 10_000,
  });

  const [inviteOpen, setInviteOpen] = useState(false);
  const [inviteInitialEmail, setInviteInitialEmail] = useState("");
  const [created, setCreated] = useState<InvitationOut | null>(null);
  const [removeTarget, setRemoveTarget] = useState<WorkspaceMemberPublic | null>(null);

  const invalidateMembers = (): void => {
    void queryClient.invalidateQueries({ queryKey: ["workspace", workspaceId, "members"] });
  };

  const invalidateInvites = (): void => {
    void queryClient.invalidateQueries({ queryKey: ["workspace", workspaceId, "invitations"] });
  };

  useWorkspaceStream(
    (event) => {
      if (event.event === "invitation.resolved") {
        invalidateInvites();
        invalidateMembers();
      }
      if (
        event.event === "workspace.member.role_changed" ||
        event.event === "workspace.member.removed" ||
        event.event === "workspace.member.joined"
      ) {
        invalidateMembers();
        if (event.event === "workspace.member.role_changed" && event.data.userId === currentUserId) {
          void queryClient.invalidateQueries({ queryKey: ["auth", "me"] });
        }
      }
      if (
        event.event === "workspace.invitation.created" ||
        event.event === "workspace.invitation.updated" ||
        event.event === "workspace.invitation.revoked" ||
        event.event === "workspace.invitation.accepted"
      ) {
        if (
          event.event === "workspace.invitation.revoked" ||
          event.event === "workspace.invitation.accepted"
        ) {
          const invData = event.data as { invitationId?: string; email?: string };
          setCreated((prev) => {
            if (!prev) return null;
            if (invData.invitationId && prev.id === invData.invitationId) return null;
            if (invData.email && prev.email.toLowerCase() === invData.email.toLowerCase()) return null;
            return prev;
          });
        }
        invalidateInvites();
      }
    },
    () => {
      invalidateMembers();
      invalidateInvites();
    },
  );

  const roleMutation = useMutation({
    mutationFn: ({ userId, role }: { userId: string; role: Role }) =>
      changeWorkspaceMemberRole(workspaceId, userId, role),
    onSuccess: (updated) => {
      toast.success("成员角色已更新");
      invalidateMembers();
      if (updated.user_id === currentUserId) {
        void queryClient.invalidateQueries({ queryKey: ["auth", "me"] });
      }
    },
    onError: (err) => {
      const msg =
        err instanceof ApiError &&
        (err.code === "SOLE_OWNER_PROTECTED" || err.message?.toLowerCase().includes("sole"))
          ? "唯一剩余的所有者角色不可修改。请先将另一位成员提升为所有者。"
          : err instanceof ApiError &&
              (err.code === "OWNER_GRANT_REQUIRES_OWNER" ||
                err.message?.toLowerCase().includes("only an owner"))
            ? "只有工作区所有者才能修改所有者角色或授予所有者角色。"
            : err instanceof ApiError
              ? err.message
              : "更新成员角色失败。";
      toast.error("角色更新失败", { description: msg });
    },
  });

  const removeMutation = useMutation({
    mutationFn: (userId: string) => removeWorkspaceMember(workspaceId, userId),
    onSuccess: async (_, userId) => {
      setRemoveTarget(null);
      if (userId === currentUserId) {
        try {
          const freshMe = (await api.get<CurrentUser>("/auth/me")).data;
          queryClient.setQueryData<CurrentUser>(["auth", "me"], freshMe);
          const remaining = freshMe.memberships.filter((m) => m.workspace_id !== workspaceId);
          if (remaining.length > 0) {
            const nextWs = remaining[0]!;
            useActiveWorkspace.getState().setWorkspaceId(nextWs.workspace_id);
            useActiveProject.getState().setProjectId(null);
            broadcastWorkspaceSwitch(nextWs.workspace_id);
            void queryClient.cancelQueries();
            void queryClient.invalidateQueries();
            void useCapabilities.getState().fetch();
            toast.info(t("workspace.leftTitle", "已离开工作区"), {
              description: t(
                "workspace.leftDesc",
                "你已离开 {{prev}}，已切换到 {{next}}。",
                { prev: workspaceName || "工作区", next: nextWs.workspace.name },
              ),
              duration: 5000,
            });
            try {
              window.location.assign("/dashboard");
            } catch {
              // 测试环境中的 jsdom
            }
          } else {
            toast.success("你已离开该工作区");
            void logoutAndRedirect("left");
          }
        } catch {
          toast.success("你已离开该工作区");
          void logoutAndRedirect("left");
        }
      } else {
        toast.success("成员已移除");
        invalidateMembers();
      }
    },
    onError: (err) => {
      const msg =
        err instanceof ApiError &&
        (err.code === "SOLE_OWNER_PROTECTED" || err.message?.toLowerCase().includes("sole"))
          ? "唯一剩余的所有者不可从工作区移除。请在离开或移除该账号前先转移所有权。"
          : err instanceof ApiError &&
              (err.code === "OWNER_GRANT_REQUIRES_OWNER" ||
                err.message?.toLowerCase().includes("only an owner"))
            ? "只有工作区所有者才能将其他所有者移出工作区。"
            : err instanceof ApiError
              ? err.message
              : "移除成员失败。";
      toast.error("操作失败", { description: msg });
    },
  });

  const [inviteTab, setInviteTab] = useState<"pending" | "all">("pending");

  const inviteRoleMutation = useMutation({
    mutationFn: ({ invitationId, role }: { invitationId: string; role: Role }) =>
      updateInvitationRole(invitationId, role),
    onSuccess: () => {
      toast.success("邀请角色已更新");
      invalidateInvites();
    },
    onError: (err) => {
      const msg = err instanceof ApiError ? err.message : "更新邀请角色失败。";
      toast.error("角色更新失败", { description: msg });
    },
  });

  const revokeMutation = useMutation({
    mutationFn: (id: string) => revokeInvitation(id),
    onSuccess: (_, revokedId) => {
      setCreated((prev) => (prev?.id === revokedId ? null : prev));
      invalidateInvites();
    },
  });

  const resendMutation = useMutation({
    mutationFn: (id: string) => resendInvitation(id),
    onSuccess: (res) => {
      if (res.link) {
        setCreated(res);
      }
      invalidateInvites();
    },
  });

  const members = membersQuery.data ?? [];
  const ownerCount = members.filter((m) => m.role === "OWNER").length;

  const allInvites = invitesQuery.data ?? [];
  const pendingInvites = allInvites.filter((inv) => invitationStatus(inv) === "pending");
  const displayedInvites = inviteTab === "pending" ? pendingInvites : allInvites;

  const activeMemberEmails = new Set(members.map((m) => m.email.toLowerCase()));
  const isCreatedRevokedOrAccepted = created?.id
    ? allInvites.some((i) => i.id === created.id && (Boolean(i.revoked_at) || Boolean(i.accepted_at)))
    : false;

  return (
    <div className="space-y-6">
      <section className="space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="text-[15px] font-semibold text-fg-1">{t("members.title")}</h2>
          {isAdmin ? (
            <button
              type="button"
              onClick={() => {
                setCreated(null);
                setInviteInitialEmail("");
                setInviteOpen(true);
              }}
              className="inline-flex h-8 items-center rounded-md bg-accent px-3 text-[13px] font-medium text-accent-fg hover:opacity-90"
              data-testid="invite-button"
            >
              {t("members.inviteButton")}
            </button>
          ) : null}
        </div>

        {membersQuery.isError ? (
          <p
            role="alert"
            className="rounded-md border border-red/30 bg-red/10 px-3 py-2 text-[12.5px] text-red"
          >
            {t("members.loadError")}
          </p>
        ) : (
          <div className="overflow-hidden rounded-lg border border-border">
            <table className="w-full text-left text-[13px]">
              <thead className="bg-bg-elev-2 text-[11px] uppercase tracking-[0.07em] text-fg-4">
                <tr>
                  <th className="px-3 py-2 font-medium">{t("members.columnMember")}</th>
                  <th className="px-3 py-2 font-medium">{t("members.columnEmail")}</th>
                  <th className="px-3 py-2 font-medium">{t("members.columnRole")}</th>
                  {canManageMembers ? (
                    <th className="px-3 py-2 text-right font-medium">操作</th>
                  ) : null}
                </tr>
              </thead>
              <tbody>
                {members.map((m) => {
                  const isSoleOwner = m.role === "OWNER" && ownerCount <= 1;
                  const isSelf = m.user_id === currentUserId;
                  const isOwnerTarget = m.role === "OWNER";
                  const cannotModifyRole = isSoleOwner || (isOwnerTarget && !isOwner);
                  const cannotRemove = isSoleOwner || (isOwnerTarget && !isOwner && !isSelf);

                  const roleTitle = isSoleOwner
                    ? "唯一剩余的所有者角色不可修改。请先将另一位成员提升为所有者。"
                    : isOwnerTarget && !isOwner
                      ? "只有工作区所有者才能修改所有者的角色。"
                      : undefined;

                  const removeTitle = isSoleOwner
                    ? "唯一剩余的所有者不可从工作区移除。请在离开或移除该账号前先转移所有权。"
                    : isOwnerTarget && !isOwner && !isSelf
                      ? "只有工作区所有者才能移除其他所有者。"
                      : undefined;

                  return (
                    <tr key={m.user_id} className="border-t border-border" data-testid="member-row">
                      <td className="px-3 py-2 text-fg-1">{m.name}</td>
                      <td className="px-3 py-2 text-fg-3">{m.email}</td>
                      <td className="px-3 py-2 font-mono text-[12px] text-fg-1">
                        {canManageMembers ? (
                          <select
                            value={m.role}
                            disabled={cannotModifyRole || roleMutation.isPending}
                            onChange={(e) => {
                              const newRole = e.target.value as Role;
                              if (newRole !== m.role) {
                                roleMutation.mutate({ userId: m.user_id, role: newRole });
                              }
                            }}
                            className="rounded border border-border bg-bg-base px-2 py-1 font-mono text-[12px] text-fg-1 outline-none focus:border-accent disabled:opacity-50"
                            data-testid={`member-role-select-${m.user_id}`}
                            title={roleTitle}
                          >
                            {isOwner || m.role === "OWNER" ? (
                              <option value="OWNER">OWNER</option>
                            ) : null}
                            <option value="ADMIN">ADMIN</option>
                            <option value="QA">QA</option>
                            <option value="VIEWER">VIEWER</option>
                          </select>
                        ) : (
                          m.role
                        )}
                      </td>
                      {canManageMembers ? (
                        <td className="px-3 py-2 text-right">
                          <button
                            type="button"
                            disabled={cannotRemove || removeMutation.isPending}
                            onClick={() => setRemoveTarget(m)}
                            className="rounded px-2 py-1 text-[12px] font-medium text-red hover:bg-red/10 disabled:opacity-40 disabled:hover:bg-transparent"
                            data-testid={`remove-member-${m.user_id}`}
                            title={removeTitle}
                          >
                            {isSelf ? "离开" : "移除"}
                          </button>
                        </td>
                      ) : null}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* 移除 / 离开的确认对话框 */}
      <Dialog open={removeTarget !== null} onOpenChange={(open) => !open && setRemoveTarget(null)}>
        <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-md">
          <DialogHeader>
            <DialogTitle className="leading-snug break-words text-lg font-semibold">
              {removeTarget?.user_id === currentUserId ? "离开工作区" : "移除成员"}
            </DialogTitle>
            <DialogDescription className="break-words leading-relaxed text-[13px] text-muted-foreground pt-1">
              {removeTarget?.user_id === currentUserId ? (
                "确定要离开该工作区吗？在管理员重新邀请你之前，你将失去对全部测试用例、测试执行与工作区数据的访问权限。"
              ) : (
                <>
                  确定要将{" "}
                  <span className="break-all font-mono font-medium text-fg-1">
                    {removeTarget?.email}
                  </span>{" "}
                  从该工作区移除吗？对方将立即失去对全部测试用例、测试执行与工作区配置的访问权限。
                </>
              )}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter className="mt-2 flex gap-2 sm:justify-end">
            <button
              type="button"
              onClick={() => setRemoveTarget(null)}
              className="inline-flex h-9 items-center justify-center rounded-md border border-border px-3 text-[13px] font-medium text-fg-2 hover:bg-bg-elev-2 whitespace-nowrap shrink-0"
            >
              Cancel
            </button>
            <button
              type="button"
              disabled={removeMutation.isPending}
              onClick={() => removeTarget && removeMutation.mutate(removeTarget.user_id)}
              className="inline-flex h-9 items-center justify-center rounded-md bg-red px-4 text-[13px] font-medium text-white hover:bg-red/90 whitespace-nowrap shrink-0 disabled:opacity-60"
              data-testid="confirm-remove-member-btn"
            >
              {removeMutation.isPending
                ? "处理中…"
                : removeTarget?.user_id === currentUserId
                  ? "离开"
                  : "移除"}
            </button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {isAdmin ? (
        <section className="space-y-3">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-3">
              <h2 className="text-[15px] font-semibold text-fg-1">邀请</h2>
              <div className="flex rounded-md border border-border bg-bg-elev-1 p-0.5 text-[12px]">
                <button
                  type="button"
                  onClick={() => setInviteTab("pending")}
                  className={`rounded px-2 py-0.5 font-medium transition-colors ${
                    inviteTab === "pending"
                      ? "bg-bg-elev-3 text-fg-1 shadow-sm"
                      : "text-fg-4 hover:text-fg-2"
                  }`}
                  data-testid="invite-tab-pending"
                >
                  待处理 ({pendingInvites.length})
                </button>
                <button
                  type="button"
                  onClick={() => setInviteTab("all")}
                  className={`rounded px-2 py-0.5 font-medium transition-colors ${
                    inviteTab === "all"
                      ? "bg-bg-elev-3 text-fg-1 shadow-sm"
                      : "text-fg-4 hover:text-fg-2"
                  }`}
                  data-testid="invite-tab-all"
                >
                  全部 ({allInvites.length})
                </button>
              </div>
            </div>
          </div>

          {invitesQuery.isError ? (
            <p
              role="alert"
              className="rounded-md border border-red/30 bg-red/10 px-3 py-2 text-[12.5px] text-red"
            >
              {t("members.pendingLoadError")}
            </p>
          ) : displayedInvites.length === 0 ? (
            <p className="text-[13px] text-fg-4">
              {inviteTab === "pending" ? "暂无待处理的邀请。" : "暂无邀请。"}
            </p>
          ) : (
            <div className="overflow-hidden rounded-lg border border-border">
              <table className="w-full text-left text-[13px]">
                <thead className="bg-bg-elev-2 text-[11px] uppercase tracking-[0.07em] text-fg-4">
                  <tr>
                    <th className="px-3 py-2 font-medium">{t("members.columnEmail")}</th>
                    <th className="px-3 py-2 font-medium">{t("members.columnRole")}</th>
                    <th className="px-3 py-2 font-medium">{t("members.columnStatus")}</th>
                    <th className="px-3 py-2 text-right font-medium">
                      {t("members.columnActions")}
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {displayedInvites.map((inv) => {
                    const status = invitationStatus(inv);
                    const isPending = status === "pending";
                    const isMemberNow = activeMemberEmails.has(inv.email.toLowerCase());
                    return (
                      <tr key={inv.id} className="border-t border-border" data-testid="invite-row">
                        <td className="px-3 py-2 text-fg-1">{inv.email}</td>
                        <td className="px-3 py-2 font-mono text-[12px] text-fg-1">
                          {isPending ? (
                            <select
                              value={inv.role}
                              disabled={inviteRoleMutation.isPending}
                              onChange={(e) => {
                                const newRole = e.target.value as Role;
                                if (newRole !== inv.role) {
                                  inviteRoleMutation.mutate({
                                    invitationId: inv.id,
                                    role: newRole,
                                  });
                                }
                              }}
                              className="rounded border border-border bg-bg-base px-2 py-1 font-mono text-[12px] text-fg-1 outline-none focus:border-accent disabled:opacity-50"
                              data-testid={`invite-role-select-${inv.id}`}
                            >
                              {ROLE_OPTIONS}
                            </select>
                          ) : (
                            inv.role
                          )}
                        </td>
                        <td className={`px-3 py-2 font-medium ${STATUS_STYLE[status]}`}>
                          {status === "accepted" && !isMemberNow ? "已接受（历史）" : t(STATUS_KEY[status])}
                        </td>
                        <td className="px-3 py-2 text-right">
                          {isPending ? (
                            <div className="flex items-center justify-end gap-2">
                              <button
                                type="button"
                                disabled={resendMutation.isPending}
                                onClick={() => resendMutation.mutate(inv.id)}
                                className="rounded-md px-2 py-1 text-[12px] font-medium text-fg-1 hover:bg-bg-elev-2 disabled:opacity-50"
                                data-testid={`resend-${inv.id}`}
                              >
                                {t("members.resend")}
                              </button>
                              <button
                                type="button"
                                disabled={revokeMutation.isPending}
                                onClick={() => revokeMutation.mutate(inv.id)}
                                className="rounded-md px-2 py-1 text-[12px] font-medium text-red hover:bg-red/10 disabled:opacity-50"
                                data-testid={`revoke-${inv.id}`}
                              >
                                {t("members.revoke")}
                              </button>
                            </div>
                          ) : status === "accepted" ? (
                            isMemberNow ? (
                              <span className="text-[12px] text-fg-4 italic">当前成员</span>
                            ) : (
                              <div className="flex items-center justify-end gap-2">
                                <span
                                  className="text-[12px] text-fg-4 italic"
                                  title="该成员已离开或已被移出此工作区"
                                >
                                  已不再是成员
                                </span>
                                {isAdmin ? (
                                  <button
                                    type="button"
                                    onClick={() => {
                                      setCreated(null);
                                      setInviteInitialEmail(inv.email);
                                      setInviteOpen(true);
                                    }}
                                    className="rounded-md border border-border px-2 py-0.5 text-[12px] font-medium text-fg-2 hover:bg-bg-elev-2 hover:text-fg-1"
                                    data-testid={`reinvite-${inv.id}`}
                                  >
                                    重新邀请
                                  </button>
                                ) : null}
                              </div>
                            )
                          ) : null}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}

          {created?.link && !isCreatedRevokedOrAccepted ? (
            <div
              className="space-y-2 rounded-lg border border-border bg-bg-elev-1 p-4"
              data-testid="invite-link-panel"
            >
              <div className="flex items-start justify-between gap-2">
                <p className="text-[12.5px] font-medium text-fg-1">
                  供 {created.email} 加入 {workspaceName || "工作区"} 的专属邀请链接
                </p>
                <button
                  type="button"
                  onClick={() => setCreated(null)}
                  aria-label="关闭链接面板"
                  className="rounded p-1 text-fg-4 hover:bg-bg-elev-2 hover:text-fg-1"
                  data-testid="dismiss-invite-link"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </div>
              <p className="text-[12px] text-fg-4">
                请只将此链接发送给 {created.email}。链接仅可使用一次，对方凭它加入{" "}
                {workspaceName ? <span className="font-medium text-fg-2">{workspaceName}</span> : "此工作区"}，
                不可被其他人重复使用。
              </p>
              <div className="flex items-center gap-2">
                <code className="flex-1 truncate rounded-md border border-border bg-bg-base px-3 py-2 font-mono text-[12px] text-fg-1">
                  {created.link}
                </code>
                <CopyButton value={created.link} label={t("members.copyLink")} />
              </div>
            </div>
          ) : null}
        </section>
      ) : null}

      <InviteModal
        open={inviteOpen}
        workspaceId={workspaceId}
        workspaceName={workspaceName}
        activeMemberEmails={activeMemberEmails}
        initialEmail={inviteInitialEmail}
        onOpenChange={setInviteOpen}
        onCreated={(inv) => {
          if (inv.link) {
            setCreated(inv);
          }
          invalidateInvites();
        }}
      />
    </div>
  );
}

interface InviteModalProps {
  open: boolean;
  workspaceId: string;
  workspaceName?: string | undefined;
  activeMemberEmails: Set<string>;
  initialEmail?: string | undefined;
  onOpenChange: (open: boolean) => void;
  onCreated: (inv: InvitationOut) => void;
}

function InviteModal({
  open,
  workspaceId,
  workspaceName,
  activeMemberEmails,
  initialEmail = "",
  onOpenChange,
  onCreated,
}: InviteModalProps): React.ReactElement {
  const { t } = useTranslation();
  const [email, setEmail] = useState(initialEmail);
  const [debouncedEmail, setDebouncedEmail] = useState(initialEmail);
  const [role, setRole] = useState<Role>("QA");
  const [error, setError] = useState<string | null>(null);

  const isReinvite = Boolean(initialEmail);
  const targetWsLabel = workspaceName || "此工作区";

  useEffect(() => {
    if (open) {
      setEmail(initialEmail);
      setDebouncedEmail(initialEmail.trim().toLowerCase());
      setError(null);
    }
  }, [open, initialEmail]);

  useEffect(() => {
    const timer = setTimeout(
      () => setDebouncedEmail(email.trim().toLowerCase()),
      EMAIL_LOOKUP_DEBOUNCE_MS,
    );
    return () => clearTimeout(timer);
  }, [email]);

  const isPlausibleEmail = /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(debouncedEmail);
  const isAlreadyMember = isPlausibleEmail && activeMemberEmails.has(debouncedEmail);

  const lookup = useQuery({
    queryKey: ["invite-lookup", workspaceId, debouncedEmail] as const,
    queryFn: () => lookupInviteEmail(workspaceId, debouncedEmail),
    enabled: isPlausibleEmail && !isAlreadyMember,
  });

  const createMutation = useMutation({
    mutationFn: () => createInvitation(workspaceId, { email, role }),
    onSuccess: (res) => {
      onCreated(res);
      setEmail("");
      setRole("QA");
      setError(null);
      onOpenChange(false);
    },
    onError: (err) => {
      if (err instanceof ApiError && err.status === 409) {
        setError(t("members.conflictError"));
        return;
      }
      setError(t("members.genericError"));
    },
  });

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>
            {isReinvite
              ? `重新邀请成员加入 ${targetWsLabel}`
              : `邀请成员加入 ${targetWsLabel}`}
          </DialogTitle>
          <DialogDescription>
            对方会收到加入 {targetWsLabel} 的邀请。
          </DialogDescription>
        </DialogHeader>

        {workspaceName ? (
          <div
            className="flex items-center gap-2 rounded-md border border-border bg-bg-elev-2 px-3 py-2 text-[12px] text-fg-2"
            data-testid="target-workspace-badge"
          >
            <span className="font-medium text-fg-3">目标工作区：</span>
            <span className="font-semibold text-fg-1">{workspaceName}</span>
          </div>
        ) : null}

        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            if (isAlreadyMember) return;
            createMutation.mutate();
          }}
        >
          <div className="space-y-2">
            <label htmlFor="invite-email" className="text-[12.5px] font-medium text-fg-1">
              {t("members.emailLabel")}
            </label>
            <input
              id="invite-email"
              name="email"
              type="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              className="w-full rounded-md border border-border bg-bg-base px-3 py-2 text-[13px] text-fg-1 outline-none focus:border-accent"
            />
            {isAlreadyMember ? (
              <p
                data-testid="invite-already-member"
                className="rounded-md border border-amber-500/30 bg-amber-500/10 px-2.5 py-1.5 text-[12px] text-amber-500"
              >
                该用户已是 {targetWsLabel} 的正式成员。
              </p>
            ) : isPlausibleEmail && lookup.data?.exists ? (
              <p
                data-testid="invite-lookup-match"
                className="rounded-md border border-accent/20 bg-accent/10 px-2.5 py-1.5 text-[12px] text-accent"
              >
                {t("members.lookupMatch", { name: lookup.data.name })}
              </p>
            ) : null}
          </div>

          <div className="space-y-2">
            <label htmlFor="invite-role" className="text-[12.5px] font-medium text-fg-1">
              {t("members.roleLabel")}
            </label>
            <select
              id="invite-role"
              name="role"
              value={role}
              onChange={(e) => setRole(e.target.value as Role)}
              className="w-full rounded-md border border-border bg-bg-base px-3 py-2 text-[13px] text-fg-1 outline-none focus:border-accent"
            >
              {ROLE_OPTIONS}
            </select>
          </div>

          {error ? (
            <p
              role="alert"
              className="rounded-md border border-red/30 bg-red/10 px-3 py-2 text-[12.5px] text-red"
            >
              {error}
            </p>
          ) : null}

          <DialogFooter>
            <button
              type="submit"
              disabled={createMutation.isPending || isAlreadyMember}
              className="inline-flex h-9 items-center rounded-md bg-accent px-4 text-[13px] font-medium text-accent-fg hover:opacity-90 disabled:opacity-60"
              data-testid="invite-submit"
            >
              {createMutation.isPending
                ? "创建中…"
                : isReinvite
                  ? `重新邀请加入 ${targetWsLabel}`
                  : `邀请加入 ${targetWsLabel}`}
            </button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
