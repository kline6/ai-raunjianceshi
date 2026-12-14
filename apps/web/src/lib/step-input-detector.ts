export type DetectedInputType = "text" | "password" | "select" | "upload" | "url" | "captcha";

export interface DetectedInputStep {
  stepId: string;
  order: number;
  type: DetectedInputType;
  label: string;
  selector: string;
  currentValue: string;
  files?: string[];
  isPassword?: boolean;
  isManual?: boolean;
  originalAction: string;
  originalCode: string | null;
}

export interface StepLike {
  id: string;
  order: number;
  action: string;
  expected?: string;
  code: string | null;
  mcp_provider?: string;
  target_kind?: string;
}

/**
 * 判断选择器或动作文本是否指向敏感的密码/凭证字段。
 */
function isPasswordField(selector: string, action: string): boolean {
  const s = selector.toLowerCase();
  const a = action.toLowerCase();
  return (
    s.includes("password") ||
    s.includes("passwd") ||
    s.includes("pass") ||
    s.includes("pwd") ||
    a.includes("password") ||
    a.includes("密码")
  );
}

/**
 * 清洗目标元素字符串，得到对用户友好的标签。
 */
function cleanLabel(target: string, fallback: string): string {
  if (!target) return fallback;
  return target.length > 35 ? `${target.slice(0, 32)}...` : target;
}

/**
 * 从步骤代码或动作描述中识别输入步骤。
 */
