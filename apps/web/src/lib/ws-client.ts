// 已在 M1c（运行日志 + MCP 健康）与 M3（代理流式输出）+
// capability.changed 事件中接入各页面。
//
// 提供：
//   1. `WsClient` —— 负责重连/派发的底层客户端（由
//      单例 `wsClient` + Vitest 单测使用）。
//   2. `useRunStream(runId, onEvent)` —— 订阅单次运行的
//      Redis 频道（`run:<id>`）的带类型订阅。供 `routes/_app/runs/$runId.tsx` 使用。
//   3. `useWorkspaceStream(onEvent)` —— 订阅当前活动工作区
//      频道（`workspace:<id>`）的带类型订阅。供 MCP 浏览器 +
//      能力变更后的重新拉取使用。
//
// 两个 hook 都会在目标变化时（runId、活动工作区 id）
// 主动重新订阅，并在卸载时退订，因此跨页面导航时
// 不会泄漏未关闭的订阅。

import { useEffect, useRef } from "react";

import { useActiveWorkspace } from "@/stores/use-active-workspace";

type Listener = (payload: { event: string; payload: unknown }) => void;
type Topic = string;

interface ServerMessage {
  topic: string;
  event: string;
  payload: unknown;
}

export class WsClient {
  private socket: WebSocket | null = null;
  private listeners = new Map<Topic, Set<Listener>>();
  private subscribed = new Set<Topic>();
  private reconnectListeners = new Set<() => void>();
  private reconnectAttempts = 0;
  private connecting = false;
  private url: string;

  constructor(url: string) {
    this.url = url;
  }

  connect(): void {
    if (this.socket || this.connecting) return;
    this.connecting = true;
    this.socket = new WebSocket(this.url);
    this.socket.onopen = () => {
      const isReconnecting = this.reconnectAttempts > 0;
      this.connecting = false;
      this.reconnectAttempts = 0;
      for (const t of this.subscribed) {
        this.socket?.send(JSON.stringify({ action: "subscribe", topic: t }));
      }
      if (isReconnecting) {
        this.reconnectListeners.forEach((cb) => {
          cb();
        });
      }
    };
    this.socket.onmessage = (ev: MessageEvent<string>) => {
      try {
        const msg = JSON.parse(ev.data) as ServerMessage;
        const set = this.listeners.get(msg.topic);
        set?.forEach((cb) => {
          cb({ event: msg.event, payload: msg.payload });
        });
      } catch {
        /* 忽略格式错误的帧 */
      }
    };
    this.socket.onclose = () => {
      this.socket = null;
      this.connecting = false;
      this.scheduleReconnect();
    };
    this.socket.onerror = () => {
      this.socket?.close();
    };
  }

  private scheduleReconnect(): void {
    const backoff = Math.min(30_000, 500 * 2 ** this.reconnectAttempts);
    this.reconnectAttempts += 1;
    setTimeout(() => {
      this.connect();
    }, backoff);
  }

  subscribe(topic: Topic, cb: Listener): () => void {
    this.subscribed.add(topic);
    let set = this.listeners.get(topic);
    if (!set) {
      set = new Set();
      this.listeners.set(topic, set);
    }
    set.add(cb);
    // 懒连接：第一个订阅者启动 socket，因此使用 hook 的地方
    // 永远不需要手动调 connect()（socket URL 不携带 token ——
    // 同源升级通过会话 cookie 认证）。
    this.connect();
    if (this.socket?.readyState === WebSocket.OPEN) {
      this.socket.send(JSON.stringify({ action: "subscribe", topic }));
    }
    return () => {
      const current = this.listeners.get(topic);
      if (current) {
        current.delete(cb);
        if (current.size === 0) {
          this.subscribed.delete(topic);
          this.listeners.delete(topic);
          if (this.socket?.readyState === WebSocket.OPEN) {
            this.socket.send(JSON.stringify({ action: "unsubscribe", topic }));
          }
        }
      }
    };
  }

  onReconnect(cb: () => void): () => void {
    this.reconnectListeners.add(cb);
    return () => {
      this.reconnectListeners.delete(cb);
    };
  }

