"use strict";

/**
 * Local MCP client registration — resolves each client's config file (or its
 * own CLI verb), merges the Divine server entry and writes it back atomically.
 *
 * This replaces the previous external `kurir` helper: the registry below is the
 * whole contract, so `npm install` needs no extra binary and the behaviour is
 * testable offline.
 */

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { spawnSync } = require("node:child_process");

const HOME = os.homedir();

function configHome() {
  if (process.env.XDG_CONFIG_HOME) return process.env.XDG_CONFIG_HOME;
  if (process.platform === "win32") {
    return process.env.APPDATA || path.join(HOME, "AppData", "Roaming");
  }
  if (process.platform === "darwin") {
    return path.join(HOME, "Library", "Application Support");
  }
  return path.join(HOME, ".config");
}

function dot(home, ...parts) {
  return path.join(HOME, ...parts);
}

/**
 * Client registry.
 *   env      — variable that overrides the config path (tests use this)
 *   file()   — default config path
 *   shape    — ["mcpServers"] | ["mcp","servers"] | ["mcp"] | "zed"
 *   cli      — client ships its own registration verb; argv instead of a file
 */
const TARGETS = {
  "claude-code": {
    env: "CLAUDE_CODE_CONFIG",
    shape: ["mcpServers"],
    file: ({ scope, cwd }) =>
      scope === "project"
        ? path.join(cwd || process.cwd(), ".mcp.json")
        : dot(HOME, ".claude.json"),
  },
  "claude-desktop": {
    env: "CLAUDE_DESKTOP_CONFIG",
    shape: ["mcpServers"],
    file: () => path.join(configHome(), "Claude", "claude_desktop_config.json"),
  },
  cursor: {
    env: "CURSOR_CONFIG",
    shape: ["mcpServers"],
    file: () => dot(HOME, ".cursor", "mcp.json"),
  },
  windsurf: {
    env: "WINDSURF_CONFIG",
    shape: ["mcpServers"],
    file: () => dot(HOME, ".codeium", "windsurf", "mcp_config.json"),
  },
  "copilot-cli": {
    env: "COPILOT_CLI_CONFIG",
    shape: ["mcpServers"],
    file: () => dot(HOME, ".copilot", "mcp-config.json"),
  },
  antigravity: {
    env: "ANTIGRAVITY_CONFIG",
    shape: ["mcpServers"],
    file: () => dot(HOME, ".gemini", "antigravity", "mcp_config.json"),
  },
  "antigravity-cli": {
    env: "ANTIGRAVITY_CLI_CONFIG",
    shape: ["mcpServers"],
    file: () => dot(HOME, ".gemini", "config", "mcp_config.json"),
  },
  "antigravity-desktop": {
    env: "ANTIGRAVITY_DESKTOP_CONFIG",
    shape: ["mcpServers"],
    file: () => path.join(configHome(), "Antigravity", "mcp_config.json"),
  },
  openclaw: {
    env: "OPENCLAW_CONFIG",
    shape: ["mcp", "servers"],
    file: () => dot(HOME, ".openclaw", "openclaw.json"),
  },
  opencode: {
    env: "OPENCODE_CONFIG",
    shape: ["mcp"],
    file: () => path.join(configHome(), "opencode", "opencode.json"),
  },
  zed: {
    env: "ZED_CONFIG",
    shape: "zed",
    file: () => path.join(configHome(), "zed", "settings.json"),
  },
  codex: { cli: "codex", argv: (name) => ["mcp", "add", name, "--", "npx", "-y", "@kline/divine-mcp"] },
  "gemini-cli": {
    cli: "gemini",
    argv: (name) => ["mcp", "add", name, "npx", "-y", "@kline/divine-mcp", "--scope", "user"],
  },
  vscode: { cli: "code", argv: (_name, entry) => ["--add-mcp", JSON.stringify(entry)] },
  hermes: { cli: "hermes", argv: (name) => ["mcp", "add", name, "npx", "-y", "@kline/divine-mcp"] },
};

// --- helpers --------------------------------------------------------------

function readJson(file) {
  if (!fs.existsSync(file)) return {};
  const raw = fs.readFileSync(file, "utf8").trim();
  if (!raw) return {};
  try {
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? parsed : {};
  } catch (err) {
    throw new Error(`${file} is not valid JSON: ${err.message}`);
  }
}

