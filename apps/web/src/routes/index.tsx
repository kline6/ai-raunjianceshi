import { createFileRoute, redirect } from "@tanstack/react-router";

/**
 * 根索引直接跳进仪表盘。`_app` 守卫负责认证；
 * 未认证用户会从那被重定向到 /login。
 */
export const Route = createFileRoute("/")({
  beforeLoad: () => {
    throw redirect({ to: "/dashboard" });
  },
});