export function detectInputSteps(steps: StepLike[]): DetectedInputStep[] {
  const detected: DetectedInputStep[] = [];

  for (const step of steps) {
    let parsedCode: { tool?: string; action?: string; arguments?: Record<string, unknown> } | null = null;
    if (step.code) {
      try {
        parsedCode = JSON.parse(step.code);
      } catch {
        parsedCode = null;
      }
    }

    if (parsedCode) {
      const tool = String(parsedCode.tool || parsedCode.action || "").toLowerCase();
      const args = parsedCode.arguments || {};
      const target = String(args.target || args.selector || args.element || "");

      // 1. 文件上传
      const isUploadTool =
        tool === "browser_upload_file" ||
        tool === "browser.upload_file" ||
        tool === "browser_file_upload" ||
        tool === "browser.file_upload" ||
        (tool === "browser_type" && (args.file || args.files || args.paths || args.path) && !args.text);

      if (isUploadTool) {
        const files: string[] = [];
        if (Array.isArray(args.files)) {
          files.push(...args.files.map(String));
        } else if (Array.isArray(args.paths)) {
          files.push(...args.paths.map(String));
        } else if (args.file) {
          files.push(String(args.file));
        } else if (args.path) {
          files.push(String(args.path));
        }

        detected.push({
          stepId: step.id,
          order: step.order,
          type: "upload",
          label: cleanLabel(target, "File Upload"),
          selector: target,
          currentValue: files.join(", "),
          files,
          isManual: false,
          originalAction: step.action,
          originalCode: step.code,
        });
        continue;
      }

      // 2. 文本 / 密码类型
      if (tool === "browser_type" || tool === "browser.type") {
        const textVal = args.text !== undefined ? String(args.text) : args.value !== undefined ? String(args.value) : "";
        const isPass = isPasswordField(target, step.action);

        detected.push({
          stepId: step.id,
          order: step.order,
          type: isPass ? "password" : "text",
          isPassword: isPass,
          label: cleanLabel(target, isPass ? "Password Field" : "Input Field"),
          selector: target,
          currentValue: textVal,
          isManual: false,
          originalAction: step.action,
          originalCode: step.code,
        });
        continue;
      }

      // 3. 下拉 / 选择项
      if (
        tool === "browser_select_option" ||
        tool === "browser.select_option" ||
        tool === "browser_select" ||
        tool === "browser.select"
      ) {
        let selectVal = "";
        if (Array.isArray(args.values) && args.values.length > 0) {
          selectVal = String(args.values[0]);
        } else if (args.value !== undefined) {
          selectVal = String(args.value);
        } else if (args.option !== undefined) {
          selectVal = String(args.option);
        }

        detected.push({
          stepId: step.id,
          order: step.order,
          type: "select",
          label: cleanLabel(target, "Dropdown Select"),
          selector: target,
          currentValue: selectVal,
          isManual: false,
          originalAction: step.action,
          originalCode: step.code,
        });
        continue;
      }

      // 4. URL 跳转
      if (tool === "browser_navigate" || tool === "browser.navigate") {
        const urlVal = String(args.url || "");
        detected.push({
          stepId: step.id,
          order: step.order,
          type: "url",
          label: "Page Navigation",
          selector: "URL",
          currentValue: urlVal,
          isManual: false,
          originalAction: step.action,
          originalCode: step.code,
        });
        continue;
      }

      // 5. 验证码求解
      if (
        tool === "browser_solve_captcha" ||
        tool === "browser.solve_captcha" ||
        tool === "solve_captcha"
      ) {
        const inputSel = String(args.input_selector || args.target || args.selector || "#captcha");
        const val = String(args.value || args.text || args.captcha_type || "auto");
        detected.push({
          stepId: step.id,
          order: step.order,
          type: "captcha",
          label: cleanLabel(inputSel, "CAPTCHA Input"),
          selector: inputSel,
          currentValue: val,
          isManual: false,
          originalAction: step.action,
          originalCode: step.code,
        });
        continue;
      }
    }

    // 第二层：针对手动步骤或纯代码，对 step.action 做启发式判断
    const action = step.action.trim();
    if (!action) continue;

    // Type / Enter / Fill 启发式
    const typeMatch = action.match(
      /(?:type|enter|input|fill)\s+["']?([^"']+)["']?\s+(?:into|in|to)\s+(.+)/i,
    );
    if (typeMatch && typeMatch[1] && typeMatch[2]) {
      const textVal = typeMatch[1].trim();
      const target = typeMatch[2].trim();
      const isPass = isPasswordField(target, action);

      detected.push({
        stepId: step.id,
        order: step.order,
        type: isPass ? "password" : "text",
        isPassword: isPass,
        label: cleanLabel(target, isPass ? "Password Field" : "Input Field"),
        selector: target,
        currentValue: textVal,
        isManual: true,
        originalAction: step.action,
        originalCode: step.code,
      });
      continue;
    }

    // Select 启发式
    const selectMatch = action.match(
      /(?:select|choose)\s+["']?([^"']+)["']?\s+(?:from|in)\s+(.+)/i,
    );
    if (selectMatch && selectMatch[1] && selectMatch[2]) {
      const selectVal = selectMatch[1].trim();
      const target = selectMatch[2].trim();

      detected.push({
        stepId: step.id,
        order: step.order,
        type: "select",
        label: cleanLabel(target, "Dropdown Select"),
        selector: target,
        currentValue: selectVal,
        isManual: true,
        originalAction: step.action,
        originalCode: step.code,
      });
      continue;
    }

    // Upload 启发式
    const uploadMatch = action.match(
      /(?:upload|attach)\s+(?:file\s+|files\s+)?["']?([^"']+)["']?\s+(?:to|into)\s+(.+)/i,
    );
    const genericUploadMatch =
      !uploadMatch &&
      action.match(/(?:upload|attach)\s+(?:multiple\s+)?(?:test\s+)?(?:files|documents|file|document)?/i);

    if (uploadMatch && uploadMatch[1] && uploadMatch[2]) {
      const fileVal = uploadMatch[1].trim();
      const target = uploadMatch[2].trim();

      detected.push({
        stepId: step.id,
        order: step.order,
        type: "upload",
        label: cleanLabel(target, "File Upload"),
        selector: target,
        currentValue: fileVal,
        files: [fileVal],
        isManual: true,
        originalAction: step.action,
        originalCode: step.code,
      });
      continue;
    } else if (genericUploadMatch) {
      detected.push({
        stepId: step.id,
        order: step.order,
        type: "upload",
        label: "File Upload",
        selector: "input[type='file']",
        currentValue: "",
        files: [],
        isManual: true,
        originalAction: step.action,
        originalCode: step.code,
      });
      continue;
    }

    // Navigate URL 启发式
    const navMatch = action.match(
      /(?:navigate|go|open|visit)\s+(?:to\s+)?(https?:\/\/[^\s]+)/i,
    );
    if (navMatch && navMatch[1]) {
      const urlVal = navMatch[1].trim();
      detected.push({
        stepId: step.id,
        order: step.order,
        type: "url",
        label: "Page Navigation",
        selector: "URL",
        currentValue: urlVal,
        isManual: true,
        originalAction: step.action,
        originalCode: step.code,
      });
      continue;
    }
  }

  return detected;
}

