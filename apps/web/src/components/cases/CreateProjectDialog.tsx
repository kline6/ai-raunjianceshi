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
import { useCreateProject } from "@/hooks/use-projects";
import { ApiError } from "@/lib/api-client";

export interface CreateProjectDialogProps {
  open: boolean;
  onClose: () => void;
}

/**
 * 首个项目引导（dogfood 阻塞项 #1）。全新的 ZERO 安装只有一个
 * 默认工作区却没有项目，而每个项目作用域的页面都会 422
 * 时没有活动项目 —— 因此用户必须能创建第一个
 * 完全在 UI 内完成。成功后新项目会被设为活动项目。
 */
export function CreateProjectDialog({
  open,
  onClose,
}: CreateProjectDialogProps): React.ReactElement {
  const [name, setName] = useState("");
  const createProject = useCreateProject();

  const reset = (): void => {
    setName("");
    createProject.reset();
  };

  const close = (): void => {
    reset();
    onClose();
  };

  const handleSubmit = (event: React.FormEvent): void => {
    event.preventDefault();
    const trimmed = name.trim();
    if (trimmed.length === 0) return;
    createProject.mutate(
      { name: trimmed },
      {
        onSuccess: () => {
          close();
        },
      },
    );
  };

  const errorMessage = createProject.isError
    ? createProject.error instanceof ApiError && createProject.error.status === 409
      ? "同名项目已存在，请换一个名称。"
      : "创建项目失败，请重试。"
    : null;

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next) close();
      }}
    >
      <DialogContent data-testid="create-project-dialog">
        <form onSubmit={handleSubmit} className="flex flex-col gap-4">
          <DialogHeader>
            <DialogTitle>新建项目</DialogTitle>
            <DialogDescription>
              项目用于归组测试集，请按被测应用或服务的名称命名。
            </DialogDescription>
          </DialogHeader>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="create-project-name">项目名称</Label>
            <Input
              id="create-project-name"
              data-testid="create-project-name"
              value={name}
              onChange={(event) => {
                setName(event.target.value);
              }}
              placeholder="例如：Swag Labs"
            />
          </div>
          {errorMessage ? (
            <p data-testid="create-project-error" className="text-[12.5px] text-red">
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
              data-testid="create-project-submit"
              disabled={name.trim().length === 0 || createProject.isPending}
            >
              {createProject.isPending ? "创建中…" : "创建项目"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
