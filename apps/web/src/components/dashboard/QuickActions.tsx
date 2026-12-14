import { useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import { Bug, ChartColumn, FilePlus2, FolderPlus } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { CreateCaseDialog } from "@/components/cases/CreateCaseDialog";
import { CreateSuiteDialog } from "@/components/cases/CreateSuiteDialog";
import { SubmitDefectDialog } from "@/components/dashboard/SubmitDefectDialog";
import { usePermissions } from "@/hooks/use-permissions";
import { useSuites } from "@/hooks/use-test-cases";

type Action = "newCase" | "newSuite" | "newDefect";

function WriteActions() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [action, setAction] = useState<Action | null>(null);
  const { data: suites } = useSuites();
  const close = () => setAction(null);
  return (
    <>
      <button
        type="button"
        onClick={() => setAction("newCase")}
        disabled={!suites.items.length}
        title={!suites.items.length ? t("dashboard.needSuite") : undefined}
      >
        <FilePlus2 aria-hidden="true" />
        {t("dashboard.newCase")}
      </button>
      <button type="button" onClick={() => setAction("newSuite")}>
        <FolderPlus aria-hidden="true" />
        {t("dashboard.newSuite")}
      </button>
      <button type="button" onClick={() => setAction("newDefect")}>
        <Bug aria-hidden="true" />
        {t("dashboard.newDefect")}
      </button>
      {action === "newCase" && (
        <CreateCaseDialog
          open
          onClose={close}
          suites={suites.items}
          onCreated={(publicId) => {
            void queryClient.invalidateQueries({ queryKey: ["analytics", "coverage"] });
            void queryClient.invalidateQueries({ queryKey: ["onboarding", "cases"] });
            void navigate({ to: "/cases", search: { case: publicId } });
          }}
        />
      )}
      {action === "newSuite" && (
        <CreateSuiteDialog
          open
          onClose={() => {
            void queryClient.invalidateQueries({ queryKey: ["analytics", "coverage"] });
            close();
          }}
        />
      )}
      {action === "newDefect" && <SubmitDefectDialog onClose={close} />}
    </>
  );
}

export function QuickActions() {
  const { canWriteTests, role } = usePermissions();
  const { t } = useTranslation();
  return (
    <nav
      className="dv-panel dv-quick"
      aria-label={t("dashboard.quick")}
      data-testid="dashboard-actions"
    >
      {canWriteTests && role ? <WriteActions /> : null}
      <Link to="/analytics">
        <ChartColumn aria-hidden="true" />
        {t("dashboard.reports")}
      </Link>
    </nav>
  );
}
