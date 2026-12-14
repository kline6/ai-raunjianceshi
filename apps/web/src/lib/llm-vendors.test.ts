import { describe, expect, it } from "vitest";

import { providerLabel, VENDORS, vendorById, vendorsInGroup } from "@/lib/llm-vendors";

describe("llm-vendors", () => {
  it("names the provider keys a sign-in produces, which are never in the picker", () => {
    // 就是这些把内部名字泄漏到了 UI 上。
    expect(providerLabel("google-vertex")).toBe("Google (Vertex AI)");
    expect(providerLabel("chatgpt")).toBe("OpenAI (ChatGPT plan)");
    // 两者都不作为服务商提供 —— 你要靠登录才能到达它们。
    expect(VENDORS.some((v) => v.id === "google-vertex" || v.id === "chatgpt")).toBe(false);
  });

  it("names the providers a pasted key produces", () => {
    expect(providerLabel("gemini")).toBe("Google");
    expect(providerLabel("openai")).toBe("OpenAI");
    expect(providerLabel("anthropic")).toBe("Anthropic");
    expect(providerLabel("llamacpp")).toBe("llama.cpp");
  });

  it("names backend providers this build does not offer", () => {
    expect(providerLabel("bedrock")).toBe("AWS Bedrock");
    expect(providerLabel("vertex")).toBe("Vertex AI (service account)");
  });

  it("passes an unknown provider through rather than hiding it", () => {
    // 我们忘了命名的服务商，显示出来仍好过被吞掉。
    expect(providerLabel("some-future-provider")).toBe("some-future-provider");
  });

  it("renders an absent provider as a dash", () => {
    expect(providerLabel(null)).toBe("—");
    expect(providerLabel(undefined)).toBe("—");
    expect(providerLabel("")).toBe("—");
  });

  it("is case- and whitespace-insensitive", () => {
    expect(providerLabel("  Google-Vertex  ")).toBe("Google (Vertex AI)");
  });

  it("maps each signed-in vendor to its own flow", () => {
    const withOauth = VENDORS.filter((v) => v.oauth);
    expect(withOauth.map((v) => v.id).sort()).toEqual(["antigravity", "google", "openai"]);
    expect(vendorById("openai")?.oauth?.flow).toBe("chatgpt");
    expect(vendorById("google")?.oauth?.flow).toBe("google");
    expect(vendorById("antigravity")?.oauth?.flow).toBe("antigravity");
  });

  it("marks antigravity as reachable only by signing in", () => {
    // 它没有可粘贴的密钥，因此面板不得把它作为选项。
    const ag = vendorById("antigravity");
    expect(ag?.oauthOnly).toBe(true);
    // 其他每个服务商都有密钥路径。
    for (const v of VENDORS.filter((x) => x.id !== "antigravity")) {
      expect(v.oauthOnly).toBeUndefined();
    }
  });

  it("names the code assist provider key", () => {
    expect(providerLabel("google-codeassist")).toBe("Google (Code Assist)");
    // Antigravity 存储的键与其服务商一致，因此能自行读回。
    expect(providerLabel("antigravity")).toBe("Antigravity");
  });

  it("marks every local vendor as needing a base url and no key", () => {
    const local = vendorsInGroup("local");
    expect(local.length).toBeGreaterThan(0);
    for (const v of local) {
      expect(v.needsBaseUrl).toBe(true);
      expect(v.keyless).toBe(true);
    }
  });

  it("gives every vendor a unique id and a provider key", () => {
    const ids = VENDORS.map((v) => v.id);
    expect(new Set(ids).size).toBe(ids.length);
    for (const v of VENDORS) expect(v.apiKeyProvider).toBeTruthy();
  });
});
