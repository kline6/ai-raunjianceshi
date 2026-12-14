import { useState } from "react";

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
import { useCreateWorkspace } from "@/hooks/use-workspaces";
import { ApiError } from "@/lib/api-client";

export interface CreateWorkspaceDialogProps {
  open: boolean;
  onClose: () => void;
}

/**
 * 创建工作区引导（dogfood 阻塞项 #1）。新注册或
 * 被邀请的用户可以零工作区；这让他们能创建第一个 ——
 * 成为其 OWNER —— 而无需离开 UI。成功后会切换到
 * 新工作区。
 */
export function CreateWorkspaceDialog({
  open,
  onClose,
}: CreateWorkspaceDialogProps): React.ReactElement {
  const [name, setName] = useState("");
  const createWorkspace = useCreateWorkspace();

  const reset = (): void => {
    setName("");
    createWorkspace.reset();
  };

  const close = (): void => {
    reset();
    onClose();
  };

  const handleSubmit = (event: React.FormEvent): void => {
    event.preventDefault();
    const trimmed = name.trim();
    if (trimmed.length === 0) return;
    createWorkspace.mutate(
      { name: trimmed },
      {
        onSuccess: () => {
          close();
        },
      },
    );
  };

  const errorMessage = createWorkspace.isError
    ? createWorkspace.error instanceof ApiError && createWorkspace.error.status === 409
      ? "同名工作区已存在，请换一个名称。"
      : "创建工作区失败，请重试。"
    : null;

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next) close();
      }}
    >
      <DialogContent data-testid="create-workspace-dialog">
        <form onSubmit={handleSubmit} className="flex flex-col gap-4">
          <DialogHeader>
            <DialogTitle>新建工作区</DialogTitle>
            <DialogDescription>
              工作区是你的顶层租户 —— 它承载项目、测试集、执行与成员。
            </DialogDescription>
          </DialogHeader>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="create-workspace-name">工作区名称</Label>
            <Input
              id="create-workspace-name"
              data-testid="create-workspace-name"
              value={name}
              onChange={(event) => {
                setName(event.target.value);
              }}
              placeholder="例如：Acme QA"
            />
          </div>
          {errorMessage ? (
            <p data-testid="create-workspace-error" className="text-[12.5px] text-red">
              {errorMessage}
            </p>
          ) : null}
          <DialogFooter>
            <Button type="button" variant="outline" size="sm" onClick={close}>
              取消
            </Button>
            <Button
              type="submit"
              size="sm"
              data-testid="create-workspace-submit"
              disabled={name.trim().length === 0 || createWorkspace.isPending}
            >
              {createWorkspace.isPending ? "创建中…" : "创建工作区"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
