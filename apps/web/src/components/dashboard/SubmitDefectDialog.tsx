import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { usePermissions } from "@/hooks/use-permissions";
import { api } from "@/lib/api-client";
import type { components } from "@/lib/api-types";

type Defect = components["schemas"]["DefectCreate"];
const severities: Defect["severity"][] = ["CRITICAL", "HIGH", "MEDIUM", "LOW"];

export function SubmitDefectDialog({ onClose }: { onClose: () => void }) {
  const { t } = useTranslation();
  const { canWriteTests } = usePermissions();
  const [title, setTitle] = useState("");
  const [severity, setSeverity] = useState<Defect["severity"]>("MEDIUM");
  const [description, setDescription] = useState("");
  const submitting = useRef(false);
  const queryClient = useQueryClient();
  const submit = useMutation({
    mutationFn: async (body: Defect) =>
      (await api.post<components["schemas"]["DefectDetail"]>("/defects", body)).data,
    onSuccess: (entry) => {
      void queryClient.invalidateQueries({ queryKey: ["defects"] });
      void queryClient.invalidateQueries({ queryKey: ["analytics", "kpis"] });
      void queryClient.invalidateQueries({ queryKey: ["analytics", "readiness"] });
      toast.success(t("dashboard.filed", { id: entry.public_id }));
      onClose();
    },
    onSettled: () => {
      submitting.current = false;
    },
  });
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !submitting.current) onClose();
      }}
    >
      <DialogContent
        data-testid="submit-defect-dialog"
        className="max-h-[90dvh] overflow-y-auto"
        showCloseButton={!submit.isPending}
      >
        <form
          className="grid gap-4"
          onSubmit={(event) => {
            event.preventDefault();
            if (!canWriteTests || !title.trim() || submitting.current) return;
            submitting.current = true;
            submit.mutate({
              title: title.trim(),
              severity,
              description: description.trim() || null,
            });
          }}
        >
          <DialogHeader>
            <DialogTitle>{t("dashboard.newDefect")}</DialogTitle>
            <DialogDescription>{t("dashboard.defectHint")}</DialogDescription>
          </DialogHeader>
          <div className="grid gap-2">
            <Label htmlFor="dv-defect-title">{t("dashboard.defectTitle")}</Label>
            <Input
              id="dv-defect-title"
              value={title}
              maxLength={255}
              required
              onChange={(e) => setTitle(e.target.value)}
              disabled={submit.isPending}
            />
          </div>
          <div className="grid gap-2">
            <Label htmlFor="dv-defect-severity">{t("dashboard.severity")}</Label>
            <select
              className="h-10 rounded-md border border-border bg-bg-elev-1 px-3 text-sm"
              id="dv-defect-severity"
              value={severity}
              disabled={submit.isPending}
              onChange={(event) => {
                const next = severities.find((key) => key === event.target.value);
                if (next) setSeverity(next);
              }}
            >
              {severities.map((key) => (
                <option key={key} value={key}>
                  {t("dashboard." + key)}
                </option>
              ))}
            </select>
          </div>
          <div className="grid gap-2">
            <Label htmlFor="dv-defect-description">{t("dashboard.description")}</Label>
            <Textarea
              rows={4}
              id="dv-defect-description"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              disabled={submit.isPending}
            />
          </div>
          {submit.isError && (
            <p role="alert" className="text-red">
              {t("dashboard.fileFailed")}
            </p>
          )}
          <DialogFooter>
            <Button type="button" variant="outline" disabled={submit.isPending} onClick={onClose}>
              {t("dashboard.cancel")}
            </Button>
            <Button type="submit" disabled={!canWriteTests || !title.trim() || submit.isPending}>
              {t(submit.isPending ? "dashboard.submitting" : "dashboard.newDefect")}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
