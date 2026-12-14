import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";

import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { api } from "@/lib/api-client";
import type { components } from "@/lib/api-types";
import { safeSourceUrl } from "@/lib/trace-source";

type Requirement = components["schemas"]["RequirementDetail"];
type MatrixCase = components["schemas"]["MatrixCase"];

export function SourceDetails({ projectId, recordId, choices, canAdd }: {
  projectId: string;
  recordId: string;
  choices: MatrixCase[];
  canAdd: boolean;
}): React.ReactElement {
  const client = useQueryClient();
  const key = ["traceability", "source", projectId, recordId] as const;
  const source = useQuery({
    queryKey: key,
    queryFn: async () => {
      const { data } = await api.get<Requirement>("/requirements/" + encodeURIComponent(recordId));
      if (data.project_id !== projectId) throw new Error("Source is not in the selected project");
      return data;
    },
  });
  const [selected, setSelected] = useState("");
  const link = useMutation({
    mutationFn: async (caseId: string) => {
      await api.post("/requirements/" + encodeURIComponent(recordId) + "/links", { testCaseId: caseId });
    },
    retry: false,
    onSuccess: async () => {
      setSelected("");
      await Promise.all([
        client.invalidateQueries({ queryKey: key }),
        client.invalidateQueries({ queryKey: ["traceability", "matrix", projectId] }),
      ]);
    },
  });
  const href = safeSourceUrl(source.data?.external_url);
  function submit(event: FormEvent<HTMLFormElement>): void {
    event.preventDefault();
    if (!link.isPending && choices.some((c) => c.record_id === selected)) link.mutate(selected);
  }

  return (
    <section className="grid gap-2 rounded-md border border-border bg-bg-elev-1 p-3" aria-label="来源详情">
      {source.isPending && <span role="status">正在加载来源…</span>}
      {source.isError && <div role="alert">来源加载失败。 <Button size="sm" variant="outline" onClick={() => { void source.refetch(); }}>重试</Button></div>}
      {source.data && (
        <>
          <h3 className="font-semibold">{source.data.public_id} · {source.data.title}</h3>
          {source.data.source && <span className="text-fg-3">{source.data.source}</span>}
          {href && <a className="w-fit text-accent underline" href={href} target="_blank" rel="noopener noreferrer">查看原文</a>}
          {source.data.description && <p className="max-h-48 overflow-auto whitespace-pre-wrap break-words text-fg-2">{source.data.description}</p>}
          {canAdd && choices.length > 0 && (
            <form onSubmit={submit} className="flex flex-wrap items-end gap-2">
              <div className="grid min-w-0 gap-1">
                <Label htmlFor="trace-case-link">选择用例</Label>
                <select id="trace-case-link" className="min-h-9 max-w-full rounded-md border border-border bg-bg-elev-1 px-2"
                  value={selected} disabled={link.isPending} onChange={(e) => { link.reset(); setSelected(e.target.value); }}>
                  <option value="">选择未关联的用例</option>
                  {choices.map((test) => <option key={test.id} value={test.record_id ?? ""}>{test.id} · {test.name}</option>)}
                </select>
              </div>
              <Button size="sm" type="submit" disabled={link.isPending || !selected}>{link.isPending ? "关联中…" : "关联用例"}</Button>
              {link.isError && <p className="text-red" role="alert">关联失败，请重试。</p>}
            </form>
          )}
        </>
      )}
    </section>
  );
}
