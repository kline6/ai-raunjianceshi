import "@testing-library/jest-dom/vitest";
// 整个测试运行只初始化一次 i18next，使调用 `useTranslation()` 的
// 路由组件能解析出键，而不是抛出 NO_I18NEXT_INSTANCE
// 警告（以及缺资源时的回退）。
import "../i18n";

import { afterAll, afterEach, beforeAll, vi } from "vitest";

import { server } from "../mocks/server";

// jsdom 的 AbortSignal/AbortController 实例过不了 undici/Node fetch 的
// `instanceof AbortSignal` 检查，因为 jsdom 跑在独立的 VM realm 里。
// 把它们对齐到 Node.js 内置实现，使 `fetch(..., { signal })` 无缝可用。
if (globalThis.window !== undefined) {
  globalThis.scrollTo = vi.fn();
  globalThis.scroll = vi.fn();
}

// 某些 jsdom 构建自带的 localStorage 无法工作（运行时为
// undefined），这会让每个 `zustand/persist` 的 setState 以及任何裸
// `localStorage` 访问都崩溃。仅在真实实现缺失时才安装这个
if (
  typeof globalThis.localStorage === "undefined" ||
  typeof globalThis.localStorage?.getItem !== "function"
) {
  const backing = new Map<string, string>();
  const shim: Storage = {
    get length(): number {
      return backing.size;
    },
    clear: (): void => {
      backing.clear();
    },
    getItem: (key: string): string | null => backing.get(key) ?? null,
    key: (index: number): string | null => [...backing.keys()][index] ?? null,
    removeItem: (key: string): void => {
      backing.delete(key);
    },
    setItem: (key: string, value: string): void => {
      backing.set(key, value);
    },
  };
  globalThis.localStorage = shim;
  globalThis.sessionStorage = shim;
}

// jsdom 没有 ImageData 构造器，但截图差异计算（M12-1）
// 会 `new ImageData(...)`。提供覆盖两种重载的最小
// polyfill —— `new ImageData(width, height)` 分配全零数组，
// `new ImageData(data, width, height?)` 包装已有数组 —— 足以让
// 纯差异函数跑起来，也足以让测试断言尺寸，而不需要
// 真实画布。
if (typeof globalThis.ImageData === "undefined") {
  class ImageDataPolyfill {
    readonly width: number;
    readonly height: number;
    readonly data: Uint8ClampedArray;
    constructor(sw: number | Uint8ClampedArray, sh?: number) {
      if (typeof sw === "number") {
        const w = sw;
        const h = sh ?? 0;
        this.width = w;
        this.height = h;
        this.data = new Uint8ClampedArray(w * h * 4);
      } else {
        this.data = sw;
        this.width = sh ?? 0;
        this.height = Math.floor(this.data.length / Math.max(this.width * 4, 1));
      }
    }
  }
  globalThis.ImageData = ImageDataPolyfill as unknown as typeof ImageData;
}

// jsdom 不自带 ResizeObserver 实现，但 Radix UI 原语
//（shadcn 使用）会从 Popover/Dialog 里调用它。提供空操作桩，使
// shell 测试能挂载 Tooltip/CommandDialog 而不炸。
class ResizeObserverStub {
  observe(): void {
    // 空操作
  }
  unobserve(): void {
    // 空操作
  }
  disconnect(): void {
    // 空操作
  }
}
if (typeof globalThis.ResizeObserver === "undefined") {
  globalThis.ResizeObserver = ResizeObserverStub as unknown as typeof ResizeObserver;
}

// jsdom 的 HTMLCanvasElement.getContext 是个桩，每次调用都打印
// "Not implemented"。截图差异查看器（M12-1）会在 effect 里
// 调 getContext；它已守卫 `null` 返回，但 jsdom 仍会打印警告
//（它的桩“确实是”函数，所以 `typeof !== "function"` 守卫永远不会安装）。
// 无条件覆盖，让画布路径静默跑通 —— 纯差异计算
//（单独测试）仍是唯一事实来源。
if (typeof globalThis.HTMLCanvasElement !== "undefined") {
  const proto = globalThis.HTMLCanvasElement.prototype as unknown as Record<
    string,
    unknown
  >;
  proto.getContext = () => null;
}

// jsdom 同样缺少 Radix Dialog 焦点陷阱所用的 PointerEvent 设置。
if (typeof globalThis.HTMLElement !== "undefined") {
  const proto = globalThis.HTMLElement.prototype as unknown as Record<string, unknown>;
  if (!("hasPointerCapture" in proto)) {
    proto["hasPointerCapture"] = () => false;
  }
  if (!("releasePointerCapture" in proto)) {
    proto["releasePointerCapture"] = () => undefined;
  }
  if (!("scrollIntoView" in proto)) {
    proto["scrollIntoView"] = () => undefined;
  }
}

beforeAll(() => {
  server.listen({ onUnhandledRequest: "error" });
});

afterEach(() => {
  server.resetHandlers();
});

afterAll(() => {
  server.close();
});
