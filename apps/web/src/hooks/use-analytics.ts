import { queryOptions, useSuspenseQuery, type UseSuspenseQueryResult } from "@tanstack/react-query";

import { api } from "@/lib/api-client";
import type { components } from "@/lib/api-types";
import { useActiveProject } from "@/stores/use-active-project";

type Coverage = components["schemas"]["CoverageOut"];
type Readiness = components["schemas"]["ReadinessOut"];
type PassRate = components["schemas"]["PassRateSeriesOut"];
type Flaky = { items: components["schemas"]["FlakyCaseOut"][] };
type Heatmap = { cells: components["schemas"]["HeatmapCell"][] };

const gateLabels: Record<string, string> = {
  NOT_CONFIGURED: "gate.notConfigured",
  NOT_RUN: "gate.notRun",
  QUEUED: "gate.queued",
  RUNNING: "gate.running",
  PASS: "gate.passed",
  FAIL: "gate.failed",
  ERROR: "gate.error",
  INTERRUPTED: "gate.interrupted",
  CANCELLED: "gate.cancelled",
  INCOMPLETE: "gate.incomplete",
  EMPTY: "gate.empty",
  NO_STEPS: "gate.noSteps",
  UNAVAILABLE: "gate.unavailable",
};

export function gateLabelKey(status: string | undefined): string {
  return (status && gateLabels[status]) || "gate.unknown";
}

export function readinessOptions(projectId: string | null) {
  return queryOptions({
    queryKey: ["analytics", "readiness", projectId] as const,
    queryFn: async () =>
      (await api.get<Readiness>("/analytics/readiness", { params: { projectId } })).data,
    // 进入页面时总是核对当前门禁；正在执行时轮询至终态。
    refetchOnMount: "always",
    refetchInterval: ({ state }) => {
      const gate = state.data?.gate_status;
      return gate === "QUEUED" || gate === "RUNNING" ? 3000 : false;
    },
  });
}

export function useAnalyticsReadiness(): UseSuspenseQueryResult<Readiness> {
  const projectId = useActiveProject((s) => s.projectId);
  return useSuspenseQuery(readinessOptions(projectId));
}

export function useAnalyticsCoverage(): UseSuspenseQueryResult<Coverage> {
  const projectId = useActiveProject((s) => s.projectId);
  return useSuspenseQuery({
    queryKey: ["analytics", "coverage", projectId] as const,
    queryFn: async () =>
      (await api.get<Coverage>("/analytics/coverage", { params: { projectId } })).data,
  });
}

export function useAnalyticsPassRate(period = "14d"): UseSuspenseQueryResult<PassRate> {
  const projectId = useActiveProject((s) => s.projectId);
  return useSuspenseQuery({
    queryKey: ["analytics", "pass-rate", projectId, period] as const,
    queryFn: async () =>
      (await api.get<PassRate>("/analytics/pass-rate", { params: { projectId, period } })).data,
  });
}

export function useAnalyticsFlaky(limit = 5): UseSuspenseQueryResult<Flaky> {
  const projectId = useActiveProject((s) => s.projectId);
  return useSuspenseQuery({
    queryKey: ["analytics", "flaky", projectId, limit] as const,
    // Backend returns a bare `FlakyCaseOut[]`; wrap it so consumers can read
    // `.items` (and stay stable if the endpoint later paginates).
    queryFn: async () => {
      const res = await api.get<
        components["schemas"]["FlakyCaseOut"][] | { items: components["schemas"]["FlakyCaseOut"][] }
      >("/analytics/flaky", { params: { projectId, limit } });
      return { items: Array.isArray(res.data) ? res.data : res.data.items };
    },
  });
}

export function useAnalyticsHeatmap(days = 14): UseSuspenseQueryResult<Heatmap> {
  const projectId = useActiveProject((s) => s.projectId);
  return useSuspenseQuery({
    queryKey: ["analytics", "heatmap", projectId, days] as const,
    // Backend returns a bare `HeatmapCell[]`; wrap it as `{ cells }` for the
    // `<Heatmap cells={...} />` consumer.
    queryFn: async () => {
      const res = await api.get<
        components["schemas"]["HeatmapCell"][] | { cells: components["schemas"]["HeatmapCell"][] }
      >("/analytics/heatmap", { params: { projectId, days } });
      return { cells: Array.isArray(res.data) ? res.data : res.data.cells };
    },
  });
}
