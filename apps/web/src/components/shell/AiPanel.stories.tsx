import type { Meta, StoryObj } from "@storybook/react-vite";

import { AiPanel } from "./AiPanel";

const meta: Meta<typeof AiPanel> = {
  title: "Shell/AiPanel",
  component: AiPanel,
};

export default meta;

/**
 * CLOUD 层级 —— 完整 agent 面板占位可见。
 */
export const CloudAssist: StoryObj<typeof AiPanel> = {
  parameters: { capabilities: "CLOUD" },
};

/**
 * ZERO 层级 —— 门禁为 null。`<Gated>` 包装器不渲染子元素，因此
 * 右侧栏在实时外壳中折叠。
 */
export const HiddenInZero: StoryObj<typeof AiPanel> = {
  parameters: { capabilities: "ZERO" },
};
