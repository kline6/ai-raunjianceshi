import { act, render, waitFor } from "@testing-library/react";
import { toast } from "sonner";
import { afterEach, expect, it } from "vitest";

import { applyTheme } from "@/lib/theme";
import { Toaster } from "./sonner";

afterEach(() => {
  toast.dismiss();
  document.documentElement.classList.remove("dark", "light");
});

it("updates visible notifications when the app theme changes", async () => {
  applyTheme("light");
  const { container } = render(<Toaster />);
  act(() => {
    toast("主题测试");
  });
  const toaster = () => container.querySelector("[data-sonner-toaster]");
  await waitFor(() => expect(toaster()).toHaveAttribute("data-sonner-theme", "light"));
  act(() => applyTheme("dark"));
  await waitFor(() => expect(toaster()).toHaveAttribute("data-sonner-theme", "dark"));
});