  close(): void {
    this.socket?.close();
  }
}

function defaultUrl(): string {
  if (typeof window === "undefined") {
    return "ws://localhost/ws";
  }
  const proto = window.location.protocol === "https:" ? "wss" : "ws";
  return `${proto}://${window.location.host}/ws`;
}

export const wsClient = new WsClient(defaultUrl());

// ---------------------------------------------------------------------------
// 带类型事件联合（订阅页面的唯一事实来源）。
// ---------------------------------------------------------------------------

export type RunEvent =
  | { event: "run.started"; data: { runId: string; tier: string } }
  | {
      event: "run.step.started";
      data: {
        runId: string;
        stepIndex: number;
        action: string;
        mcpProvider: string;
        targetKind: string;
      };
    }
  | {
      event: "run.step.log";
      data: {
        runId: string;
        stepIndex: number;
        level: string;
        message: string;
        time: string;
      };
    }
  | {
      event: "run.step.completed";
      data: {
        runId: string;
        stepIndex: number;
        outcome: string;
        durationMs: number;
      };
    }
  | {
      event: "run.completed";
      data: {
        runId: string;
        status: string;
        totalSteps: number;
        passedSteps: number;
        failedSteps: number;
        durationMs: number;
      };
    };

export type WorkspaceEvent =
  | {
      event: "mcp.provider.health";
      data: { providerId: string; status: "ok" | "degraded" | "down" | "unknown" };
    }
  | {
      event: "capability.changed";
      data: { llmStatus: "not_configured" | "validation_required" | "ready" };
    }
  | {
      // M3-13：代理在对话模式下请求了一次工具调用；UI
      // 会展示确认卡片（变更类操作始终需要显式确认）。
      event: "agent.tool.call";
      data: { tool: string; arguments: Record<string, unknown>; agent_session_id: string };
    }
  | {
      // M1e-9 后续：受邀者批准/拒绝了应用内邀请 ——
      // 让发起邀请的管理员的 Members 面板无需手动刷新即可更新
      //（与 `mcp.provider.health` 同理）。
      event: "invitation.resolved";
      data: { invitationId: string; status: "approved" | "declined"; email: string };
    }
  | {
      event: "workspace.member.role_changed";
      data: { workspaceId: string; userId: string; from: string; to: string; by: string };
    }
  | {
      event: "workspace.member.removed";
      data: { workspaceId: string; userId: string; role: string; by: string };
    }
  | {
      event: "workspace.member.joined";
      data: { workspaceId: string; userId: string; email: string; role: string };
    }
  | {
      event: "workspace.invitation.created";
      data: { workspaceId: string; invitationId: string; email: string; role: string };
    }
  | {
      event: "workspace.invitation.updated";
      data: { workspaceId: string; invitationId: string; email: string; role?: string };
    }
  | {
      event: "workspace.invitation.revoked";
      data: { workspaceId: string; invitationId: string; email: string };
    }
  | {
      event: "workspace.invitation.accepted";
      data: { workspaceId: string; invitationId: string; email: string };
    };

/**
 * 一次实时浏览器录制交互，在 `recorder:<id>` 频道上随用户演示流程
 * 逐条扇出。对应后端的 `RecorderEvent` schema。
 * 网关会给每条包上 `generator.recorder.step` 信封。
 */
export interface RecorderLiveEvent {
  kind:
    | "navigate"
    | "click"
    | "type"
    | "assert"
    | "network"
    | "select"
    | "upload"
    | "solve_captcha";
  timestamp?: string;
  url?: string | null;
  selector?: string | null;
  text?: string | null;
  masked?: boolean;
  assertion?: Record<string, unknown> | null;
  network?: Record<string, unknown> | null;
  data?: Record<string, unknown> | null;
}

// ---------------------------------------------------------------------------
// React hook 辅助。它们接受单例客户端，或在测试中接受
// 任何实现了 `subscribe(topic, cb)` 契约的对象（通过下面的
// `WsTransportLike` 接口）。测试会注入 `MockWs` 实例。
// ---------------------------------------------------------------------------

export interface WsTransportLike {
  subscribe(topic: Topic, cb: Listener): () => void;
  onReconnect?: (cb: () => void) => () => void;
}

