/**
 * 纯粹的截图差异计算 —— 不依赖框架，因此无需
 * 渲染用的 canvas（jsdom 没有 `getImageData`）。
 *
 * M12-1（ZERO 层级，确定性）。两张图片在**较小的
 * 共享尺寸**：较大图片只在重叠区域内比较，
 * 这与实际的「同一视口、不同渲染」情形相符，且
 * 避免仅仅因为一张截图拍到了滚动条就判定差异。
 *
 * `pixelDiffPct` 返回 *参与比较* 的像素中 RGBA 距离
 * 超过阈值的比例，以百分比表示（0–100）。`diffImage` 会产出一个
 * 叠加层：变更像素为亮红，未变更像素压暗
 * 为浅灰 —— 即 `ScreenshotDiffViewer` canvas 渲染出的可视化。
 */

/** 逐像素的 RGBA 通道。 */
const CHANNELS = 4;

/** 每个通道的最大可能距离（0–255）。 */
const MAX_CHANNEL = 255;

/**
 * 把通道读作数字。`Uint8ClampedArray` 索引返回
 * 在 `noUncheckedIndexedAccess` 下的 `number | undefined`；这个本地辅助函数
 * 恢复了下方算术所依赖的非 undefined 读取。这些索引
 * 始终在边界内（它们由重叠区域尺寸计算得出）。
 */
function ch(data: Uint8ClampedArray, i: number): number {
  return data[i] as number;
}

/** RGBA 距离平方阈值，超过则像素被视为「已变更」。 */
export const DEFAULT_PIXEL_THRESHOLD = 30;

/** 感知模式已搭好脚手架，但 M12-1 中未实现（不依赖 LLM/额外依赖）。 */
export type DiffMode = "pixel" | "perceptual";

export interface DiffOptions {
  /** 像素被视为「已变更」的 RGB 距离阈值（0–255）；
   * distance² > threshold²。默认 30 —— 单通道约 30 的偏移看起来就像
   * 可见变化，同时抑制低于阈值的渲染噪声。 */
  threshold?: number;
}

/**
 * 比较像素中不同的比例，按 0–100 的百分比表示。
 *
 * 两个 `ImageData` 在交集区域（最小宽 × 最小高）上比较。
 * 任一侧没有可比较像素时返回 `0`。
 */
export function pixelDiffPct(
  a: ImageData,
  b: ImageData,
  { threshold = DEFAULT_PIXEL_THRESHOLD }: DiffOptions = {},
): number {
  const w = Math.min(a.width, b.width);
  const h = Math.min(a.height, b.height);
  const comparable = w * h;
  if (comparable === 0) return 0;

  let changed = 0;
  const tSq = threshold * threshold;
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      const i = (y * w + x) * CHANNELS;
      const dr = ch(a.data, i) - ch(b.data, i);
      const dg = ch(a.data, i + 1) - ch(b.data, i + 1);
      const db = ch(a.data, i + 2) - ch(b.data, i + 2);
      // 忽略 alpha：一个透明与不透明的像素会主导差异结果
      // 而掩盖真实的视觉变化。只比较 RGB。
      const distSq = dr * dr + dg * dg + db * db;
      if (distSq > tSq) changed++;
    }
  }
  return (changed / comparable) * 100;
}

/**
 * 构造与重叠区域等大的可视化 `ImageData`。变更的像素为
 * 纯红（`#ff0000`）；未变更像素压暗为浅灰，使眼睛
 * 落在这份变更上。返回新的 `ImageData` —— 从不修改入参。
 */
export function diffImage(
  a: ImageData,
  b: ImageData,
  { threshold = DEFAULT_PIXEL_THRESHOLD }: DiffOptions = {},
): ImageData {
  const w = Math.min(a.width, b.width);
  const h = Math.min(a.height, b.height);
  const out = new ImageData(w, h);
  const tSq = threshold * threshold;

  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      const i = (y * w + x) * CHANNELS;
      const dr = ch(a.data, i) - ch(b.data, i);
      const dg = ch(a.data, i + 1) - ch(b.data, i + 1);
      const db = ch(a.data, i + 2) - ch(b.data, i + 2);
      const distSq = dr * dr + dg * dg + db * db;
      const changed = distSq > tSq;
      // 未变更像素压暗为浅灰；变更处标为不透明红色。
      const set = (idx: number, v: number): void => {
        out.data[idx] = v;
      };
      set(i, changed ? MAX_CHANNEL : 40);
      set(i + 1, changed ? 0 : 40);
      set(i + 2, changed ? 0 : 40);
      set(i + 3, MAX_CHANNEL);
    }
  }
  return out;
}

/** 用于差异百分比的颜色 token，与既有 StateDiff 模式一致。 */
export function diffPctColor(pct: number): "text-accent" | "text-amber" | "text-red" {
  if (pct < 1) return "text-accent";
  if (pct <= 10) return "text-amber";
  return "text-red";
}
