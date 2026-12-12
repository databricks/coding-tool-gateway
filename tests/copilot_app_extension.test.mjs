import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { appendFileSync, copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import http from "node:http";
import { tmpdir } from "node:os";
import { dirname, join, join as joinPath } from "node:path";
import { test as nodeTest } from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

import { RESTART_HINT } from "../src/ucode/agents/desktop/copilot_app_plugin/app-restart.mjs";
import { DEBUG_LOG_FILE } from "../src/ucode/agents/desktop/copilot_app_plugin/app-debug.mjs";
import { LOCK_FILE } from "../src/ucode/agents/desktop/copilot_app_plugin/app-rows.mjs";
import { RUNTIME_STATE_FILE } from "../src/ucode/agents/desktop/copilot_app_plugin/app-runtime.mjs";
import { SESSIONS_FILE } from "../src/ucode/agents/desktop/copilot_app_plugin/app-seat-redirect.mjs";
import { FakeApp } from "./copilot_app_fake.mjs";

// The entry point runs in a child process, the way the Copilot runtime starts it, with the SDK
// import redirected to a fake that writes every call to a log file this test reads.
const skip = typeof WebSocket === "function" ? false : "this Node has no global WebSocket";
const test = (name, fn) => nodeTest(name, { skip }, fn);

const SOURCE = join(dirname(fileURLToPath(import.meta.url)), "..", "src", "ucode", "agents", "desktop", "copilot_app_plugin");
const PLUGIN_FILES = [
  "extension.mjs",
  "ug-plugin.mjs",
  "app-rows.mjs",
  "app-runtime.mjs",
  "app-remove.mjs",
  "app-restart.mjs",
  "app-state.mjs",
  "app-host.mjs",
  "app-proxy.mjs",
  "app-windows.mjs",
  "app-debug.mjs",
  "app-system-proxy.mjs",
  "app-seat-relay.mjs",
  "app-seat-redirect.mjs",
  "app-seat-github.mjs",
];
const CLAUDE = "11111111-1111-5111-8111-111111111111";
const SEAT_CATALOG = [
  { id: "gpt-4.1", name: "GPT-4.1", capabilities: { type: "chat", limits: { max_prompt_tokens: 128000 } }, supported_endpoints: ["/chat/completions"], policy: { state: "enabled" } },
];
const LOGIN_HINT = "Run `databricks auth login` and restart the app.";
// Variables a Copilot CLI session running these tests would pass on, which change the extension's mode.
const INHERITED_ENV = ["HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "COPILOT_EXTENSION_SANDBOXED", "COPILOT_CLI_BINARY_VERSION"];

const FAKE_SDK = `
import { appendFileSync } from "node:fs";
const record = (entry) => appendFileSync(process.env.UG_FAKE_LOG, JSON.stringify({ ...entry, at: Date.now() }) + "\\n");
export async function joinSession(options = {}) {
  record({
    kind: "join",
    providers: (options.providers ?? []).map((p) => ({ name: p.name, token: typeof p.bearerTokenProvider })),
    models: options.models ?? null,
  });
  if (process.env.UG_FAKE_REFUSE_OPTIONS && (options.providers || options.models)) {
    throw new Error("Request session.resume failed with message: Session option 'inference.models' is not available to extension connections.");
  }
  const events = JSON.parse(process.env.UG_FAKE_EVENTS || "[]");
  return {
    on(handler) {
      record({ kind: "on" });
      setTimeout(async () => {
        for (const event of events) handler(event);
        if (process.env.UG_FAKE_MINT && options.providers?.[0]) {
          try {
            record({ kind: "mint", token: await options.providers[0].bearerTokenProvider() });
          } catch (error) {
            record({ kind: "mint", error: error.message });
          }
        }
        record({ kind: "ready" });
      }, 50);
    },
    async log(message, opts) {
      record({ kind: "log", message, level: opts?.level });
    },
    rpc: {
      options: {
        update: async (opts) => {
          record({ kind: "update", options: opts });
          if (process.env.UG_FAKE_REFUSE_URL) throw new Error("Session option 'github.copilotUrl' is not available to extensions");
          return { success: true };
        },
      },
      provider: {
        sync: async (request) => {
          record({ kind: "sync", request });
          if (process.env.UG_FAKE_REFUSE_SYNC) throw new Error("Session option 'inference.providers' is not available to extension connections.");
          return { models: [], selectionIds: [] };
        },
      },
      gitHubAuth: { getStatus: async () => JSON.parse(process.env.UG_FAKE_GITHUB_STATUS || '{"host":"github.com","copilotPlan":"business"}') },
    },
  };
}
`;
// Slow host and proxy checks stand in for a Windows machine whose PowerShell takes seconds.
const REGISTER = `
import { registerHooks } from "node:module";
import { pathToFileURL } from "node:url";
const fake = pathToFileURL(process.env.UG_FAKE_SDK).href;
// GitHub's account lookup, answered for the one token the fake gh hands out.
if (process.env.UG_FAKE_GITHUB_USER) {
  const real = globalThis.fetch;
  globalThis.fetch = async (url, init) => {
    if (String(url) !== "https://api.github.com/user") return real(url, init);
    const [token, login] = process.env.UG_FAKE_GITHUB_USER.split(" ");
    if (init?.headers?.Authorization !== "Bearer " + token) return new Response("{}", { status: 401 });
    return Response.json({ login });
  };
}
const slow = { "./app-host.mjs": process.env.UG_FAKE_HOST, "./app-proxy.mjs": process.env.UG_FAKE_PROXY };
registerHooks({
  resolve: (specifier, context, next) => {
    if (specifier === "@github/copilot-sdk/extension") return { url: fake, shortCircuit: true };
    if (slow[specifier]) return { url: pathToFileURL(slow[specifier]).href, shortCircuit: true };
    return next(specifier, context);
  },
});
`;
const SLOW_HOST = `
import { appendFileSync } from "node:fs";
import { setTimeout as delay } from "node:timers/promises";
const record = (entry) => appendFileSync(process.env.UG_FAKE_LOG, JSON.stringify({ ...entry, at: Date.now() }) + "\\n");
export async function runningUnderApp() {
  record({ kind: "host-start" });
  await delay(Number(process.env.UG_FAKE_HOST_MS));
  record({ kind: "host-done" });
  return { app: true, via: "ancestry" };
}
`;
const SLOW_PROXY = `
import { appendFileSync } from "node:fs";
import { setTimeout as delay } from "node:timers/promises";
const record = (entry) => appendFileSync(process.env.UG_FAKE_LOG, JSON.stringify({ ...entry, at: Date.now() }) + "\\n");
export async function detectLoopbackProxy() {
  record({ kind: "proxy-start" });
  await delay(Number(process.env.UG_FAKE_PROXY_MS));
  record({ kind: "proxy-done" });
  return { captured: false, reason: null };
}
`;
// gh for one account: \`gh auth token --hostname github.com --user <UG_FAKE_GH_USER>\` prints its token.
const FAKE_GH = `#!/usr/bin/env node
import { appendFileSync } from "node:fs";
appendFileSync(process.env.UG_FAKE_LOG, JSON.stringify({ kind: "gh", args: process.argv.slice(2) }) + "\\n");
const user = process.argv[process.argv.indexOf("--user") + 1];
if (user !== process.env.UG_FAKE_GH_USER) {
  process.stderr.write("no oauth token found for github.com account " + user + "\\n");
  process.exit(1);
}
process.stdout.write("gho_fake-gh-token\\n");
`;
const TOKEN_COMMAND = `
import { appendFileSync } from "node:fs";
appendFileSync(process.env.UG_FAKE_LOG, JSON.stringify({ kind: "token-command", args: process.argv.slice(2) }) + "\\n");
process.stdout.write("dbx");
`;

function rows(id, name) {
  return {
    provider: { id, name, kind: "custom", settings: { baseUrl: `https://ws/${name}` } },
    secret: null,
    models: [{ id: `${id}/m`, providerId: id, modelId: "m", wireModel: "m", displayName: "m" }],
  };
}

function startGateway(t) {
  const gateway = { requests: [] };
  const server = http.createServer((req, res) => {
    const chunks = [];
    req.on("data", (chunk) => chunks.push(chunk));
    req.on("end", () => {
      gateway.requests.push({ url: req.url, headers: req.headers, body: Buffer.concat(chunks).toString() });
      res.writeHead(200, { "content-type": "application/json" });
      res.end(req.url === "/ai-gateway/v1/models" ? JSON.stringify({ data: SEAT_CATALOG }) : "{}");
    });
  });
  t.after(() => server.close());
  return new Promise((resolve) => server.listen(0, "127.0.0.1", () => resolve({ ...gateway, base: `http://127.0.0.1:${server.address().port}` })));
}

async function setup(t, { config = {}, rawConfig, env = {}, events = [], mint = false, appPid, slowHostMs, slowProxyMs, fakeGh = false } = {}) {
  const app = new FakeApp();
  await app.listen();
  t.after(() => app.close());
  const home = mkdtempSync(join(tmpdir(), "ug-copilot-home-"));
  const dir = mkdtempSync(join(tmpdir(), "ug-copilot-extension-"));
  app.writeRunFiles(home);
  if (appPid !== undefined) writeFileSync(join(home, "run", "app-owner.pid"), `${appPid}`);
  for (const name of PLUGIN_FILES) copyFileSync(join(SOURCE, name), join(dir, name));
  writeFileSync(join(dir, "fake-sdk.mjs"), FAKE_SDK);
  writeFileSync(join(dir, "register.mjs"), REGISTER);
  writeFileSync(join(dir, "token.mjs"), TOKEN_COMMAND);
  writeFileSync(join(dir, "gh"), FAKE_GH, { mode: 0o755 });
  writeFileSync(join(dir, "slow-host.mjs"), SLOW_HOST);
  writeFileSync(join(dir, "slow-proxy.mjs"), SLOW_PROXY);
  const gateway = await startGateway(t);
  writeFileSync(
    join(dir, "config.json"),
    JSON.stringify({
      remove: false,
      pluginRoot: dir,
      providers: [{ name: CLAUDE, baseUrl: "https://ws/claude", headers: {} }],
      models: [{ id: "m" }],
      tokenCommand: [process.execPath, join(dir, "token.mjs")],
      loginHint: LOGIN_HINT,
      missingUgHint: "ug is missing.",
      app: { providers: [rows(CLAUDE, "claude")], ownedProviderIds: [CLAUDE] },
      seatRelay: { gatewayBase: gateway.base, providerService: "main.default.seat", askGitHub: false, userAgent: "ucode/1.0 (linux; x86_64)" },
      ...config,
      ...(fakeGh ? { ghPath: join(dir, "gh"), ghDirs: [] } : {}),
    }),
  );
  if (rawConfig !== undefined) writeFileSync(join(dir, "config.json"), rawConfig);
  const log = join(dir, "fake.log");
  writeFileSync(log, "");
  const childEnv = Object.fromEntries(Object.entries(process.env).filter(([key]) => !INHERITED_ENV.includes(key.toUpperCase())));
  const spawnChild = ({ cwd, env: extra = {} } = {}) => spawn(process.execPath, ["--import", join(dir, "register.mjs"), join(dir, "extension.mjs")], {
    cwd,
    env: {
      ...childEnv,
      COPILOT_HOME: home,
      SESSION_ID: "session-1",
      UG_FAKE_LOG: log,
      UG_FAKE_SDK: join(dir, "fake-sdk.mjs"),
      UG_FAKE_EVENTS: JSON.stringify(events),
      ...(mint ? { UG_FAKE_MINT: "1" } : {}),
      ...(slowHostMs ? { UG_FAKE_HOST: join(dir, "slow-host.mjs"), UG_FAKE_HOST_MS: String(slowHostMs) } : {}),
      ...(slowProxyMs ? { UG_FAKE_PROXY: join(dir, "slow-proxy.mjs"), UG_FAKE_PROXY_MS: String(slowProxyMs) } : {}),
      ...env,
      ...extra,
    },
    stdio: ["ignore", "pipe", "pipe"],
  });
  const timed = () => readCompleteJsonLines(log);
  const entries = () => timed().map(({ at, ...entry }) => entry);
  const { child, exited, waitFor, stderr } = watch(t, spawnChild(), entries);
  const sessions = () => (existsSync(join(dir, SESSIONS_FILE)) ? JSON.parse(readFileSync(join(dir, SESSIONS_FILE), "utf8")) : []);
  async function terminate() {
    child.kill("SIGTERM");
    return exited;
  }
  const runtime = () => JSON.parse(readFileSync(join(dir, RUNTIME_STATE_FILE), "utf8"));
  return { app, dir, home, log, gateway, child, spawnChild, entries, timed, sessions, runtime, waitFor, terminate, exited, stderr };
}

// Reads the child's output so its pipes never fill, and waits on `entries`.
function watch(t, child, entries) {
  let stderr = "";
  child.stdout.resume();
  child.stderr.on("data", (chunk) => (stderr += chunk));
  t.after(() => child.kill("SIGKILL"));
  let done = false;
  const exited = new Promise((resolve) => child.on("exit", (code, signal) => resolve({ code, signal })));
  exited.then(() => (done = true));
  // Resolves once the log satisfies `predicate` or the child has exited.
  async function waitFor(predicate, ms = 10_000) {
    const deadline = Date.now() + ms;
    while (Date.now() < deadline) {
      if (predicate(entries())) return true;
      if (done) return false;
      await delay(25);
    }
    throw new Error(`timed out waiting; log: ${JSON.stringify(entries())} stderr: ${stderr}`);
  }
  return { child, exited, waitFor, stderr: () => stderr };
}

function readCompleteJsonLines(path) {
  const lines = readFileSync(path, "utf8").split("\n");
  lines.pop(); // The writer may not have finished the last record yet.
  return lines.map((line) => JSON.parse(line));
}

nodeTest("live JSON line logs expose only complete records", (t) => {
  const dir = mkdtempSync(join(tmpdir(), "ug-copilot-jsonl-"));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const log = join(dir, "events.log");
  writeFileSync(log, "");
  assert.deepEqual(readCompleteJsonLines(log), []);
  appendFileSync(log, '{"event":"start');
  assert.deepEqual(readCompleteJsonLines(log), []);
  appendFileSync(log, '"}\n{"event":');
  assert.deepEqual(readCompleteJsonLines(log), [{ event: "start" }]);
  appendFileSync(log, '"done"}\n');
  assert.deepEqual(readCompleteJsonLines(log), [{ event: "start" }, { event: "done" }]);
  appendFileSync(log, '{invalid}\n');
  assert.throws(() => readCompleteJsonLines(log), SyntaxError);
});

const kinds = (entries, kind) => entries.filter((entry) => entry.kind === kind);

// Another start of the extension on the same plugin directory and app, as the next session's.
function spawnAgain(t, run, options) {
  writeFileSync(run.log, "");
  return watch(t, run.spawnChild(options), run.entries);
}
const sawRestartHint = (entries) => kinds(entries, "log").some((entry) => entry.message === RESTART_HINT);

test("under the app the extension serves its rows, redirects the session to the relay and reverts on SIGTERM", async (t) => {
  const run = await setup(t);
  await run.waitFor(sawRestartHint);

  const entries = run.entries();
  const [join] = kinds(entries, "join");
  assert.deepEqual(join, { kind: "join", providers: [{ name: CLAUDE, token: "function" }], models: [{ id: "m" }] });
  const [update] = kinds(entries, "update");
  assert.match(update.options.copilotUrl, /^http:\/\/127\.0\.0\.1:\d+\/[A-Za-z0-9_-]{43}$/);
  // The redirect applies right after the join, before the session's events are handled.
  assert.ok(entries.indexOf(join) < entries.indexOf(update) && entries.indexOf(update) < entries.indexOf(kinds(entries, "on")[0]));
  assert.deepEqual([...run.app.providers.keys()], [CLAUDE]);
  assert.equal(kinds(entries, "log").at(-1).level, "info");

  const response = await fetch(`${update.options.copilotUrl}/responses`, {
    method: "POST",
    headers: { authorization: "Bearer gho_app", "content-type": "application/json", "user-agent": "copilot/1.0 client/github-app (linux)" },
    body: JSON.stringify({ model: "gpt-5", input: "hi" }),
  });
  assert.equal(response.status, 200);
  const [relayed] = run.gateway.requests;
  assert.equal(relayed.url, "/ai-gateway/openai/v1/responses");
  assert.equal(relayed.headers.authorization, "Bearer gho_app");
  assert.equal(relayed.headers["x-databricks-ai-gateway-token"], "Bearer dbx");
  assert.equal(relayed.headers["databricks-model-provider-service"], "main.default.seat");
  assert.equal(relayed.headers["session-id"], "session-1");
  assert.deepEqual(kinds(run.entries(), "token-command")[0].args, []);

  const { signal } = await run.terminate();
  assert.equal(signal, "SIGTERM");
  assert.deepEqual(kinds(run.entries(), "update").at(-1).options, { copilotUrl: null });
  assert.equal(run.stderr(), "");

  // The diagnostics log has every step, and never a credential or the relay secret.
  const debugText = readFileSync(joinPath(run.dir, DEBUG_LOG_FILE), "utf8");
  const events = debugText.trim().split("\n").map((line) => JSON.parse(line).event);
  for (const expected of ["start", "config", "host.check", "proxy.env", "relay.listening", "session.joined", "redirect.apply.done", "relay.mint", "relay.request", "redirect.shutdown"]) {
    assert.ok(events.includes(expected), `${expected} missing from ${events}`);
  }
  const secret = update.options.copilotUrl.split("/").at(-1);
  assert.ok(!debugText.includes(secret), "relay secret in the debug log");
  assert.ok(!debugText.includes("gho_"), "GitHub token in the debug log");
  assert.ok(!debugText.includes("Bearer dbx"), "Databricks token in the debug log");
  const start = JSON.parse(debugText.split("\n")[0]);
  assert.equal(start.event, "start");
  assert.equal(start.env.SESSION_ID, "session-1");
  assert.equal(start.sid, "session-1");
});

test("a 401 from the session invalidates the token and shows the sign-in hint once", async (t) => {
  const run = await setup(t, { events: [{ type: "session.error", data: { statusCode: 401 } }], mint: true });
  await run.waitFor((entries) => kinds(entries, "ready").length > 0);
  await run.terminate();

  const entries = run.entries();
  assert.ok(kinds(entries, "log").some((entry) => entry.message === LOGIN_HINT && entry.level === "error"));
  assert.deepEqual(kinds(entries, "mint"), [{ kind: "mint", token: "dbx" }]);
  assert.deepEqual(kinds(entries, "token-command")[0].args, ["--force-refresh"]);
});

test("a sandboxed session keeps its rows and clears the redirect instead of applying one", async (t) => {
  const run = await setup(t, { env: { COPILOT_EXTENSION_SANDBOXED: "1" } });
  await run.waitFor(sawRestartHint);
  const { code } = await run.terminate();

  const entries = run.entries();
  assert.equal(kinds(entries, "join").length, 1);
  assert.deepEqual(kinds(entries, "update"), [{ kind: "update", options: { copilotUrl: null } }]);
  assert.deepEqual(run.sessions().map((entry) => entry.redirect), ["sandboxed"]);
  // Nothing was listening, so the plain SIGTERM ends the process.
  assert.equal(code, null);
});

test("a proxy that could capture loopback skips the redirect, clears it and warns in the session", async (t) => {
  const run = await setup(t, { env: { HTTP_PROXY: "http://127.0.0.1:9" } });
  await run.waitFor(sawRestartHint);
  await run.terminate();

  const entries = run.entries();
  assert.equal(kinds(entries, "join").length, 1);
  assert.deepEqual(kinds(entries, "update")[0].options, { copilotUrl: null });
  assert.ok(kinds(entries, "update").every((entry) => entry.options.copilotUrl === null));
  const warning = kinds(entries, "log").find((entry) => entry.level === "warning");
  assert.match(warning.message, /proxy/);
  const [entry] = run.sessions();
  assert.equal(entry.redirect, "proxied");
  assert.equal(entry.reason, "HTTP_PROXY without a loopback exception in NO_PROXY");
});

test("with NO_PROXY covering loopback the env proxy doesn't stop the redirect", async (t) => {
  const run = await setup(t, { env: { HTTP_PROXY: "http://127.0.0.1:9", NO_PROXY: "localhost,127.0.0.1" } });
  await run.waitFor(sawRestartHint);
  await run.terminate();

  assert.match(kinds(run.entries(), "update")[0].options.copilotUrl, /^http:\/\/127\.0\.0\.1:/);
  assert.deepEqual(run.sessions(), []);
});

test("outside the app, as in a Copilot CLI session, the extension joins nothing and exits", async (t) => {
  const run = await setup(t, { appPid: 2 ** 22 - 2 });
  const { code } = await run.exited;

  assert.equal(code, 0);
  assert.deepEqual(run.entries(), []);
  assert.equal(run.app.connections, 0);
  const [entry] = run.sessions();
  assert.equal(entry.redirect, "not the app");
  assert.equal(entry.host, "ancestry");
  assert.equal(typeof entry.hostMs, "number");
  assert.equal(run.stderr(), "");
  const events = readFileSync(join(run.dir, DEBUG_LOG_FILE), "utf8").trim().split("\n").map((line) => JSON.parse(line));
  const host = events.find((event) => event.event === "host.check");
  assert.equal(host.app, false);
  assert.equal(events.at(-1).event, "exit");
});

test("an unreadable config ends the extension once, as an uncaught error would", async (t) => {
  const run = await setup(t, { rawConfig: "not json" });
  const { code } = await run.exited;

  assert.equal(code, 1);
  assert.match(run.stderr(), /SyntaxError/);
  const events = readFileSync(join(run.dir, DEBUG_LOG_FILE), "utf8").trim().split("\n").map((line) => JSON.parse(line));
  assert.deepEqual(
    events.filter((event) => event.event === "fatal").map((event) => event.kind),
    ["config", "uncaughtException"],
  );
  assert.equal(events.at(-1).event, "exit");
});

test("slow host and proxy checks overlap with the relay's start, and the applied entry records their timing", async (t) => {
  const run = await setup(t, {
    slowHostMs: 4_000,
    slowProxyMs: 1_500,
    events: [{ type: "model.call_start", data: { model: "gpt-5" } }, { type: "session.idle" }],
  });
  await run.waitFor((entries) => run.sessions().length > 0, 15_000);
  await run.terminate();

  const entries = run.timed();
  const at = (kind) => kinds(entries, kind)[0].at;
  // The relay (and with it the proxy check) started before the host decision came back.
  assert.ok(at("proxy-start") < at("host-done"), JSON.stringify(entries));
  // The session is joined only once the host is known, and without the checks adding up.
  assert.ok(at("join") >= at("host-done"));
  assert.ok(at("join") - at("host-start") < 4_000 + 1_000, `join took ${at("join") - at("host-start")} ms`);
  const [entry] = run.sessions();
  assert.equal(entry.redirect, "applied");
  assert.ok(entry.hostMs >= 4_000, `hostMs ${entry.hostMs}`);
  assert.ok(entry.proxyMs >= 1_500 && entry.proxyMs < 4_000, `proxyMs ${entry.proxyMs}`);
  assert.equal(entry.builtInCalls, 1);
});

const RUNTIME_119 = { COPILOT_CLI_BINARY_VERSION: "1.0.119-3", UG_FAKE_REFUSE_OPTIONS: "1", UG_FAKE_REFUSE_URL: "1" };

test("on a runtime that refuses extension models, the session gets ug's providers by sync with a bearer token", async (t) => {
  const run = await setup(t, { config: { seatRelay: null }, env: RUNTIME_119 });
  await run.waitFor(sawRestartHint);
  await run.terminate();

  const entries = run.entries();
  assert.deepEqual(kinds(entries, "join"), [{ kind: "join", providers: [], models: null }]);
  const [sync] = kinds(entries, "sync");
  assert.deepEqual(sync.request.models, [{ id: "m" }]);
  assert.deepEqual(
    sync.request.providers.map(({ name, bearerToken, bearerTokenProvider }) => ({ name, bearerToken, bearerTokenProvider })),
    [{ name: CLAUDE, bearerToken: "dbx", bearerTokenProvider: undefined }],
  );
  assert.equal(sync.request.providers[0].headers["session-id"], "session-1");
  assert.deepEqual([...run.app.providers.keys()], [CLAUDE]);
  const state = run.runtime();
  assert.equal(state.runtimeVersion, "1.0.119-3");
  assert.equal(state.join, "sync");
  assert.equal(state.models, "synced");
  assert.deepEqual(state.refused, []);
  assert.equal(existsSync(join(run.dir, LOCK_FILE)), false);
});

test("a 401 re-syncs the session with a freshly minted token and says so once", async (t) => {
  const run = await setup(t, {
    config: { seatRelay: null },
    env: RUNTIME_119,
    events: [{ type: "model.call_failure", data: { statusCode: 401 } }, { type: "session.error", data: { statusCode: 401 } }],
  });
  await run.waitFor((entries) => kinds(entries, "sync").length >= 2 && kinds(entries, "log").some((e) => /new one now/.test(e.message)));
  await run.terminate();

  const entries = run.entries();
  assert.equal(kinds(entries, "sync").length, 2);
  assert.equal(kinds(entries, "log").filter((entry) => /new one now/.test(entry.message)).length, 1);
  assert.deepEqual(kinds(entries, "token-command").at(-1).args, ["--force-refresh"]);
  assert.ok(!kinds(entries, "log").some((entry) => entry.message === LOGIN_HINT));
});

const FAILING_TOKEN = [process.execPath, "-e", "process.exit(1)"];
const isLoginHint = (entry) => entry.message === LOGIN_HINT && entry.level === "error";

test("a first sync without a Databricks token shows the sign-in hint once the session is joined", async (t) => {
  const run = await setup(t, { config: { seatRelay: null, tokenCommand: FAILING_TOKEN }, env: RUNTIME_119 });
  await run.waitFor((entries) => kinds(entries, "log").some(isLoginHint) && sawRestartHint(entries));
  await run.terminate();

  assert.equal(kinds(run.entries(), "log").filter(isLoginHint).length, 1);
  assert.equal(kinds(run.entries(), "sync").length, 0);
  assert.equal(run.runtime().models, "no_token");
});

test("a token that fails after a joinSession with models shows the sign-in hint once", async (t) => {
  const run = await setup(t, { config: { seatRelay: null, tokenCommand: FAILING_TOKEN }, mint: true });
  await run.waitFor((entries) => kinds(entries, "ready").length > 0);
  await run.terminate();

  const entries = run.entries();
  assert.deepEqual(kinds(entries, "join")[0].providers, [{ name: CLAUDE, token: "function" }]);
  assert.equal(kinds(entries, "log").filter(isLoginHint).length, 1);
});

test("a later sync that gets a token records the session's models as synced", async (t) => {
  const scratch = mkdtempSync(join(tmpdir(), "ug-copilot-token-"));
  t.after(() => rmSync(scratch, { recursive: true, force: true }));
  const script = join(scratch, "fail-once.mjs");
  writeFileSync(
    script,
    `import { existsSync, writeFileSync } from "node:fs";
const marker = ${JSON.stringify(join(scratch, "failed"))};
if (!existsSync(marker)) { writeFileSync(marker, ""); process.exit(1); }
process.stdout.write("dbx");
`,
  );
  const run = await setup(t, {
    config: { seatRelay: null, tokenCommand: [process.execPath, script] },
    env: RUNTIME_119,
    events: [{ type: "model.call_failure", data: { statusCode: 401 } }],
  });
  const synced = () => existsSync(join(run.dir, RUNTIME_STATE_FILE)) && run.runtime().models === "synced";
  await run.waitFor(synced);
  await run.terminate();

  assert.ok(synced(), JSON.stringify(run.runtime()));
  const state = run.runtime();
  assert.equal(state.join, "sync");
  assert.equal(state.error, undefined);
  assert.equal(kinds(run.entries(), "sync").at(-1).request.providers[0].bearerToken, "dbx");
});

// The token fails once; the next mint first leaves `foreign` as another start's record.
async function syncAfterForeignRecord(t, foreign, until = () => true) {
  const scratch = mkdtempSync(join(tmpdir(), "ug-copilot-token-"));
  t.after(() => rmSync(scratch, { recursive: true, force: true }));
  const script = join(scratch, "fail-once.mjs");
  writeFileSync(
    script,
    `import { existsSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
const marker = ${JSON.stringify(join(scratch, "failed"))};
if (!existsSync(marker)) { writeFileSync(marker, ""); process.exit(1); }
writeFileSync(join(dirname(process.env.UG_FAKE_LOG), ${JSON.stringify(RUNTIME_STATE_FILE)}), ${JSON.stringify(JSON.stringify(foreign))});
process.stdout.write("dbx");
`,
  );
  const run = await setup(t, {
    config: { seatRelay: null, tokenCommand: [process.execPath, script] },
    env: RUNTIME_119,
    events: [{ type: "model.call_failure", data: { statusCode: 401 } }],
  });
  const debugEvents = () =>
    existsSync(join(run.dir, DEBUG_LOG_FILE))
      ? readCompleteJsonLines(join(run.dir, DEBUG_LOG_FILE))
      : [];
  assert.ok(
    await run.waitFor(
      () => debugEvents().some((event) => event.event === "models.sync" && event.ok === true) && until(run.runtime()),
    ),
  );
  await run.terminate();
  return run.runtime();
}

test("a later sync that works replaces a pending record another start left", async (t) => {
  const foreign = { time: "probe", join: "sync", models: "no_token", error: "probe" };
  const state = await syncAfterForeignRecord(t, foreign, (current) => current.models === "synced");
  assert.equal(state.models, "synced");
  assert.notEqual(state.time, "probe");
  assert.equal(state.error, undefined);
});

test("a later sync leaves another start's settled record alone", async (t) => {
  const foreign = { time: "newer", join: "sync", models: "refused", refused: ["session.rpc.provider.sync"] };
  assert.deepEqual(await syncAfterForeignRecord(t, foreign), foreign);
});

test("the app's catalog probe session leaves the chat's runtime record alone", async (t) => {
  const run = await setup(t, { config: { seatRelay: null }, env: RUNTIME_119 });
  await run.waitFor(() => existsSync(join(run.dir, RUNTIME_STATE_FILE)) && run.runtime().models === "synced");
  const chat = run.runtime();
  const configPath = join(run.dir, "config.json");
  writeFileSync(configPath, JSON.stringify({ ...JSON.parse(readFileSync(configPath, "utf8")), tokenCommand: FAILING_TOKEN }));
  const probeDir = join(run.home, "canvas-catalog-probe");
  mkdirSync(probeDir, { recursive: true });

  const probe = spawnAgain(t, run, { cwd: probeDir });
  assert.ok(await probe.waitFor((entries) => kinds(entries, "log").some(isLoginHint)));
  await run.terminate();

  assert.deepEqual(run.runtime(), chat);
});

test("an unknown runtime that refuses the models in joinSession doesn't crash, writes no rows, and the next start syncs", async (t) => {
  const run = await setup(t, { config: { seatRelay: null }, env: { UG_FAKE_REFUSE_OPTIONS: "1" } });
  const { code } = await run.exited;

  assert.equal(code, 0);
  assert.equal(run.app.providers.size, 0);
  assert.equal(existsSync(join(run.dir, LOCK_FILE)), false);
  const state = run.runtime();
  assert.equal(state.join, "options");
  assert.equal(state.models, "refused");
  assert.deepEqual(state.refused, ["inference.models"]);
  assert.equal(state.optionsRefused, true);

  const again = spawnAgain(t, run);
  await again.waitFor(() => run.runtime().join === "sync");
  again.child.kill("SIGTERM");
  await again.exited;
  assert.equal(kinds(run.entries(), "sync").length, 1);
  assert.equal(run.runtime().models, "synced");
});

test("a runtime that refuses the sync as well gets ug's rows taken out of the picker", async (t) => {
  const run = await setup(t, { config: { seatRelay: null }, env: { ...RUNTIME_119, UG_FAKE_REFUSE_SYNC: "1" } });
  run.app.providers.set(CLAUDE, { id: CLAUDE, name: "claude" });
  await run.waitFor(() => existsSync(join(run.dir, RUNTIME_STATE_FILE)) && run.app.providers.size === 0);
  await run.terminate();

  assert.equal(run.app.providers.size, 0);
  const state = run.runtime();
  assert.equal(state.models, "refused");
  assert.deepEqual(state.refused, ["inference.providers"]);
  assert.ok(!sawRestartHint(run.entries()));
});

const SIGNED_IN = JSON.stringify({ isAuthenticated: true, host: "github.com", login: "Octo", copilotUser: { endpoints: { api: "https://api.individual.githubcopilot.com" } } });

function seatSetup(t, { ghUser = "Octo", githubUser = "octo", events = [] } = {}) {
  return setup(t, {
    config: { providers: [], models: [], app: { providers: [], ownedProviderIds: [CLAUDE] } },
    fakeGh: true,
    env: { ...RUNTIME_119, UG_FAKE_GITHUB_STATUS: SIGNED_IN, UG_FAKE_GH_USER: ghUser, UG_FAKE_GITHUB_USER: `gho_fake-gh-token ${githubUser}` },
    events,
  });
}

test("from runtime 1.0.119 the relay's models are ug's rows, signed in with gh's token for the app's account", async (t) => {
  const run = await seatSetup(t);
  await run.waitFor((entries) => kinds(entries, "sync").length > 0 && run.app.providers.size > 0 && existsSync(join(run.dir, RUNTIME_STATE_FILE)));
  await run.terminate();

  const entries = run.entries();
  assert.equal(kinds(entries, "update").length, 0);
  assert.deepEqual(kinds(entries, "gh")[0].args, ["auth", "token", "--hostname", "github.com", "--user", "Octo"]);
  const [{ request }] = kinds(entries, "sync");
  assert.deepEqual(request.models.map((model) => [model.id, model.wireModel, model.name]), [["databricks.gpt-4.1", "gpt-4.1", "GPT-4.1 (Copilot via Databricks)"]]);
  const [provider] = request.providers;
  assert.equal(provider.bearerToken, "gho_fake-gh-token");
  assert.equal(provider.baseUrl, `${run.gateway.base}/ai-gateway/openai/v1`);
  assert.equal(provider.headers["x-databricks-ai-gateway-token"], "Bearer dbx");
  assert.equal(provider.headers["databricks-model-provider-service"], "main.default.seat");
  assert.equal(provider.headers["x-databricks-github-copilot-api-host"], "api.individual.githubcopilot.com");
  assert.equal(provider.headers["session-id"], "session-1");
  const [models] = run.gateway.requests;
  assert.equal(models.url, "/ai-gateway/v1/models");
  assert.equal(models.headers.authorization, "Bearer gho_fake-gh-token");
  assert.deepEqual([...run.app.providers.keys()], [provider.name]);
  const state = run.runtime();
  assert.equal(state.models, "seat");
  assert.deepEqual(state.seat, { login: "Octo", host: "github.com" });
  for (const file of [DEBUG_LOG_FILE, RUNTIME_STATE_FILE, "seat-checked.json", "seat-catalog.json", "app-sync.json"]) {
    assert.ok(!readFileSync(join(run.dir, file), "utf8").includes("gho_fake-gh-token"), `GitHub token in ${file}`);
  }
});

test("when gh isn't signed in as the app's account, nothing is served and the chat and ug status are told why", async (t) => {
  const run = await seatSetup(t, { ghUser: "someone-else", events: [{ type: "session.error", data: { statusCode: 401 } }] });
  const told = (entries) => kinds(entries, "log").filter((entry) => entry.level === "error" && /aren't available: the GitHub CLI isn't signed in as Octo/.test(entry.message));
  await run.waitFor((entries) => told(entries).length > 0 && kinds(entries, "ready").length > 0 && existsSync(join(run.dir, RUNTIME_STATE_FILE)));
  await run.terminate();

  const entries = run.entries();
  assert.equal(kinds(entries, "sync").length, 0);
  assert.equal(run.app.providers.size, 0);
  // Only the turn's 401 tells the chat: a line logged before the first turn isn't shown.
  assert.equal(told(entries).length, 1);
  assert.match(told(entries)[0].message, /^Databricks: GitHub Copilot models through main\.default\.seat aren't available: .*`gh auth login --hostname github\.com` as Octo, then start a new chat\.$/);
  const state = run.runtime();
  assert.equal(state.models, "seat_failed");
  assert.equal(state.seat.login, "Octo");
  assert.equal(state.seat.error, "gh_no_account");
  assert.match(state.seat.message, /isn't signed in as Octo/);
});

test("rows an earlier chat served stay in the picker after gh loses the account, so picking one says why", async (t) => {
  const run = await seatSetup(t);
  await run.waitFor(() => run.app.providers.size > 0 && existsSync(join(run.dir, RUNTIME_STATE_FILE)));
  await run.terminate();
  const served = [...run.app.providers.keys()];

  writeFileSync(run.log, "");
  const again = watch(t, run.spawnChild({ env: { UG_FAKE_GH_USER: "someone-else", UG_FAKE_EVENTS: JSON.stringify([{ type: "session.error", data: { statusCode: 401 } }]) } }), run.entries);
  await again.waitFor((entries) => kinds(entries, "log").some((entry) => /aren't available/.test(entry.message)));
  again.child.kill("SIGTERM");
  await again.exited;

  assert.deepEqual([...run.app.providers.keys()], served);
  assert.equal(run.runtime().models, "seat_failed");
});

test("a gh token GitHub says is another account's is never used", async (t) => {
  const run = await seatSetup(t, { githubUser: "mallory" });
  await run.waitFor(() => existsSync(join(run.dir, RUNTIME_STATE_FILE)));
  await run.terminate();

  assert.equal(kinds(run.entries(), "sync").length, 0);
  assert.equal(run.gateway.requests.length, 0);
  assert.equal(run.runtime().seat.error, "gh_other_account");
});

test("an extension that dies holding the sync lock doesn't stop the next one's sync", async (t) => {
  const run = await setup(t, { config: { seatRelay: null } });
  await run.waitFor(sawRestartHint);
  await run.terminate();
  const dead = spawn(process.execPath, ["-e", ""]);
  await new Promise((resolve) => dead.on("exit", resolve));
  writeFileSync(join(run.dir, LOCK_FILE), `${dead.pid}-crashed`);
  rmSync(join(run.dir, "app-sync.json"));
  run.app.providers.clear();

  const again = spawnAgain(t, run);
  await again.waitFor(() => run.app.providers.size === 1);
  again.child.kill("SIGTERM");
  await again.exited;
  assert.equal(existsSync(join(run.dir, LOCK_FILE)), false);
});
