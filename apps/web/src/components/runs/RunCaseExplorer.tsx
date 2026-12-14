import { useQuery } from "@tanstack/react-query";
import { AlertCircle, AlertTriangle, ListChecks } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";

import { CaseDetailPanel } from "@/components/runs/CaseDetailPanel";
import { CaseList } from "@/components/runs/CaseList";
import { groupStepsByCase, type CaseGroup } from "@/components/runs/case-grouping";
import { EmptyState } from "@/components/shared/EmptyState";
import { fetchRunArtifacts, fetchRunSteps } from "@/lib/api-client";
import type { PlaywrightConfigInput } from "@/hooks/use-runs";
import type { components } from "@/lib/api-types";
import { useRunStream } from "@/lib/ws-client";

type RunStatus = components["schemas"]["RunStatus"];
type RunCaseSummary = components["schemas"]["RunCaseSummary"];

interface RunCaseExplorerProps {
  /** 执行 id 或 public_id —— 端点两者都能解析。 */
  runId: string;
  /** 执行状态，当调用方已持有时 —— 驱动轮询 + 空状态文案。 */
  status?: RunStatus | undefined;
  /** 本次执行配置的计划用例（M1-15b）。 */
  plannedCases?: RunCaseSummary[] | undefined;
  /** 本次执行使用的执行设置（Playwright 配置）。 */
  playwrightConfig?: PlaywrightConfigInput | null | undefined;
  /** 每当聚焦的测试用例变化时触发（返回形如 "TC-101" 的 public_id）。 */
  onSelectCasePublicId?: (publicId: string | null) => void;
  /** 每当分组的测试用例变化时触发。 */
  onGroupsChange?: (groups: CaseGroup[]) => void;
  /** 为单个测试用例触发重跑。 */
  onRerunCase?: (caseId: string) => void;
  /** 当重跑变更正在进行中时为 true。 */
  isRerunning?: boolean;
}

/** 一旦执行到达这些状态之一，就不会再出现新步骤。 */
function isTerminal(status: RunStatus | undefined): boolean {
  return (
    status === "PASS" ||
    status === "FAIL" ||
    status === "ERROR" ||
    status === "CANCELLED" ||
    status === "INTERRUPTED"
  );
}

/**
 * 执行中 TEST-CASE 的主从视图：扁平的步骤列表被分组为
 * 测试用例（左侧），选中用例展示其步骤 + 证据页签
 * 右侧为（预览/代码/日志/产物），而不是原始的步骤
 * 转储。由整页执行路由与 /runs 侧面板共用，因此两者都给出
 * 相同的视频/代码/截图体验。
 */
