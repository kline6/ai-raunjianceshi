import * as React from "react";
import { ChevronLeft, ChevronRight, Download, ExternalLink, Maximize2, Minimize2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { cn } from "@/lib/utils";

export interface LightboxImage {
  src: string;
  alt?: string | undefined;
  title?: string | undefined;
  subtitle?: string | null | undefined;
  downloadFilename?: string | undefined;
}

export interface LightboxPhase {
  id: string;
  label: string;
  phase?: "before" | "after" | string | undefined;
  isSelected: boolean;
}

export interface ImageLightboxModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  src?: string | null | undefined;
  alt?: string | undefined;
  title?: string | undefined;
  subtitle?: string | null | undefined;
  downloadFilename?: string | undefined;
  images?: LightboxImage[] | undefined;
  currentIndex?: number | undefined;
  onNavigate?: ((index: number) => void) | undefined;
  phases?: LightboxPhase[] | undefined;
  onSelectPhase?: ((phaseId: string) => void) | undefined;
}

export function ImageLightboxModal({
  open,
  onOpenChange,
  src,
  alt = "截图预览",
  title = "截图预览",
  subtitle,
  downloadFilename,
  images,
  currentIndex,
  onNavigate,
  phases,
  onSelectPhase,
}: ImageLightboxModalProps): React.ReactElement | null {
  const [isActualSize, setIsActualSize] = React.useState(false);

  const hasMultipleImages = Boolean(images && images.length > 1);
  const activeIndex =
    images && images.length > 0
      ? Math.max(0, Math.min(currentIndex ?? 0, images.length - 1))
      : 0;

  const currentItem: LightboxImage | null =
    images && images[activeIndex]
      ? images[activeIndex]
      : src
        ? { src, alt, title, subtitle, downloadFilename }
        : null;

  const activeSrc = currentItem?.src ?? "";
  const activeTitle = currentItem?.title ?? title;
  const activeSubtitle = currentItem?.subtitle ?? subtitle;
  const activeAlt = currentItem?.alt ?? alt;
  const activeDownloadFilename = currentItem?.downloadFilename ?? downloadFilename;

  // 弹窗打开/关闭或激活图片变化时重置缩放模式
  React.useEffect(() => {
    if (!open) {
      setIsActualSize(false);
    }
  }, [open, activeSrc]);

  const handlePrev = React.useCallback(
    (e?: React.MouseEvent) => {
      e?.stopPropagation();
      if (!images || images.length <= 1) return;
      const prevIndex = activeIndex > 0 ? activeIndex - 1 : images.length - 1;
      onNavigate?.(prevIndex);
    },
    [images, activeIndex, onNavigate],
  );

  const handleNext = React.useCallback(
    (e?: React.MouseEvent) => {
      e?.stopPropagation();
      if (!images || images.length <= 1) return;
      const nextIndex = activeIndex < images.length - 1 ? activeIndex + 1 : 0;
      onNavigate?.(nextIndex);
    },
    [images, activeIndex, onNavigate],
  );

  // 键盘导航：ArrowLeft（上一个）、ArrowRight（下一个）、'b'（动作前）、'a'（动作后）、'p'（切换阶段）
  React.useEffect(() => {
    const hasPhases = Boolean(phases && phases.length > 1);
    if (!open || (!hasMultipleImages && !hasPhases)) return;

    const onKeyDown = (e: KeyboardEvent) => {
      if (
        document.activeElement instanceof HTMLInputElement ||
        document.activeElement instanceof HTMLTextAreaElement
      ) {
        return;
      }
      if (e.key === "ArrowLeft") {
        e.preventDefault();
        handlePrev();
      } else if (e.key === "ArrowRight") {
        e.preventDefault();
        handleNext();
      } else if (hasPhases && phases) {
        const key = e.key.toLowerCase();
        if (key === "b") {
          const beforePhase = phases.find((p) => p.phase === "before");
          if (beforePhase) {
            e.preventDefault();
            onSelectPhase?.(beforePhase.id);
          }
        } else if (key === "a") {
          const afterPhase = phases.find((p) => p.phase === "after");
          if (afterPhase) {
            e.preventDefault();
            onSelectPhase?.(afterPhase.id);
          }
        } else if (key === "p") {
          e.preventDefault();
          const curIdx = phases.findIndex((p) => p.isSelected);
          const nextIdx = curIdx >= 0 ? (curIdx + 1) % phases.length : 0;
          const nextPhase = phases[nextIdx];
          if (nextPhase) onSelectPhase?.(nextPhase.id);
        }
      }
    };

    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [open, hasMultipleImages, handlePrev, handleNext, phases, onSelectPhase]);

  if (!activeSrc) {
    return null;
  }

  const computedFilename =
    activeDownloadFilename ||
    (activeTitle
      ? `${activeTitle.toLowerCase().replace(/[^a-z0-9]+/g, "-")}.png`
      : "screenshot.png");

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        data-testid="image-lightbox-modal"
        className="flex h-[88vh] max-h-[92vh] w-[95vw] sm:max-w-6xl flex-col gap-0 overflow-hidden border border-border bg-bg-elev-1 p-0 shadow-2xl"
      >
        <DialogHeader className="flex flex-row items-center justify-between border-b border-border px-4 py-3 sm:px-6">
          <div className="flex flex-col gap-0.5 pr-4 text-left min-w-0 flex-1">
            <div className="flex items-center gap-2">
              <DialogTitle className="truncate text-[14px] font-semibold text-fg-1">
                {activeTitle}
              </DialogTitle>
              {hasMultipleImages && images ? (
                <span
                  className="shrink-0 rounded-full bg-bg-elev-2 px-2 py-0.5 font-mono text-[11px] text-fg-3 border border-border"
                  data-testid="lightbox-image-counter"
                >
                  {activeIndex + 1} / {images.length}
                </span>
              ) : null}
            </div>
            <DialogDescription
              className={
                activeSubtitle
                  ? "font-mono text-[11.5px] text-fg-4 truncate"
                  : "sr-only"
              }
            >
              {activeSubtitle ?? "全分辨率截图查看器"}
            </DialogDescription>
          </div>

          <div className="mr-6 flex items-center gap-1.5 sm:mr-8 shrink-0">
            {phases && phases.length > 1 ? (
              <div
                className="flex items-center gap-1 font-mono text-[11px] mr-2"
                data-testid="lightbox-phase-navigator"
              >
                <span className="text-[10.5px] text-fg-4 mr-0.5 hidden md:inline">阶段：</span>
                {phases.map((p) => {
                  const phaseType = p.phase || "phase";
                  return (
                    <button
                      key={p.id}
                      type="button"
                      onClick={() => onSelectPhase?.(p.id)}
                      className={cn(
                        "rounded border px-2 py-0.5 text-[11px] transition-colors",
                        p.isSelected
                          ? "border-accent bg-accent/15 text-accent font-semibold"
                          : "border-border bg-bg-elev-2 text-fg-3 hover:bg-bg-elev-3 hover:text-fg-1",
                      )}
                      data-testid={`lightbox-phase-btn-${phaseType}`}
                    >
                      {p.label}
                    </button>
                  );
                })}
              </div>
            ) : null}
            {hasMultipleImages ? (
              <div className="flex items-center gap-1 mr-1">
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={handlePrev}
                  data-testid="lightbox-prev-btn"
                  aria-label="上一个图片（左方向键）"
                  title="上一个图片（左方向键）"
                  className="h-7 px-2 text-xs"
                >
                  <ChevronLeft className="h-3.5 w-3.5" aria-hidden="true" />
                </Button>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={handleNext}
                  data-testid="lightbox-next-btn"
                  aria-label="下一个图片（右方向键）"
                  title="下一个图片（右方向键）"
                  className="h-7 px-2 text-xs"
                >
                  <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
                </Button>
              </div>
            ) : null}

            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={(e) => {
                e.stopPropagation();
                setIsActualSize((prev) => !prev);
              }}
              data-testid="lightbox-zoom-toggle"
              aria-label={isActualSize ? "适应窗口" : "查看 1:1 实际大小"}
              title={isActualSize ? "适应窗口" : "查看 1:1 实际大小"}
              className="h-7 text-xs font-normal"
            >
              {isActualSize ? (
                <>
                  <Minimize2 className="h-3.5 w-3.5" aria-hidden="true" />
                  <span className="hidden sm:inline">适应</span>
                </>
              ) : (
                <>
                  <Maximize2 className="h-3.5 w-3.5" aria-hidden="true" />
                  <span className="hidden sm:inline">1:1 大小</span>
                </>
              )}
            </Button>

            <Button
              asChild
              variant="outline"
              size="sm"
              className="h-7 text-xs font-normal"
            >
              <a
                href={activeSrc}
                target="_blank"
                rel="noreferrer noopener"
                data-testid="lightbox-open-tab"
                aria-label="在新标签页中打开图片"
                title="在新标签页打开"
                onClick={(e) => e.stopPropagation()}
              >
                <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
                <span className="hidden sm:inline">新标签页</span>
              </a>
            </Button>

            <Button
              asChild
              variant="outline"
              size="sm"
              className="h-7 text-xs font-normal"
            >
              <a
                href={activeSrc}
                download={computedFilename}
                data-testid="lightbox-download"
                aria-label="下载图片"
                title="下载图片"
                onClick={(e) => e.stopPropagation()}
              >
                <Download className="h-3.5 w-3.5" aria-hidden="true" />
                <span className="hidden sm:inline">下载</span>
              </a>
            </Button>
          </div>
        </DialogHeader>

        <div
          data-testid="lightbox-viewport"
          onClick={() => setIsActualSize((prev) => !prev)}
          className={cn(
            "group relative flex flex-1 select-none overflow-auto bg-bg-code p-4",
            isActualSize
              ? "cursor-zoom-out items-start justify-start"
              : "cursor-zoom-in items-center justify-center"
          )}
        >
          {hasMultipleImages ? (
            <>
              <button
                type="button"
                onClick={handlePrev}
                data-testid="lightbox-floating-prev"
                aria-label="上一张图片"
                className="absolute left-4 top-1/2 -translate-y-1/2 z-10 flex h-10 w-10 items-center justify-center rounded-full border border-border/80 bg-bg-elev-1/90 text-fg-2 shadow-lg backdrop-blur hover:bg-bg-elev-2 hover:text-fg-1 opacity-0 group-hover:opacity-100 transition-all focus:opacity-100"
              >
                <ChevronLeft className="h-5 w-5" />
              </button>
              <button
                type="button"
                onClick={handleNext}
                data-testid="lightbox-floating-next"
                aria-label="下一张图片"
                className="absolute right-4 top-1/2 -translate-y-1/2 z-10 flex h-10 w-10 items-center justify-center rounded-full border border-border/80 bg-bg-elev-1/90 text-fg-2 shadow-lg backdrop-blur hover:bg-bg-elev-2 hover:text-fg-1 opacity-0 group-hover:opacity-100 transition-all focus:opacity-100"
              >
                <ChevronRight className="h-5 w-5" />
              </button>
            </>
          ) : null}

          <img
            src={activeSrc}
            alt={activeAlt}
            data-testid="lightbox-image"
            className={cn(
              "transition-all duration-150",
              isActualSize
                ? "m-auto max-h-none max-w-none shadow-md"
                : "max-h-full max-w-full rounded object-contain shadow-sm"
            )}
          />
        </div>
      </DialogContent>
    </Dialog>
  );
}