function writeJson(file, data) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  if (fs.existsSync(file)) {
    fs.copyFileSync(file, `${file}.bak`);
  }
  const tmp = `${file}.${process.pid}.tmp`;
  fs.writeFileSync(tmp, `${JSON.stringify(data, null, 2)}\n`);
  fs.renameSync(tmp, file);
}

function sameJson(a, b) {
  return JSON.stringify(a) === JSON.stringify(b);
}

function requireCli(bin) {
  const probe = process.platform === "win32" ? "where" : "which";
  const res = spawnSync(probe, [bin], { encoding: "utf8" });
  if (res.status !== 0) {
    throw new Error(
      `'${bin}' is not on PATH — install that client's CLI, or register manually (see --print).`,
    );
  }
}

function zedEntry(entry) {
  return {
    source: "custom",
    command: {
      path: entry.command,
      args: entry.args,
      env: entry.env,
    },
  };
}

function container(data, shape) {
  if (shape === "zed") {
    if (!data.context_servers || typeof data.context_servers !== "object") {
      data.context_servers = {};
    }
    return { bag: data.context_servers };
  }
  let cursor = data;
  for (const key of shape) {
    if (!cursor[key] || typeof cursor[key] !== "object") cursor[key] = {};
    cursor = cursor[key];
  }
  return { bag: cursor };
}

// --- public API -----------------------------------------------------------

/**
 * Register one client.
 *
 * @returns {{ path?: string, changed: boolean }}
 */
function apply(clientId, { name, entry, scope, config, cwd, force, dryRun, print } = {}) {
  const target = TARGETS[clientId];
  if (!target) throw new Error(`unknown client: ${clientId}`);

  const spec = target.shape === "zed" ? zedEntry(entry) : entry;

  if (target.cli) {
    const argv = target.argv(name || "divine", target.shape === "zed" ? spec : entry);
    if (print || dryRun) {
      process.stdout.write(`${target.cli} ${argv.join(" ")}\n`);
      return { changed: false };
    }
    requireCli(target.cli);
    const res = spawnSync(target.cli, argv, { encoding: "utf8" });
    if (res.error) throw new Error(`${target.cli}: ${res.error.message}`);
    if (res.status !== 0) {
      throw new Error((res.stderr || res.stdout || `exit ${res.status}`).trim());
    }
    return { changed: true };
  }

  const file = config || (target.env && process.env[target.env]) || target.file({ scope, cwd });

  if (print) {
    process.stdout.write(
      `${JSON.stringify({ [target.shape === "zed" ? "context_servers" : target.shape.join(".")]: { [name || "divine"]: spec } }, null, 2)}\n`,
    );
    return { changed: false };
  }

  const data = readJson(file);
  const { bag } = container(data, target.shape);
  const key = name || "divine";
  const existing = bag[key];

  if (existing && sameJson(existing, spec)) {
    return { path: file, changed: false };
  }
  if (existing && !force) {
    throw new Error(
      `${clientId}: '${key}' is already registered in ${file} — re-run with --force to replace it.`,
    );
  }

  bag[key] = spec;
  if (dryRun) {
    process.stdout.write(`[dry-run] would write ${file}\n`);
    return { path: file, changed: false };
  }
  writeJson(file, data);
  process.stdout.write(`${clientId}: registered '${key}' in ${file}\n`);
  return { path: file, changed: true };
}

/** Human-readable inventory of every known client and its registration state. */
function describe(entryName = "divine") {
  const rows = [];
  for (const [id, target] of Object.entries(TARGETS)) {
    if (target.cli) {
      const probe = process.platform === "win32" ? "where" : "which";
      const ok = spawnSync(probe, [target.cli], { encoding: "utf8" }).status === 0;
      rows.push({ id, state: ok ? "cli-found" : "cli-missing", where: target.cli });
      continue;
    }
    const file = (target.env && process.env[target.env]) || target.file({});
    if (!fs.existsSync(file)) {
      rows.push({ id, state: "no-config", where: file });
      continue;
    }
    let registered = false;
    try {
      const { bag } = container(readJson(file), target.shape);
      registered = Boolean(bag[entryName]);
    } catch {
      rows.push({ id, state: "unreadable", where: file });
      continue;
    }
    rows.push({ id, state: registered ? "registered" : "config-only", where: file });
  }
  return rows;
}

module.exports = { TARGETS, apply, describe };
