import { useQueryClient } from "@tanstack/react-query";
import { Outlet, createFileRoute, isRedirect, redirect } from "@tanstack/react-router";
import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";

import { AiPanel } from "@/components/shell/AiPanel";
import { CreateWorkspaceDialog } from "@/components/shell/CreateWorkspaceDialog";
import { Topbar } from "@/components/shell/Topbar";
import { useInbox } from "@/hooks/use-inbox";
import { useCurrentUser, type CurrentUser } from "@/hooks/use-current-user";
import { api } from "@/lib/api-client";
import { broadcastWorkspaceSwitch, initAuthBroadcastSync, logoutAndRedirect } from "@/lib/auth-session";
import { useWorkspaceStream, type WorkspaceEvent } from "@/lib/ws-client";
import { useAiPanel } from "@/stores/use-ai-panel";
import { useActiveProject } from "@/stores/use-active-project";
import { useActiveWorkspace } from "@/stores/use-active-workspace";
import { useCapabilities } from "@/stores/use-capabilities";
import type { components } from "@/lib/api-types";

type ProjectsPage = components["schemas"]["Page_ProjectPublic_"];

/**
 * 无路径的受保护布局。每个已认证路由都嵌在其下，因此
 * `beforeLoad` 守卫每次导航运行一次。401 时我们重定向到
 * `/login?next=<original-path>`，以便用户回到原先所在的位置
 * 在认证之后。
 *
 * 注意：`api-client` 已在其响应拦截器中处理 401 重定向 ——
 * 这道守卫是双保险，并且还确保路由状态保持
 * 同步（拦截器在 React 之外修改 `window.location`）。
 *
 * 该守卫还执行两项启动期副作用：
 *
 *   1. 没有时，从第一个成员关系种入活动工作区
 *      选择是持久化的 —— 这正是让 `X-Workspace-Id`
 *      在后续请求中头部非空。
 *
 *   2. 等待 capabilities 拉取，以便门禁界面用真实的
 *      首屏渲染时的 LLM 就绪状态。
 */