let activeTransport: WsTransportLike = wsClient;

/**
 * 测试接缝。在单元测试里把单例传输替换为 `MockWs`
 *（`apps/web/src/test/mock-ws.ts`）。务必通过返回的 cleanup 函数
 * 或调用 `setWsTransport(wsClient)` 恢复。
 */
export function setWsTransport(t: WsTransportLike): () => void {
  const prev = activeTransport;
  activeTransport = t;
  return () => {
    activeTransport = prev;
  };
}

/** 供 hook 实现与测试使用的只读访问器。 */
export function getWsTransport(): WsTransportLike {
  return activeTransport;
}

function isRunEvent(raw: { event: string; payload: unknown }): raw is {
  event: RunEvent["event"];
  payload: unknown;
} {
  return (
    raw.event === "run.started" ||
    raw.event === "run.step.started" ||
    raw.event === "run.step.log" ||
    raw.event === "run.step.completed" ||
    raw.event === "run.completed"
  );
}

function isWorkspaceEvent(raw: { event: string; payload: unknown }): raw is {
  event: WorkspaceEvent["event"];
  payload: unknown;
} {
  return (
    raw.event === "mcp.provider.health" ||
    raw.event === "capability.changed" ||
    raw.event === "agent.tool.call" ||
    raw.event === "invitation.resolved" ||
    raw.event === "workspace.member.role_changed" ||
    raw.event === "workspace.member.removed" ||
    raw.event === "workspace.member.joined" ||
    raw.event === "workspace.invitation.created" ||
    raw.event === "workspace.invitation.updated" ||
    raw.event === "workspace.invitation.revoked" ||
    raw.event === "workspace.invitation.accepted"
  );
}

/**
 * 通过 WS 网关订阅 `run:<runId>` Redis 频道。
 * `RunEvent` 联合中的每个带类型事件都会触发 `onEvent` 回调。
 * 在卸载时**以及** `runId` 变化时退订，因此在两次运行之间导航
 * 能干净地拆掉旧订阅。
 *
 * 最新的 `onEvent` 引用存在 ref 里，订阅不会因为父组件每次
 * 重渲染而反复重建。
 */
export function useRunStream(runId: string, onEvent: (e: RunEvent) => void): void {
  const cbRef = useRef(onEvent);
  cbRef.current = onEvent;

  useEffect(() => {
    const transport = getWsTransport();
    const unsubscribe = transport.subscribe(`run:${runId}`, (msg) => {
      if (!isRunEvent(msg)) return;
      // 网关发出 `{ event, payload }`；带类型的回调期望
      // `{ event, data }`。按 `event` 收窄后做转换是安全的 ——
      // 网关是负载形状的唯一事实来源。
      cbRef.current({
        event: msg.event,
        data: msg.payload,
      } as RunEvent);
    });
    return unsubscribe;
  }, [runId]);
}

/**
 * 订阅当前活动工作区的网关频道。工作区切换时会重新订阅，
 * 因此健康 / 能力事件始终反映当前活动的租户。
 */
export function useWorkspaceStream(
  onEvent: (e: WorkspaceEvent) => void,
  onReconnect?: () => void,
): void {
  const workspaceId = useActiveWorkspace((s) => s.workspaceId);
  const cbRef = useRef(onEvent);
  cbRef.current = onEvent;
  const reconRef = useRef(onReconnect);
  reconRef.current = onReconnect;

  useEffect(() => {
    if (!workspaceId) return;
    const transport = getWsTransport();
    const unsubscribe = transport.subscribe(`workspace:${workspaceId}`, (msg) => {
      if (!isWorkspaceEvent(msg)) return;
      cbRef.current({
        event: msg.event,
        data: msg.payload,
      } as WorkspaceEvent);
    });

    let unsubReconnect: (() => void) | undefined;
    if (typeof transport.onReconnect === "function") {
      unsubReconnect = transport.onReconnect(() => {
        reconRef.current?.();
      });
    }

    return () => {
      unsubscribe();
      unsubReconnect?.();
    };
  }, [workspaceId]);
}
