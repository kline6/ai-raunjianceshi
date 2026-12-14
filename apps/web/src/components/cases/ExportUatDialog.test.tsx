import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { toast } from "sonner";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ExportUatDialog } from "@/components/cases/ExportUatDialog";
import i18n from "@/i18n";
import * as api from "@/lib/api-client";

const initialLanguage = i18n.language;
const props = {
  projectId: "demo",
  projectName: "Checkout",
  selectedIds: ["case_a"],
  open: true,
  onOpenChange: vi.fn(),
};

afterEach(async () => {
  cleanup();
  vi.restoreAllMocks();
  await i18n.changeLanguage(initialLanguage);
});

describe("ExportUatDialog", () => {
  it("uses English for the controls and default PDF when the UI is English", async () => {
    await i18n.changeLanguage("en");
    render(<ExportUatDialog {...props} />);
    expect(screen.getByRole("dialog", { name: "Export UAT document" })).toBeVisible();
    expect(screen.getByRole("textbox", { name: "Document title" })).toHaveValue("Checkout");
    expect(screen.getByRole("radiogroup", { name: "Document language" })).toBeVisible();
    expect(screen.getByRole("radio", { name: /English/ })).toBeChecked();
    expect(screen.getByRole("button", { name: "Export PDF" })).toBeEnabled();
  });

  it("keeps the Chinese empty-selection message and prevents submission", async () => {
    await i18n.changeLanguage("zh");
    render(<ExportUatDialog {...props} selectedIds={[]} />);
    expect(screen.getByRole("dialog", { name: "导出 UAT 文档" })).toBeVisible();
    expect(screen.getByRole("radio", { name: /简体中文/ })).toBeChecked();
    expect(screen.getByTestId("export-uat-summary")).toHaveTextContent("请至少选择一条");
    expect(screen.getByRole("button", { name: "导出 PDF" })).toBeDisabled();
  });

  it("submits a deliberate override and restores the UI locale on next open", async () => {
    await i18n.changeLanguage("en");
    const user = userEvent.setup();
    const send = vi.spyOn(api, "exportUatDocument").mockRejectedValue(new Error("offline"));
    const showError = vi.spyOn(toast, "error").mockReturnValue(1);
    const { rerender } = render(<ExportUatDialog {...props} />);
    await user.click(screen.getByRole("radio", { name: /简体中文/ }));
    await user.click(screen.getByTestId("export-uat-submit"));
    await waitFor(() => expect(showError).toHaveBeenCalledWith("Could not export UAT. Try again."));
    expect(send).toHaveBeenCalledWith("demo", {
      case_ids: ["case_a"],
      title: "Checkout",
      locale: "zh",
    });
    expect(screen.getByRole("radio", { name: /简体中文/ })).toBeChecked();
    rerender(<ExportUatDialog {...props} open={false} />);
    rerender(<ExportUatDialog {...props} />);
    expect(screen.getByRole("radio", { name: /English/ })).toBeChecked();
  });
});