/**
 * 为 DDT 列推导干净、人可读的语义变量名。
 */
export function deriveSemanticVarName(
  item: DetectedInputStep,
  existingSchema: string[] = [],
): string {
  // 1. 若值已经是 {{var_name}}，沿用该 var_name
  const val = item.currentValue || "";
  const varMatch = val.match(/^\{\{([a-zA-Z0-9_.-]+)\}\}$/);
  if (varMatch && varMatch[1]) {
    return varMatch[1];
  }

  // 2. 按类型与标签/选择器归一化
  const label = (item.label || "").toLowerCase();
  const sel = (item.selector || "").toLowerCase();
  const act = (item.originalAction || "").toLowerCase();
  const combined = `${label} ${sel} ${act}`;

  if (item.type === "password" || combined.includes("pass") || combined.includes("密码")) {
    const match = existingSchema.find((k) => k.toLowerCase().includes("pass"));
    return match || "password";
  }
  if (combined.includes("user") || combined.includes("username") || combined.includes("用户")) {
    const match = existingSchema.find((k) => k.toLowerCase().includes("user"));
    return match || "username";
  }
  if (combined.includes("email") || combined.includes("e-mail")) {
    const match = existingSchema.find((k) => k.toLowerCase().includes("email"));
    return match || "email";
  }
  if (
    item.type === "url" ||
    combined.includes("url") ||
    combined.includes("link") ||
    combined.includes("domain")
  ) {
    return "base_url";
  }
  if (
    item.type === "upload" ||
    combined.includes("file") ||
    combined.includes("upload") ||
    combined.includes("文件") ||
    combined.includes("文档")
  ) {
    return "upload_file";
  }
  if (item.type === "captcha" || combined.includes("captcha")) {
    return "captcha_code";
  }

  // 3. 回退：若标签合理，取其清洗后的词
  const clean = label
    .replace(/[^a-zA-Z0-9_]/g, "_")
    .replace(/^_+|_+$/g, "")
    .toLowerCase();
  if (
    clean &&
    clean.length >= 3 &&
    clean.length <= 20 &&
    !clean.startsWith("input") &&
    !clean.startsWith("step")
  ) {
    return clean;
  }

  return `var_step_${item.order}`;
}

/**
 * 把更新后的输入值写回步骤，同时同步代码与动作。
 */
