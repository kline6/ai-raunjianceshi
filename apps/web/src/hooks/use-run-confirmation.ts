import { useEffect, useState } from "react";

// 校验失效时丢弃旧的确认状态，恢复就绪后需要用户重新打开。
export function useRunConfirmation(allowed: boolean) {
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (!allowed) setOpen(false);
  }, [allowed]);
  return [allowed && open, setOpen] as const;
}
