import { useEffect, useState } from "react";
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
import { useUpdateProject } from "@/hooks/use-projects";
import { ApiError } from "@/lib/api-client";
import type { components } from "@/lib/api-types";

type ProjectPublic = components["schemas"]["ProjectPublic"];

export interface EditProjectDialogProps {
  open: boolean;
  onClose: () => void;
  project: (Pick<ProjectPublic, "id" | "name" | "slug"> & { description?: string | null }) | null;
}

/**
 * 编辑项目详情（名称与描述）。
 *
 * slug 在后端严格不可变。仅限 OWNER 与 ADMIN 角色。
 */
export function EditProjectDialog({
  open,
  onClose,
  project,
}: EditProjectDialogProps): React.ReactElement {
  const [name, setName] = useState(project?.name ?? "");
  const [description, setDescription] = useState(project?.description ?? "");
  const updateProject = useUpdateProject();

  useEffect(() => {
    if (project) {
      setName(project.name);
      setDescription(project.description ?? "");
    }
  }, [project]);

  const reset = (): void => {
    if (project) {
      setName(project.name);
      setDescription(project.description ?? "");
    } else {
      setName("");
      setDescription("");
    }
    updateProject.reset();
  };

  const close = (): void => {
    reset();
    onClose();
  };

  const handleSubmit = (event: React.FormEvent): void => {
    event.preventDefault();
    if (!project) return;
    const trimmedName = name.trim();
    if (trimmedName.length === 0) return;

    const trimmedDescription = description.trim();
    updateProject.mutate(
      {
        projectId: project.id,
        name: trimmedName,
        description: trimmedDescription.length > 0 ? trimmedDescription : undefined,
      },
      {
        onSuccess: () => {
          toast.success("项目已更新");
          close();
        },
      },
    );
  };

  const errorMessage = updateProject.isError
    ? updateProject.error instanceof ApiError && updateProject.error.status === 403
      ? "你没有编辑该项目的权限。"
      : updateProject.error instanceof ApiError && updateProject.error.status === 409
        ? "同名项目已存在，请换一个名称。"
        : "更新项目失败，请重试。"
    : null;

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next) close();
      }}
    >
      <DialogContent data-testid="edit-project-dialog">
        <form onSubmit={handleSubmit} className="flex flex-col gap-4">
          <DialogHeader>
            <DialogTitle>编辑项目</DialogTitle>
            <DialogDescription>
              更新项目名称与描述。项目创建后 slug 不可修改。
            </DialogDescription>
          </DialogHeader>

          <div className="flex flex-col gap-1.5">
            <Label htmlFor="edit-project-name">项目名称</Label>
            <Input
              id="edit-project-name"
              data-testid="edit-project-name"
              value={name}
              onChange={(event) => {
                setName(event.target.value);
              }}
              placeholder="例如：Swag Labs"
            />
          </div>

          <div className="flex flex-col gap-1.5">
            <div className="flex items-center justify-between">
              <Label htmlFor="edit-project-slug">项目 slug</Label>
              <span className="text-[11px] text-fg-5">slug 创建后不可修改</span>
            </div>
            <Input
              id="edit-project-slug"
              data-testid="edit-project-slug"
              value={project?.slug ?? ""}
              disabled
              readOnly
              className="cursor-not-allowed bg-bg-elev-2 text-fg-4"
            />
          </div>

          <div className="flex flex-col gap-1.5">
            <Label htmlFor="edit-project-description">描述</Label>
            <Textarea
              id="edit-project-description"
              data-testid="edit-project-description"
              value={description}
              onChange={(event) => {
                setDescription(event.target.value);
              }}
              placeholder="项目描述（可选）"
              rows={3}
            />
          </div>

          {errorMessage ? (
            <p data-testid="edit-project-error" className="text-[12.5px] text-red">
              {errorMessage}
            </p>
          ) : null}

          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={close}
              data-testid="edit-project-cancel"
            >
              取消
            </Button>
            <Button
              type="submit"
              size="sm"
              data-testid="edit-project-submit"
              disabled={name.trim().length === 0 || updateProject.isPending}
            >
              {updateProject.isPending ? "保存中…" : "保存修改"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
