import { Camera, CameraOff, Maximize2, X } from "lucide-react";
import { useState } from "react";

import type { PlaywrightConfigInput } from "@/hooks/use-runs";
import { ImageLightboxModal } from "./ImageLightboxModal";

interface BrowserPreviewProps {
  url: string | null;
  /** 该次执行 VIDEO 产物的预签名 URL（若有）（Phase 2）。 */
  videoUrl?: string | null;
  /** 代码页签所用的生成测试源码（Phase 2 生命周期摄取）。 */
  code?: string | null;
  /** 用户所点击步骤的预签名截图 URL（单步预览）。 */
  stepScreenshotUrl?: string | null;
  /** 选中步骤的标签，例如「步骤 3」。 */
  stepLabel?: string | null;
  /** 清除选中的步骤并回到执行视频。 */
  onClearStep?: () => void;
  /** 来自执行元数据的执行设置（若媒体被禁用）。 */
  playwrightConfig?: PlaywrightConfigInput | null | undefined;
}

type Tab = "preview" | "code";

/**
 * 执行预览面板。两个页签：
 *  - **预览**：有执行视频时播放视频，否则展示最新截图。
 *  - **代码**：持久化的生成测试源码（只读）。
 * 父路由解析预签名 URL 与代码，并注入进来。
 */
export function BrowserPreview({
  url,
  videoUrl,
  code,
  stepScreenshotUrl,
  stepLabel,
  onClearStep,
  playwrightConfig,
}: BrowserPreviewProps): React.ReactElement {
  const [tab, setTab] = useState<Tab>("preview");
  const [lightboxImage, setLightboxImage] = useState<{ src: string; title?: string } | null>(null);
  const hasCode = Boolean(code);
  const showStep = Boolean(stepScreenshotUrl);

  return (
    <div
      className="flex flex-col rounded-md border border-border bg-bg-elev-1 p-3"
      data-testid="browser-preview"
    >
      <div className="flex items-center gap-2 border-b border-border pb-2">
        <button
          type="button"
          onClick={() => setTab("preview")}
          className={`rounded-md px-2 py-0.5 text-[12px] ${
            tab === "preview" ? "bg-bg-elev-2 text-fg-1" : "text-fg-4 hover:text-fg-1"
          }`}
          data-testid="preview-tab"
        >
          预览
        </button>
        <button
          type="button"
          onClick={() => setTab("code")}
          disabled={!hasCode}
          className={`rounded-md px-2 py-0.5 text-[12px] ${
            tab === "code" ? "bg-bg-elev-2 text-fg-1" : "text-fg-4 hover:text-fg-1"
          } disabled:opacity-40`}
          data-testid="code-tab"
        >
          代码
        </button>
        <span className="ml-auto flex items-center gap-1.5 truncate text-right font-mono text-[11px] text-fg-4">
          {tab === "preview"
            ? showStep
              ? `预览：${stepLabel ?? "步骤"}`
              : videoUrl
                ? "视频"
                : "截图"
            : "测试源码"}
          {tab === "preview" && showStep && onClearStep ? (
            <button
              type="button"
              onClick={onClearStep}
              aria-label="返回执行视频"
              data-testid="preview-clear-step"
              className="rounded p-0.5 text-fg-4 hover:bg-bg-elev-2 hover:text-fg-1"
            >
              <X className="h-3 w-3" aria-hidden="true" />
            </button>
          ) : null}
        </span>
      </div>

      {tab === "preview" ? (
        <div className="mt-3 flex h-[280px] items-center justify-center overflow-hidden rounded-md bg-bg-code text-[12px] text-fg-5">
          {showStep && stepScreenshotUrl ? (
            <button
              type="button"
              onClick={() =>
                setLightboxImage({
                  src: stepScreenshotUrl,
                  title: stepLabel ? `${stepLabel} 截图` : "步骤截图",
                })
              }
              className="group relative flex h-full w-full items-center justify-center cursor-zoom-in focus:outline-none"
              aria-label="放大步骤截图"
              data-testid="browser-preview-zoom-step-trigger"
            >
              <img
                src={stepScreenshotUrl}
                alt={stepLabel ? `${stepLabel} 截图` : "步骤截图"}
                data-testid="browser-preview-step-image"
                className="max-h-full max-w-full object-contain transition-transform group-hover:scale-[1.01]"
              />
              <span className="pointer-events-none absolute bottom-2 right-2 flex items-center gap-1 rounded bg-bg-root/80 px-2 py-0.5 text-[11px] text-fg-2 backdrop-blur-sm opacity-0 group-hover:opacity-100 transition-opacity">
                <Maximize2 className="h-3 w-3" aria-hidden="true" />
                点击放大
              </span>
            </button>
          ) : videoUrl ? (
            <video
              src={videoUrl}
              controls
              data-testid="browser-preview-video"
              className="max-h-full max-w-full"
            />
          ) : url ? (
            <button
              type="button"
              onClick={() =>
                setLightboxImage({
                  src: url,
                  title: "最近一次执行截图",
                })
              }
              className="group relative flex h-full w-full items-center justify-center cursor-zoom-in focus:outline-none"
              aria-label="放大最近一次执行截图"
              data-testid="browser-preview-zoom-run-trigger"
            >
              <img
                src={url}
                alt="最近一次执行截图"
                data-testid="browser-preview-image"
                className="max-h-full max-w-full object-contain transition-transform group-hover:scale-[1.01]"
              />
              <span className="pointer-events-none absolute bottom-2 right-2 flex items-center gap-1 rounded bg-bg-root/80 px-2 py-0.5 text-[11px] text-fg-2 backdrop-blur-sm opacity-0 group-hover:opacity-100 transition-opacity">
                <Maximize2 className="h-3 w-3" aria-hidden="true" />
                点击放大
              </span>
            </button>
          ) : (
            <div
              className="flex flex-col items-center justify-center gap-1.5 p-4 text-center"
              data-testid="browser-preview-placeholder"
            >
              {playwrightConfig &&
              (playwrightConfig.screenshot === "off" || playwrightConfig.video === "off") ? (
                <>
                  <CameraOff className="h-5 w-5 text-fg-4/70" />
                  <span className="font-medium text-[12px] text-fg-3">无可用预览</span>
                  <span className="text-[11px] text-fg-4 max-w-xs">
                    截图与视频录制已在执行设置中关闭。
                  </span>
                </>
              ) : (
                <span className="flex items-center gap-2">
                  <Camera className="h-4 w-4" aria-hidden="true" />
                  预览
                </span>
              )}
            </div>
          )}
        </div>
      ) : (
        <pre
          className="mt-3 h-[280px] overflow-auto rounded-md bg-bg-code p-3 font-mono text-[11.5px] leading-relaxed text-fg-3"
          data-testid="browser-preview-code"
        >
          {code ?? "无生成的源码。"}
        </pre>
      )}

      <ImageLightboxModal
        open={lightboxImage !== null}
        onOpenChange={(isOpen) => {
          if (!isOpen) {
            setLightboxImage(null);
          }
        }}
        src={lightboxImage?.src ?? ""}
        title={lightboxImage?.title}
      />
    </div>
  );
}
