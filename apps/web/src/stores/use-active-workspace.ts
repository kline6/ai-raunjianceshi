import { create } from "zustand";
import { persist } from "zustand/middleware";

/**
 * 活动工作区（active workspace）选择器状态。
 *
 * 后端的 `require_workspace_membership` 依赖要求每个已认证请求都带
 * `X-Workspace-Id` 头。我们把活动工作区 id 放在一个很小的持久化
 * Zustand slice 里，这样：
 *
 *   1. `apps/web/src/lib/api-client.ts` 能在 axios 请求拦截器里同步读到它
 *      （热路径上没有 React 状态）。
 *   2. `apps/web/src/routes/_app.tsx#beforeLoad` 能在用户首次认证时
 *      为它播种（自动选中第一个成员关系）。
 *   3. Sidebar 的工作区选择器可以用 `/auth/me` 返回的真实成员关系
 *      显示活动工作区名称。
 *
 * 持久化键故意加了命名空间（`divine.*`），使同一源上的多个
 * divine 实例不会互相冲突。
 */
interface ActiveWorkspaceState {
  workspaceId: string | null;
  setWorkspaceId: (id: string | null) => void;
}

export const useActiveWorkspace = create<ActiveWorkspaceState>()(
  persist(
    (set) => ({
      workspaceId: null,
      setWorkspaceId: (id) => set({ workspaceId: id }),
    }),
    { name: "divine.activeWorkspaceId" },
  ),
);
