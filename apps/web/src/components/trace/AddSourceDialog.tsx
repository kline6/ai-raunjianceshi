import { useMutation } from "@tanstack/react-query";
import { useRef, useState, type FormEvent } from "react";

import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { ApiError, api } from "@/lib/api-client";
import type { components } from "@/lib/api-types";
import { safeSourceUrl } from "@/lib/trace-source";

type Requirement = components["schemas"]["RequirementDetail"];
type Payload = components["schemas"]["RequirementCreate"];
type Source = "PRD" | "OpenAPI";
const MAX_CONTENT = 256_000;

function isOpenApiJson(text: string): boolean {
  try {
    const spec: unknown = JSON.parse(text);
    if (typeof spec !== "object" || spec === null || Array.isArray(spec)) return false;
    const root = spec as Record<string, unknown>;
    return (typeof root.openapi === "string" && /^3\.\d+\.\d+$/.test(root.openapi) || root.swagger === "2.0")
      && typeof root.paths === "object" && root.paths !== null && !Array.isArray(root.paths);
  } catch {
    return false;
  }
}

export function AddSourceDialog({ projectId, close, saved }: {
  projectId: string;
  close: () => void;
  saved: (requirement: Requirement) => void;
}): React.ReactElement {
  const [source, setSource] = useState<Source>("PRD");
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [link, setLink] = useState("");
  const [error, setError] = useState("");
  const fileVersion = useRef(0);
  const saving = useMutation({
    mutationFn: async (body: Payload) => (await api.post<Requirement>("/requirements", body)).data,
    retry: false,
    onSuccess: saved,
    onError: (failure) => {
      setError(failure instanceof ApiError && failure.status === 403
        ? "没有权限添加来源。"
        : failure instanceof ApiError && failure.status === 404
          ? "项目已不可用，请重新选择项目。"
          : "保存来源失败，内容已保留，请重试。");
    },
  });

  function submit(event: FormEvent<HTMLFormElement>): void {
    event.preventDefault();
    if (saving.isPending) return;
    const label = title.trim();
    const text = description.trim();
    const rawUrl = link.trim();
    const externalUrl = safeSourceUrl(rawUrl);
    if (!label || [...label].length > 255) return setError("请输入不超过 255 字的标题。");
    if (rawUrl && !externalUrl) return setError("请输入有效的 HTTP 或 HTTPS 链接，不要包含账号或密码。");
    if (text.length > MAX_CONTENT) return setError("来源正文过长，请精简内容。");
    if (source === "OpenAPI" && !isOpenApiJson(text)) return setError("请选择或粘贴有效的 OpenAPI JSON。");
    if (!text && !externalUrl) return setError("请粘贴需求正文，或填写原文链接。");
    setError("");
    saving.mutate({ projectId, title: label, description: text || null, source, externalUrl: rawUrl || null });
  }

  async function readFile(file: File | undefined): Promise<void> {
    if (!file) return;
    const version = ++fileVersion.current;
    if (file.size > MAX_CONTENT) {
      setError("JSON 文件不能超过 256 KB，可以粘贴精简后的内容。");
      return;
    }
    try {
      const text = (await file.text()).replace(/^\uFEFF/, "");
      if (version !== fileVersion.current) return;
      setDescription(text);
      setError("");
    } catch {
      if (version === fileVersion.current) setError("文件读取失败，请重新选择。");
    }
  }

  return (
    <Dialog open onOpenChange={(open) => { if (!open && !saving.isPending) close(); }}>
      <DialogContent className="max-h-[calc(100dvh-2rem)] overflow-y-auto">
        <form onSubmit={submit} className="flex flex-col gap-3">
          <DialogHeader>
            <DialogTitle>添加来源</DialogTitle>
            <DialogDescription>保存为当前项目的一条需求，之后可关联已有用例。不会自动生成用例。</DialogDescription>
          </DialogHeader>
          <div className="grid gap-1">
            <Label htmlFor="trace-source-type">来源类型</Label>
            <select id="trace-source-type" className="min-h-9 rounded-md border border-border bg-bg-elev-1 px-2"
              value={source} disabled={saving.isPending} onChange={(e) => {
                fileVersion.current++;
                setSource(e.target.value === "OpenAPI" ? "OpenAPI" : "PRD");
                setError("");
              }}>
              <option value="PRD">PRD / 验收文档</option>
              <option value="OpenAPI">OpenAPI JSON</option>
            </select>
          </div>
          <div className="grid gap-1">
            <Label htmlFor="trace-source-title">需求标题</Label>
            <Input id="trace-source-title" maxLength={255} value={title} disabled={saving.isPending}
              onChange={(e) => setTitle(e.target.value)} autoFocus />
          </div>
          {source === "OpenAPI" && (
            <div className="grid gap-1">
              <Label htmlFor="trace-source-file">选择 JSON 文件（或粘贴正文）</Label>
              <Input id="trace-source-file" type="file" accept=".json,application/json" disabled={saving.isPending}
                onChange={(e) => { const file = e.target.files?.[0]; e.target.value = ""; void readFile(file); }} />
            </div>
          )}
          <div className="grid gap-1">
            <Label htmlFor="trace-source-body">来源正文</Label>
            <Textarea id="trace-source-body" rows={6} maxLength={MAX_CONTENT}
              value={description} disabled={saving.isPending} onChange={(e) => {
                fileVersion.current++;
                setDescription(e.target.value);
              }} />
          </div>
          <div className="grid gap-1">
            <Label htmlFor="trace-source-url">原文链接（可选）</Label>
            <Input id="trace-source-url" maxLength={500} value={link}
              disabled={saving.isPending} onChange={(e) => setLink(e.target.value)} />
          </div>
          {error && <p className="text-red" role="alert">{error}</p>}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={close} disabled={saving.isPending}>取消</Button>
            <Button type="submit" disabled={saving.isPending}>{saving.isPending ? "保存中…" : "保存来源"}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
