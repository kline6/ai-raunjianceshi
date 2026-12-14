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
import { useCreateTestCase } from "@/hooks/use-test-cases";
import type { components } from "@/lib/api-types";

type Suite = components["schemas"]["SuitePublic"];

export interface CreateCaseDialogProps {
  open: boolean;
  onClose: () => void;
  /** 用例可创建在哪些测试集下；数量 ≥2 时展示选择器。 */
  suites: Suite[];
  /** 从特定测试集打开时可选预选的测试集 ID */
  initialSuiteId?: string | undefined;
  /** 以新用例的 public id 调用，以便调用方打开编辑器。 */
  onCreated?: ((publicId: string) => void) | undefined;
}

/**
 * 从头编写一条手动测试用例（bootstrap 阻塞项 #2）。在此之前，
 * ZERO 用户只能通过确定性生成器拿到用例 —— 那份
 * 「手动编写」空状态操作原本是失效的。现在会创建一个 MANUAL、无步骤的
 * 所选测试集下的用例；调用方在步骤编辑器中打开它。
 */
export function CreateCaseDialog({
  open,
  onClose,
  suites,
  initialSuiteId,
  onCreated,
}: CreateCaseDialogProps): React.ReactElement {
  const [name, setName] = useState("");
  // 用户的显式选择（空 = 「使用默认值」）。我们推导
  // 每次渲染都从当前 props 取生效测试集，以便在
  // 该弹窗已挂载（它是持久渲染的）时仍能正确取默认值 ——
  // `useState(suites[0]?.id)` 会把首次渲染的值冻结。
  const [chosenSuiteId, setChosenSuiteId] = useState("");
  const effectiveDefault =
    initialSuiteId && suites.some((s) => s.id === initialSuiteId)
      ? initialSuiteId
      : (suites[0]?.id ?? "");
  const suiteId = chosenSuiteId !== "" ? chosenSuiteId : effectiveDefault;
  const createCase = useCreateTestCase();

  const reset = (): void => {
    setName("");
    setChosenSuiteId("");
    createCase.reset();
  };

  const close = (): void => {
    reset();
    onClose();
  };

  const handleSubmit = (event: React.FormEvent): void => {
    event.preventDefault();
    const trimmed = name.trim();
    if (trimmed.length === 0 || suiteId === "") return;
    createCase.mutate(
      { suiteId, name: trimmed },
      {
        onSuccess: (detail) => {
          onCreated?.(detail.public_id);
          close();
        },
      },
    );
  };

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next) close();
      }}
    >
      <DialogContent data-testid="create-case-dialog">
        <form onSubmit={handleSubmit} className="flex flex-col gap-4">
          <DialogHeader>
            <DialogTitle>新建测试用例</DialogTitle>
            <DialogDescription>
              手动编写一条测试用例，接下来可以补充步骤、预期结果与断言。
            </DialogDescription>
          </DialogHeader>
          {suites.length > 1 ? (
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="create-case-suite">测试集</Label>
              <select
                id="create-case-suite"
                data-testid="create-case-suite"
                value={suiteId}
                onChange={(event) => {
                  setChosenSuiteId(event.target.value);
                }}
                className="h-9 rounded-md border border-border bg-bg-base px-2 text-[13px] text-fg-1 outline-none focus:border-accent"
              >
                {suites.map((suite) => (
                  <option key={suite.id} value={suite.id}>
                    {suite.name}
                  </option>
                ))}
              </select>
            </div>
          ) : null}
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="create-case-name">用例名称</Label>
            <Input
              id="create-case-name"
              data-testid="create-case-name"
              value={name}
              onChange={(event) => {
                setName(event.target.value);
              }}
              placeholder="例如：正常登录"
            />
          </div>
          {createCase.isError ? (
            <p data-testid="create-case-error" className="text-[12.5px] text-red">
              创建测试用例失败，请重试。
            </p>
          ) : null}
          <DialogFooter>
            <Button type="button" variant="outline" size="sm" onClick={close}>
              取消
            </Button>
            <Button
              type="submit"
              size="sm"
              data-testid="create-case-submit"
              disabled={name.trim().length === 0 || suiteId === "" || createCase.isPending}
            >
              {createCase.isPending ? "创建中…" : "创建用例"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