export function applyStepInputUpdate<T extends StepLike>(
  step: T,
  newValue: string,
  newFiles?: string[],
): T {
  let updatedCode = step.code;
  let updatedAction = step.action;
  let updatedExpected = step.expected;

  if (step.code) {
    try {
      const parsed = JSON.parse(step.code);
      const tool = String(parsed.tool || parsed.action || "").toLowerCase();
      parsed.arguments = parsed.arguments || {};

      const isUploadTool =
        tool === "browser_upload_file" ||
        tool === "browser.upload_file" ||
        tool === "browser_file_upload" ||
        tool === "browser.file_upload" ||
        (tool === "browser_type" &&
          (parsed.arguments.file || parsed.arguments.files || parsed.arguments.paths || parsed.arguments.path) &&
          !parsed.arguments.text);

      if (isUploadTool) {
        const filesToSet = newFiles && newFiles.length > 0 ? newFiles : newValue ? [newValue] : [];
        if (parsed.arguments.files || filesToSet.length > 1) {
          parsed.arguments.files = filesToSet;
          if (filesToSet.length > 0) parsed.arguments.file = filesToSet[0];
        } else {
          parsed.arguments.file = filesToSet[0] || "";
          parsed.arguments.files = filesToSet;
        }
        if (parsed.arguments.paths) {
          parsed.arguments.paths = filesToSet;
        }

        const target = parsed.arguments.target || parsed.arguments.selector || "file input";
        const fileNames = filesToSet.map((p) => p.split("/").pop() || p);

        if (fileNames.length > 1) {
          updatedAction = `Upload ${fileNames.length} files (${fileNames.join(", ")}) to ${target}`;
          updatedExpected = `${fileNames.length} files are attached`;
        } else if (fileNames.length === 1) {
          updatedAction = `Upload file '${fileNames[0]}' to ${target}`;
          updatedExpected = `File '${fileNames[0]}' is attached`;
        }
      } else if (tool === "browser_type" || tool === "browser.type") {
        const oldVal = String(parsed.arguments.text ?? parsed.arguments.value ?? "");
        parsed.arguments.text = newValue;
        if (parsed.arguments.value !== undefined) {
          parsed.arguments.value = newValue;
        }

        // 若 action 中包含 oldVal，则自动更新 action
        if (oldVal && updatedAction.includes(oldVal)) {
          updatedAction = updatedAction.replace(oldVal, newValue);
        }
      } else if (
        tool === "browser_select_option" ||
        tool === "browser.select_option" ||
        tool === "browser_select" ||
        tool === "browser.select"
      ) {
        let oldVal = "";
        if (Array.isArray(parsed.arguments.values) && parsed.arguments.values.length > 0) {
          oldVal = String(parsed.arguments.values[0]);
          parsed.arguments.values = [newValue];
        } else if (parsed.arguments.value !== undefined) {
          oldVal = String(parsed.arguments.value);
          parsed.arguments.value = newValue;
        } else {
          oldVal = String(parsed.arguments.option || "");
          parsed.arguments.option = newValue;
        }

        if (oldVal && updatedAction.includes(oldVal)) {
          updatedAction = updatedAction.replace(oldVal, newValue);
        }
      } else if (tool === "browser_navigate" || tool === "browser.navigate") {
        const oldUrl = String(parsed.arguments.url || "");
        parsed.arguments.url = newValue;
        if (oldUrl && updatedAction.includes(oldUrl)) {
          updatedAction = updatedAction.replace(oldUrl, newValue);
        }
      } else if (
        tool === "browser_solve_captcha" ||
        tool === "browser.solve_captcha" ||
        tool === "solve_captcha"
      ) {
        if (newValue.startsWith("{{") && newValue.endsWith("}}")) {
          parsed.arguments.value = newValue;
        } else if (["auto", "alphanumeric", "numeric", "math"].includes(newValue.toLowerCase())) {
          parsed.arguments.captcha_type = newValue.toLowerCase();
          delete parsed.arguments.value;
          delete parsed.arguments.text;
        } else {
          parsed.arguments.value = newValue;
        }
      }

      updatedCode = JSON.stringify(parsed, null, 2);
    } catch {
      // 代码解析失败时保留代码原样，只同步 action
    }
  } else {
    // 手动步骤：对 action 做启发式判断
    const oldTypeMatch = updatedAction.match(
      /((?:type|enter|input|fill)\s+["']?)([^"']+)(["']?\s+(?:into|in|to)\s+.+)/i,
    );
    if (oldTypeMatch) {
      updatedAction = `${oldTypeMatch[1]}${newValue}${oldTypeMatch[3]}`;
    }

    const oldSelectMatch = updatedAction.match(
      /((?:select|choose)\s+["']?)([^"']+)(["']?\s+(?:from|in)\s+.+)/i,
    );
    if (oldSelectMatch) {
      updatedAction = `${oldSelectMatch[1]}${newValue}${oldSelectMatch[3]}`;
    }

    const oldUploadMatch = updatedAction.match(
      /((?:upload|attach)\s+(?:file\s+)?["']?)([^"']+)(["']?\s+(?:to|into)\s+.+)/i,
    );
    if (oldUploadMatch) {
      const fileNames = (newFiles && newFiles.length > 0 ? newFiles : [newValue]).map(
        (p) => p.split("/").pop() || p,
      );
      updatedAction = `${oldUploadMatch[1]}${fileNames.join(", ")}${oldUploadMatch[3]}`;
    }

    const oldNavMatch = updatedAction.match(
      /((?:navigate|go|open|visit)\s+(?:to\s+)?)(https?:\/\/[^\s]+)/i,
    );
    if (oldNavMatch) {
      updatedAction = `${oldNavMatch[1]}${newValue}`;
    }
  }

  return {
    ...step,
    code: updatedCode,
    action: updatedAction,
    expected: (updatedExpected ?? step.expected ?? "") as string,
  };
}
