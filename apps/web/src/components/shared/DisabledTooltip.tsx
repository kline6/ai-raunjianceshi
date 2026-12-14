import type { ReactElement } from "react";

import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";

export interface DisabledTooltipProps {
  reason: string;
  children: ReactElement;
}

/**
 * 包裹一个被禁用的控件，以便提示框说明它为何被禁用（UI_SPEC
 * § 4.14）。内部元素渲染在一个可聚焦的 `<span>` 内，使
 * 悬停/聚焦时提示框仍能触发，即使下层按钮
 * 带 `pointer-events: none`（`disabled` 的默认值）。
 *
 * 包装器还会为 AT 打上 `aria-disabled="true"`，并使用
 * 用 `pointer-events-none` 把指针状态转发给外层元素。
 */
export function DisabledTooltip({
  reason,
  children,
}: DisabledTooltipProps): React.ReactElement {
  return (
    <TooltipProvider delayDuration={150}>
      <Tooltip>
        <TooltipTrigger asChild>
          <span
            tabIndex={0}
            aria-disabled="true"
            data-testid="disabled-tooltip-wrapper"
            className="inline-flex [&>*]:pointer-events-none"
          >
            {children}
          </span>
        </TooltipTrigger>
        <TooltipContent data-testid="disabled-tooltip-content">{reason}</TooltipContent>
      </Tooltip>
    </TooltipProvider>
  );
}
