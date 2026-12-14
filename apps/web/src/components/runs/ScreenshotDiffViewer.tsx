import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { GitCompareArrows } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { EmptyState } from "@/components/shared/EmptyState";
import {
  fetchRunSignedUrl,
  fetchTestCaseDiffThreshold,
  updateTestCaseDiffThreshold,
} from "@/lib/api-client";
import type { components } from "@/lib/api-types";
import { cn } from "@/lib/utils";

import {
  DEFAULT_PIXEL_THRESHOLD,
  diffImage,
  diffPctColor,
  pixelDiffPct,
  type DiffMode,
} from "./screenshot-diff";

type ArtifactPublic = components["schemas"]["ArtifactPublic"];

interface ScreenshotDiffViewerProps {
  /** 执行 id（或 public id）—— 用于解析预签名产物 URL。 */
  runId: string;
  /** 产物已由父组件过滤为 SCREENSHOT 类型。 */
  artifacts: ArtifactPublic[];
  /** 用例 id —— 用于加载/持久化单用例阈值覆盖（M12-3）。 */
  caseId: string;
}

type ViewMode = "side-by-side" | "overlay" | "diff";

/**
 * M12-1 —— 截图差异查看器（像素模式，确定性 / ZERO 层级）。
 * 比较同一次执行中采集的任意两个 SCREENSHOT 产物：分别加载
 * 通过预签名 URL API 拉取，绘制到 canvas，并报告像素差异
 * 百分比以及红色叠加可视化。感知模式只是脚手架
 * 作为一个被禁用的开关 —— 它落在 M12-2 的 LLM 门禁之后。
 *
 * M12-3 —— 像素阈值可按用例调节：模式下方的选择器
 * 开关通过 `PATCH /test-cases/:id` 加载/持久化 `TestCase.diff_threshold`
 * 并在用例没有覆盖值时回退到 `DEFAULT_PIXEL_THRESHOLD`。
 */
export function ScreenshotDiffViewer({
  runId,
  artifacts,
  caseId,
}: ScreenshotDiffViewerProps): React.ReactElement {
  // 两个选择器默认取前两张截图。
  const [aId, setAId] = useState<string | null>(null);
  const [bId, setBId] = useState<string | null>(null);
  const [view, setView] = useState<ViewMode>("side-by-side");
  const [mode, setMode] = useState<DiffMode>("pixel");

  // 产物集合变化时重置选择（例如切换测试用例）。
  useEffect(() => {
    const first = artifacts[0]?.id ?? null;
    const second = artifacts[1]?.id ?? first;
    setAId(first);
    setBId(second);
  }, [artifacts]);

  if (artifacts.length < 2) {
    return (
      <div data-testid="screenshot-diff-empty">
        <EmptyState
          icon={GitCompareArrows}
          title="至少需要 2 张截图才能对比"
          subtitle="该测试用例采集到的截图少于两张，暂无可对比的差异。"
        />
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-3" data-testid="screenshot-diff-viewer">
      {/* 控件：选择器 + 模式 + 视图 */}
      <div className="flex flex-wrap items-end gap-3">
        <Picker
          label="A"
          artifacts={artifacts}
          value={aId}
          onChange={setAId}
          testId="diff-pick-a"
        />
        <Picker
          label="B"
          artifacts={artifacts}
          value={bId}
          onChange={setBId}
          testId="diff-pick-b"
        />
        <ModeToggle mode={mode} onModeChange={setMode} />
        <ViewToggle view={view} onViewChange={setView} />
        <ThresholdControl caseId={caseId} />
      </div>

      <DiffCanvas
        runId={runId}
        caseId={caseId}
        aId={aId}
        bId={bId}
        view={view}
        // 模式目前始终是「pixel」；感知模式是一个被禁用的桩。
        computeMode="pixel"
      />
    </div>
  );
}

// ---------------------------------------------------------------------------

/**
 * 单用例像素差异阈值控件（M12-3）。加载 `TestCase.diff_threshold`
 * （未设置时回退显示 `DEFAULT_PIXEL_THRESHOLD`）并持久化
 * 通过 `PATCH /test-cases/:id` 编辑。数字输入不加防抖 ——
 * 在失焦/回车时提交，因此每次按键不会刷爆 API。
 */
function ThresholdControl({ caseId }: { caseId: string }): React.ReactElement {
  const queryClient = useQueryClient();
  const { data: savedThreshold } = useQuery({
    queryKey: ["case-diff-threshold", caseId] as const,
    queryFn: () => fetchTestCaseDiffThreshold(caseId),
  });

  const effective = savedThreshold ?? DEFAULT_PIXEL_THRESHOLD;
  const [draft, setDraft] = useState<string>(effective.toString());

  // 当持久值在底层变化时重新同步草稿（新的
  // 用例，或一次保存往返带回规范化后的值）。
  useEffect(() => {
    setDraft(effective.toString());
  }, [effective]);

  const mutation = useMutation({
    mutationFn: (value: number | null) => updateTestCaseDiffThreshold(caseId, value),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["case-diff-threshold", caseId] });
    },
  });

  const commit = (): void => {
    const trimmed = draft.trim();
    if (trimmed === "") {
      mutation.mutate(null); // 清除覆盖 → 回到 DEFAULT_PIXEL_THRESHOLD
      return;
    }
    const parsed = Number(trimmed);
    if (!Number.isInteger(parsed) || parsed < 0 || parsed > 255) {
      setDraft(effective.toString()); // 拒绝越界输入，回退
      return;
    }
    if (parsed !== savedThreshold) mutation.mutate(parsed);
  };

  return (
    <label className="flex flex-col gap-1">
      <span className="text-[10.5px] uppercase tracking-wide text-fg-5">
        阈值
      </span>
      <input
        type="number"
        min={0}
        max={255}
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={commit}
        onKeyDown={(e) => {
          if (e.key === "Enter") e.currentTarget.blur();
        }}
        data-testid="diff-threshold-input"
        title="按用例设置的像素 RGB 距离阈值（0-255）。留空即清除覆盖值。"
        className="w-16 rounded-md border border-border bg-bg-elev-1 px-2 py-1 font-mono text-[12px] text-fg-1 focus:border-accent focus:outline-none"
      />
    </label>
  );
}

