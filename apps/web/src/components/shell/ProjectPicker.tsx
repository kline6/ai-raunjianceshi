import { useQuery } from "@tanstack/react-query";
import { Check, ChevronDown, Pencil, Plus } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { CreateProjectDialog } from "@/components/cases/CreateProjectDialog";
import { EditProjectDialog } from "@/components/cases/EditProjectDialog";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { api } from "@/lib/api-client";
import type { components } from "@/lib/api-types";
import { cn } from "@/lib/utils";
import { useActiveProject } from "@/stores/use-active-project";

type Project = components["schemas"]["ProjectPublic"];
type ProjectsPage = { items: Project[] };

export interface ProjectPickerProps {
  /** 控制选择器的开合状态。 */
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  /** 当为 true（默认）时，展示「+ 新建项目」与「编辑项目」控件。 */
  canManage?: boolean;
}

/**
 * 项目切换器 —— 测试用例 / 测试执行 / 分析都限定在
 * 活动项目（`useActiveProject`）。一个工作区可以容纳多个项目
 * （例如一个后端 + 一个前端测试集），因此没有这个切换器时只会显示第一个
 * 项目的数据始终可见。
 */
export function ProjectPicker({
  open: openProp,
  onOpenChange: onOpenChangeProp,
  canManage = true,
}: ProjectPickerProps = {}): React.ReactElement | null {
  const zh = useTranslation().i18n.language.startsWith("zh");
  const [internalOpen, setInternalOpen] = useState(false);
  const [createOpen, setCreateOpen] = useState(false);
  const [editOpen, setEditOpen] = useState(false);
  const [editingProject, setEditingProject] = useState<Project | null>(null);

  const isControlled = openProp !== undefined;
  const open = isControlled ? openProp : internalOpen;
  const onOpenChange = isControlled ? (onOpenChangeProp ?? (() => {})) : setInternalOpen;

  const projectId = useActiveProject((s) => s.projectId);
  const setProjectId = useActiveProject((s) => s.setProjectId);
  const { data, isPending } = useQuery({
    queryKey: ["projects"] as const,
    queryFn: async () => (await api.get<ProjectsPage>("/projects")).data,
  });
  const projects = data?.items ?? [];

  const frame =
    "min-w-0 max-w-[42vw] border-l border-border pl-2 ml-1 sm:ml-4 sm:pl-4 lg:ml-6 lg:pl-6 lg:max-w-[min(23vw,23rem)]";
  const trigger =
    "flex min-h-9 max-w-full items-center gap-1.5 rounded-lg px-1 text-left text-[14px] font-medium text-fg-1 hover:bg-bg-elev-2 sm:gap-2 sm:px-2 sm:text-base xl:text-project-label";
  if (isPending) return null;
  if (projects.length === 0) {
    if (!canManage) return null;
    return (
      <div className={frame}>
        <button
          type="button"
          data-testid="project-picker-new-fallback"
          onClick={() => setCreateOpen(true)}
          className={trigger}
        >
          <Plus className="size-4 shrink-0" aria-hidden="true" />
          <span className="truncate">{zh ? "新建项目" : "New project"}</span>
        </button>
        <CreateProjectDialog open={createOpen} onClose={() => setCreateOpen(false)} />
      </div>
    );
  }

  const active = projects.find((p) => p.id === projectId) ?? projects[0];

  return (
    <>
      <div className={frame}>
        <Popover open={open} onOpenChange={onOpenChange}>
          <PopoverTrigger asChild>
            <button
              type="button"
              title={active?.name}
              className={cn(trigger, "group")}
              data-testid="project-picker"
            >
              <span className="truncate">
                {active?.name ?? (zh ? "选择项目" : "Choose project")}
              </span>
              <ChevronDown
                className="size-4 shrink-0 text-fg-2 transition-transform group-data-[state=open]:rotate-180"
                aria-hidden="true"
              />
            </button>
          </PopoverTrigger>
          <PopoverContent
            align="start"
            collisionPadding={12}
            sideOffset={14}
            className="max-h-[var(--radix-popover-content-available-height)] w-[min(19rem,calc(100vw-24px))] overflow-y-auto rounded-xl border-border bg-bg-elev-1 p-2 text-fg-1 shadow-lg"
          >
            {canManage && active ? (
              <div
                className="mb-1 flex items-center justify-between border-b border-border-subtle px-2 py-1 text-[11px]"
                data-testid="project-picker-action-bar"
              >
                <span className="truncate font-medium text-fg-4">
                  {zh ? "活动项目" : "Current project"}
                </span>
                <button
                  type="button"
                  data-testid="project-picker-edit-btn"
                  aria-label={zh ? "编辑项目" : "Edit project"}
                  title={zh ? "编辑项目" : "Edit project"}
                  onClick={() => {
                    onOpenChange(false);
                    setEditingProject(active);
                    setEditOpen(true);
                  }}
                  className="flex items-center gap-1 rounded px-1.5 py-0.5 text-[11px] text-fg-3 hover:bg-bg-elev-2 hover:text-fg-1"
                >
                  <Pencil className="h-3 w-3 shrink-0" aria-hidden="true" />
                  <span>{zh ? "编辑" : "Edit"}</span>
                </button>
              </div>
            ) : null}
            <ul className="space-y-0.5" data-testid="project-picker-list">
              {projects.map((p) => {
                const isActive = p.id === active?.id;
                return (
                  <li key={p.id}>
                    <button
                      type="button"
                      data-testid="project-picker-item"
                      data-active={isActive ? "true" : "false"}
                      onClick={() => {
                        onOpenChange(false);
                        if (!isActive) setProjectId(p.id);
                      }}
                      className={cn(
                        "flex w-full items-center gap-2 rounded-sm px-2 py-1.5 text-left text-[12.5px] hover:bg-bg-elev-2",
                        isActive ? "bg-bg-elev-2 text-fg-1" : "text-fg-3",
                      )}
                    >
                      <span className="flex-1 truncate">{p.name}</span>
                      {isActive ? (
                        <Check className="h-3.5 w-3.5 shrink-0 text-accent" aria-hidden="true" />
                      ) : null}
                    </button>
                  </li>
                );
              })}
            </ul>
            {canManage ? (
              <div className="mt-1 border-t border-border-subtle pt-1">
                <button
                  type="button"
                  data-testid="project-picker-create"
                  onClick={() => {
                    onOpenChange(false);
                    setCreateOpen(true);
                  }}
                  className="flex w-full items-center gap-2 rounded-sm px-2 py-1.5 text-left text-[12.5px] text-fg-3 hover:bg-bg-elev-2 hover:text-fg-1"
                >
                  <Plus className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  {zh ? "新建项目" : "New project"}
                </button>
              </div>
            ) : null}
          </PopoverContent>
        </Popover>
      </div>

      <CreateProjectDialog
        open={createOpen}
        onClose={() => {
          setCreateOpen(false);
        }}
      />
      <EditProjectDialog
        open={editOpen}
        onClose={() => {
          setEditOpen(false);
          setEditingProject(null);
        }}
        project={editingProject}
      />
    </>
  );
}
