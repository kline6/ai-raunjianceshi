import type { ReactNode } from "react";

import { useFeatureEnabled } from "@/hooks/use-feature-enabled";
import type { FeatureKey } from "@/stores/use-capabilities";

interface GatedProps {
  feature: FeatureKey;
  fallback?: ReactNode;
  children: ReactNode;
}

/**
 * 仅当指定能力特性在当前层级启用时，才渲染 `children`；
 * 否则渲染 `fallback`（默认 `null`）。
 *
 * 用法：
 * ```tsx
 * <Gated feature="ai_generation" fallback={<span>需要 LLM 服务商</span>}>
 *   <GenerateButton />
 * </Gated>
 * ```
 */
export function Gated({ feature, fallback = null, children }: GatedProps): ReactNode {
  const enabled = useFeatureEnabled(feature);
  return enabled ? <>{children}</> : <>{fallback}</>;
}
