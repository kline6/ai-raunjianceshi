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
import { useCreateSuite } from "@/hooks/use-test-cases";
import type { components } from "@/lib/api-types";

type TestingApproach = components["schemas"]["TestingApproach"];

export interface CreateSuiteDialogProps {
  open: boolean;
  onClose: () => void;
}

/**
 * 首个测试集引导（dogfood 阻塞项 #1）。测试用例挂在测试集下，因此
 * 空项目需要先有测试集，才能创作或生成任何用例。
 * 提交到活动项目；成功后用例树会带出新测试集
 * 通过查询失效。
 */
export function CreateSuiteDialog({ open, onClose }: CreateSuiteDialogProps): React.ReactElement {
  const [name, setName] = useState("");
  const [approach, setApproach] = useState<TestingApproach>("BLACK_BOX");
  const createSuite = useCreateSuite();

  const reset = (): void => {
    setName("");
    setApproach("BLACK_BOX");
    createSuite.reset();
  };

  const close = (): void => {
    reset();
    onClose();
  };

  const handleSubmit = (event: React.FormEvent): void => {
    event.preventDefault();
    const trimmed = name.trim();
    if (trimmed.length === 0) return;
    createSuite.mutate(
      { name: trimmed, defaultTestingApproach: approach },
      {
        onSuccess: () => {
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
      <DialogContent data-testid="create-suite-dialog">
        <form onSubmit={handleSubmit} className="flex flex-col gap-4">
          <DialogHeader>
            <DialogTitle>新建测试集</DialogTitle>
            <DialogDescription>
              测试集用于归组相关测试用例 —— 例如登录流程或下单流程。
            </DialogDescription>
          </DialogHeader>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="create-suite-name">测试集名称</Label>
            <Input
              id="create-suite-name"
              data-testid="create-suite-name"
              value={name}
              onChange={(event) => {
                setName(event.target.value);
              }}
              placeholder="例如：登录流程"
            />
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="create-suite-approach">默认测试方法</Label>
            <select
              id="create-suite-approach"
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
          {createSuite.isError ? (
            <p data-testid="create-suite-error" className="text-[12.5px] text-red">
              创建测试集失败，请重试。
            </p>
          ) : null}
          <DialogFooter>
            <Button type="button" variant="outline" size="sm" onClick={close}>
              取消
            </Button>
            <Button
              type="submit"
              size="sm"
              data-testid="create-suite-submit"
              disabled={name.trim().length === 0 || createSuite.isPending}
            >
              {createSuite.isPending ? "创建中…" : "创建测试集"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
