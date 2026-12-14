import { Download, ExternalLink, ZoomIn, ZoomOut } from "lucide-react";
import { useState } from "react";

import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";

interface ImageLightboxProps {
  /** 全分辨率图片 URL（通常是预签名的产物 URL）。 */
  src: string;
  /** 头部展示的上下文，例如「步骤 2 —— 截图」。 */
  title: string;
  /** 行内预览；渲染在放大触发按钮内部。 */
  children: React.ReactNode;
}

/**
 * 截图与图片产物的全分辨率查看器。包装一个内联
 * 预览；点击它会打开带适应/1:1 缩放、在新页签打开，以及
 * 下载。Esc 关闭与焦点陷阱来自 Radix Dialog。
 */
export function ImageLightbox({ src, title, children }: ImageLightboxProps): React.ReactElement {
  const [actualSize, setActualSize] = useState(false);

  const toolButtonClass = "rounded p-1.5 text-fg-4 hover:bg-bg-elev-2 hover:text-fg-1";

  return (
    <Dialog
      onOpenChange={(open) => {
        if (!open) setActualSize(false);
      }}
    >
      <DialogTrigger asChild>
        <button
          type="button"
          className="flex h-full w-full cursor-zoom-in items-center justify-center"
          aria-label={`查看 ${title} 原图大小`}
          data-testid="image-lightbox-trigger"
        >
          {children}
        </button>
      </DialogTrigger>
      <DialogContent
        className="flex max-h-[90vh] w-full max-w-7xl flex-col gap-3 border-border bg-bg-elev-1 p-4"
        aria-describedby={undefined}
        data-testid="image-lightbox"
      >
        <DialogHeader className="flex-row items-center gap-2">
          <DialogTitle className="truncate text-[13px] font-medium text-fg-1">{title}</DialogTitle>
          <DialogDescription className="sr-only">
            {`${title} 的全分辨率视图`}
          </DialogDescription>
          <div className="ml-auto flex items-center gap-1">
            <button
              type="button"
              onClick={() => {
                setActualSize((v) => !v);
              }}
              aria-label={actualSize ? "适应窗口" : "查看实际大小"}
              data-testid="image-lightbox-zoom"
              className={toolButtonClass}
            >
              {actualSize ? (
                <ZoomOut className="h-4 w-4" aria-hidden="true" />
              ) : (
                <ZoomIn className="h-4 w-4" aria-hidden="true" />
              )}
            </button>
            <a
              href={src}
              target="_blank"
              rel="noreferrer"
              aria-label="在新标签页中打开图片"
              data-testid="image-lightbox-open-tab"
              className={toolButtonClass}
            >
              <ExternalLink className="h-4 w-4" aria-hidden="true" />
            </a>
            <a
              href={src}
              download
              aria-label="下载图片"
              data-testid="image-lightbox-download"
              className={toolButtonClass}
            >
              <Download className="h-4 w-4" aria-hidden="true" />
            </a>
          </div>
        </DialogHeader>
        <div
          className={
            actualSize
              ? "min-h-0 flex-1 overflow-auto rounded-md bg-bg-code"
              : "flex min-h-0 flex-1 items-center justify-center overflow-hidden rounded-md bg-bg-code"
          }
        >
          <img
            src={src}
            alt={title}
            data-testid="image-lightbox-image"
            onClick={() => {
              setActualSize((v) => !v);
            }}
            className={
              actualSize
                ? "max-w-none cursor-zoom-out"
                : "max-h-full max-w-full cursor-zoom-in object-contain"
            }
          />
        </div>
      </DialogContent>
    </Dialog>
  );
}
