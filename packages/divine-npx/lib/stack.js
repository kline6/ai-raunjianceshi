"use strict";

const fs = require("node:fs");
const net = require("node:net");
const path = require("node:path");
const { spawn, execFileSync } = require("node:child_process");

const {
  projectDirs,
  ensureProjectDirs,
  loadOrCreateCredentials,
  saveCredentials,
  loadConfig,
  saveConfig,
  dbUrl,
} = require("./project.js");
const { ensureApiKey } = require("./api-key.js");

const pkg = require("../package.json");

function isFree(port) {
  return new Promise((resolve) => {
    const srv = net.createServer();
    srv.once("error", () => resolve(false));
    srv.listen(port, "127.0.0.1", () => srv.close(() => resolve(true)));
  });
}

// No silent fallback to preferred+1: the IDE MCP config and the user's muscle
// memory both point at ONE port — booting somewhere else just hides the problem.
async function pickPort(preferred = 4000) {
  if (await isFree(preferred)) return preferred;
  throw new Error(
    `Port ${preferred} is already in use.\n` +
      `Stop the app using it first, then run again.\n` +
      `(Another Divine project? Run "divine down" in that project.)\n` +
      `Or pick a different port: divine up --port ${preferred + 1}`,
  );
}

// One env for API + supervisor: both MUST point at the same sqlite/artifacts
// (the runner honors the unprefixed DIVINE_DATABASE_URL / DIVINE_ARTIFACTS_* aliases).
function buildEnv(cwd, { port, webDist, creds }) {
  const dirs = projectDirs(cwd);
  return {
    ...process.env,
    // stdout is redirected to .divine/logs/*.log; without this Python
    // block-buffers and log lines are delayed or lost on SIGTERM.
    PYTHONUNBUFFERED: "1",
    DIVINE_MODE: "local",
    DIVINE_DATABASE_URL: dbUrl(cwd),
    DIVINE_ARTIFACTS_BACKEND: "local",
    DIVINE_ARTIFACTS_DIR: dirs.artifacts,
    DIVINE_WEB_DIST: webDist,
    DIVINE_OTEL_DISABLED: "1",
    DIVINE_SUPERADMIN_EMAIL: creds.email,
    DIVINE_SUPERADMIN_PASSWORD: creds.password,
    DIVINE_ENCRYPTION_KEY: creds.encryptionKey,
    DIVINE_AUTH_SECRET: creds.authSecret,
    DIVINE_API_URL: `http://127.0.0.1:${port}`,
  };
}

function isAlive(pid) {
  try {
    process.kill(pid, 0);
    return true;
  } catch {
    return false;
  }
}

async function spawnLogged(cmd, args, { env, logFile }) {
  const out = fs.openSync(logFile, "a");
  const base = { env, stdio: ["ignore", out, out], windowsHide: true };
  // detached:true is what keeps the stack alive once the launcher exits — an
  // attached child dies with the npx console on Windows, which surfaced as
  // `divine up` succeeding and `divine status` immediately reporting "Not
  // responding". It can still be refused with AssignProcessToJobObject (87)
  // when the parent already sits in a no-breakaway job (VS Code terminal, CI),
  // so fall back to attached rather than not starting at all. The refusal
  // arrives as a sync throw on some hosts and an async 'error' event on others;
  // awaiting 'spawn' covers both and keeps the returned pid the real one.
  const attempt = (detached) =>
    new Promise((resolve, reject) => {
      const child = spawn(cmd, args, { ...base, detached });
      child.once("spawn", () => resolve(child));
      child.once("error", reject);
    });
  try {
    let child;
    try {
      child = await attempt(true);
    } catch {
      child = await attempt(false);
    }
    child.unref();
    return child.pid;
  } finally {
    // Both attempts can fail (a missing interpreter, say) — without the finally
    // the log fd leaks out of every failed boot.
    fs.closeSync(out);
  }
}

function tailFile(file, lines = 15) {
  try {
    const content = fs.readFileSync(file, "utf8").trimEnd().split("\n");
    return content.slice(-lines).join("\n");
  } catch {
    return "(no log file yet)";
  }
}

// 60s: slow disks + antivirus scans on first boot blow past 30s regularly.
async function waitHealthy(base, timeoutMs = 60_000, logFile = null) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(base + "/health");
      if (res.ok) return;
    } catch {
      // not up yet
    }
    await new Promise((r) => setTimeout(r, 500));
  }
  const tail = logFile ? `\n\nLast lines of ${logFile}:\n${tailFile(logFile)}` : "";
  throw new Error(`API not healthy after ${timeoutMs / 1000}s.${tail}`);
}

async function isHealthy(base) {
  try {
    const res = await fetch(base + "/health", { signal: AbortSignal.timeout(2000) });
    return res.ok;
  } catch {
    return false;
  }
}

