import { Link } from "@tanstack/react-router";
import { useQuery } from "@tanstack/react-query";
import { Check, ChevronDown, ChevronRight, Rocket, X } from "lucide-react";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import GuideIllustration from "@/components/dashboard/GuideIllustration";

import { api } from "@/lib/api-client";
import { usePermissions } from "@/hooks/use-permissions";
import { useActiveProject } from "@/stores/use-active-project";
import { useActiveWorkspace } from "@/stores/use-active-workspace";

/** 按当前工作区权限展示首次运行清单，进度源于实际资源。 */

// 引导进度是按工作区的，因此关闭状态也必须如此 —— 一个全局
// 键会让该卡片在被关闭一次后于其他所有工作区都隐藏。
function dismissKey(workspaceId: string): string {
  return `divine.onboardingDismissed:${workspaceId}`;
}

function isDismissed(workspaceId: string | null): boolean {
  if (workspaceId === null || typeof localStorage === "undefined") return false;
  return localStorage.getItem(dismissKey(workspaceId)) === "1";
}

export function OnboardingCard(): React.ReactElement | null {
  const { t } = useTranslation();
  const projectId = useActiveProject((s) => s.projectId);
  const workspaceId = useActiveWorkspace((s) => s.workspaceId);
  const { canManageWorkspace } = usePermissions();
  const [dismissed, setDismissed] = useState(() => isDismissed(workspaceId));

  // 活动工作区变化时重新读取该工作区标志。
  useEffect(() => {
    setDismissed(isDismissed(workspaceId));
  }, [workspaceId]);

  // `limit=1` 让这些保持廉价：我们只需要「是否已存在一个」。
  const casesQuery = useQuery({
    queryKey: ["onboarding", "cases", projectId] as const,
    queryFn: async () => {
      const res = await api.get<{ items: unknown[] }>("/test-cases", {
        params: { projectId, limit: 1 },
      });
      return res.data.items.length;
    },
    enabled: !dismissed && projectId !== null,
  });
  const runsQuery = useQuery({
    queryKey: ["onboarding", "runs", projectId] as const,
    queryFn: async () => {
      const res = await api.get<{ items: unknown[] }>("/runs", {
        params: { projectId, limit: 1 },
      });
      return res.data.items.length;
    },
    enabled: !dismissed && projectId !== null,
  });
  const keysQuery = useQuery({
    queryKey: ["onboarding", "api-keys", workspaceId] as const,
    queryFn: async () => {
      const res = await api.get<{ items: unknown[] }>(`/workspaces/${workspaceId}/api-keys`);
      return res.data.items.length;
    },
    enabled: !dismissed && workspaceId !== null && canManageWorkspace,
  });

  const steps = [
    { key: "project", title: t("dashboard.projectStep"), done: Boolean(projectId) },
    { key: "case", title: t("dashboard.caseStep"), done: Boolean(casesQuery.data) },
    { key: "run", title: t("dashboard.runStep"), done: Boolean(runsQuery.data) },
    ...(canManageWorkspace
      ? [{ key: "apikey", title: t("dashboard.keyStep"), done: Boolean(keysQuery.data) }]
      : []),
  ];
  const completed = steps.filter((step) => step.done).length;
  const next = steps.find((step) => !step.done);
  if (dismissed || !next) return null;
  const error =
    casesQuery.isError || runsQuery.isError || (canManageWorkspace && keysQuery.isError);
  const pending = casesQuery.isLoading || runsQuery.isLoading || keysQuery.isLoading;

  const dismiss = (): void => {
    if (workspaceId !== null && typeof localStorage !== "undefined") {
      localStorage.setItem(dismissKey(workspaceId), "1");
    }
    setDismissed(true);
  };

  return (
    <section className="dv-panel dv-guide" data-testid="onboarding-card">
      <div className="dv-guide-art" aria-hidden="true">
        <GuideIllustration />
      </div>
      <button
        type="button"
        aria-label={t("dashboard.dismiss")}
        data-testid="onboarding-dismiss"
        className="absolute top-2 right-2 z-10 rounded-full p-1.5 text-fg-3 hover:bg-bg-elev-1"
        onClick={dismiss}
      >
        <X size={17} aria-hidden="true" />
      </button>
      <div className="dv-guide-content">
        <header className="dv-panel-heading">
          <h2>
            <Rocket aria-hidden="true" />
            {t("dashboard.guide")}
          </h2>
          <span className="font-semibold text-accent tabular-nums" aria-live="polite">
            {pending || error ? "—" : completed} / {steps.length}
          </span>
        </header>
        <div aria-hidden="true" className="my-3 flex gap-1.5">
          {steps.map((step) => (
            <span
              key={step.key}
              className={
                step.done
                  ? "h-2 flex-1 rounded-full bg-chart-primary"
                  : "h-2 flex-1 rounded-full bg-track"
              }
            />
          ))}
        </div>
        <p className="text-fg-2">
          {error ? t("dashboard.guideError") : pending ? t("defects.loading") : next.title}
        </p>
        <div className="mt-2 flex flex-wrap items-center gap-x-4">
          <Link
            to={next.key === "apikey" ? "/settings" : "/cases"}
            search={next.key === "apikey" ? { tab: "api-keys" } : {}}
            className="dv-link"
          >
            {t("dashboard.start")}
            <ChevronRight size={17} aria-hidden="true" />
          </Link>
          <details className="dv-steps">
            <summary className="flex cursor-pointer items-center gap-1 text-sm text-fg-2">
              {t("dashboard.guideToggle")}
              <ChevronDown size={15} aria-hidden="true" />
            </summary>
            <ol>
              {steps.map((step, index) => (
                <li
                  key={step.key}
                  data-testid={"onboarding-step-" + step.key}
                  className="flex items-center gap-2 text-sm"
                >
                  {step.done ? (
                    <Check size={17} className="text-success" aria-hidden="true" />
                  ) : (
                    <span className="w-[17px] text-center">{index + 1}</span>
                  )}
                  <span className="min-w-0 flex-1">{step.title}</span>
                  {!step.done && (
                    <Link
                      to={step.key === "apikey" ? "/settings" : "/cases"}
                      search={step.key === "apikey" ? { tab: "api-keys" } : {}}
                      className="text-accent hover:underline"
                      data-testid={"onboarding-action-" + step.key}
                    >
                      {t(step.key === "apikey" ? "dashboard.settingsLink" : "dashboard.casesLink")}
                    </Link>
                  )}
                </li>
              ))}
            </ol>
          </details>
        </div>
      </div>
    </section>
  );
}