export const Route = createFileRoute("/_app")({
  beforeLoad: async ({ context, location }) => {
    try {
      const me = await context.queryClient.ensureQueryData<CurrentUser>({
        queryKey: ["auth", "me"],
        queryFn: async () => (await api.get<CurrentUser>("/auth/me")).data,
      });
      // 当管理员重置设置了
      // 标记。在 `beforeLoad` 中完成（不是组件 effect），因此没有
      // 渲染闪烁，也不会出现重定向循环 —— `/settings` 被排除在外。
      if (me.must_change_password && location.pathname !== "/settings") {
        throw redirect({ to: "/settings", search: { force_password: "1" } });
      }
      // 当用户尚未选择时种入活动工作区，或者当
      // 持久化的 id 已陈旧（例如数据库被重新种入，工作区 id
      // 重新生成过，或该成员身份此后被吊销）。没有这一条，
      // 协调时，api-client 一直发送一个已失效的 `X-Workspace-Id`，
      // 并且每个需认证的端点都返回 403「user is not a member of the」
      // 请求的工作区」。
      const ws = useActiveWorkspace.getState();
      const validIds = new Set(me.memberships.map((m) => m.workspace_id));
      if (me.memberships.length === 0) {
        // 零成员身份的用户（刚被邀请/注册，或每个
        // 成员身份此后被吊销/离开）：任何持久化的 `workspaceId` 都
        // 必然陈旧或来自外部 —— `useActiveWorkspace` 是
        // 它是 `localStorage` 持久化的，因此能跨登出与另一个
        // 账号在同一浏览器上登录。此前这一点被留在
        // 未被触碰，因此下面的 `/projects` 拉取仍针对
        // 陈旧的 id 时返回 403，并把整个外壳弹到 /login —— 恰恰
        // 仅持有 WORKSPACE_INVITE 的收件箱访问需要存活的场景
        // （M1e-9 后续缺陷，在 M1e-10 发布后报告）。
        if (ws.workspaceId !== null) {
          ws.setWorkspaceId(null);
        }
      } else if (ws.workspaceId === null || !validIds.has(ws.workspaceId)) {
        const first = me.memberships[0];
        if (first) {
          ws.setWorkspaceId(first.workspace_id);
        }
      }
      // 种入 / 协调活动项目 —— 但只在存在活动
      // 工作区。刚注册或被邀请、零工作区的用户
      // 在没有工作区的情况下到达外壳，并从侧栏引导出一个
      // 选择器；`/projects`（像每个工作区作用域端点一样）在没有
      // 一个 `X-Workspace-Id`，因此在这里拉取会把它们弹到 /login。
      const activeWorkspaceId = useActiveWorkspace.getState().workspaceId;
      if (activeWorkspaceId) {
        // 每个项目作用域的端点（`/analytics/*`、`/suites`、`/runs`、
        // `/traceability/matrix`）在没有 `projectId` 时返回 422，因此要解析
        // 外壳渲染前的活动项目。持久化的 id 可能
        // 为 null（首次登录）、陈旧（数据库重新种入），或属于另一个工作区。
        const projects = await context.queryClient.ensureQueryData<ProjectsPage>({
          queryKey: ["projects"],
          queryFn: async () => (await api.get<ProjectsPage>("/projects")).data,
        });
        const proj = useActiveProject.getState();
        const validProjectIds = new Set(projects.items.map((p) => p.id));
        if (
          (proj.projectId === null || !validProjectIds.has(proj.projectId)) &&
          projects.items.length > 0
        ) {
          const firstProject = projects.items[0];
          if (firstProject) {
            proj.setProjectId(firstProject.id);
          }
        }
      }
      // Capabilities 启动 —— 在 LLM 就绪状态已知之前阻塞渲染。
      if (useCapabilities.getState().capabilities === null) {
        await useCapabilities.getState().fetch();
      }
    } catch (err) {
      // 有意的重定向（例如上面的 must_change_password 守卫）必须
      // 原样透传 —— 只有认证失败会落到 /login。
      if (isRedirect(err)) {
        throw err;
      }
      throw redirect({
        to: "/login",
        search: { next: location.pathname },
      });
    }
  },
  component: AppLayout,
});

