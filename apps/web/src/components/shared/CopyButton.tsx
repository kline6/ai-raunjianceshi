import { Check, Copy } from "lucide-react";
import { useState } from "react";

import { cn } from "@/lib/utils";

interface CopyButtonProps {
  /** 点击时写入剪贴板的文本。 */
  value: string;
  /** 无障碍标签；默认为「复制」。 */
  label?: string;
  className?: string;
}

/**
 * 用于一次性邀请链接、重置链接与
 * 临时密码（M1e）。复制成功后会展示 1.5s 的短暂勾选状态，
 * 并在 `navigator.clipboard` 不可用时静默回退
 * （值仍可见，便于手动选择）。
 */
export function CopyButton({
  value,
  label = "复制",
  className,
}: CopyButtonProps): React.ReactElement {
  const [copied, setCopied] = useState(false);

  const onCopy = async (): Promise<void> => {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      // 剪贴板被阻止（不安全上下文 / 权限不足）—— 空操作。
    }
  };

  return (
    <button
      type="button"
      aria-label={label}
      onClick={() => {
        void onCopy();
      }}
      className={cn(
        "inline-flex h-8 shrink-0 items-center gap-1.5 rounded-md border border-border bg-bg-elev-1 px-2.5 text-[12px] font-medium text-fg-1 hover:bg-bg-elev-2",
        className,
      )}
      data-testid="copy-button"
    >
      {copied ? (
        <Check className="h-3.5 w-3.5 text-accent" aria-hidden="true" />
      ) : (
        <Copy className="h-3.5 w-3.5 text-fg-3" aria-hidden="true" />
      )}
      <span>{copied ? "已复制" : label}</span>
    </button>
  );
}
