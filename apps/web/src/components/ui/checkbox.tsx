/**
 * 复选框 —— 无依赖、带样式的原生 `input type="checkbox"`。
 *
 * 支持：
 *   - `checked` / `onCheckedChange`（兼容 shadcn）或标准 `onChange`
 *   - `indeterminate` 属性（通过 ref 设置 HTMLInputElement.indeterminate）
 *   - `forwardRef` 供外部访问
 *
 * 设计 token：bg-bg-elev-2、border-border、accent。不引入新依赖。
 */

import * as React from "react";

import { cn } from "@/lib/utils";

export interface CheckboxProps extends Omit<React.ComponentProps<"input">, "type" | "onChange"> {
  /** 兼容 shadcn 的回调；以新的布尔勾选状态调用。 */
  onCheckedChange?: (checked: boolean) => void;
  /** 标准 input onChange（可选；优先用 onCheckedChange）。 */
  onChange?: React.ChangeEventHandler<HTMLInputElement>;
  /** 设置不确定态视觉（三态复选框）。 */
  indeterminate?: boolean;
}

const Checkbox = React.forwardRef<HTMLInputElement, CheckboxProps>(
  ({ className, onCheckedChange, onChange, indeterminate, ...props }, ref) => {
    const innerRef = React.useRef<HTMLInputElement>(null);

    // 把透传的 ref 与内部 ref 合并，以便设置 indeterminate。
    React.useImperativeHandle(ref, () => innerRef.current as HTMLInputElement);

    // 以命令式方式同步不确定态（它不是 HTML 属性，无法直接支持）。
    React.useEffect(() => {
      if (innerRef.current) {
        innerRef.current.indeterminate = indeterminate ?? false;
      }
    }, [indeterminate]);

    const handleChange: React.ChangeEventHandler<HTMLInputElement> = (e) => {
      onCheckedChange?.(e.target.checked);
      onChange?.(e);
    };

    return (
      <input
        type="checkbox"
        ref={innerRef}
        data-slot="checkbox"
        className={cn(
          // 尺寸 + 形状
          "h-4 w-4 shrink-0 cursor-pointer rounded-sm",
          // 使用设计 token 的颜色
          "border border-border bg-bg-elev-2",
          "accent-accent",
          // 焦点环
          "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-card",
          // 禁用态
          "disabled:cursor-not-allowed disabled:opacity-50",
          className,
        )}
        onChange={handleChange}
        {...props}
      />
    );
  },
);

Checkbox.displayName = "Checkbox";

export { Checkbox };
