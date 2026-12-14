import { useEffect, useState } from "react";

import { VariablesTable } from "@/components/settings/VariablesTable";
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
import { useDeleteSuite, useUpdateSuite } from "@/hooks/use-test-cases";
import type { components } from "@/lib/api-types";

type TestingApproach = components["schemas"]["TestingApproach"];
type SuitePublic = components["schemas"]["SuitePublic"];

export interface EditSuiteDialogProps {
  open: boolean;
  onClose: () => void;
  suite: SuitePublic | null;
}

export function EditSuiteDialog({ open, onClose, suite }: EditSuiteDialogProps): React.ReactElement {
  const [name, setName] = useState("");
  const [approach, setApproach] = useState<TestingApproach>("BLACK_BOX");
  const [confirmDelete, setConfirmDelete] = useState(false);

  const updateSuite = useUpdateSuite();
  const deleteSuite = useDeleteSuite();
  const resetUpdate = updateSuite.reset;
  const resetDelete = deleteSuite.reset;

  useEffect(() => {
    if (suite && open) {
      setName(suite.name);
      setApproach(suite.default_testing_approach ?? "BLACK_BOX");
      setConfirmDelete(false);
      resetUpdate();
      resetDelete();
    }
  }, [suite, open, resetUpdate, resetDelete]);

  const handleClose = (): void => {
    setConfirmDelete(false);
    updateSuite.reset();
    deleteSuite.reset();
    onClose();
  };

  const handleSubmit = (event: React.FormEvent): void => {
    event.preventDefault();
    if (!suite) return;
    const trimmed = name.trim();
    if (trimmed.length === 0) return;

    updateSuite.mutate(
      {
        suiteId: suite.id,
        name: trimmed,
        defaultTestingApproach: approach,
      },
      {
        onSuccess: () => {
          handleClose();
        },
      },
    );
  };

  const handleDelete = (): void => {
    if (!suite) return;
    deleteSuite.mutate(
      { suiteId: suite.id, confirmCascade: true },
      {
        onSuccess: () => {
          handleClose();
        },
      },
    );
  };

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next) handleClose();
      }}
    >
      <DialogContent data-testid="edit-suite-dialog" className="max-w-2xl max-h-[85vh] overflow-y-auto">
        <form onSubmit={handleSubmit} className="flex flex-col gap-4">
          <DialogHeader>
            <DialogTitle>编辑测试集</DialogTitle>
            <DialogDescription>
              更新测试集信息，或从项目中移除该测试集。
            </DialogDescription>
          </DialogHeader>

          {confirmDelete ? (
            <div
              data-testid="delete-suite-confirm-pane"
              className="flex flex-col gap-3 rounded-md border border-red/30 bg-red/5 p-3"
            >
              <p className="text-[12.5px] font-medium text-red">
                确定要删除&ldquo;{suite?.name}&rdquo;吗？
              </p>
              <p className="text-[12px] text-fg-3">
                该测试集及其中的全部测试用例都会被软删除。
              </p>
              <div className="flex items-center justify-end gap-2 pt-1">
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  data-testid="delete-suite-cancel"
                  onClick={() => setConfirmDelete(false)}
                  disabled={deleteSuite.isPending}
                >
                  取消
                </Button>
                <Button
                  type="button"
                  variant="destructive"
                  size="sm"
                  data-testid="delete-suite-confirm"
                  onClick={handleDelete}
                  disabled={deleteSuite.isPending}
                >
                  {deleteSuite.isPending ? "删除中…" : "删除测试集"}
                </Button>
              </div>
            </div>
          ) : (
            <>
              <div className="flex flex-col gap-1.5">
                <Label htmlFor="edit-suite-name">测试集名称</Label>
                <Input
                  id="edit-suite-name"
                  data-testid="edit-suite-name"
                  value={name}
                  onChange={(event) => {
                    setName(event.target.value);
                  }}
                  placeholder="例如：登录流程"
                />
              </div>

              <div className="flex flex-col gap-1.5">
                <Label htmlFor="edit-suite-approach">默认测试方法</Label>
                <select
                  id="edit-suite-approach"
                  data-testid="edit-suite-approach"
                  value={approach}
                  onChange={(event) => {
                    setApproach(event.target.value as TestingApproach);
                  }}
                  className="h-9 rounded-md border border-border bg-bg-base px-3 text-[13px] text-fg-2 outline-none focus:border-accent"
                >
                  <option value="BLACK_BOX">黑盒 —— 仅验证外部可见行为</option>
                  <option value="GRAY_BOX">灰盒 —— 外部可见行为 + 内部上下文</option>
                  <option value="WHITE_BOX">白盒 —— 内部测试与覆盖率</option>
                </select>
              </div>

              {suite && (
                <div className="pt-4 border-t border-border">
                  <VariablesTable scope="suite" suiteId={suite.id} />
                </div>
              )}
            </>
          )}

          {updateSuite.isError ? (
            <p data-testid="edit-suite-error" className="text-[12.5px] text-red">
              更新测试集失败，请重试。
            </p>
          ) : null}

          {deleteSuite.isError ? (
            <p data-testid="delete-suite-error" className="text-[12.5px] text-red">
              删除测试集失败，请重试。
            </p>
          ) : null}

          {!confirmDelete ? (
            <DialogFooter className="flex items-center justify-between sm:justify-between">
              <Button
                type="button"
                variant="ghost"
                size="sm"
                data-testid="delete-suite-trigger"
                className="text-red hover:bg-red/10 hover:text-red"
                onClick={() => setConfirmDelete(true)}
              >
                删除测试集
              </Button>
              <div className="flex items-center gap-2">
                <Button type="button" variant="outline" size="sm" onClick={handleClose}>
                  取消
                </Button>
                <Button
                  type="submit"
                  size="sm"
                  data-testid="edit-suite-submit"
                  disabled={name.trim().length === 0 || updateSuite.isPending}
                >
                  {updateSuite.isPending ? "保存中…" : "保存修改"}
                </Button>
              </div>
            </DialogFooter>
          ) : null}
        </form>
      </DialogContent>
    </Dialog>
  );
}
