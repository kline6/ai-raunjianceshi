import { create } from "zustand";
import { persist } from "zustand/middleware";

/**
 * 活动项目（active project）选择器状态。
 *
 * 每个按项目作用域的后端端点（`/analytics` 系列通配端点、`/suites`、`/runs`、
 * `/traceability/matrix`……）都要求 `projectId` 查询参数，缺了会返回
 * 422。我们把活动项目 id 放在一个很小的持久化 Zustand slice 里
 * —— 与 `use-active-workspace` 同理 —— 这样：
 *
 *   1. 数据 hook（`use-analytics`、`use-dashboard`、`use-runs`……）能同步
 *      读到它，并注入到参数 + 查询键里。
 *   2. `routes/_app.tsx#beforeLoad` 依据真实 `/projects` 列表为它播种
 *      （并在重新播种或切换工作区后校正过期的 id）。
 *
 * 项目是按工作区隔离的，因此持久化的 id 可能属于另一个工作区；
 * 调用方**必须**拿活动工作区的项目列表去校正它，
 * 而不能盲信持久化的值。
 */
interface ActiveProjectState {
  projectId: string | null;
  setProjectId: (id: string | null) => void;
}

export const useActiveProject = create<ActiveProjectState>()(
  persist(
    (set) => ({
      projectId: null,
      setProjectId: (id) => set({ projectId: id }),
    }),
    { name: "divine.activeProjectId" },
  ),
);
