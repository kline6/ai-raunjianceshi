import { QueryErrorResetBoundary } from "@tanstack/react-query";
import { Component, type ErrorInfo, type ReactNode } from "react";

interface Props {
  /** 渲染函数：接收捕获到的错误 + 一个重置处理函数。 */
  fallback: (args: { error: Error; reset: () => void }) => ReactNode;
  children: ReactNode;
}

interface State {
  error: Error | null;
}

// 每个面板独立重置：只清 React 的错误会让 Suspense 再次抛出缓存的查询错误。
export function ErrorBoundary(props: Props) {
  return (
    <QueryErrorResetBoundary>
      {({ reset }) => <RenderBoundary {...props} resetQueries={reset} />}
    </QueryErrorResetBoundary>
  );
}

class RenderBoundary extends Component<Props & { resetQueries: () => void }, State> {
  override state: State = { error: null };

  static getDerivedStateFromError(error: unknown): State {
    return { error: error instanceof Error ? error : new Error(String(error)) };
  }

  override componentDidCatch(error: unknown, info: ErrorInfo): void {
    console.error("[ErrorBoundary]", error, info.componentStack);
  }

  reset = (): void => {
    this.props.resetQueries();
    this.setState({ error: null });
  };

  override render(): ReactNode {
    if (this.state.error) {
      return this.props.fallback({ error: this.state.error, reset: this.reset });
    }
    return this.props.children;
  }
}