export function RunCaseExplorer({
  runId,
  status,
  plannedCases,
  playwrightConfig,
  onSelectCasePublicId,
  onGroupsChange,
  onRerunCase,
  isRerunning,
}: RunCaseExplorerProps): React.ReactElement {
  const terminalRetriesRef = useRef<number>(0);
  const prevRunIdRef = useRef<string>(runId);
  const prevStatusRef = useRef<RunStatus | undefined>(status);

  // 轮询直到执行进入终态。下面的 WS 重取是快路径，但
  // 本地模式发布到 NullPublisher —— 没有任何事件到达浏览器，
  const { data: stepsData, refetch: refetchSteps } = useQuery({
    queryKey: ["run-steps", runId] as const,
    queryFn: () => fetchRunSteps(runId),
    refetchInterval: (query) => {
      if (!isTerminal(status)) return 1500;
      const items = query.state.data?.items ?? [];
      const hasMissing =
        status !== "CANCELLED" &&
        status !== "INTERRUPTED" &&
        plannedCases !== undefined &&
        plannedCases.length > 0 &&
        plannedCases.some((pc) => {
          const stepsCount = pc.total_steps ?? 0;
          return stepsCount > 0 && !items.some((s) => s.case_id === pc.case_id);
        });
      if (hasMissing && terminalRetriesRef.current < 2) {
        terminalRetriesRef.current += 1;
        return 1500;
      }
      return false;
    },
  });
  const { data: artifactsData, refetch: refetchArtifacts } = useQuery({
    queryKey: ["run-artifacts", runId] as const,
    queryFn: () => fetchRunArtifacts(runId),
    refetchInterval: () => (!isTerminal(status) ? 1500 : false),
  });

  const steps = useMemo(() => stepsData?.items ?? [], [stepsData]);
  const artifacts = useMemo(() => artifactsData?.items ?? [], [artifactsData]);

  useEffect(() => {
    const runChanged = prevRunIdRef.current !== runId;
    prevRunIdRef.current = runId;
    const wasTerminal = isTerminal(prevStatusRef.current);
    const nowTerminal = isTerminal(status);
    prevStatusRef.current = status;
    if (!nowTerminal) {
      terminalRetriesRef.current = 0;
    }
    if (runChanged || (!wasTerminal && nowTerminal)) {
      void refetchSteps();
      void refetchArtifacts();
    }
  }, [runId, status, refetchSteps, refetchArtifacts]);

  const groups = useMemo(
    () => groupStepsByCase(steps, artifacts, plannedCases, status),
    [steps, artifacts, plannedCases, status],
  );

  useEffect(() => {
    onGroupsChange?.(groups);
  }, [groups, onGroupsChange]);

  const [selectedCaseId, setSelectedCaseId] = useState<string | null>(null);

  useEffect(() => {
    setSelectedCaseId(null);
  }, [runId]);

  // 默认选中第一个失败用例（优先排查），否则选中第一个用例 —— 仅一次，
  // 绝不覆盖用户的显式选择。
  useEffect(() => {
    const first = groups[0];
    if (!first) return;
    setSelectedCaseId((cur) => {
      if (cur && groups.some((g) => g.caseId === cur)) return cur;
      const failing = groups.find((g) => g.rollup === "fail");
      return (failing ?? first).caseId;
    });
  }, [groups]);

  useRunStream(runId, (e) => {
    if (
      e.event === "run.step.started" ||
      e.event === "run.step.completed" ||
      e.event === "run.completed"
    ) {
      void refetchSteps();
      void refetchArtifacts();
    }
  });

  const selectedGroup = useMemo(
    () => groups.find((g) => g.caseId === selectedCaseId) ?? null,
    [groups, selectedCaseId],
  );

  const selectedCasePublicId = selectedGroup?.casePublicId ?? null;
  useEffect(() => {
    onSelectCasePublicId?.(selectedCasePublicId);
  }, [selectedCasePublicId, onSelectCasePublicId]);

  if (groups.length === 0) {
    // 区分「还没跑过」与「跑过但什么都没产出」——
    // 单条消息，使任何只是排队的执行都被读成数据丢失。
    if (status === "QUEUED") {
      return (
        <EmptyState
          icon={ListChecks}
          title="排队中"
          subtitle="等待执行器接管本次执行。"
        />
      );
    }
    if (status === "RUNNING") {
      return (
        <EmptyState
          icon={ListChecks}
          title="运行中"
          subtitle="测试用例会随着步骤完成逐个出现。"
        />
      );
    }
    if (status === "INTERRUPTED") {
      return (
        <EmptyState
          icon={AlertCircle}
          title="执行已中断"
          subtitle="连接或执行在记录步骤之前被突然中断。"
        />
      );
    }
    if (status === "CANCELLED") {
      return (
        <EmptyState
          icon={AlertCircle}
          title="执行已中止"
          subtitle="本次执行在任何步骤开始前已被取消。"
        />
      );
    }
    if (status === "ERROR") {
      return (
        <EmptyState
          icon={AlertTriangle}
          title="执行中断或出错"
          subtitle="本次执行在测试用例完成前遇到错误或被中断。"
        />
      );
    }
    return (
      <EmptyState
        icon={ListChecks}
        title="未记录任何测试用例"
        subtitle="本次执行结束，但没有执行任何步骤。"
      />
    );
  }

  return (
    // 容器查询（而非视口查询）：浏览器同时渲染整页与
    // 在 /runs 侧面板内部，因此列分割基于它自身的宽度。
    <div className="grid min-w-0 grid-cols-12 items-start gap-4 @container">
      <div className="col-span-12 min-w-0 @3xl:sticky @3xl:top-4 self-start @3xl:col-span-4" data-testid="run-case-master">
        <CaseList
          groups={groups}
          selectedCaseId={selectedCaseId}
          onSelectCase={setSelectedCaseId}
          runStatus={status}
        />
      </div>
      <div className="col-span-12 min-w-0 @3xl:col-span-8" data-testid="run-case-detail">
        {selectedGroup ? (
          <CaseDetailPanel
            runId={runId}
            group={selectedGroup}
            artifacts={artifacts}
            runStatus={status}
            onRerunCase={onRerunCase}
            isRerunning={isRerunning}
            hasMultipleCases={groups.length > 1}
            playwrightConfig={playwrightConfig}
          />
        ) : (
          <EmptyState
            icon={ListChecks}
            title="未选择测试用例"
            subtitle="从列表中选择一个测试用例，查看其步骤与证据。"
          />
        )}
      </div>
    </div>
  );
}
