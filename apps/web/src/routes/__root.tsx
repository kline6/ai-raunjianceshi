import type { QueryClient } from "@tanstack/react-query";
import { Outlet, createRootRouteWithContext } from "@tanstack/react-router";
import { Suspense, useEffect } from "react";

import { Toaster } from "@/components/ui/sonner";
import { useCapabilitySync } from "@/hooks/use-capability-sync";
import { useCapabilities } from "@/stores/use-capabilities";

/**
 * 路由 context 契约。`main.tsx` 提供 QueryClient；`_app.tsx`
 * （以及其他路由 loader）从 `beforeLoad`/`loader` 参数中读取它。
 */
export interface RouterContext {
  queryClient: QueryClient;
}

/**
 * 扩展 TanStack 的 `StaticDataRouteOption`，使路由可以声明带类型的 staticData。
 * 元数据（例如供顶栏面包屑用的 `title`）。
 */
declare module "@tanstack/react-router" {
  interface StaticDataRouteOption {
    /** 供顶栏面包屑使用的展示标签。 */
    title?: string;
  }
}

function RootLayout(): React.ReactElement {
  // 在根挂载时启动一次 capabilities，使 `<Gated>` / `<TierBadge>` 拿到
  // 数据在任何功能界面渲染前就绪。任务 5 会把它换成
  // 外壳接好线时的一个 Suspense `<CapabilityBoot>`。
  const fetch = useCapabilities((s) => s.fetch);
  useEffect(() => {
    void fetch();
  }, [fetch]);

  // 能力实时更新：任何 LLM 配置变更（设置保存、头部
  // 快速测试、OAuth 完成、断开 —— 来自本页签或另一个客户端）
  // 会发布 `capability.changed`；在这里重新拉取会移动头部徽标
  // 以及每个 `<Gated>` 界面立即更新，无需刷新页面。
  useCapabilitySync();

  return (
    <Suspense fallback={<RootFallback />}>
      <Outlet />
      <Toaster richColors closeButton position="bottom-right" duration={8000} />
    </Suspense>
  );
}

function RootFallback(): React.ReactElement {
  return (
    <div className="flex min-h-screen items-center justify-center text-fg-3">
      <span className="font-mono text-xs">加载中…</span>
    </div>
  );
}

export const Route = createRootRouteWithContext<RouterContext>()({
  component: RootLayout,
});
