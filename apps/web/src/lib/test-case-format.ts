/**
 * 测试用例与步骤的展示辅助函数。
 *
 * 后端用例只带技术性的 ``name``（对 MCP/生命周期发布的用例而言是
 * ``successful_login_opens_the_dashboard`` 这样的 slug）以及
 * ``public_id``（面向人的编号，例如 ``TC-1036``）。步骤只有
 * ``action`` / ``expected`` / ``target_kind`` —— 没有 ``type``、``title`` 或
 * ``status``。QA 需要可读标题、步骤 ``type`` 徽标，以及指令与预期的
 * 清晰拆分，因此本模块在客户端推导出这一切。
 *
 * 这些是纯函数，不依赖 React/DOM，可单独做单元测试
 *（见 test-case-format.test.ts）。
 */

import type { components } from "@/lib/api-types";

type TestStepPublic = components["schemas"]["TestStepPublic"];
type TargetKind = components["schemas"]["TargetKind"];

/** 前端侧的步骤类型（与后端步骤分类法一致）。 */
export type StepType = "navigation" | "action" | "assertion" | "wait" | "api";

/** 依据用例各步骤的 target kind 推导出的前端侧用例类型。 */
export type CaseType = "frontend" | "backend" | "api" | "e2e";

export type SourceKind = "MANUAL" | "AI" | "MCP" | "IMPORT";

export function caseSourceToPill(source: SourceKind | "RECORDER" | "HEURISTIC_CRAWL"): SourceKind {
  if (source === "RECORDER" || source === "HEURISTIC_CRAWL") return "IMPORT";
  return source;
}

/** 已推导、可直接展示的步骤。无论来自服务端还是回退生成器，结构一致。 */
export interface DerivedStep {
  id: string;
  order: number;
  title: string;
  type: StepType;
  instruction: string;
  expected: string;
  /** 按工作区层级判断是否可执行（仅服务端步骤；回退步骤为 false）。 */
  executable: boolean;
  /** 以小型元数据形式展示的可选指针。 */
  mcpProvider?: string;
  targetKind?: TargetKind;
}

// ---------------------------------------------------------------------------
// 标题人性化
// ---------------------------------------------------------------------------

/** 单独出现时更适合全大写的词元。 */
const ACRONYMS = new Set(["api", "url", "id", "ui", "ux", "http", "sql", "ok", "sso", "mcp"]);

/**
 * 把 slug / snake_case / kebab-case 键转成可读的句首大写标题。
 *
 *   ``successful_login_opens_the_dashboard`` → ``Successful login opens the dashboard``
 *   ``invalid_login_shows_an_error``         → ``Invalid login shows an error``
 *
 * 用句首大写（只有首词大写）而非标题式大写，因为整句读起来更自然，
 * 而这些 slug 本身就是整句。已知缩写仍然全大写。
 */
export function humanizeTestTitle(value: string): string {
  const words = value
    .replace(/[-_]+/g, " ")
    .replace(/\s+/g, " ")
    .trim()
    .split(" ")
    .filter((w) => w.length > 0);
  if (words.length === 0) return value.trim();

  const out = words.map((word, i) => {
    const lower = word.toLowerCase();
    if (ACRONYMS.has(lower)) return lower.toUpperCase();
    if (i === 0) return word.charAt(0).toUpperCase() + word.slice(1).toLowerCase();
    return lower;
  });
  return out.join(" ");
}

/**
 * 启发式判断：这个字符串看起来像技术性 slug，还是已经写好的
 * 人写标题？含分隔符（``_``/``-``）且不含空格时为真，
 * 这样只人性化键，而放过真正的标题（``POST /users — contract``）。
 */
export function looksLikeSlug(value: string): boolean {
  const v = value.trim();
  if (v.length === 0) return false;
  if (/\s/.test(v)) return false;
  return /[_-]/.test(v);
}

/** 作为用例主标题渲染的文本。 */
export function displayTitle(name: string): string {
  return looksLikeSlug(name) ? humanizeTestTitle(name) : name;
}

/** 作为小型元数据展示的原始技术键（若本身已是人写标题则为 null，
 *  即无需额外展示）。 */
export function technicalKey(name: string): string | null {
  return looksLikeSlug(name) ? name.trim() : null;
}

// ---------------------------------------------------------------------------
// 步骤类型推导
// ---------------------------------------------------------------------------