function Picker({
  label,
  artifacts,
  value,
  onChange,
  testId,
}: {
  label: string;
  artifacts: ArtifactPublic[];
  value: string | null;
  onChange: (id: string) => void;
  testId: string;
}): React.ReactElement {
  return (
    <label className="flex flex-col gap-1">
      <span className="text-[10.5px] uppercase tracking-wide text-fg-5">{label}</span>
      <select
        value={value ?? ""}
        onChange={(e) => onChange(e.target.value)}
        data-testid={testId}
        className="rounded-md border border-border bg-bg-elev-1 px-2 py-1 font-mono text-[12px] text-fg-1 focus:border-accent focus:outline-none"
      >
        {artifacts.map((a, i) => (
          <option key={a.id} value={a.id}>
            #{(i + 1).toString().padStart(2, "0")} · {a.id}
          </option>
        ))}
      </select>
    </label>
  );
}

function ModeToggle({
  mode,
  onModeChange,
}: {
  mode: DiffMode;
  onModeChange: (m: DiffMode) => void;
}): React.ReactElement {
  return (
    <div
      className="flex rounded-md border border-border bg-bg-elev-1 p-0.5"
      role="group"
      aria-label="差异模式"
      data-testid="diff-mode"
    >
      <ModeButton
        active={mode === "pixel"}
        disabled={false}
        onClick={() => onModeChange("pixel")}
        testId="diff-mode-pixel"
      >
        像素
      </ModeButton>
      <ModeButton
        active={mode === "perceptual"}
        disabled
        onClick={() => undefined}
        testId="diff-mode-perceptual"
        title="感知模式将随视觉 LLM 提供（M12-2）"
      >
        感知
      </ModeButton>
    </div>
  );
}

function ModeButton({
  active,
  disabled,
  onClick,
  children,
  testId,
  title,
}: {
  active: boolean;
  disabled: boolean;
  onClick: () => void;
  children: React.ReactNode;
  testId: string;
  title?: string;
}): React.ReactElement {
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={onClick}
      title={title}
      data-testid={testId}
      className={cn(
        "rounded px-2 py-0.5 text-[12px]",
        active ? "bg-bg-elev-2 text-fg-1" : "text-fg-4 hover:text-fg-1",
        disabled && "cursor-not-allowed opacity-40 hover:text-fg-4",
      )}
    >
      {children}
    </button>
  );
}

function ViewToggle({
  view,
  onViewChange,
}: {
  view: ViewMode;
  onViewChange: (v: ViewMode) => void;
}): React.ReactElement {
  const views: ViewMode[] = ["side-by-side", "overlay", "diff"];
  return (
    <div
      className="flex rounded-md border border-border bg-bg-elev-1 p-0.5"
      role="group"
      aria-label="视图模式"
      data-testid="diff-view"
    >
      {views.map((v) => (
        <button
          key={v}
          type="button"
          onClick={() => onViewChange(v)}
          data-testid={`diff-view-${v}`}
          className={cn(
            "rounded px-2 py-0.5 text-[12px]",
            view === v ? "bg-bg-elev-2 text-fg-1" : "text-fg-4 hover:text-fg-1",
          )}
        >
          {v === "side-by-side" ? "并排" : v === "overlay" ? "叠加" : "差异"}
        </button>
      ))}
    </div>
  );
}

// ---------------------------------------------------------------------------

