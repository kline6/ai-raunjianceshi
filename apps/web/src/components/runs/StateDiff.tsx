import type { StateChange } from "@/lib/api-client";

/**
 * 状态增量差异查看器（M5-1）。渲染重放之间键级别的变化
 * 步骤与上一步骤：新增键用强调色，删除用红色，变更的展示
 * 动作前 → 动作后。确定性、与层级无关 —— 纯粹的执行数据。
 */
export function StateDiff({ changes }: { changes: StateChange[] }): React.ReactElement {
  if (changes.length === 0) {
    return (
      <p className="text-[12px] text-fg-4" data-testid="state-diff-empty">
        该步骤没有状态变化。
      </p>
    );
  }
  return (
    <ul className="space-y-1 font-mono text-[11.5px]" data-testid="state-diff">
      {changes.map((c) => (
        <li key={`${c.op}:${c.path}`} className="flex gap-2" data-op={c.op}>
          <span className={`w-14 shrink-0 ${OP_COLOR[c.op]}`}>{OP_LABEL[c.op]}</span>
          <span className="flex-1 break-all">
            <span className="text-fg-1">{c.path}</span>
            {c.op === "added" ? <span className="ml-2 text-accent">{c.after}</span> : null}
            {c.op === "removed" ? (
              <span className="ml-2 text-red line-through">{c.before}</span>
            ) : null}
            {c.op === "changed" ? (
              <span className="ml-2">
                <span className="text-red line-through">{c.before}</span>
                <span className="mx-1 text-fg-4">→</span>
                <span className="text-accent">{c.after}</span>
              </span>
            ) : null}
          </span>
        </li>
      ))}
    </ul>
  );
}

const OP_LABEL: Record<StateChange["op"], string> = {
  added: "+ 新增",
  removed: "− 删除",
  changed: "~ 变更",
};

const OP_COLOR: Record<StateChange["op"], string> = {
  added: "text-accent",
  removed: "text-red",
  changed: "text-amber",
};