const NAV_RE = /\b(navigate|open|go to|goto|visit|load|browse|redirect|land on)\b/i;
const WAIT_RE = /\b(wait|pause|sleep|delay)\b/i;
const ASSERT_RE =
  /\b(assert|verify|check|expect|should|ensure|confirm|is visible|is shown|is displayed|is rendered|contains|returns|stays|remains|see|shows)\b/i;

/** 依据 target kind 与动作措辞推导步骤类型。 */
export function deriveStepType(action: string, targetKind?: TargetKind | null): StepType {
  if (targetKind === "BE_REST" || targetKind === "BE_GRAPHQL" || targetKind === "BE_GRPC") {
    return "api";
  }
  const a = action ?? "";
  if (NAV_RE.test(a)) return "navigation";
  if (WAIT_RE.test(a)) return "wait";
  if (ASSERT_RE.test(a)) return "assertion";
  return "action";
}

const STEP_TYPE_LABEL: Record<StepType, string> = {
  navigation: "Navigation",
  action: "Action",
  assertion: "Assertion",
  wait: "Wait",
  api: "API",
};

export function stepTypeLabel(type: StepType): string {
  return STEP_TYPE_LABEL[type];
}

/**
 * 从服务端的 ``TestStepPublic`` 构建可直接展示的步骤。
 *
 * 发布/导入路径有时会把 ``expected`` 存成与 ``action`` 相同
 *（多余的占位符）。我们识别这种情况并推导出合理的预期，
 * 而不是重复一遍指令：断言类步骤把动作当作预期，
 * 其余步骤给一句通用的“成功完成”。
 */
export function deriveServerStep(step: TestStepPublic): DerivedStep {
  const type = deriveStepType(step.action, step.target_kind);
  const action = step.action.trim();
  const rawExpected = (step.expected ?? "").trim();
  const hasRealExpected = rawExpected.length > 0 && rawExpected !== action;

  let expected: string;
  if (hasRealExpected) {
    expected = rawExpected;
  } else if (type === "assertion") {
    expected = action;
  } else {
    expected = "Step completes successfully.";
  }

  return {
    id: step.id,
    order: step.order,
    title: action,
    type,
    instruction: action,
    expected,
    executable: step.executable,
    mcpProvider: step.mcp_provider,
    targetKind: step.target_kind,
  };
}

// ---------------------------------------------------------------------------
// 用例类型
// ---------------------------------------------------------------------------

/** 把用例各步骤的 target kind 归总成一个用例级类型徽标。 */
export function deriveCaseType(steps: readonly TestStepPublic[]): CaseType {
  const kinds = steps.map((s) => s.target_kind);
  if (kinds.includes("FE_WEB")) return "e2e";
  if (kinds.includes("FE_MOBILE")) return "frontend";
  if (kinds.some((k) => k === "BE_REST" || k === "BE_GRAPHQL" || k === "BE_GRPC")) return "api";
  if (kinds.some((k) => k === "DATA" || k === "INFRA")) return "backend";
  return "e2e";
}

const CASE_TYPE_LABEL: Record<CaseType, string> = {
  frontend: "Frontend",
  backend: "Backend",
  api: "API",
  e2e: "E2E",
};

export function caseTypeLabel(type: CaseType): string {
  return CASE_TYPE_LABEL[type];
}

// ---------------------------------------------------------------------------
// 回退步骤生成器
// ---------------------------------------------------------------------------

type FallbackSpec = Omit<DerivedStep, "id" | "order" | "executable">;

function fallback(steps: FallbackSpec[]): DerivedStep[] {
  return steps.map((s, i) => ({
    ...s,
    id: `__fallback_${(i + 1).toString()}`,
    order: i + 1,
    executable: false,
  }));
}

const LOGIN_STEPS: FallbackSpec[] = [
  {
    title: "Navigate to login page",
    type: "navigation",
    instruction: "Open the login page.",
    expected: "Login form is visible.",
  },
  {
    title: "Fill credentials",
    type: "action",
    instruction: "Enter a valid email and password into the login form.",
    expected: "Credentials are entered into the fields.",
  },
  {
    title: "Submit login form",
    type: "action",
    instruction: "Click the Sign In button.",
    expected: "The application processes the login attempt.",
  },
];

