import { cn } from "@/lib/utils";

/**
 * 中性加载骨架。使用带微妙
 * 从左到右的微光，不与按钮或通过状态混淆。
 */
function Skeleton({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="skeleton"
      className={cn(
        "relative overflow-hidden rounded-md bg-bg-elev-3",
        "after:absolute after:inset-0 after:-translate-x-full",
        "after:bg-gradient-to-r after:from-transparent after:via-fg-1/[0.06] after:to-transparent",
        "after:[animation:divine-shimmer_1.6s_ease-in-out_infinite]",
        className,
      )}
      {...props}
    />
  );
}

export { Skeleton };
