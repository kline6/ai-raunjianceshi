import { afterEach, describe, expect, it } from "vitest";

import i18n from "./i18n";

/**
 * i18n 链路的冒烟测试（Task 12.4）。不断言整本词典 —— 那属于文案评审。
 * 这里只证明链路本身：
 *  - 无存储、英文环境时默认英文；
 *  - 切到 `zh` 后同一个键解析为中文；
 *  - 未知语言回退到英文。
 */
describe("i18n", () => {
  afterEach(async () => {
    // 复位，避免语言状态串到下一个用例。
    await i18n.changeLanguage("en");
  });

  it("英文环境下默认英文", () => {
    expect(i18n.language).toBe("en");
    expect(i18n.t("dashboard.title")).toBe("Dashboard");
  });

  it("changeLanguage('zh') 后返回中文", async () => {
    await i18n.changeLanguage("zh");
    expect(i18n.t("dashboard.title")).toBe("仪表盘");
    expect(i18n.t("runs.title")).toBe("测试执行");
    expect(i18n.t("defects.title")).toBe("缺陷");
  });

  it("未知语言回退到英文", async () => {
    await i18n.changeLanguage("xx");
    expect(i18n.t("dashboard.title")).toBe("Dashboard");
  });
});
