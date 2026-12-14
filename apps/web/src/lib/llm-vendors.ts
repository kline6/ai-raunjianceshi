/** 工作区可配置的 LLM 服务商，以及如何把它们写回人可读的名字。
 *
 * 服务商（vendor）是用户挑选的对象；*提供商键*（provider key）是后端存储的
 * 对象。两者并不等同，因为同一个服务商可以有多种接入方式：
 * OpenAI 既能用粘贴的密钥（`openai`），也能用 ChatGPT 登录（`chatgpt`）；
 * Google 既能用 AI Studio 密钥（`gemini`），也能登录后调用 Vertex
 *（`google-vertex`）。
 *
 * 若在选择器里把它们拆成独立行，用户就得先搞清自己要的是哪个端点，
 * 才能决定买谁的服务，因此选择器只问服务商，认证方式放在它下面。
 *
 * 后端自己的列表才是*接受*哪些的权威
 *（`apps/api/src/divine_api/services/llm_config_service.py`）；
 * 本表只决定*提供*什么，以及读出来是什么样子。
 */

export type VendorGroup = "cloud" | "local" | "other";

export interface Vendor {
  /** `<option>` 的值。不一定是提供商键。 */
  id: string;
  label: string;
  group: VendorGroup;
  /** 用户用粘贴密钥认证时存储的提供商键。 */
  apiKeyProvider: string;
  /** 仅当该服务商也能通过登录接入时才存在。 */
  oauth?: {
    label: string;
    /** 由哪种登录流程驱动 —— 面板据此映射到对应组件。 */
    flow: "chatgpt" | "google" | "antigravity";
  };
  /** 端点必须由用户提供；没有可回退的默认值。 */
  needsBaseUrl?: boolean;
  /** 没有 API 密钥字段：端点无鉴权，或使用环境自带的凭证。 */
  keyless?: boolean;
  /** 只能通过登录接入 —— 这一个没有可粘贴的密钥。 */
  oauthOnly?: boolean;
}

export const VENDORS: readonly Vendor[] = [
  {
    id: "anthropic",
    label: "Anthropic",
    group: "cloud",
    apiKeyProvider: "anthropic",
  },
  {
    id: "openai",
    label: "OpenAI",
    group: "cloud",
    apiKeyProvider: "openai",
    oauth: { label: "Sign in with ChatGPT", flow: "chatgpt" },
  },
  {
    id: "google",
    label: "Google",
    group: "cloud",
    // 粘贴的密钥是 AI Studio 密钥，走 Gemini API。
    apiKeyProvider: "gemini",
    oauth: { label: "Sign in with Google", flow: "google" },
  },
  {
    id: "antigravity",
    label: "Antigravity",
    group: "cloud",
    // 没有密钥路径：该产品只能通过登录接入。
    apiKeyProvider: "antigravity",
    oauth: { label: "Sign in with Google", flow: "antigravity" },
    keyless: true,
    oauthOnly: true,
  },
  { id: "groq", label: "Groq", group: "cloud", apiKeyProvider: "groq" },
  { id: "openrouter", label: "OpenRouter", group: "cloud", apiKeyProvider: "openrouter" },
  { id: "deepseek", label: "DeepSeek", group: "cloud", apiKeyProvider: "deepseek" },

  {
    id: "ollama",
    label: "Ollama",
    group: "local",
    apiKeyProvider: "ollama",
    needsBaseUrl: true,
    keyless: true,
  },
  {
    id: "llamacpp",
    label: "llama.cpp",
    group: "local",
    apiKeyProvider: "llamacpp",
    needsBaseUrl: true,
    keyless: true,
  },
  {
    id: "vllm",
    label: "vLLM",
    group: "local",
    apiKeyProvider: "vllm",
    needsBaseUrl: true,
    keyless: true,
  },
  {
    id: "lmstudio",
    label: "LM Studio",
    group: "local",
    apiKeyProvider: "lmstudio",
    needsBaseUrl: true,
    keyless: true,
  },

  {
    id: "custom",
    label: "Custom (OpenAI-compatible URL)",
    group: "other",
    apiKeyProvider: "custom",
    needsBaseUrl: true,
  },
];

export function vendorById(id: string): Vendor | undefined {
  return VENDORS.find((v) => v.id === id);
}

export function vendorsInGroup(group: VendorGroup): Vendor[] {
  return VENDORS.filter((v) => v.group === group);
}

/** 把已存储的提供商键解析为对应的 UI 服务商。 */
export function vendorForProvider(provider: string | null | undefined): Vendor | undefined {
  if (!provider) return undefined;
  const key = provider.trim().toLowerCase();
  const direct = VENDORS.find((v) => v.apiKeyProvider === key || v.id === key);
  if (direct) return direct;
  if (key === "chatgpt") return vendorById("openai");
  if (key === "google-vertex" || key === "google-codeassist") return vendorById("google");
  return undefined;
}

/** 只会由登录产生的提供商键，因此选择器里永不提供。 */
const OAUTH_ONLY_LABELS: Record<string, string> = {
  chatgpt: "OpenAI (ChatGPT plan)",
  "google-vertex": "Google (Vertex AI)",
  "google-codeassist": "Google (Code Assist)",
};

/** 后端接受、但本构建在选择器里不提供的提供商键。 */
const UNLISTED_LABELS: Record<string, string> = {
  azure: "Azure OpenAI",
  bedrock: "AWS Bedrock",
  vertex: "Vertex AI (service account)",
  mock: "Mock (test provider)",
};

/** 已存储的提供商键该怎样写在人能读懂的地方。
 *
 * 以前每个界面都直接打印原始键，于是用 Google 登录过的工作区
 * 被告知它在跑 `google-vertex` —— 一个只对这份代码库有意义的
 * 内部名字。未知键保持原样透出，而不是藏起来：
 * 我们忘了命名的服务商，显示出来仍好过被吞掉。
 */
export function providerLabel(provider: string | null | undefined): string {
  if (!provider) return "—";
  const key = provider.trim().toLowerCase();
  return (
    OAUTH_ONLY_LABELS[key] ??
    UNLISTED_LABELS[key] ??
    VENDORS.find((v) => v.apiKeyProvider === key)?.label ??
    provider
  );
}
