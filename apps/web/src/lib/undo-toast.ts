/**
 * undoToast —— 基于 sonner 的 8 秒撤销提示，用于软删除操作。
 *
 * 用法：
 *   await undoToast({
 *     label: "Deleted TC-101",
 *     onUndo: () => api.post(`/test-cases/${id}/restore`),
 *   });
 *
 * 返回一个 promise：用户点了撤销（且 onUndo 成功执行）时解析为 `true`，
 * 提示自动消失则解析为 `false`。
 *
 * ZERO 层：不涉及 LLM，没有能力门禁。纯 UI 提示。
 */

import { toast } from "sonner";

export interface UndoToastOptions {
  /** 人可读标签，例如 "Deleted TC-101" */
  label: string;
  /** 用户点击撤销时调用。抛出异常会弹出错误提示。 */
  onUndo: () => Promise<unknown> | unknown;
  /** 覆盖默认的 8 秒窗口 */
  durationMs?: number;
  /** 撤销成功后可选展示的成功提示 */
  undoSuccessMessage?: string;
  /** 撤销抛出异常时可选展示的错误消息 */
  undoErrorMessage?: string;
}

export function undoToast(opts: UndoToastOptions): Promise<boolean> {
  const duration = opts.durationMs ?? 8000;

  return new Promise<boolean>((resolve) => {
    let resolved = false;
    const finish = (undone: boolean): void => {
      if (resolved) return;
      resolved = true;
      resolve(undone);
    };

    const toastId = toast(opts.label, {
      duration,
      action: {
        label: "Undo",
        onClick: () => {
          void (async () => {
            try {
              await opts.onUndo();
              if (opts.undoSuccessMessage) {
                toast.success(opts.undoSuccessMessage);
              }
              finish(true);
            } catch (err) {
              const msg =
                opts.undoErrorMessage ??
                (err instanceof Error ? err.message : "Undo failed");
              toast.error(msg);
              finish(false);
            } finally {
              toast.dismiss(toastId);
            }
          })();
        },
      },
      onAutoClose: () => {
        finish(false);
      },
      onDismiss: () => {
        finish(false);
      },
    });
  });
}
