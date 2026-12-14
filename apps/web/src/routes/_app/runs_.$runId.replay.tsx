import { useQuery } from "@tanstack/react-query";
import { createFileRoute, Link } from "@tanstack/react-router";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

import { BrowserPreview } from "@/components/runs/BrowserPreview";
import { StateDiff } from "@/components/runs/StateDiff";
import { formatTimestamp } from "@/lib/date";
import {
  fetchRun,
  fetchRunArtifacts,
  fetchRunLogs,
  fetchRunReplay,
  fetchRunSignedUrl,
  fetchRunSteps,
} from "@/lib/api-client";

export const Route = createFileRoute("/_app/runs_/$runId/replay")({
  component: RunReplayPage,
  staticData: { title: "Run replay" },
});

/**
 * 时间旅行式执行重放（M4-10）。对已完成执行的只读单步浏览：
 * 上一个/下一个 + 拖动条遍历录制的步骤；每个步骤展示其采集到的
 * 截图、结果/耗时/错误，以及该执行持久化的日志 + LLM 消息
 * 直到该点的流。没有实时流 —— 纯粹历史回放。
 */
export function RunReplayPage(): React.ReactElement {
  const { runId } = Route.useParams();

  const { data: run } = useQuery({
    queryKey: ["run", runId] as const,
    queryFn: () => fetchRun(runId),
  });
  const { data: stepsData } = useQuery({
    queryKey: ["run-steps", runId] as const,
    queryFn: () => fetchRunSteps(runId),
  });
  const { data: artifactsData } = useQuery({
    queryKey: ["run-artifacts", runId] as const,
    queryFn: () => fetchRunArtifacts(runId),
  });
  const { data: logsData } = useQuery({
    queryKey: ["run-logs", runId] as const,
    queryFn: () => fetchRunLogs(runId),
  });
  const { data: replayData } = useQuery({
    queryKey: ["run-replay", runId] as const,
    queryFn: () => fetchRunReplay(runId),
  });

  const steps = useMemo(
    () => [...(stepsData?.items ?? [])].sort((a, b) => a.step_order - b.step_order),
    [stepsData],
  );
  const artifacts = useMemo(() => artifactsData?.items ?? [], [artifactsData]);
  const logs = logsData?.items ?? [];

  const [index, setIndex] = useState(0);
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);

  useEffect(() => {
    setIndex(0);
  }, [runId]);

  // 步骤列表解析完成后再做截断。
  useEffect(() => {
    if (steps.length > 0 && index > steps.length - 1) setIndex(steps.length - 1);
  }, [steps.length, index]);

  const current = steps[index];
  // M5-1：当前步骤的状态增量，按步骤顺序匹配，使其保持
  // 即使 /replay 与 /steps 是两次独立拉取，也与拖动条对齐。
  const currentDelta = useMemo(() => {
    const replayStep = replayData?.steps.find((s) => s.stepOrder === current?.step_order);
    return replayStep?.delta ?? [];
  }, [replayData, current]);

  // 为选中步骤解析截图（kind=SCREENSHOT，同一步骤）。
  useEffect(() => {
    let cancelled = false;
    setPreviewUrl(null);
    if (!current) return;
    const shot = artifacts.find((a) => a.run_step_id === current.id && a.kind === "SCREENSHOT");
    if (!shot) return;
    void fetchRunSignedUrl(runId, shot.id).then((res) => {
      if (!cancelled) setPreviewUrl(res.url);
    });
    return () => {
      cancelled = true;
    };
  }, [current, artifacts, runId]);

  // 键盘拖动浏览。
  useEffect(() => {
    const onKey = (e: KeyboardEvent): void => {
      if (e.key === "ArrowLeft") setIndex((i) => Math.max(0, i - 1));
      if (e.key === "ArrowRight") setIndex((i) => Math.min(steps.length - 1, i + 1));
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [steps.length]);

  return (
    <div className="flex flex-col gap-4 p-4" data-testid="run-replay">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-[15px] font-semibold text-fg-1">执行回放</h1>
          <p className="text-[12.5px] text-fg-3">{run?.name ?? runId} · 只读时间回溯</p>
        </div>
        <Link
          to="/runs/$runId"
          params={{ runId }}
          className="text-[12.5px] text-fg-3 hover:text-fg-1"
        >
          ← 返回执行
        </Link>
      </div>

      {steps.length === 0 ? (
        <p className="text-[13px] text-fg-4" data-testid="run-replay-empty">
          没有可回放的步骤记录。
        </p>
      ) : (
        <>
          {/* 拖动条 */}
          <div className="flex items-center gap-3" data-testid="run-replay-scrubber">
            <button
              type="button"
              onClick={() => setIndex((i) => Math.max(0, i - 1))}
              disabled={index === 0}
              aria-label="上一步"
              className="flex h-7 w-7 items-center justify-center rounded-md border border-border text-fg-3 disabled:opacity-40 hover:bg-bg-elev-2"
            >
              <ChevronLeft className="h-4 w-4" aria-hidden="true" />
            </button>
            <input
              type="range"
              min={0}
              max={steps.length - 1}
              value={index}
              onChange={(e) => setIndex(Number(e.target.value))}
              aria-label="步骤拖动条"
              className="flex-1 accent-accent"
            />
            <button
              type="button"
              onClick={() => setIndex((i) => Math.min(steps.length - 1, i + 1))}
              disabled={index === steps.length - 1}
              aria-label="下一步"
              className="flex h-7 w-7 items-center justify-center rounded-md border border-border text-fg-3 disabled:opacity-40 hover:bg-bg-elev-2"
            >
              <ChevronRight className="h-4 w-4" aria-hidden="true" />
            </button>
            <span className="font-mono text-[12px] text-fg-4">
              {index + 1} / {steps.length}
            </span>
          </div>

          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <BrowserPreview url={previewUrl} />

            {/* 步骤元数据 */}
            <div className="rounded-md border border-border bg-bg-elev-1 p-3 text-[12.5px]">
              <h2 className="mb-2 text-[13px] font-medium text-fg-1">
                步骤 {current?.step_order} · {current?.case_public_id}
              </h2>
              <dl className="space-y-1.5">
                <Row label="结果" value={current?.outcome ?? "—"} />
                <Row
                  label="耗时"
                  value={current?.duration_ms != null ? `${current.duration_ms} ms` : "—"}
                />
                <Row label="开始时间" value={formatTimestamp(current?.started_at)} />
                {current?.error_message ? (
                  <div className="pt-1">
                    <dt className="text-fg-4">错误</dt>
                    <dd className="mt-0.5 whitespace-pre-wrap font-mono text-[11.5px] text-red">
                      {current.error_message}
                    </dd>
                  </div>
                ) : null}
              </dl>
            </div>
          </div>

          {/* 状态增量差异查看器（M5-1） */}
          <div
            className="rounded-md border border-border bg-bg-elev-1 p-3"
            data-testid="run-replay-delta"
          >
            <h2 className="mb-2 text-[13px] font-medium text-fg-1">
              状态增量 <span className="text-fg-4">· 本步骤发生的变化</span>
            </h2>
            <StateDiff changes={currentDelta} />
          </div>

          {/* 日志 + LLM 消息流 */}
          <div className="rounded-md border border-border bg-bg-elev-1 p-3">
            <h2 className="mb-2 text-[13px] font-medium text-fg-1">日志与 LLM 消息</h2>
            <div
              className="max-h-[260px] overflow-auto font-mono text-[11.5px] leading-relaxed"
              data-testid="run-replay-log"
            >
              {logs.length === 0 ? (
                <p className="text-fg-5">没有持久化的日志行。</p>
              ) : (
                logs.map((line) => (
                  <div key={line.seq} className="flex gap-2">
                    <span className="text-fg-5">{line.level}</span>
                    <span className="flex-1 whitespace-pre-wrap text-fg-3">{line.message}</span>
                  </div>
                ))
              )}
            </div>
          </div>
        </>
      )}
    </div>
  );
}

function Row({ label, value }: { label: string; value: string }): React.ReactElement {
  return (
    <div className="flex justify-between gap-3">
      <dt className="text-fg-4">{label}</dt>
      <dd className="text-fg-1">{value}</dd>
    </div>
  );
}