/**
 * 服务端没有步骤时，从用例标题/slug 尽力推导出的步骤。
 * 故意做得粗糙 —— UI 会把它们标为生成的回退内容，好让 QA 知道
 * 它们不是权威的 MCP/生成步骤。
 *
 * TODO(evidence)：改为来自 MCP 计划 / 生成测试数据的真实步骤
 *（packages/lifecycle plan_frontend.py 已经带类型化步骤 ——
 * 确保它们能在 publish → bulk-import 往返中存活，
 * 使已发布用例永远不需要这条回退路径）。
 */
export function generateFallbackSteps(nameOrSlug: string): DerivedStep[] {
  const key = nameOrSlug.toLowerCase();

  if (/login|sign[\s_-]?in|auth/.test(key)) {
    const steps = [...LOGIN_STEPS];
    if (/dashboard/.test(key)) {
      steps.push({
        title: "Verify dashboard is visible",
        type: "assertion",
        instruction: "Check that the dashboard renders after a successful login.",
        expected: "Dashboard page is visible with its summary.",
      });
    } else if (/error|invalid|fail/.test(key)) {
      steps.push({
        title: "Verify error is shown",
        type: "assertion",
        instruction: "Check that an error message is shown and the user stays on login.",
        expected: "An error message is visible; URL remains on the login page.",
      });
    }
    return fallback(steps);
  }

  if (/dashboard/.test(key)) {
    return fallback([
      {
        title: "Log in",
        type: "action",
        instruction: "Sign in with a valid account.",
        expected: "User is authenticated.",
      },
      {
        title: "Open dashboard",
        type: "navigation",
        instruction: "Navigate to the dashboard.",
        expected: "Dashboard page loads.",
      },
      {
        title: "Verify dashboard summary",
        type: "assertion",
        instruction: "Check that the dashboard summary cards are rendered.",
        expected: "Dashboard summary is visible.",
      },
    ]);
  }

  if (/product|item|catalog/.test(key)) {
    const steps: FallbackSpec[] = [
      {
        title: "Log in",
        type: "action",
        instruction: "Sign in with a valid account.",
        expected: "User is authenticated.",
      },
      {
        title: "Open products page",
        type: "navigation",
        instruction: "Navigate to the products list.",
        expected: "Products page is visible.",
      },
    ];
    if (/create|add|new|form/.test(key)) {
      steps.push(
        {
          title: "Fill product form",
          type: "action",
          instruction: "Fill the required fields in the product form and submit.",
          expected: "The form is submitted.",
        },
        {
          title: "Verify return to list",
          type: "assertion",
          instruction: "Check that the app returns to the products list with the new product.",
          expected: "Products list is shown and includes the created product.",
        },
      );
    } else {
      steps.push({
        title: "Verify products loaded",
        type: "assertion",
        instruction: "Check that the products list is rendered.",
        expected: "Products list is visible.",
      });
    }
    return fallback(steps);
  }

  if (/search|filter|query/.test(key)) {
    return fallback([
      {
        title: "Open the page",
        type: "navigation",
        instruction: "Navigate to the page that has the search input.",
        expected: "The page and its search input are visible.",
      },
      {
        title: "Enter a search keyword",
        type: "action",
        instruction: "Type a keyword into the search input.",
        expected: "The keyword is entered.",
      },
      {
        title: "Verify results",
        type: "assertion",
        instruction: "Check that the results (or empty state) match the keyword.",
        expected: /no[\s_-]?match|empty/.test(key)
          ? "An empty state is shown."
          : "Matching results are shown.",
      },
    ]);
  }

  // 通用场景。
  return fallback([
    {
      title: "Open the application",
      type: "navigation",
      instruction: "Open the application under test.",
      expected: "The application is reachable.",
    },
    {
      title: "Execute the scenario",
      type: "action",
      instruction: "Perform the actions this test case describes.",
      expected: "The scenario runs without error.",
    },
    {
      title: "Verify expected result",
      type: "assertion",
      instruction: "Check the expected outcome of the scenario.",
      expected: "The expected result is observed.",
    },
  ]);
}

// ---------------------------------------------------------------------------
// 时长格式化
// ---------------------------------------------------------------------------

/** 运行/步骤耗时的紧凑时长标签：`850ms`、`4.2s`、`2m 5s`。 */
export function formatDuration(ms: number | null | undefined): string {
  if (ms == null) return "—";
  if (ms < 1000) return `${ms.toString()}ms`;
  const s = ms / 1000;
  if (s < 60) return `${s.toFixed(1)}s`;
  const m = Math.floor(s / 60);
  return `${m.toString()}m ${Math.round(s % 60).toString()}s`;
}
