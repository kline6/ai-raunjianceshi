import type { LucideIcon } from "lucide-react";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

export interface EmptyStateAction {
  label: string;
  onClick?: () => void;
  href?: string;
  disabledReason?: string;
  variant?: "default" | "outline";
}

export interface EmptyStateProps {
  icon: LucideIcon;
  title: string;
  subtitle?: string;
  /** 单个 CTA，或多 CTA 空状态时的数组（UI_SPEC § 6）。 */
  action?: EmptyStateAction | ReadonlyArray<EmptyStateAction>;
  className?: string;
}

/**
 * 居中图标 + 标题 + 副标题 + 可选 CTA。用在任何列表、
 * 页签，或页面没有数据可展示。
 */
export function EmptyState({
  icon: Icon,
  title,
  subtitle,
  action,
  className,
}: EmptyStateProps): React.ReactElement {
  const actions = action == null ? [] : Array.isArray(action) ? [...action] : [action];

  return (
    <div
      data-testid="empty-state"
      className={cn(
        "flex flex-col items-center justify-center gap-4 rounded-xl border border-border bg-card px-6 py-14 text-center",
        className,
      )}
    >
      <span className="inline-flex size-12 items-center justify-center rounded-xl bg-accent-soft text-accent">
        <Icon className="h-5 w-5" aria-hidden="true" />
      </span>
      <div className="flex max-w-sm flex-col gap-1.5">
        <div className="text-base font-semibold tracking-[-.01em] text-fg-1">{title}</div>
        {subtitle ? (
          <div className="text-sm leading-relaxed text-fg-3">{subtitle}</div>
        ) : null}
      </div>
      {actions.length > 0 ? (
        <div
          className="mt-1 flex flex-wrap items-center justify-center gap-2"
          data-testid="empty-state-actions"
        >
          {actions.map((a, idx) =>
            a.href ? (
              <a
                key={`${a.label}-${idx.toString()}`}
                href={a.href}
                className="inline-flex h-8 items-center gap-1.5 rounded-md border border-border bg-bg-elev-1 px-3 text-[12.5px] font-medium text-fg-1 hover:bg-bg-elev-2"
              >
                {a.label}
              </a>
            ) : (
              <Button
                key={`${a.label}-${idx.toString()}`}
                type="button"
                size="sm"
                variant={a.variant ?? "outline"}
                disabled={Boolean(a.disabledReason)}
                aria-description={a.disabledReason}
                onClick={a.onClick}
              >
                {a.label}
              </Button>
            ),
          )}
        </div>
      ) : null}
    </div>
  );
}
