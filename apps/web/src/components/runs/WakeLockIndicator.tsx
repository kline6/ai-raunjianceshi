import { Zap } from "lucide-react";
import * as React from "react";
import { cn } from "@/lib/utils";

interface WakeLockIndicatorProps {
  /** 当执行当前正在运行 / 执行中时为 true */
  isLive: boolean;
  className?: string;
  /** 本次执行是否启用了睡眠阻止（默认 true） */
  preventSleep?: boolean;
}

/**
 * 表示睡眠抑制 / 唤醒锁已激活的视觉指示。
 *
 * 除了后端层面的系统休眠抑制（caffeinate/kernel32/systemd），
 * 该组件在支持时申请浏览器的屏幕唤醒锁，使
 * 屏幕与浏览器在观看实时测试执行期间保持活跃。
 */
export function WakeLockIndicator({
  isLive,
  className,
  preventSleep = false,
}: WakeLockIndicatorProps): React.ReactElement | null {
  const [hasScreenLock, setHasScreenLock] = React.useState(false);

  React.useEffect(() => {
    if (!isLive || preventSleep === false) {
      setHasScreenLock(false);
      return;
    }

    let sentinel: WakeLockSentinel | null = null;
    let released = false;

    async function acquireLock() {
      if (typeof navigator !== "undefined" && "wakeLock" in navigator) {
        try {
          sentinel = await navigator.wakeLock.request("screen");
          if (!released) {
            setHasScreenLock(true);
          } else {
            void sentinel.release();
          }
          sentinel.addEventListener("release", () => {
            if (!released) {
              setHasScreenLock(false);
            }
          });
        } catch {
          // 优雅地失败放行（例如低电量模式或权限被拒）
          setHasScreenLock(false);
        }
      }
    }

    void acquireLock();

    const handleVisibilityChange = () => {
      if (document.visibilityState === "visible" && isLive) {
        void acquireLock();
      }
    };

    document.addEventListener("visibilitychange", handleVisibilityChange);

    return () => {
      released = true;
      document.removeEventListener("visibilitychange", handleVisibilityChange);
      if (sentinel) {
        void sentinel.release().catch(() => {});
      }
    };
  }, [isLive, preventSleep]);

  if (!isLive || preventSleep === false) return null;

  return (
    <div
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full border border-amber-500/30 bg-amber-500/10 px-2.5 py-0.5 text-[11px] font-medium text-amber-500 transition-all select-none",
        className,
      )}
      data-testid="wake-lock-indicator"
      title={
        hasScreenLock
          ? "System sleep and display sleep are actively prevented while tests are running. Normal power settings resume automatically when the run completes."
          : "System sleep is actively prevented while tests are running. Normal power settings resume automatically when the run completes."
      }
    >
      <span className="relative flex h-2 w-2">
        <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-amber-400 opacity-75" />
        <span className="relative inline-flex h-2 w-2 rounded-full bg-amber-500" />
      </span>
      <Zap className="h-3 w-3 fill-amber-500 text-amber-500" aria-hidden="true" />
      <span>已阻止休眠</span>
    </div>
  );
}
