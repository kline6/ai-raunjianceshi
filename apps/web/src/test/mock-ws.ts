/**
 * 内存版 WebSocket 传输，供消费 `useRunStream` / `useWorkspaceStream`
 * 的组件测试使用。hook 从 `getWsTransport()` 取传输对象；
 * 测试通过 `setWsTransport(...)` 装上新的 `MockWs`，
 * 再调用 `mock.emit({ event, data, topic? })` 驱动页面。
 *
 * 形状对应网关协议：每个回调收到 `{ event, payload }`，
 * hook 在转发给页面之前把它收窄/重塑为带类型的
 * `{ event, data }` 判别联合。
 */

import { setWsTransport, type WsTransportLike } from "@/lib/ws-client";

type Listener = (payload: { event: string; payload: unknown }) => void;

export interface MockWsEmit {
  /** 消息所属的主题。默认取唯一的活动订阅。 */
  topic?: string;
  event: string;
  /** 作为 WS 网关的 `payload` 发送；以 `data` 形式暴露给 hook。 */
  data: unknown;
}

export class MockWs implements WsTransportLike {
  private listeners = new Map<string, Set<Listener>>();

  subscribe(topic: string, cb: Listener): () => void {
    let set = this.listeners.get(topic);
    if (!set) {
      set = new Set();
      this.listeners.set(topic, set);
    }
    set.add(cb);
    return () => {
      const current = this.listeners.get(topic);
      if (!current) return;
      current.delete(cb);
      if (current.size === 0) {
        this.listeners.delete(topic);
      }
    };
  }

  /**
   * 派发一个合成事件。若省略 `topic` 且当前恰好只有一个主题
   * 被订阅，则用该主题 —— 这让常见的单订阅场景写测试更简短。
   */
  emit(msg: MockWsEmit): void {
    const topic = msg.topic ?? this.singleTopic();
    if (!topic) {
      throw new Error("MockWs.emit: no subscription active and no `topic` provided");
    }
    const set = this.listeners.get(topic);
    if (!set) return;
    set.forEach((cb) => {
      cb({ event: msg.event, payload: msg.data });
    });
  }

  /** 活动主题 —— 便于断言。 */
  topics(): string[] {
    return Array.from(this.listeners.keys());
  }

  private singleTopic(): string | null {
    const keys = Array.from(this.listeners.keys());
    return keys.length === 1 ? (keys[0] ?? null) : null;
  }
}

/**
 * 在单个测试期间安装新的 `MockWs` 作为活动传输。
 * 同时返回 mock 与恢复函数，使测试能在 `afterEach` 里确定性地拆卸。
 */
export function installMockWs(): { ws: MockWs; restore: () => void } {
  const ws = new MockWs();
  const restore = setWsTransport(ws);
  return { ws, restore };
}
