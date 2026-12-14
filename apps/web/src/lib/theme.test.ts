import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { applyTheme, getTheme, setTheme } from "@/lib/theme";

const STORAGE_KEY = "divine.theme";

describe("theme", () => {
  beforeEach(() => {
    localStorage.removeItem(STORAGE_KEY);
    document.documentElement.classList.remove("dark", "light");
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    localStorage.removeItem(STORAGE_KEY);
    document.documentElement.classList.remove("dark", "light");
  });

  it("defaults to light without overwriting a future preference", () => {
    expect(getTheme()).toBe("light");
    expect(localStorage.getItem(STORAGE_KEY)).toBeNull();
  });

  it.each(["light", "dark"])("respects an explicit %s preference", (theme) => {
    localStorage.setItem(STORAGE_KEY, theme);
    expect(getTheme()).toBe(theme);
  });

  it("ignores a garbage stored value", () => {
    localStorage.setItem(STORAGE_KEY, "neon");
    expect(getTheme()).toBe("light");
  });

  it("keeps switching themes when the browser blocks storage", () => {
    const deny = () => {
      throw new DOMException("Storage disabled", "SecurityError");
    };
    vi.stubGlobal("localStorage", { getItem: deny, setItem: deny });
    expect(getTheme()).toBe("light");
    setTheme("dark");
    expect(document.documentElement).toHaveClass("dark");
  });

  it("setTheme persists and swaps the html class", () => {
    setTheme("light");
    expect(localStorage.getItem(STORAGE_KEY)).toBe("light");
    expect(document.documentElement.classList.contains("light")).toBe(true);
    expect(document.documentElement.classList.contains("dark")).toBe(false);

    setTheme("dark");
    expect(localStorage.getItem(STORAGE_KEY)).toBe("dark");
    expect(document.documentElement.classList.contains("dark")).toBe(true);
    expect(document.documentElement.classList.contains("light")).toBe(false);
  });

  it("applyTheme swaps class without touching storage", () => {
    applyTheme("light");
    expect(document.documentElement.classList.contains("light")).toBe(true);
    expect(localStorage.getItem(STORAGE_KEY)).toBeNull();
  });
});
