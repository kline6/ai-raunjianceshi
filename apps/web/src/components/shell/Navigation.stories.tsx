import type { Meta, StoryObj } from "@storybook/react-vite";

import { Topbar } from "./Topbar";

const meta: Meta<typeof Topbar> = {
  title: "Shell/Navigation",
  component: Topbar,
};

export default meta;

export const Default: StoryObj<typeof Topbar> = {};

export const ActiveOnRuns: StoryObj<typeof Topbar> = {
  args: { activeRunsCount: 3 },
};

export const WithBadges: StoryObj<typeof Topbar> = {
  args: { unreadCount: 2, activeRunsCount: 1 },
};