/** 统一顶栏和全宽内容区，聊天面板按需浮在内容上。 */
function AppLayout(): React.ReactElement {
  const { t } = useTranslation();
  const llmReady = useCapabilities((s) => s.capabilities?.llm.status === "ready");

  const queryClient = useQueryClient();
  const { data: user } = useCurrentUser();
  const notificationFeed = useInbox(true);
  // An unconfigured preference should not open a drawer over the first page.
  // Keep saved choices and leave the underlying chat session intact.
  useEffect(() => {
    if (!llmReady) return;
    try {
      if (localStorage.getItem("divine.aiPanelOpen") === null) {
        useAiPanel.getState().setOpen(false);
      }
    } catch {
      // Storage may be disabled.
    }
  }, [llmReady]);
  const activeWorkspaceId = useActiveWorkspace((s) => s.workspaceId);
  const setWorkspaceId = useActiveWorkspace((s) => s.setWorkspaceId);
  const setProjectId = useActiveProject((s) => s.setProjectId);

  // 跨标签页登出与工作区切换监听（通过 BroadcastChannel 做标签页同步）
  useEffect(() => {
    return initAuthBroadcastSync((_newWsId) => {
      void queryClient.cancelQueries();
      void queryClient.invalidateQueries();
      void useCapabilities.getState().fetch();
      try {
        window.location.assign("/dashboard");
      } catch {
        // 测试环境中的 jsdom
      }
    });
  }, [queryClient]);

  const handleWorkspaceFallback = useCallback(
    async (removedWorkspaceId: string, reason: "removed" | "left", removedWsName?: string) => {
      // 幂等检查：若已从该工作区切走，则忽略
      const currentWsId = useActiveWorkspace.getState().workspaceId;
      if (currentWsId && currentWsId !== removedWorkspaceId) {
        return;
      }

      // 阻止任何后台实时轮询刷屏
      void queryClient.cancelQueries();

      try {
        const freshMe = (await api.get<CurrentUser>("/auth/me")).data;
        queryClient.setQueryData<CurrentUser>(["auth", "me"], freshMe);
        const remaining = freshMe.memberships.filter((m) => m.workspace_id !== removedWorkspaceId);

        if (remaining.length > 0) {
          const nextWs = remaining[0]!;
          setWorkspaceId(nextWs.workspace_id);
          setProjectId(null);
          broadcastWorkspaceSwitch(nextWs.workspace_id);

          void queryClient.invalidateQueries();
          void useCapabilities.getState().fetch();

          const prevName = removedWsName || "工作区";
          if (reason === "removed") {
            toast.warning(t("workspace.accessRevokedTitle", "Workspace access revoked"), {
              description: t(
                "workspace.accessRevokedDesc",
                "Your access to {{prev}} was revoked by an administrator. Switched to {{next}}.",
                { prev: prevName, next: nextWs.workspace.name },
              ),
              duration: 6000,
            });
          } else {
            toast.info(t("workspace.leftTitle", "Left workspace"), {
              description: t(
                "workspace.leftDesc",
                "You left {{prev}}. Switched to {{next}}.",
                { prev: prevName, next: nextWs.workspace.name },
              ),
              duration: 5000,
            });
          }

          try {
            window.location.assign("/dashboard");
          } catch {
            // 测试环境中的 jsdom
          }
          return;
        }

        const safeReason: "removed" | "left" = reason === "left" ? "left" : "removed";
        void logoutAndRedirect(safeReason);
      } catch {
        const safeReason: "removed" | "left" = reason === "left" ? "left" : "removed";
        void logoutAndRedirect(safeReason);
      }
    },
    [queryClient, setProjectId, setWorkspaceId, t],
  );

  // 工作区实时事件（角色降级/提升、成员增删/加入，以及邀请同步）
  const handleWorkspaceEvent = useCallback(
    (event: WorkspaceEvent) => {
      if (event.event === "workspace.member.role_changed") {
        const payload = event.data;
        if (payload?.userId === user.id) {
          const newRole = payload.to;
          if (newRole) {
            queryClient.setQueryData<CurrentUser>(["auth", "me"], (old) => {
              if (!old) return old;
              return {
                ...old,
                memberships: old.memberships.map((m) =>
                  m.workspace_id === (payload.workspaceId ?? activeWorkspaceId)
                    ? { ...m, role: newRole }
                    : m,
                ),
              };
            });
            void queryClient.invalidateQueries({ queryKey: ["auth", "me"] });
            if (activeWorkspaceId) {
              void queryClient.invalidateQueries({ queryKey: ["workspace", activeWorkspaceId, "members"] });
            }
            toast.info(
              t(
                "workspace.roleChanged",
                "Your role in this workspace has been changed to {{role}}",
                { role: newRole },
              ),
            );
          }
        } else if (activeWorkspaceId) {
          void queryClient.invalidateQueries({ queryKey: ["workspace", activeWorkspaceId, "members"] });
        }
      } else if (event.event === "workspace.member.removed") {
        const payload = event.data as { userId?: string; workspaceId?: string; workspaceName?: string };
        if (payload?.userId === user.id) {
          const removedWsId = payload.workspaceId ?? activeWorkspaceId ?? "";
          void handleWorkspaceFallback(removedWsId, "removed", payload.workspaceName);
        } else if (activeWorkspaceId) {
          void queryClient.invalidateQueries({ queryKey: ["workspace", activeWorkspaceId, "members"] });
        }
      } else if (
        event.event === "workspace.member.joined" ||
        event.event === "workspace.invitation.accepted"
      ) {
        if (activeWorkspaceId) {
          void queryClient.invalidateQueries({ queryKey: ["workspace", activeWorkspaceId, "members"] });
          void queryClient.invalidateQueries({ queryKey: ["workspace", activeWorkspaceId, "invitations"] });
        }
      } else if (
        event.event === "workspace.invitation.created" ||
        event.event === "workspace.invitation.updated" ||
        event.event === "workspace.invitation.revoked"
      ) {
        if (activeWorkspaceId) {
          void queryClient.invalidateQueries({ queryKey: ["workspace", activeWorkspaceId, "invitations"] });
        }
      }
    },
    [user.id, activeWorkspaceId, queryClient, handleWorkspaceFallback, t],
  );

  useWorkspaceStream(handleWorkspaceEvent);

  // 协调从 API 客户端派发的租户 403 吊销
  useEffect(() => {
    if (typeof window === "undefined") return;
    const onMembershipRevoked = (e: Event) => {
      const customEvent = e as CustomEvent<{ workspaceId?: string }>;
      const revokedId = customEvent.detail?.workspaceId ?? activeWorkspaceId ?? "";
      void handleWorkspaceFallback(revokedId, "removed");
    };
    window.addEventListener("divine:workspace_membership_revoked", onMembershipRevoked);
    return () => {
      window.removeEventListener("divine:workspace_membership_revoked", onMembershipRevoked);
    };
  }, [activeWorkspaceId, handleWorkspaceFallback]);
  // Do not cover the notification bell or Inbox for accounts awaiting an invite.
  const [workspaceDialogOpen, setWorkspaceDialogOpen] = useState(false);
  const memberships = user.memberships;
  const activeMembership =
    memberships.find((m) => m.workspace_id === activeWorkspaceId) ?? memberships[0];
  const workspaceName = activeMembership?.workspace.name;
  const workspaces = memberships.map((m) => ({
    id: m.workspace.id,
    name: m.workspace.name,
  }));
  const userName = user.name ?? user.email.split("@")[0] ?? "账号";
  const userRole = activeMembership?.role;

  // 切换租户会重置活动项目（另一个工作区有其
  // 自己的项目）并硬导航，使 `_app.beforeLoad` 重新种入项目
  // + 为新工作区从头获取 capabilities。
  const handleSwitchWorkspace = (id: string): void => {
    setWorkspaceId(id);
    setProjectId(null);
    window.location.assign("/dashboard");
  };

  return (
    <div className="flex h-dvh min-w-0 flex-col overflow-hidden bg-bg-base" data-testid="app-shell">
      <Topbar
        unreadCount={notificationFeed.unreadCount}
        notificationFeed={notificationFeed}
        {...(workspaceName !== undefined ? { workspaceName } : {})}
        userName={userName}
        {...(userRole !== undefined ? { userRole } : {})}
        {...(workspaces.length > 0 ? { workspaces } : {})}
        {...(activeWorkspaceId ? { activeWorkspaceId } : {})}
        onSelectWorkspace={handleSwitchWorkspace}
        onCreateWorkspace={() => {
          setWorkspaceDialogOpen(true);
        }}
        isSuperuser={user.is_superuser === true}
      />
      <CreateWorkspaceDialog
        open={workspaceDialogOpen}
        onClose={() => {
          setWorkspaceDialogOpen(false);
        }}
      />
      <main className="min-h-0 min-w-0 flex-1 overflow-y-auto px-4 py-4 sm:px-6 sm:py-6 lg:px-7 lg:py-[18px]">
        {memberships.length === 0 && !user.must_change_password ? (
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border bg-bg-elev-1 px-3 py-2 text-xs text-fg-3">
            <span>{t("inbox.noWorkspace")}</span>
            <button
              type="button"
              data-testid="zero-workspace-create"
              className="rounded px-2 py-1 font-medium text-accent hover:bg-bg-elev-2 focus-visible:outline-2 focus-visible:outline-accent"
              onClick={() => setWorkspaceDialogOpen(true)}
            >
              {t("inbox.createWorkspace")}
            </button>
          </div>
        ) : null}
        <Outlet />
      </main>
      {llmReady ? <AiPanel floating /> : null}
    </div>
  );
}
