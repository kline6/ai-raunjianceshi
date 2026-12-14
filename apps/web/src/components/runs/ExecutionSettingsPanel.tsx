import { Camera, ChevronDown, ChevronRight, Eye, Info, RotateCcw, Settings2, Sparkles, Video, Zap } from "lucide-react";
import * as React from "react";

import { type ExecutionSettings, type VideoQuality } from "./execution-settings";
import { cn } from "@/lib/utils";

export interface ExecutionSettingsPanelProps {
  value: ExecutionSettings;
  onChange: (value: ExecutionSettings) => void;
  defaultExpanded?: boolean;
  className?: string;
}

/**
 * 供测试执行与重跑使用的可复用执行设置面板。
 *
 * 配置无头模式、截图采集、视频录制与 DOM 元素高亮。
 * 默认折叠以减少干扰；折叠时展示一个摘要徽标。
 */
export function ExecutionSettingsPanel({
  value,
  onChange,
  defaultExpanded = false,
  className,
}: ExecutionSettingsPanelProps): React.ReactElement {
  const [isExpanded, setIsExpanded] = React.useState(defaultExpanded);

  const isNoMedia = value.screenshot === "off" && value.video === "off";
  const screenshotSummary = isNoMedia
    ? "无媒体（最快）"
    : value.screenshot === "on"
      ? "每个步骤"
      : value.screenshot === "only-on-failure"
        ? "仅失败时"
        : "不截图";

  const videoSummary =
    value.video === "on"
      ? `视频：${value.videoQuality ?? "720p"}`
      : value.video === "retain-on-failure"
        ? `视频：失败时录制（${value.videoQuality ?? "720p"}）`
        : null;

  const modeSummary = value.headless ? "无头" : "有头";

  return (
    <div
      className={cn("rounded-md border border-border bg-bg-elev-1 text-[12px]", className)}
      data-testid="execution-settings-container"
    >
      <button
        type="button"
        onClick={() => setIsExpanded((prev) => !prev)}
        className="flex w-full items-center justify-between p-3 text-left transition-colors hover:bg-bg-elev-2/50"
        data-testid="toggle-execution-settings"
        aria-expanded={isExpanded}
      >
        <span className="flex items-center gap-1.5 font-medium text-fg-1">
          <Settings2 className="h-3.5 w-3.5 text-accent" aria-hidden="true" />
          执行设置
        </span>
        <div className="flex items-center gap-2">
          {!isExpanded ? (
            <span
              className="text-[11px] text-fg-4 font-mono"
              data-testid="execution-settings-summary"
            >
              {modeSummary} • {screenshotSummary}
              {videoSummary ? ` • ${videoSummary}` : ""}
              {value.highlightSteps ? " • 高亮" : ""}
            </span>
          ) : null}

          <span className="text-[11px] font-medium text-accent hover:underline">
            {isExpanded ? "收起" : "自定义"}
          </span>
          {isExpanded ? (
            <ChevronDown className="h-3.5 w-3.5 text-fg-4" aria-hidden="true" />
          ) : (
            <ChevronRight className="h-3.5 w-3.5 text-fg-4" aria-hidden="true" />
          )}
        </div>
      </button>

      {isExpanded ? (
        <div
          className="flex flex-col gap-3 border-t border-border p-3 pt-2.5"
          data-testid="execution-settings-panel"
        >
          {/* 截图采集 */}
          <div className="flex flex-col gap-1 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex flex-col">
              <label
                htmlFor="cfg-screenshot"
                className="flex items-center gap-1.5 font-medium text-fg-2"
              >
                <Camera className="h-3.5 w-3.5 text-fg-4" aria-hidden="true" />
                截图采集
              </label>
              <span className="text-[11px] text-fg-4">
                捕获截图，供灯箱查看器检查。
              </span>
            </div>
            <select
              id="cfg-screenshot"
              value={value.screenshot}
              onChange={(e) =>
                onChange({
                  ...value,
                  screenshot: e.target.value as "off" | "only-on-failure" | "on",
                })
              }
              data-testid="config-screenshot-select"
              className="h-7 rounded border border-border bg-bg-root px-2 text-[11.5px] text-fg-1 focus:outline-none focus:ring-1 focus:ring-accent"
            >
              <option value="only-on-failure">仅失败时（推荐）</option>
              <option value="on">每个步骤（全量捕获）</option>
              <option value="off">关闭</option>
            </select>
          </div>

          {/* 视频录制 */}
          <div className="flex flex-col gap-1 sm:flex-row sm:items-center sm:justify-between border-t border-border/50 pt-2.5">
            <div className="flex flex-col">
              <label
                htmlFor="cfg-video"
                className="flex items-center gap-1.5 font-medium text-fg-2"
              >
                <Video className="h-3.5 w-3.5 text-fg-4" aria-hidden="true" />
                视频录制
              </label>
              <span className="text-[11px] text-fg-4">
                录制浏览器会话视频产物。
              </span>
            </div>
            <select
              id="cfg-video"
              value={value.video}
              onChange={(e) =>
                onChange({
                  ...value,
                  video: e.target.value as "off" | "retain-on-failure" | "on",
                })
              }
              data-testid="config-video-select"
              className="h-7 rounded border border-border bg-bg-root px-2 text-[11.5px] text-fg-1 focus:outline-none focus:ring-1 focus:ring-accent"
            >
              <option value="off">关闭</option>
              <option value="retain-on-failure">仅保留失败</option>
              <option value="on">始终录制</option>
            </select>
          </div>

          {/* 视频质量 / 分辨率 */}
          {value.video !== "off" ? (
            <div className="flex flex-col gap-1 sm:flex-row sm:items-center sm:justify-between border-t border-border/30 bg-bg-elev-2/30 px-2 py-1.5 rounded">
              <div className="flex flex-col">
                <label
                  htmlFor="cfg-video-quality"
                  className="font-medium text-fg-2 text-[11px]"
                >
                  视频质量 / 分辨率
                </label>
                <span className="text-[10.5px] text-fg-4">
                  录制的 .webm 会话输出分辨率。
                </span>
              </div>
              <select
                id="cfg-video-quality"
                value={value.videoQuality ?? "720p"}
                onChange={(e) =>
                  onChange({
                    ...value,
                    videoQuality: e.target.value as VideoQuality,
                  })
                }
                data-testid="config-video-quality-select"
                className="h-6.5 rounded border border-border bg-bg-root px-2 text-[11px] text-fg-1 focus:outline-none focus:ring-1 focus:ring-accent"
              >
                <option value="360p">360p（低带宽）</option>
                <option value="480p">480p（标清）</option>
                <option value="720p">720p（高清 · 推荐）</option>
                <option value="1080p">1080p（全高清）</option>
              </select>
            </div>
          ) : null}

          {/* 无头模式 */}
          <div className="flex items-start justify-between border-t border-border/50 pt-2.5">
            <div className="flex flex-col pr-2">
              <label
                htmlFor="cfg-headless"
                className="flex cursor-pointer items-center gap-1.5 font-medium text-fg-2"
              >
                <Eye className="h-3.5 w-3.5 text-fg-4" aria-hidden="true" />
                无头模式
              </label>
              <span className="text-[11px] text-fg-4">
                浏览器在后台运行。关闭后可在屏幕上实时观看操作。
              </span>
            </div>
            <input
              id="cfg-headless"
              type="checkbox"
              checked={value.headless}
              onChange={(e) => onChange({ ...value, headless: e.target.checked })}
              data-testid="config-headless-toggle"
              className="mt-0.5 h-4 w-4 cursor-pointer rounded border-border accent-accent"
            />
          </div>

          {/* 有头模式自动关闭与会话清理选项 */}
          {!value.headless ? (
            <div className="flex items-start justify-between border-t border-border/40 bg-accent/5 p-2 rounded border-l-2 border-l-accent">
              <div className="flex flex-col pr-2">
                <label
                  htmlFor="cfg-clean-session"
                  className="flex cursor-pointer items-center gap-1.5 font-medium text-fg-1 text-[11.5px]"
                >
                  <RotateCcw className="h-3.5 w-3.5 text-accent" aria-hidden="true" />
                  用例之间自动关闭浏览器并清理会话
                </label>
                <span className="text-[11px] text-fg-4 leading-tight mt-0.5">
                  在开始下一个测试用例前自动关闭浏览器窗口并清除 cookies/localStorage，避免窗口堆积与状态串味。
                </span>
              </div>
              <input
                id="cfg-clean-session"
                type="checkbox"
                checked={value.cleanSessionBetweenCases}
                onChange={(e) =>
                  onChange({ ...value, cleanSessionBetweenCases: e.target.checked })
                }
                data-testid="config-clean-session-toggle"
                className="mt-0.5 h-4 w-4 cursor-pointer rounded border-border accent-accent"
              />
            </div>
          ) : null}

          {/* 高亮元素 */}
          <div className="flex flex-col border-t border-border/50 pt-2.5">
            <div className="flex items-start justify-between">
              <div className="flex flex-col pr-2">
                <label
                  htmlFor="cfg-highlight"
                  className="flex cursor-pointer items-center gap-1.5 font-medium text-fg-2"
                >
                  <Sparkles className="h-3.5 w-3.5 text-fg-4" aria-hidden="true" />
                  每步高亮目标元素
                </label>
                <span className="text-[11px] text-fg-4">
                  在执行步骤动作前用视觉轮廓标出目标元素。
                </span>
              </div>
              <input
                id="cfg-highlight"
                type="checkbox"
                checked={value.highlightSteps}
                onChange={(e) => onChange({ ...value, highlightSteps: e.target.checked })}
                data-testid="config-highlight-toggle"
                className="mt-0.5 h-4 w-4 cursor-pointer rounded border-border accent-accent"
              />
            </div>
            {value.headless && value.screenshot === "off" && value.video === "off" && value.highlightSteps ? (
              <div
                className="mt-2 flex items-start gap-1.5 rounded border border-border/60 bg-bg-elev-2/60 p-2 text-[11px] text-fg-4 leading-normal"
                data-testid="highlight-no-media-note"
              >
                <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-accent" aria-hidden="true" />
                <span>
                  <strong>仅实时可视：</strong>高亮发生在浏览器内部。由于当前开启了无头模式且截图/视频均已关闭，产物中不会记录任何视觉证据。若要实时看到高亮，请关闭无头模式（有头模式），或启用截图/视频。
                </span>
              </div>
            ) : null}
          </div>

          {/* 睡眠阻止 */}
          <div className="flex flex-col border-t border-border/50 pt-2.5">
            <div className="flex items-start justify-between">
              <div className="flex flex-col pr-2">
                <label
                  htmlFor="cfg-prevent-sleep"
                  className="flex cursor-pointer items-center gap-1.5 font-medium text-fg-2"
                >
                  <Zap className="h-3.5 w-3.5 text-amber-500" aria-hidden="true" />
                  执行期间保持系统唤醒
                </label>
                <span className="text-[11px] text-fg-4">
                  在测试用例执行期间阻止运行执行器的机器（不是你的浏览器）进入系统睡眠。在 docker/服务器部署下无效。
                </span>
              </div>
              <input
                id="cfg-prevent-sleep"
                type="checkbox"
                checked={value.preventSleep}
                onChange={(e) => onChange({ ...value, preventSleep: e.target.checked })}
                data-testid="config-prevent-sleep-toggle"
                className="mt-0.5 h-4 w-4 cursor-pointer rounded border-border accent-accent"
              />
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}
