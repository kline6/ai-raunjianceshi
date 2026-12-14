import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { createFileRoute } from "@tanstack/react-router";
import { Database, Lock, Play, TrendingDown, TrendingUp } from "lucide-react";

import { EmptyState } from "@/components/shared/EmptyState";
import { formatTimestamp } from "@/lib/date";
import {
  type EvalRunListItem,
  ApiError,
  createEvalRun,
  fetchEvalFixtures,
  fetchEvalRuns,
} from "@/lib/api-client";

export const Route = createFileRoute("/_app/eval")({
  component: EvalPage,
  staticData: { title: "评估测试集" },
});

/**
 * 评估测试集仪表盘（M5-2）。三个确定性 / ZERO 层级面板：
 * 黄金数据集（每周 CI 打分用的那份）、执行触发器，以及
 * 分数回归仪表盘（最近几次执行的通过率）。仅 ADMIN+ ——
 * 其他角色后端会 403，我们改为渲染访问提示。
 */
export function EvalPage(): React.ReactElement {
  const qc = useQueryClient();

  const fixtures = useQuery({
    queryKey: ["eval-fixtures"] as const,
    queryFn: fetchEvalFixtures,
    retry: false,
  });
  const runs = useQuery({
    queryKey: ["eval-runs"] as const,
    queryFn: () => fetchEvalRuns(),
    retry: false,
  });

  const runEval = useMutation({
    mutationFn: () => createEvalRun("default"),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["eval-runs"] });
    },
  });

  const forbidden =
    (fixtures.error instanceof ApiError && fixtures.error.status === 403) ||
    (runs.error instanceof ApiError && runs.error.status === 403);

  if (forbidden) {
    return (
      <div className="p-4" data-testid="eval-forbidden">
        <EmptyState
          icon={Lock}
          title="需要管理员权限"
          subtitle="评估测试集仅对工作区管理员与所有者开放。"
        />
      </div>
    );
  }

  const runList = runs.data ?? [];
  const totalFixtures = (fixtures.data ?? []).reduce((acc, s) => acc + s.fixtures, 0);

  return (
    <div className="flex flex-col gap-4 p-4" data-testid="eval-page">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-page-title font-extrabold leading-[1.14] tracking-[-.027em] text-fg-1">评估测试集</h1>
          <p className="text-[12.5px] text-fg-3">
            确定性金标数据集打分 · 每周 CI 门禁
          </p>
        </div>
        <button
          type="button"
          onClick={() => runEval.mutate()}
          disabled={runEval.isPending}
          className="inline-flex items-center gap-1.5 rounded-md border border-border bg-bg-elev-1 px-3 py-1.5 text-[12.5px] font-medium text-fg-1 hover:bg-bg-elev-2 disabled:opacity-50"
          data-testid="eval-run-button"
        >
          <Play className="h-3.5 w-3.5 text-accent" aria-hidden="true" />
          {runEval.isPending ? "运行中…" : "运行评估"}
        </button>
      </div>

      {/* 金标数据集 */}
      <section
        className="rounded-md border border-border bg-bg-elev-1 p-[14px]"
        data-testid="eval-datasets"
      >
        <div className="mb-3 flex items-center gap-2">
          <Database className="h-4 w-4 text-fg-4" aria-hidden="true" />
          <h2 className="text-[13px] font-medium text-fg-1">金标数据集</h2>
          <span className="font-mono text-[11.5px] text-fg-4">{totalFixtures} 个样例</span>
        </div>
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
          {(fixtures.data ?? []).map((s) => (
            <div
              key={s.suite}
              className="rounded-md border border-border bg-bg-elev-2 p-3"
              data-testid={`eval-dataset-${s.suite}`}
            >
              <div className="text-[12.5px] font-medium text-fg-1">{s.suite}</div>
              <div className="mt-1 font-mono text-[18px] text-accent">{s.fixtures}</div>
              <div className="text-[11px] text-fg-4">样例</div>
            </div>
          ))}
        </div>
      </section>

      {/* 分数回归仪表盘 */}
      <section
        className="rounded-md border border-border bg-bg-elev-1 p-[14px]"
        data-testid="eval-regression"
      >
        <h2 className="mb-3 text-[13px] font-medium text-fg-1">分数回归</h2>
        {runList.length === 0 ? (
          <EmptyState
            icon={TrendingUp}
            title="还没有评估执行"
            subtitle="运行评估测试集后即可开始追踪分数变化。"
          />
        ) : (
          <RegressionChart runs={runList} />
        )}
      </section>
    </div>
  );
}

/**
 * 通过率随时间的柱状图（最新优先的列表，按最旧→最新渲染）。每根柱子
 * 高度即该执行的分数；与上一次执行的差值标出回归。
 */
function RegressionChart({ runs }: { runs: EvalRunListItem[] }): React.ReactElement {
  // API 返回最新优先；图表从左到右读作最旧→最新。
  const ordered = [...runs].reverse();
  return (
    <div data-testid="eval-regression-chart">
      <div className="flex items-end gap-2" style={{ height: 160 }}>
        {ordered.map((run, i) => {
          const prev = i > 0 ? ordered[i - 1] : undefined;
          const delta = prev ? run.scorePct - prev.scorePct : 0;
          const regressed = delta < 0;
          return (
            <div key={run.id} className="flex flex-1 flex-col items-center justify-end gap-1">
              <span className="font-mono text-[10px] text-fg-4">{run.scorePct}%</span>
              <div
                className={`w-full rounded-t-sm ${regressed ? "bg-red" : "bg-accent"}`}
                style={{ height: `${Math.max(run.scorePct, 2)}%` }}
                data-testid="eval-bar"
                data-regressed={regressed}
                title={`通过 ${run.passed}/${run.fixturesCount}`}
              />
            </div>
          );
        })}
      </div>
      <table className="mt-4 w-full text-left text-[12px]">
        <thead className="text-fg-4">
          <tr>
            <th className="py-1 font-medium">执行</th>
            <th className="py-1 font-medium">测试集</th>
            <th className="py-1 font-medium">分数</th>
            <th className="py-1 font-medium">通过</th>
            <th className="py-1 font-medium">Δ</th>
          </tr>
        </thead>
        <tbody className="font-mono text-fg-3">
          {runs.map((run, i) => {
            const next = runs[i + 1];
            const delta = next ? run.scorePct - next.scorePct : 0;
            return (
              <tr key={run.id} className="border-t border-border">
                <td className="py-1">{formatTimestamp(run.runAt)}</td>
                <td className="py-1">{run.suiteName}</td>
                <td className="py-1">{run.scorePct}%</td>
                <td className="py-1">
                  {run.passed}/{run.fixturesCount}
                </td>
                <td className="py-1">
                  {delta === 0 ? (
                    <span className="text-fg-5">—</span>
                  ) : delta < 0 ? (
                    <span className="inline-flex items-center gap-1 text-red">
                      <TrendingDown className="h-3 w-3" aria-hidden="true" />
                      {delta.toFixed(1)}
                    </span>
                  ) : (
                    <span className="inline-flex items-center gap-1 text-accent">
                      <TrendingUp className="h-3 w-3" aria-hidden="true" />+{delta.toFixed(1)}
                    </span>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
