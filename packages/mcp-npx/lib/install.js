"use strict";

/**
 * `divine-mcp install` — register the Divine MCP server into a supported
 * IDE agent's config. Each client is either a JSON config we merge into, or
 * that client's own registration verb; see lib/registrar.js for the registry.
 */

const creds = require("./creds.js");
const picker = require("./picker.js");
const theme = require("./theme.js");
const { findPython } = require("./python.js");
const registrar = require("./registrar.js");

const PKG = "@kline/divine-mcp";
const NPX_ARGS = ["-y", PKG];

// Client registry — supported targets, how each one is written, and its hint
const CLIENTS = {
  "claude-code": {
    kind: "file",
    label: "claude-code",
    hint: "writes ~/.claude.json or .mcp.json mcpServers",
    envOverride: "CLAUDE_CODE_CONFIG",
  },
  "claude-desktop": {
    kind: "file",
    label: "claude-desktop",
    hint: "writes claude_desktop_config.json in Claude support dir",
    envOverride: "CLAUDE_DESKTOP_CONFIG",
  },
  cursor: {
    kind: "file",
    label: "cursor",
    hint: "writes ~/.cursor/mcp.json",
    envOverride: "CURSOR_CONFIG",
  },
  windsurf: {
    kind: "file",
    label: "windsurf",
    hint: "writes ~/.codeium/windsurf/mcp_config.json",
    envOverride: "WINDSURF_CONFIG",
  },
  codex: {
    kind: "cli",
    label: "codex",
    hint: "delegates to `codex mcp add`",
  },
  "gemini-cli": {
    kind: "cli",
    label: "gemini-cli",
    hint: "delegates to `gemini mcp add`",
  },
  vscode: {
    kind: "cli",
    label: "vscode",
    hint: "delegates to `code --add-mcp` (GitHub Copilot in VS Code)",
  },
  "copilot-cli": {
    kind: "file",
    label: "copilot-cli",
    hint: "writes ~/.copilot/mcp-config.json (GitHub Copilot CLI)",
    envOverride: "COPILOT_CLI_CONFIG",
  },
  opencode: {
    kind: "file",
    label: "opencode",
    hint: "writes opencode.json",
    envOverride: "OPENCODE_CONFIG",
  },
  antigravity: {
    kind: "file",
    label: "antigravity",
    hint: "writes ~/.gemini/antigravity/mcp_config.json",
    envOverride: "ANTIGRAVITY_CONFIG",
  },
  "antigravity-cli": {
    kind: "file",
    label: "antigravity-cli",
    hint: "writes ~/.gemini/config/mcp_config.json",
    envOverride: "ANTIGRAVITY_CLI_CONFIG",
  },
  "antigravity-desktop": {
    kind: "file",
    label: "antigravity-desktop",
    hint: "writes Antigravity Desktop mcp_config.json",
    envOverride: "ANTIGRAVITY_DESKTOP_CONFIG",
  },
  hermes: {
    kind: "cli",
    label: "hermes",
    hint: "delegates to `hermes mcp add` (~/.hermes/config.yaml)",
  },
  openclaw: {
    kind: "file",
    label: "openclaw",
    hint: "writes openclaw.json under mcp.servers",
    envOverride: "OPENCLAW_CONFIG",
  },
  zed: {
    kind: "file",
    label: "zed",
    hint: "writes Zed context_servers",
  },
  omp: {
    kind: "snippet",
    label: "omp",
    hint: "print portable snippet only",
  },
  "generic-json": {
    kind: "snippet",
    label: "generic-json",
    hint: "print snippet only, no file changes",
  },
};

const CLIENT_ORDER = Object.keys(CLIENTS);

// --- JSON entry shape preview helper -------------------------------------

function serverSpec(client, env) {
  if (client === "opencode") {
    const entry = {
      type: "local",
      command: ["npx", ...NPX_ARGS],
      environment: env,
      enabled: true,
    };
    return { entry, snippet: { mcp: { divine: entry } } };
  }
  if (client === "openclaw") {
    const entry = { command: "npx", args: NPX_ARGS, env, transport: "stdio" };
    return {
      entry,
      snippet: { mcp: { servers: { divine: entry } } },
    };
  }
  const entry = { command: "npx", args: NPX_ARGS, env };
  return { entry, snippet: { mcpServers: { divine: entry } } };
}

// --- install one client ---------------------------------------------------

function installClient(clientId, { name = "divine", scope, env = {}, print, dryRun, force, config, cwd } = {}) {
  const client = CLIENTS[clientId];
  if (!client) throw new Error(`unknown client: ${clientId}`);

  if (client.kind === "snippet") {
    const { snippet } = serverSpec(clientId, env);
    process.stdout.write(`${JSON.stringify(snippet, null, 2)}\n`);
    return;
  }

  const { entry } = serverSpec(clientId, env);
  const payload =
    clientId === "vscode" ? { name, command: "npx", args: NPX_ARGS, env } : entry;

  registrar.apply(clientId, {
    name,
    entry: payload,
    scope: scope === "project" ? "project" : "user",
    config,
    cwd,
    force,
    dryRun,
    print,
  });
}

// --- doctor ---------------------------------------------------------------

function doctor(only) {
  process.stdout.write("MCP doctor\n──────────\n");

  const py = findPython();
  process.stdout.write(
    py
      ? `[ok] Python ${py.version} on PATH (${py.cmd})\n`
      : "[warn] Python >= 3.11 not found on PATH (set DIVINE_PYTHON)\n",
  );

  const saved = creds.loadCreds();
  process.stdout.write(
    saved
      ? `[ok] Credentials saved at ${creds.credsPath()}\n`
      : "[warn] No saved credentials — run `divine-mcp login`\n",
  );

  for (const row of registrar.describe()) {
    if (only && row.id !== only) continue;
    const mark = row.state === "registered" || row.state === "cli-found" ? "[ok]  " : "[info]";
    process.stdout.write(`${mark} ${row.id}: ${row.state} (${row.where})\n`);
  }
}