function DiffCanvas({
  runId,
  caseId,
  aId,
  bId,
  view,
  computeMode,
}: {
  runId: string;
  caseId: string;
  aId: string | null;
  bId: string | null;
  view: ViewMode;
  computeMode: DiffMode;
}): React.ReactElement {
  const aUrl = useSignedUrl(runId, aId);
  const bUrl = useSignedUrl(runId, bId);

  // 把两张图片都载入 HTMLImageElement 以便画布绘制。
  const aImg = useImage(aUrl);
  const bImg = useImage(bUrl);

  // M12-3：持久化的单用例覆盖（回退为
  // 用例未设置时用 DEFAULT_PIXEL_THRESHOLD）。
  const { data: savedThreshold } = useQuery({
    queryKey: ["case-diff-threshold", caseId] as const,
    queryFn: () => fetchTestCaseDiffThreshold(caseId),
  });
  const threshold = savedThreshold ?? DEFAULT_PIXEL_THRESHOLD;

  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [pct, setPct] = useState<number | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // 每当图片、视图或阈值变化时重绘。
  useEffect(() => {
    const canvas = canvasRef.current;
    if (canvas === null) return;
    const ctx = canvas.getContext("2d");
    if (ctx === null) return;

    // 清空上一帧与状态。
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    setPct(null);
    setNotice(null);

    if (aImg.status !== "loaded" || bImg.status !== "loaded") return;
    const imgA = aImg.image;
    const imgB = bImg.image;
    if (imgA === null || imgB === null) return;

    // 对比画布按较小的尺寸对齐。
    const w = Math.min(imgA.naturalWidth, imgB.naturalWidth);
    const h = Math.min(imgA.naturalHeight, imgB.naturalHeight);
    if (w === 0 || h === 0) return;
    canvas.width = w;
    canvas.height = h;

    if (view === "side-by-side") {
      // 并排：A 画在左，B 画在右，各占一半宽度。
      canvas.width = w * 2;
      ctx.drawImage(imgA, 0, 0, w, h);
      ctx.drawImage(imgB, w, 0, w, h);
      return;
    }

    if (view === "overlay") {
      // B 以 50% 不透明度叠在 A 上 —— 经典的闪烁对比。
      ctx.drawImage(imgA, 0, 0, w, h);
      ctx.globalAlpha = 0.5;
      ctx.drawImage(imgB, 0, 0, w, h);
      ctx.globalAlpha = 1;
      return;
    }

    // view === "diff" —— 计算像素差异叠加层。
    if (computeMode !== "pixel") {
      setNotice("Perceptual mode arrives with the vision LLM (M12-2).");
      ctx.drawImage(imgA, 0, 0, w, h);
      return;
    }
    ctx.drawImage(imgA, 0, 0, w, h);
    const dataA = ctx.getImageData(0, 0, w, h);
    ctx.clearRect(0, 0, w, h);
    ctx.drawImage(imgB, 0, 0, w, h);
    const dataB = ctx.getImageData(0, 0, w, h);
    const diff = diffImage(dataA, dataB, { threshold });
    ctx.putImageData(diff, 0, 0);
    setPct(pixelDiffPct(dataA, dataB, { threshold }));
  }, [aImg, bImg, view, computeMode, threshold]);

  const loading = aImg.status === "loading" || bImg.status === "loading";
  const error = aImg.status === "error" || bImg.status === "error";

  return (
    <div className="flex flex-col gap-2" data-testid="diff-canvas-wrap">
      <div className="flex items-center gap-2 font-mono text-[11px] text-fg-4">
        {pct !== null ? (
          <span
            className={cn("font-semibold", diffPctColor(pct))}
            data-testid="diff-pct"
          >
            {pct.toFixed(1)}% pixel diff
          </span>
        ) : (
          <span data-testid="diff-pct-pending">—</span>
        )}
        {notice ? <span className="text-amber">{notice}</span> : null}
      </div>
      <div className="flex min-h-[280px] items-center justify-center overflow-hidden rounded-md border border-border bg-bg-code text-[12px] text-fg-5">
        {error ? (
          <span data-testid="diff-canvas-error">无法加载一张或两张截图。</span>
        ) : loading ? (
          <span data-testid="diff-canvas-loading">正在加载截图…</span>
        ) : (
          <canvas
            ref={canvasRef}
            data-testid="diff-canvas"
            className="max-h-[420px] max-w-full object-contain"
          />
        )}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------

/** 为产物 id 解析预签名 URL，按 (runId, id) 缓存。 */
function useSignedUrl(runId: string, artifactId: string | null): string | null {
  const { data } = useQuery({
    queryKey: ["artifact-signed", runId, artifactId] as const,
    queryFn: () => fetchRunSignedUrl(runId, artifactId as string),
    enabled: artifactId !== null,
  });
  return data?.url ?? null;
}

type ImageState =
  | { status: "idle" }
  | { status: "loading" }
  | { status: "loaded"; image: HTMLImageElement | null }
  | { status: "error" };

/** 把 URL 载入 HTMLImageElement，并为画布跟踪 load/error。 */
function useImage(url: string | null): ImageState {
  const [state, setState] = useState<ImageState>({ status: "idle" });

  useEffect(() => {
    if (url === null) {
      setState({ status: "idle" });
      return;
    }
    setState({ status: "loading" });
    const img = new Image();
    img.onload = () => setState({ status: "loaded", image: img });
    img.onerror = () => setState({ status: "error" });
    img.src = url;
    return () => {
      img.onload = null;
      img.onerror = null;
    };
  }, [url]);

  return state;
}
