import { useQueryClient } from "@tanstack/react-query";
import { createFileRoute } from "@tanstack/react-router";
import { AlertTriangle, Bug, FileText, ListTree, Sparkles } from "lucide-react";
import { Suspense, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import { AddSourceDialog } from "@/components/trace/AddSourceDialog";
import { SourceDetails } from "@/components/trace/SourceDetails";
import { TraceSkeleton } from "@/components/trace/skeleton";
import { DisabledTooltip } from "@/components/shared/DisabledTooltip";
import { FirstProjectBootstrap } from "@/components/shared/FirstProjectBootstrap";
import { EmptyState } from "@/components/shared/EmptyState";
import { ErrorBoundary } from "@/components/shared/ErrorBoundary";
import { SourcePill } from "@/components/shared/SourcePill";
import { StatusBadge } from "@/components/shared/StatusBadge";
import { Button } from "@/components/ui/button";
import { usePermissions } from "@/hooks/use-permissions";
import { useActiveProject } from "@/stores/use-active-project";
import { useActiveWorkspace } from "@/stores/use-active-workspace";
import { useTraceabilityMatrix } from "@/hooks/use-traceability";
import type { components } from "@/lib/api-types";
import { caseSourceToPill } from "@/lib/test-case-format";
import { cn } from "@/lib/utils";

type Matrix = components["schemas"]["TraceabilityMatrix"];

function CalloutBar({ matrix }: { matrix: Matrix }): React.ReactElement {
  const total = matrix.requirements?.length ?? 0;
  const linked = (matrix.requirements ?? []).filter((r) => (r.tests ?? []).length > 0).length;
  const withDefects = (matrix.requirements ?? []).filter(
    (r) => (r.defects ?? []).length > 0,
  ).length;

  return (
    <div
      className="flex items-center justify-between gap-3 rounded-md border border-border bg-bg-elev-1 p-[14px]"
      data-testid="trace-callout"
    >
      <div className="flex items-center gap-3">
        <Sparkles className="h-4 w-4 text-accent" aria-hidden="true" />
        <p className="text-[12.5px] text-fg-3">
          <span className="font-mono text-fg-1">
            {linked}/{total}
          </span>{" "}
          个需求已关联测试用例 ·{" "}
          <span className="font-mono text-fg-1">{withDefects}</span> 个存在未关闭缺陷
        </p>
      </div>
      <DisabledTooltip reason="差距分析将在 M2 提供">
        <Button type="button" size="sm" variant="outline" disabled>
          查找差距
        </Button>
      </DisabledTooltip>
    </div>
  );
}

function MatrixBody({ projectId, canAdd }: { projectId: string; canAdd: boolean }): React.ReactElement {
  const { data } = useTraceabilityMatrix();
  const client = useQueryClient();
  const [selectedReq, setSelectedReq] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);

  const requirements = useMemo(() => data.requirements ?? [], [data.requirements]);
  const cases = data.cases ?? [];
  const defects = data.defects ?? [];

  const linkedCaseIds = useMemo(() => {
    if (!selectedReq) return new Set<string>();
    const req = requirements.find((r) => r.id === selectedReq);
    return new Set(req?.tests ?? []);
  }, [selectedReq, requirements]);

  const linkedDefectIds = useMemo(() => {
    if (!selectedReq) return new Set<string>();
    const req = requirements.find((r) => r.id === selectedReq);
    return new Set(req?.defects ?? []);
  }, [selectedReq, requirements]);

  const selected = requirements.find((r) => r.id === selectedReq);
  const dialog = canAdd && adding ? (
    <AddSourceDialog projectId={projectId} close={() => setAdding(false)} saved={(item) => {
      setAdding(false);
      setSelectedReq(item.public_id);
      const matrixKey = ["traceability", "matrix", projectId] as const;
      client.setQueryData<Matrix>(matrixKey, (old) => old ? {
        ...old,
        requirements: [
          ...(old.requirements ?? []).filter((r) => r.id !== item.public_id),
          {id: item.public_id, record_id: item.id, title: item.title, tests: item.case_public_ids ?? [], defects: item.defect_public_ids ?? []},
        ],
      } : old);
      void client.invalidateQueries({ queryKey: matrixKey });
    }} />
  ) : null;

  if (requirements.length === 0) {
    return (
      <>
        <EmptyState
          icon={ListTree}
          title="尚未导入需求"
          subtitle={canAdd ? "粘贴 PRD、填写链接，或导入 OpenAPI JSON。" : "请联系项目的维护者添加来源。"}
          action={canAdd ? { label: "添加来源", variant: "outline", onClick: () => setAdding(true) } : []}
        />
        {dialog}
      </>
    );
  }

  return (
    <>
      {canAdd && <Button type="button" variant="outline" size="sm" className="self-end" onClick={() => setAdding(true)}>添加来源</Button>}
      {dialog}
      <CalloutBar matrix={data} />
      {selected?.record_id && (
        <SourceDetails key={selected.record_id} recordId={selected.record_id} projectId={projectId} canAdd={canAdd}
          choices={cases.filter((c) => c.record_id && !linkedCaseIds.has(c.id))} />
      )}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3" data-testid="trace-grid">
        <Column title="需求" icon={FileText}>
          <ul className="flex flex-col">
            {requirements.map((r) => (
              <li key={r.id}>
                <button
                  type="button"
                  data-testid="trace-req-row"
                  data-req-id={r.id}
                  data-selected={r.id === selectedReq ? "true" : "false"}
                  onClick={() => {
                    setSelectedReq(r.id === selectedReq ? null : r.id);
                  }}
                  className={cn(
                    "flex w-full flex-col gap-0.5 rounded-md px-2 py-2 text-left text-[12.5px] hover:bg-bg-elev-2",
                    r.id === selectedReq && "bg-accent/15",
                  )}
                >
                  <span className="font-mono text-[11px] text-fg-4">{r.id}</span>
                  <span className="text-fg-1">{r.title}</span>
                </button>
              </li>
            ))}
          </ul>
        </Column>

        <Column title="测试用例" icon={ListTree}>
          <ul className="flex flex-col">
            {cases.map((c) => {
              const linked = linkedCaseIds.has(c.id);
              return (
                <li key={c.id}>
                  <div
                    data-testid="trace-case-row"
                    data-case-id={c.id}
                    data-linked={linked ? "true" : "false"}
                    className={cn(
                      "flex items-center justify-between gap-2 rounded-md px-2 py-2 text-[12.5px]",
                      linked && "bg-accent/15",
                    )}
                  >
                    <div className="flex min-w-0 items-center gap-2">
                      <span className="font-mono text-[11px] text-fg-4">{c.id}</span>
                      <span className="truncate text-fg-1">{c.name}</span>
                    </div>
                    <div className="flex items-center gap-1.5">
                      <SourcePill source={caseSourceToPill(c.source)} />
                      <StatusBadge
                        status={c.status === "ACTIVE" ? "pass" : "neutral"}
                        label={c.status}
                      />
                    </div>
                  </div>
                </li>
              );
            })}
          </ul>
        </Column>

        <Column title="缺陷" icon={Bug}>
          {defects.length === 0 ? (
            <div className="text-[12px] text-fg-4">尚未关联缺陷。</div>
          ) : (
            <ul className="flex flex-col">
              {defects.map((d) => {
                const linked = linkedDefectIds.has(d.id);
                return (
                  <li key={d.id}>
                    <div
                      data-testid="trace-defect-row"
                      data-defect-id={d.id}
                      data-linked={linked ? "true" : "false"}
                      className={cn(
                        "flex items-center justify-between gap-2 rounded-md px-2 py-2 text-[12.5px]",
                        linked && "bg-accent/15",
                      )}
                    >
                      <div className="flex min-w-0 items-center gap-2">
                        <span className="font-mono text-[11px] text-fg-4">{d.id}</span>
                        <span className="truncate text-fg-1">{d.title}</span>
                      </div>
                      <StatusBadge
                        status={d.status === "OPEN" ? "fail" : "warn"}
                        label={d.severity}
                      />
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </Column>
      </div>
    </>
  );
}

function Column({
  title,
  icon: Icon,
  children,
}: {
  title: string;
  icon: typeof FileText;
  children: React.ReactNode;
}): React.ReactElement {
  return (
    <section className="rounded-md border border-border bg-bg-elev-1 p-3">
      <header className="mb-2 flex items-center gap-1.5 text-[11px] uppercase tracking-wide text-fg-5">
        <Icon className="h-3 w-3" aria-hidden="true" />
        {title}
      </header>
      {children}
    </section>
  );
}

function TraceError({ reset }: { reset: () => void }): React.ReactElement {
  return (
    <EmptyState
      icon={AlertTriangle}
      title="可追溯性矩阵加载失败"
      action={{ label: "重试", onClick: reset }}
    />
  );
}

function Trace(): React.ReactElement {
  const { t } = useTranslation();
  const projectId = useActiveProject((state) => state.projectId);
  const workspaceId = useActiveWorkspace((state) => state.workspaceId);
  const { isOwner, isAdmin, isQA } = usePermissions();
  return (
    <section className="flex flex-col gap-4" data-testid="trace-screen">
      <header>
        <h2 className="text-page-title font-extrabold leading-[1.14] tracking-[-.027em] text-fg-1">
          {t("trace.title")}
        </h2>
      </header>
      {projectId && workspaceId ? (
        <ErrorBoundary key={workspaceId + "/" + projectId} fallback={({ reset }) => <TraceError reset={reset} />}>
          <Suspense fallback={<TraceSkeleton />}>
            <MatrixBody projectId={projectId} canAdd={isOwner || isAdmin || isQA} />
          </Suspense>
        </ErrorBoundary>
      ) : <FirstProjectBootstrap />}
    </section>
  );
}

export const Route = createFileRoute("/_app/trace")({
  component: Trace,
  staticData: { title: "可追溯性" },
});