// --- interactive orchestration -------------------------------------------

async function runInteractive(opts) {
  process.stdout.write(theme.banner() + "\n\n");

  const py = findPython();
  const saved = creds.loadCreds();
  process.stdout.write(
    theme.step(
      "install — preflight",
      [
        py
          ? `[ok]   Python interpreter: ${py.cmd} (${py.version})`
          : "[fail] Python >= 3.11 not found on PATH",
        saved
          ? "[ok]   Credentials saved (reused automatically)"
          : "[info] No saved credentials — you'll be asked once",
      ],
      { color: py ? theme.accent : theme.amber },
    ) + "\n",
  );

  if (!py) {
    throw new Error(
      "Python >= 3.11 is required to run the server. Install from https://python.org, then retry.",
    );
  }

  const resolved = await interactiveLogin(opts);
  const env = {
    DIVINE_API_URL: resolved.apiUrl,
    DIVINE_API_KEY: resolved.apiKey,
  };
  if (resolved.warn) {
    process.stderr.write(
      "[warn] Using placeholder credentials — edit the config or run `divine-mcp login`.\n",
    );
  }

  const items = CLIENT_ORDER.map((id) => ({
    value: id,
    label: CLIENTS[id].label,
    hint: CLIENTS[id].hint,
  }));
  const clientIds = await picker.multiselect("Pick the MCP client(s) to install into:", items);

  for (const clientId of clientIds) {
    installClient(clientId, { ...opts, env });
  }
}

async function interactiveLogin(opts, streams = {}) {
  if (opts.apiUrl && opts.apiKey) {
    return { apiUrl: opts.apiUrl, apiKey: opts.apiKey, warn: false };
  }
  if (process.env.DIVINE_API_URL && process.env.DIVINE_API_KEY) {
    return {
      apiUrl: process.env.DIVINE_API_URL,
      apiKey: process.env.DIVINE_API_KEY,
      warn: false,
    };
  }

  const saved = creds.loadCreds();

  let wantLogin;
  for (;;) {
    try {
      wantLogin = await picker.confirm("Set up Divine login now?", { default: "yes" }, streams);
    } catch (err) {
      if (err.code !== "BACK") throw err;
      continue;
    }
    if (!wantLogin) return { ...creds.PLACEHOLDER, warn: true };

    if (!saved) break;

    let useExisting;
    try {
      useExisting = await picker.confirm(
        `Saved credentials found (${saved.apiUrl}) — use them?`,
        { default: "yes" },
        streams,
      );
    } catch (err) {
      if (err.code === "BACK") continue;
      throw err;
    }
    if (useExisting) return { ...saved, warn: false };
    break;
  }

  const entered = await creds.promptCreds(saved || {});
  if (!entered) {
    throw new Error("login cancelled — both URL and key are required.");
  }
  creds.saveCreds(entered);
  process.stdout.write(`Saved credentials to ${creds.credsPath()} (chmod 600).\n\n`);
  return { ...entered, warn: false };
}

// --- arg parsing + entrypoints -------------------------------------------

function parseArgs(argv) {
  const out = {
    client: null,
    name: "divine",
    scope: "global",
    print: false,
    dryRun: false,
    force: false,
    apiUrl: undefined,
    apiKey: undefined,
    config: undefined,
  };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    switch (a) {
      case "--client":
        out.client = argv[++i];
        break;
      case "--name":
        out.name = argv[++i];
        break;
      case "--scope":
        out.scope = argv[++i];
        break;
      case "--config":
        out.config = argv[++i];
        break;
      case "--api-url":
        out.apiUrl = argv[++i];
        break;
      case "--api-key":
        out.apiKey = argv[++i];
        break;
      case "--print":
        out.print = true;
        break;
      case "--dry-run":
        out.dryRun = true;
        break;
      case "--force":
        out.force = true;
        break;
      default:
        throw new Error(`unknown flag: ${a}`);
    }
  }
  return out;
}

async function handleInstall(argv) {
  const opts = parseArgs(argv);
  if (!opts.client) {
    return runInteractive(opts);
  }
  if (!CLIENTS[opts.client]) {
    throw new Error(
      `unknown --client '${opts.client}'. Choose from: ${CLIENT_ORDER.join(", ")}`,
    );
  }
  const resolved = await creds.resolveCreds(opts);
  if (resolved.warn) {
    process.stderr.write(
      "[warn] No credentials — writing placeholders. Run `divine-mcp login` or pass --api-url/--api-key.\n",
    );
  }
  const env = {
    DIVINE_API_URL: resolved.apiUrl,
    DIVINE_API_KEY: resolved.apiKey,
  };
  installClient(opts.client, { ...opts, env });
}

async function handleLogin() {
  if (!process.stdin.isTTY) {
    throw new Error(
      "login needs a TTY. Non-interactive? Pass --api-url/--api-key to install, or set DIVINE_API_URL/KEY.",
    );
  }
  const existing = creds.loadCreds() || {};
  const entered = creds.promptCreds(existing);
  if (!entered) {
    throw new Error("login cancelled — both URL and key are required.");
  }
  const p = creds.saveCreds(entered);
  process.stdout.write(`Saved credentials to ${p} (chmod 600).\n`);
}

function handleDoctor(argv) {
  const opts = parseArgs(argv);
  doctor(opts.client || null);
}

module.exports = {
  CLIENTS,
  CLIENT_ORDER,
  serverSpec,
  installClient,
  interactiveLogin,
  parseArgs,
  handleInstall,
  handleLogin,
  handleDoctor,
};
