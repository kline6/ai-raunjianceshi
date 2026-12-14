import { useActiveProject } from "@/stores/use-active-project";
import { useActiveWorkspace } from "@/stores/use-active-workspace";

export type LogoutReason = "removed" | "left" | "expired";

export type AuthBroadcastMessage =
  | { type: "logout"; reason?: LogoutReason }
  | { type: "workspace_switched"; newWorkspaceId: string };

const BROADCAST_CHANNEL_NAME = "divine_auth_channel";

let isLoggingOut = false;

/**
 * 向浏览器中所有其他打开的标签页广播工作区切换事件。
 */
export function broadcastWorkspaceSwitch(newWorkspaceId: string): void {
  try {
    if (typeof window !== "undefined" && typeof BroadcastChannel !== "undefined") {
      const channel = new BroadcastChannel(BROADCAST_CHANNEL_NAME);
      channel.postMessage({
        type: "workspace_switched",
        newWorkspaceId,
      } satisfies AuthBroadcastMessage);
      channel.close();
    }
  } catch {
    // 在不支持 BroadcastChannel 的环境里忽略相关错误
  }
}

/**
 * 在所有打开的标签页里干净地终止当前工作区/认证会话，
 * 清除本地 active workspace 与 active project store，并跳转到 /login。
 */
export async function logoutAndRedirect(reason?: LogoutReason): Promise<void> {
  if (isLoggingOut) return;
  isLoggingOut = true;

  // 广播给其他标签页，让它们同步并立即跳转
  try {
    if (typeof window !== "undefined" && typeof BroadcastChannel !== "undefined") {
      const channel = new BroadcastChannel(BROADCAST_CHANNEL_NAME);
      channel.postMessage({ type: "logout", ...(reason !== undefined ? { reason } : {}) } satisfies AuthBroadcastMessage);
      channel.close();
    }
  } catch {
    // 在不支持 BroadcastChannel 的环境里忽略相关错误
  }

  // 清除本地 store
  try {
    useActiveWorkspace.getState().setWorkspaceId(null);
    useActiveProject.getState().setProjectId(null);
  } catch {
    // 忽略 store 重置错误
  }

  // fastapi-users 的 cookie 后端：POST 会清除 HTTP-only 会话 cookie
  try {
    await fetch("/auth/cookie/logout", {
      method: "POST",
      credentials: "include",
    });
  } catch {
    // 退出登录时的网络或服务端错误不应妨碍客户端跳转
  }

  if (typeof window !== "undefined") {
    const query = reason ? `?reason=${encodeURIComponent(reason)}` : "";
    try {
      window.location.assign(`/login${query}`);
    } catch {
      // 测试环境的 jsdom 不实现页面跳转
    }
  }
}

/**
 * 初始化多标签页认证广播同步。
 * 监听其他标签页触发的退出登录与工作区切换事件。
 */
export function initAuthBroadcastSync(
  onWorkspaceSwitched?: (newWorkspaceId: string) => void,
): () => void {
  if (typeof window === "undefined" || typeof BroadcastChannel === "undefined") {
    return () => {};
  }

  const channel = new BroadcastChannel(BROADCAST_CHANNEL_NAME);
  channel.onmessage = (event: MessageEvent<AuthBroadcastMessage>) => {
    if (event.data?.type === "logout") {
      try {
        useActiveWorkspace.getState().setWorkspaceId(null);
        useActiveProject.getState().setProjectId(null);
      } catch {
        // 忽略 store 重置错误
      }
      const query = event.data.reason ? `?reason=${encodeURIComponent(event.data.reason)}` : "";
      try {
        window.location.assign(`/login${query}`);
      } catch {
        // jsdom 测试环境
      }
    } else if (event.data?.type === "workspace_switched") {
      const newWsId = event.data.newWorkspaceId;
      try {
        useActiveWorkspace.getState().setWorkspaceId(newWsId);
        useActiveProject.getState().setProjectId(null);
      } catch {
        // 忽略 store 重置错误
      }
      if (onWorkspaceSwitched) {
        onWorkspaceSwitched(newWsId);
      } else {
        try {
          window.location.assign("/dashboard");
        } catch {
          // jsdom 测试环境
        }
      }
    }
  };

  return () => {
    channel.close();
  };
}
