import { Inbox } from "lucide-react";
import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { axe } from "vitest-axe";
import type { AxeMatchers } from "vitest-axe";
import * as axeMatchers from "vitest-axe/matchers";

import { LanguageSwitcher } from "@/components/shell/LanguageSwitcher";
import { EmptyState } from "@/components/shared/EmptyState";
import { Gauge } from "@/components/shared/Gauge";
import { KpiCard } from "@/components/shared/KpiCard";
import { ProgressBar } from "@/components/shared/ProgressBar";
import { StatusBadge } from "@/components/shared/StatusBadge";

// vitest-axe 提供了一个针对旧版
// `Vi` 全局命名空间，而它在 Vitest 2.x 中不会触及 `expect`。扩展
// 直接引入 Vitest 模块，使 `toHaveNoViolations` 在这里有类型。
declare module "vitest" {
  interface Assertion<T> extends AxeMatchers {
    __axe?: T;
  }
  interface AsymmetricMatchersContaining extends AxeMatchers {
    __axe?: never;
  }
}

// 把 toHaveNoViolations 匹配器注册到 Vitest 的 expect。
expect.extend(axeMatchers);

/**
 * 基线无障碍检查（任务 11.3）。我们聚合了渲染次数最多的共享
 * 原语挂到同一个宿主元素上，并对整棵树跑 axe。这
 * 刻意比整页审计更窄（Dashboard 会引入
 * MSW + 路由状态）—— M1b 的目标是捕获
 * 共用套件，之后页面级覆盖会在 M4 落地。
 */
describe("a11y baseline (shared primitives)", () => {
  it("has no WCAG 2.0 A/AA axe violations", async () => {
    const { container } = render(
      <div>
        <KpiCard label="Pass rate" value="92%" />
        <Gauge value={72} label="Score" />
        <ProgressBar value={50} label="Coverage" />
        <StatusBadge status="pass" label="Healthy" />
        <EmptyState icon={Inbox} title="Nothing here" subtitle="Add an item to start" />
      </div>,
    );
    const results = await axe(container, {
      runOnly: { type: "tag", values: ["wcag2a", "wcag2aa"] },
    });
    await expect(results).toHaveNoViolations();
  });

  // M4-13：启动审计门禁 —— 在整个
  // 可交互的 M4 界面（i18n 语言切换器 + 一个带标签的表单式
  // 组合）。与「axe DevTools 无严重违规」的验收相对应。
  it("has no critical violations on the M4 interactive surface", async () => {
    const { container } = render(
      <main aria-label="Audit host">
        <h1>Settings</h1>
        <LanguageSwitcher />
        <KpiCard label="Total spend" value="$1.20" />
        <StatusBadge status="pass" label="Healthy" />
      </main>,
    );
    const results = await axe(container, {
      runOnly: { type: "tag", values: ["wcag2a", "wcag2aa"] },
    });
    const critical = (results.violations ?? []).filter((v) => v.impact === "critical");
    expect(critical).toEqual([]);
  });
});