// A spawned Python process may still fail to import or acquire the singleton
// lock. Wait for this launch's marker, never one left by an earlier process.
async function startSupervisor(python, env, dirs) {
  const token = require("node:crypto").randomBytes(16).toString("hex");
  const ready = path.join(dirs.root, "supervisor-" + token + ".ready");
  const logFile = path.join(dirs.logs, "supervisor.log");
  const pid = await spawnLogged(python, ["-m", "divine_runner.local_supervisor"], {
    env: { ...env, DIVINE_DATA_DIR: dirs.root, DIVINE_SUPERVISOR_READY_TOKEN: token },
    logFile,
  });
  try {
    const deadline = Date.now() + 60_000;
    while (Date.now() < deadline && isAlive(pid)) {
      if (fs.existsSync(ready)) return pid;
      await new Promise((resolve) => setTimeout(resolve, 200));
    }
    if (isAlive(pid)) process.kill(pid, "SIGTERM");
    throw new Error("Local runner failed to start. Check " + logFile);
  } finally {
    fs.rmSync(ready, { force: true });
  }
}

async function up(cwd, { webDist, python, port: preferred }) {
  const dirs = ensureProjectDirs(cwd);
  const config = loadConfig(dirs.config);

  if (fs.existsSync(dirs.pids)) {
    const prev = JSON.parse(fs.readFileSync(dirs.pids, "utf8"));
    // PID alone lies after a reboot (PIDs get reused) — the health probe decides.
    if (isAlive(prev.api) && (await isHealthy(`http://127.0.0.1:${prev.port}`))) {
      if (prev.version && prev.version !== pkg.version) {
        console.log(
          `Detected version bump (${prev.version} -> ${pkg.version}). Recycling running stack...`,
        );
        down(cwd);
        await new Promise((resolve) => setTimeout(resolve, 500));
      } else if (!isAlive(prev.supervisor)) {
        const creds = loadOrCreateCredentials(dirs.credentials);
        const env = buildEnv(cwd, { port: prev.port, webDist, creds });
        const supervisor = await startSupervisor(python, env, dirs);
        const recovered = { ...prev, supervisor };
        fs.writeFileSync(dirs.pids, JSON.stringify(recovered, null, 2) + "\n");
        console.log("Local runner restarted. API still running: http://127.0.0.1:" + prev.port);
        return recovered;
      } else {
        console.log(`Already running: http://127.0.0.1:${prev.port}`);
        return prev;
      }
    }
    if (fs.existsSync(dirs.pids)) {
      // Do not lose the only process handles if the API is unavailable but
      // the supervisor still owns the database lock.
      if (isAlive(prev.api) || isAlive(prev.supervisor)) {
        throw new Error('API unavailable but local processes remain. Run "divine down" then "divine up".');
      }
      fs.rmSync(dirs.pids, { force: true });
    }
  }

  // Priority: explicit --port > port this project used before > 4000.
  const port = await pickPort(preferred || config.port || 4000);
  const creds = loadOrCreateCredentials(dirs.credentials);
  const env = buildEnv(cwd, { port, webDist, creds });
  const base = `http://127.0.0.1:${port}`;

  // Schema first (idempotent) — the API lifespan queries users during superadmin bootstrap.
  execFileSync(python, ["-m", "divine_db.bootstrap"], { env, stdio: "inherit" });

  // Verified: create_app(settings=None) is a sync zero-arg-callable factory, so --factory works.
  const api = await spawnLogged(
    python,
    [
      "-m", "uvicorn", "divine_api.main:create_app", "--factory",
      "--host", "127.0.0.1", // trust boundary: NEVER 0.0.0.0
      "--port", String(port),
    ],
    { env, logFile: path.join(dirs.logs, "api.log") },
  );

  let supervisor;
  try {
    await waitHealthy(base, 60_000, path.join(dirs.logs, "api.log"));
    creds.apiKey = await ensureApiKey(base, creds);
    saveCredentials(dirs.credentials, creds);
    supervisor = await startSupervisor(python, env, dirs);
  } catch (err) {
    if (isAlive(api)) process.kill(api, "SIGTERM");
    throw err;
  }

  const state = { api, supervisor, port, version: pkg.version };
  fs.writeFileSync(dirs.pids, JSON.stringify(state, null, 2) + "\n");
  saveConfig(dirs.config, { ...config, port });
  console.log(`Divine local up: ${base}`);
  return state;
}

// For `divine status`: never boots anything, just reports.
async function status(cwd) {
  const dirs = projectDirs(cwd);
  if (!fs.existsSync(dirs.credentials)) {
    return { state: "not-onboarded" };
  }
  if (!fs.existsSync(dirs.pids)) {
    return { state: "stopped" };
  }
  const pids = JSON.parse(fs.readFileSync(dirs.pids, "utf8"));
  const url = `http://127.0.0.1:${pids.port}`;
  const healthy = isAlive(pids.api) && (await isHealthy(url));
  if (!healthy) return { ...pids, url, state: "stale" };
  return { ...pids, url, state: isAlive(pids.supervisor) ? "running" : "runner-stopped" };
}

function down(cwd) {
  const dirs = projectDirs(cwd);
  if (!fs.existsSync(dirs.pids)) {
    console.log("Not running (no .divine/pids.json).");
    return false;
  }
  const pids = JSON.parse(fs.readFileSync(dirs.pids, "utf8"));
  for (const pid of [pids.supervisor, pids.api]) {
    if (pid && isAlive(pid)) {
      try {
        process.kill(pid, "SIGTERM");
      } catch {
        // died between check and kill — ignore
      }
    }
  }
  fs.rmSync(dirs.pids);
  console.log("Divine local stopped.");
  return true;
}

module.exports = { pickPort, isFree, buildEnv, up, down, status, isAlive, isHealthy, waitHealthy };
