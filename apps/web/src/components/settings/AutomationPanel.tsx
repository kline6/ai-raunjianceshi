import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import {
  type AutonomyLevel,
  type AutonomyState,
  fetchAutonomy,
  putAutonomy,
} from "@/lib/api-client";
import { useCapabilities } from "@/stores/use-capabilities";

/** 四个自主度级别及其 UI 文案（与 docs/AUTONOMY.md §2 + §7 对应）。 */
const LEVELS: { id: AutonomyLevel; name: string; blurb: string; hint: string }[] = [
  {
    id: "manual",
    name: "手动",
    blurb: "纯人工流程。不执行任何 AI 动作，代理界面隐藏。",
    hint: "无代理动作",
  },
  {
    id: "assist",
    name: "辅助",
    blurb: "AI 提出建议，每个产物与代理步骤都由人工批准。",
    hint: "多数团队",
  },
  {
    id: "semi_auto",
    name: "半自动",
    blurb: "P2/P3 自动批准，P0/P1 走门禁。诊断自动归类。",
    hint: "可信测试集",
  },
  {
    id: "auto",
    name: "自动",
    blurb: "全自动 CI，代理直接执行，人工审阅审计日志。",
    hint: "生产 CI",
  },
];

/** v2.x / 需集成门禁的密钥渲染为禁用开关。 */
const DISABLED_KEYS = new Set(["auto_pr_fix", "exec_self_heal_enabled"]);

function humanize(key: string): string {
  return key.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

interface AutomationPanelProps {
  workspaceId: string;
  /** ADMIN 及以上可写；其余人看到只读状态。 */
  canWrite: boolean;
}

export function AutomationPanel({
  workspaceId,
  canWrite,
}: AutomationPanelProps): React.ReactElement {
  const queryClient = useQueryClient();
  const query = useQuery({
    queryKey: ["workspace", workspaceId, "autonomy"],
    queryFn: () => fetchAutonomy(workspaceId),
  });

  const [level, setLevel] = useState<AutonomyLevel>("manual");
  const [overrides, setOverrides] = useState<Record<string, boolean>>({});
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  // 服务端状态落定后种入本地状态（并在成功保存后
  // 会通过失效 → 重新拉取来重新种入）。
  useEffect(() => {
    if (query.data) {
      setLevel(query.data.level);
      setOverrides(query.data.overrides);
    }
  }, [query.data]);

  const data: AutonomyState | undefined = query.data;
  // 就绪状态来自权威的 capabilities store，而不是
  // 自主度端点的文案 —— LLM 通过校验后两者会漂移
  // 别处（头部快速测试、另一个页签）创建，而这次查询并非
  // 重新拉取。根布局中的 WS `capability.changed` 订阅
  // 使 store 保持最新。
  const llmStatus = useCapabilities((s) => s.capabilities?.llm?.status);
  const llmReady = llmStatus === "ready";

  const saveMutation = useMutation({
    mutationFn: () => putAutonomy(workspaceId, { level, overrides }),
    onSuccess: () => {
      setError(null);
      setSaved(true);
      void queryClient.invalidateQueries({ queryKey: ["workspace", workspaceId, "autonomy"] });
      void queryClient.invalidateQueries({ queryKey: ["capabilities"] });
    },
    onError: () => setError("更新自主度失败。请先校验 LLM 以启用自动化。"),
  });

  if (query.isLoading || !data) {
    return (
      <section className="max-w-2xl text-[13px] text-fg-3" data-testid="automation-panel">
        正在加载自动化设置…
      </section>
    );
  }

  const toggleOverride = (key: string, value: boolean): void => {
    setSaved(false);
    setOverrides((prev) => ({ ...prev, [key]: value }));
  };

  return (
    <section className="max-w-2xl space-y-6" data-testid="automation-panel">
      <div className="space-y-1">
        <h2 className="text-[15px] font-semibold text-fg-1">自动化</h2>
        <p className="text-[13px] text-fg-3">
          智能体在未经询问时可以自主操作的程度。
          {!llmReady ? " 校验 LLM 后可解锁更高的自主度。" : null}
        </p>
      </div>

      <div
        className="grid grid-cols-1 gap-3 sm:grid-cols-2"
        role="radiogroup"
        aria-label="自主度级别"
      >
        {LEVELS.map((lvl) => {
          const selected = level === lvl.id;
          const disabled = !canWrite || (!llmReady && lvl.id !== "manual");
          return (
            <button
              key={lvl.id}
              type="button"
              role="radio"
              aria-checked={selected}
              disabled={disabled}
              data-testid={`autonomy-level-${lvl.id}`}
              onClick={() => {
                setSaved(false);
                setLevel(lvl.id);
              }}
              className={`rounded-lg border p-4 text-left transition ${
                selected ? "border-accent bg-accent/5" : "border-border bg-bg-elev-1"
              } ${disabled ? "cursor-not-allowed opacity-50" : "hover:border-fg-4"}`}
            >
              <div className="flex items-center justify-between">
                <span className="text-[14px] font-medium text-fg-1">{lvl.name}</span>
                {selected ? (
                  <span className="text-[11px] font-medium text-accent">已启用</span>
                ) : null}
              </div>
              <p className="mt-1 text-[12px] text-fg-3">{lvl.blurb}</p>
              <p className="mt-2 text-[11px] text-fg-4">For: {lvl.hint}</p>
            </button>
          );
        })}
      </div>

      <details className="rounded-lg border border-border bg-bg-elev-1 p-4">
        <summary className="cursor-pointer text-[13px] font-medium text-fg-1">
          高级覆盖
        </summary>
        <p className="mt-2 text-[12px] text-fg-4">
          在选择级别内单独开关各项行为。未改动时显示实际生效值。
        </p>
        <ul className="mt-3 space-y-2">
          {data.knownOverrideKeys.map((key) => {
            const overridden = key in overrides;
            const value = overridden ? overrides[key] : data.effective[key];
            const keyDisabled = !canWrite || !llmReady || DISABLED_KEYS.has(key);
            return (
              <li key={key} className="flex items-center justify-between gap-3">
                <span className="text-[12.5px] text-fg-1">
                  {humanize(key)}
                  {DISABLED_KEYS.has(key) ? (
                    <span className="ml-2 text-[11px] text-fg-4">（即将推出）</span>
                  ) : null}
                </span>
                <input
                  type="checkbox"
                  checked={Boolean(value)}
                  disabled={keyDisabled}
                  data-testid={`autonomy-override-${key}`}
                  onChange={(e) => toggleOverride(key, e.target.checked)}
                  className="h-4 w-4 accent-accent disabled:opacity-40"
                />
              </li>
            );
          })}
        </ul>
      </details>

      {error ? (
        <p
          role="alert"
          className="rounded-md border border-red/30 bg-red/10 px-3 py-2 text-[12.5px] text-red"
        >
          {error}
        </p>
      ) : null}
      {saved ? (
        <p
          role="status"
          className="rounded-md border border-accent/30 bg-accent/10 px-3 py-2 text-[12.5px] text-accent"
        >
          自动化设置已保存。
        </p>
      ) : null}

      {canWrite ? (
        <button
          type="button"
          disabled={saveMutation.isPending}
          data-testid="autonomy-save"
          onClick={() => saveMutation.mutate()}
          className="inline-flex h-9 items-center justify-center rounded-md bg-accent px-4 text-[13px] font-medium text-accent-fg hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-60"
        >
          {saveMutation.isPending ? "保存中…" : "保存自动化设置"}
        </button>
      ) : null}
    </section>
  );
}
