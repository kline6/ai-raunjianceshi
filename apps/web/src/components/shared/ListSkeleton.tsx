import { Skeleton } from "@/components/ui/skeleton";

interface ListSkeletonProps {
  /** 占位行数。 */
  count: number;
  /** 容器布局类（flex column / grid + gap）。 */
  className: string;
  /** 每行的骨架类（高度 + 圆角）。 */
  rowClassName: string;
  testId: string;
}

/**
 * 共用加载占位：在有样式的容器内渲染 `count` 行骨架。
 * 各页面骨架（收件箱/缺陷/文档）以自己的配置委托到这里
 * 布局、行大小与测试 id，使渲染出的 DOM 保持页面专属。
 */
export function ListSkeleton({
  count,
  className,
  rowClassName,
  testId,
}: ListSkeletonProps): React.ReactElement {
  return (
    <div className={className} data-testid={testId}>
      {Array.from({ length: count }).map((_, i) => (
        <Skeleton key={i} className={rowClassName} />
      ))}
    </div>
  );
}
