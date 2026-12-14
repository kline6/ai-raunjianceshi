import { create } from "zustand";
import { persist } from "zustand/middleware";

/**
 * 助手对话面板的状态 slice。
 *
 * 持久化在 `localStorage` 的 `divine.aiPanelOpen` 下，并与
 * `divine.agentPanelCollapsed` 同步，以保持跨组件兼容。
 */
interface AiPanelState {
  isOpen: boolean;
  setOpen: (open: boolean) => void;
  toggle: () => void;
}

function readInitialOpen(): boolean {
  try {
    if (localStorage.getItem("divine.agentPanelCollapsed") === "1") {
      return false;
    }
    const val = localStorage.getItem("divine.aiPanelOpen");
    if (val !== null) {
      return val === "true" || val === "1";
    }
    return true;
  } catch {
    return true;
  }
}

function syncCollapsedStorage(open: boolean): void {
  try {
    localStorage.setItem("divine.agentPanelCollapsed", open ? "0" : "1");
  } catch {
    /* 隐私浏览模式 */
  }
}

export const useAiPanel = create<AiPanelState>()(
  persist(
    (set) => ({
      isOpen: readInitialOpen(),
      setOpen: (open) => {
        syncCollapsedStorage(open);
        set({ isOpen: open });
      },
      toggle: () =>
        set((state) => {
          const next = !state.isOpen;
          syncCollapsedStorage(next);
          return { isOpen: next };
        }),
    }),
    {
      name: "divine.aiPanelOpen",
    },
  ),
);
