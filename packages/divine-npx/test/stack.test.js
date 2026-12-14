"use strict";
const { test } = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const net = require("node:net");
const os = require("node:os");
const path = require("node:path");

const { pickPort, buildEnv, down, isAlive } = require("../lib/stack.js");
const { ensureProjectDirs } = require("../lib/project.js");

function tmp() {
  return fs.mkdtempSync(path.join(os.tmpdir(), "divine-stack-"));
}

test("pickPort fails loudly on an occupied port (no silent fallback)", async () => {
  const blocker = net.createServer();
  await new Promise((r) => blocker.listen(0, "127.0.0.1", r));
  const busy = blocker.address().port;
  try {
    await assert.rejects(() => pickPort(busy), new RegExp(`Port ${busy} is already in use`));
  } finally {
    blocker.close();
  }
});

test("pickPort returns the preferred port when free", async () => {
  const srv = net.createServer();
  await new Promise((r) => srv.listen(0, "127.0.0.1", r));
  const free = srv.address().port;
  await new Promise((r) => srv.close(r));
  assert.strictEqual(await pickPort(free), free);
});

test("buildEnv composes the full local env for both processes", () => {
  const cwd = tmp();
  const creds = {
    email: "admin@divine.local",
    password: "pw",
    encryptionKey: "a2V5",
    authSecret: "c2VjcmV0",
    apiKey: null,
  };
  const env = buildEnv(cwd, { port: 4321, webDist: "/cache/web", creds });
  assert.strictEqual(env.DIVINE_ENCRYPTION_KEY, "a2V5");
  // without this the API falls back to the published default in settings.py
  assert.strictEqual(env.DIVINE_AUTH_SECRET, "c2VjcmV0");
  assert.strictEqual(env.PYTHONUNBUFFERED, "1");
  assert.strictEqual(env.DIVINE_MODE, "local");
  assert.ok(env.DIVINE_DATABASE_URL.startsWith("sqlite+aiosqlite:///"));
  assert.strictEqual(env.DIVINE_ARTIFACTS_BACKEND, "local");
  assert.strictEqual(env.DIVINE_ARTIFACTS_DIR, path.join(cwd, ".divine", "artifacts"));
  assert.strictEqual(env.DIVINE_WEB_DIST, "/cache/web");
  assert.strictEqual(env.DIVINE_OTEL_DISABLED, "1");
  assert.strictEqual(env.DIVINE_SUPERADMIN_EMAIL, "admin@divine.local");
  assert.strictEqual(env.DIVINE_SUPERADMIN_PASSWORD, "pw");
  assert.strictEqual(env.DIVINE_API_URL, "http://127.0.0.1:4321");
});

test("down with stale pidfile cleans up and returns true", () => {
  const cwd = tmp();
  const dirs = ensureProjectDirs(cwd);
  fs.writeFileSync(dirs.pids, JSON.stringify({ api: 99999999, supervisor: 99999998, port: 4000 }));
  assert.strictEqual(down(cwd), true);
  assert.strictEqual(fs.existsSync(dirs.pids), false);
});

test("down without pidfile returns false", () => {
  assert.strictEqual(down(tmp()), false);
});

test("isAlive: own pid true, bogus pid false", () => {
  assert.strictEqual(isAlive(process.pid), true);
  assert.strictEqual(isAlive(99999999), false);
});

test("status reports not-onboarded / stopped / stale", async () => {
  const { status } = require("../lib/stack.js");
  const { saveCredentials } = require("../lib/project.js");
  const cwd = tmp();
  assert.strictEqual((await status(cwd)).state, "not-onboarded");

  const dirs = ensureProjectDirs(cwd);
  saveCredentials(dirs.credentials, { email: "a@b.c", password: "x", encryptionKey: "k", apiKey: null });
  assert.strictEqual((await status(cwd)).state, "stopped");

  // dead PID + nothing listening on the port → stale
  fs.writeFileSync(dirs.pids, JSON.stringify({ api: 99999999, supervisor: 99999999, port: 1 }));
  assert.strictEqual((await status(cwd)).state, "stale");
});

test("a healthy API cannot hide a stopped local supervisor", async () => {
  const { createServer } = require("node:http");
  const { status, up } = require("../lib/stack.js");
  const { saveCredentials } = require("../lib/project.js");
  const cwd = tmp();
  const dirs = ensureProjectDirs(cwd);
  saveCredentials(dirs.credentials, { email: "qa@example.org", password: "x", encryptionKey: "k", authSecret: "a" });
  const srv = createServer((_req, res) => res.end("ok"));
  await new Promise((resolve) => srv.listen(0, "127.0.0.1", resolve));
  try {
    const pids = { api: process.pid, supervisor: 99999999, port: srv.address().port };
    fs.writeFileSync(dirs.pids, JSON.stringify(pids));
    assert.strictEqual((await status(cwd)).state, "runner-stopped");
    // up must try to restore the supervisor, not just say "Already running".
    await assert.rejects(up(cwd, { python: path.join(cwd, "absent-python"), webDist: cwd }), /ENOENT/);
    assert.deepStrictEqual(JSON.parse(fs.readFileSync(dirs.pids, "utf8")), pids);
    assert.ok(isAlive(pids.api));
  } finally {
    srv.closeAllConnections();
    srv.close();
  }
});

test("up does not orphan a running supervisor when the API is gone", async () => {
  const { up } = require("../lib/stack.js");
  const cwd = tmp();
  const dirs = ensureProjectDirs(cwd);
  const pids = { api: 99999999, supervisor: process.pid, port: 4000 };
  fs.writeFileSync(dirs.pids, JSON.stringify(pids));
  await assert.rejects(up(cwd, { python: "absent-python", webDist: cwd }), /divine down/);
  assert.deepStrictEqual(JSON.parse(fs.readFileSync(dirs.pids, "utf8")), pids);
});
