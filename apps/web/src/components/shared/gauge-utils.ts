/**
 * {@link Gauge} / {@link SmallGauge} 的颜色阈值辅助函数（UI_SPEC § 4.6）。
 *
 * 放在独立模块中，以便与组件一起做单元测试
 * 而不触发 `react-refresh/only-export-components` 规则，该规则
 * 不允许在组件文件中做非组件的具名导出。
 */
export function gaugeColorClass(value: number): string {
  const v = clamp(value);
  if (v >= 80) return "text-success";
  if (v >= 60) return "text-amber";
  return "text-red";
}

export function clampGaugeValue(value: number): number {
  return clamp(value);
}

function clamp(value: number): number {
  if (Number.isNaN(value)) return 0;
  if (value < 0) return 0;
  if (value > 100) return 100;
  return value;
}
