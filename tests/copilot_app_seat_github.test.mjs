import assert from "node:assert/strict";
import { mkdtempSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";

import {
  CATALOG_FILE,
  CHECKED_FILE,
  SEAT_LABEL_SUFFIX,
  SEAT_PROVIDER_IDS,
  SeatError,
  checkLogin,
  githubToken,
  resolveGh,
  seatAccount,
  seatFailure,
  seatRows,
  seatWireProviders,
  serveSeatModels,
} from "../src/ucode/agents/desktop/copilot_app_plugin/app-seat-github.mjs";

const GATEWAY = "https://ws.example.com";
const MPS = "main.default.copilot_seat";
const API_HOST = "api.individual.githubcopilot.com";
const RELAY = { gatewayBase: GATEWAY, providerService: MPS, headers: { "x-databricks-use-coding-agent-mode": "true" }, userAgent: "ucode/1.0 (linux)" };
const GH_TOKEN = "gho_for-octo";
const STATUS = {
  isAuthenticated: true,
  host: "https://github.com",
  login: "Octo",
  copilotPlan: "individual",
  copilotUser: { login: "Octo", endpoints: { api: `https://${API_HOST}` } },
};
const CATALOG = [
  { id: "gpt-4.1", name: "GPT-4.1", capabilities: { type: "chat", limits: { max_prompt_tokens: 128000, max_output_tokens: 16384 } }, supported_endpoints: ["/chat/completions"], policy: { state: "enabled" } },
  { id: "claude-sonnet-4.5", name: "Claude Sonnet 4.5", capabilities: { type: "chat", limits: { max_prompt_tokens: 128000, max_output_tokens: 32000 }, supports: { vision: true } }, supported_endpoints: ["/chat/completions", "/v1/messages"], policy: { state: "enabled" } },
  { id: "gpt-5.5", name: "GPT-5.5", capabilities: { type: "chat", limits: {} }, supported_endpoints: ["/responses"], policy: { state: "enabled" } },
  { id: "gpt-5-disabled", name: "Off", capabilities: { type: "chat" }, supported_endpoints: ["/responses"], policy: { state: "disabled" } },
  { id: "text-embedding-3-small", name: "Embeddings", capabilities: { type: "embeddings" }, policy: { state: "enabled" } },
];

const session = (status = STATUS) => {
  const syncs = [];
  return {
    syncs,
    rpc: {
      gitHubAuth: { getStatus: async () => status },
      provider: { sync: async (request) => syncs.push(request) },
    },
  };
};

// gh as a function of its argv: the token for the named --user, or the failure it reports.
function fakeGh(accounts = { "github.com": { Octo: GH_TOKEN } }, calls = []) {
  return async (argv) => {
    calls.push(argv);
    const host = argv[argv.indexOf("--hostname") + 1];
    if (argv[2] === "status") return JSON.stringify({ hosts: { [host]: Object.keys(accounts[host] ?? {}).map((login) => ({ login, active: false })) } });
    const user = argv[argv.indexOf("--user") + 1];
    const token = accounts[host]?.[user];
    if (!token) {
      const error = new Error(`no oauth token found for ${host} account ${user}`);
      error.code = 1;
      throw error;
    }
    return token;
  };
}

function fakeFetch({ users = { [GH_TOKEN]: "octo" }, catalog = CATALOG, modelsStatus = 200 } = {}, calls = []) {
  return async (url, init) => {
    calls.push({ url: String(url), headers: init?.headers ?? {} });
    const auth = init?.headers?.Authorization ?? "";
    if (String(url).endsWith("/user")) {
      const login = users[auth.replace(/^Bearer /, "")];
      return login ? Response.json({ login }) : new Response("{}", { status: 401 });
    }
    if (String(url) === `${GATEWAY}/ai-gateway/v1/models`) {
      return modelsStatus === 200 ? Response.json({ data: catalog }) : Response.json({ message: "denied" }, { status: modelsStatus });
    }
    throw new Error(`unexpected ${url}`);
  };
}

const account = { login: "Octo", host: "github.com", apiHost: API_HOST };

test("the app's account comes from getStatus, with its Copilot API host", async () => {
  assert.deepEqual(await seatAccount(session()), { login: "Octo", host: "github.com", apiHost: API_HOST, apiHostFrom: "endpoints", plan: "individual" });
  const tenant = await seatAccount(session({ isAuthenticated: true, host: "https://acme.ghe.com", login: "octo_acme", copilotUser: {} }));
  assert.equal(tenant.host, "acme.ghe.com");
  assert.equal(tenant.apiHost, "copilot-api.acme.ghe.com");
});

test("a signed-out app or a host that isn't GitHub gets no GitHub token", async () => {
  await assert.rejects(seatAccount(session({ isAuthenticated: false })), { code: "app_signed_out" });
  await assert.rejects(seatAccount(session({ ...STATUS, host: "https://evil.example.com" })), { code: "unsupported_host" });
});

test("gh is asked for exactly the app's account, and GitHub must agree, case-insensitively", async () => {
  const ghCalls = [];
  const fetchCalls = [];
  const token = await githubToken(account, { gh: "/opt/gh", run: fakeGh(undefined, ghCalls), fetchImpl: fakeFetch({}, fetchCalls) });
  assert.equal(token, GH_TOKEN);
  assert.deepEqual(ghCalls, [["/opt/gh", "auth", "token", "--hostname", "github.com", "--user", "Octo"]]);
  assert.equal(fetchCalls[0].url, "https://api.github.com/user");
});

test("a multi-account gh never hands over its active account when the app uses another", async () => {
  const ghCalls = [];
  const run = fakeGh({ "github.com": { "other-user": "gho_other" } }, ghCalls);
  await assert.rejects(githubToken(account, { run, fetchImpl: fakeFetch() }), (error) => {
    assert.equal(error.code, "gh_no_account");
    assert.match(error.message, /isn't signed in as Octo, the account this app uses\. Run `gh auth login --hostname github\.com` as Octo/);
    return true;
  });
  const asked = ghCalls.filter((argv) => argv[2] === "token");
  assert.deepEqual(asked.map((argv) => argv.at(-1)), ["Octo"]);
  assert.ok(ghCalls.every((argv) => !argv.includes("--show-token")));
});

test("gh's own spelling of the app's login is used, since gh matches --user case-sensitively", async () => {
  const ghCalls = [];
  const run = fakeGh({ "github.com": { "other-user": "gho_other", octo: GH_TOKEN } }, ghCalls);
  assert.equal(await githubToken(account, { run, fetchImpl: fakeFetch() }), GH_TOKEN);
  assert.deepEqual(
    ghCalls.map((argv) => argv.slice(1)),
    [
      ["auth", "token", "--hostname", "github.com", "--user", "Octo"],
      ["auth", "status", "--hostname", "github.com", "--json", "hosts"],
      ["auth", "token", "--hostname", "github.com", "--user", "octo"],
    ],
  );
});

test("a token GitHub says is another account's is refused", async () => {
  await assert.rejects(githubToken(account, { run: fakeGh(), fetchImpl: fakeFetch({ users: { [GH_TOKEN]: "someone-else" } }) }), (error) => {
    assert.equal(error.code, "gh_other_account");
    assert.match(error.message, /belongs to someone-else, not Octo/);
    return true;
  });
});

test("a missing or outdated gh, a classic token and a revoked one each say what to do", async () => {
  const missing = async () => {
    throw Object.assign(new Error("spawn gh ENOENT"), { code: "ENOENT" });
  };
  await assert.rejects(githubToken(account, { run: missing }), { code: "gh_missing", message: /isn't installed\. Install it from https:\/\/cli\.github\.com/ });
  const outdated = async () => {
    throw Object.assign(new Error("  --hostname string"), { code: 1, stderr: "unknown flag: --user\n\nUsage:  gh auth token [flags]\n  --hostname string" });
  };
  await assert.rejects(githubToken(account, { run: outdated }), { code: "gh_outdated", message: /gh 2\.40 or later/ });
  const classic = fakeGh({ "github.com": { Octo: "ghp_classic" } });
  await assert.rejects(githubToken(account, { run: classic, fetchImpl: fakeFetch() }), { code: "gh_token_kind" });
  await assert.rejects(githubToken(account, { run: fakeGh(), fetchImpl: fakeFetch({ users: {} }) }), { code: "gh_token_rejected" });
});

test("a GHE.com account is looked up on its tenant's host", async () => {
  const tenant = { login: "octo_acme", host: "acme.ghe.com", apiHost: "copilot-api.acme.ghe.com" };
  const ghCalls = [];
  const fetchCalls = [];
  const run = fakeGh({ "acme.ghe.com": { octo_acme: "gho_acme" } }, ghCalls);
  await githubToken(tenant, { run, fetchImpl: fakeFetch({ users: { gho_acme: "octo_acme" } }, fetchCalls) });
  assert.deepEqual(ghCalls[0].slice(3), ["--hostname", "acme.ghe.com", "--user", "octo_acme"]);
  assert.equal(fetchCalls[0].url, "https://api.acme.ghe.com/user");
  await assert.rejects(checkLogin(tenant, "gho_acme", { fetchImpl: fakeFetch({ users: {} }) }), { code: "gh_token_rejected" });
});

test("rows carry ug's own ids and labels, one provider per wire, for enabled chat models only", () => {
  const { providers, models, app } = seatRows(CATALOG, RELAY);
  assert.deepEqual(
    providers.map(({ name, type, wireApi, baseUrl }) => ({ name, type, wireApi, baseUrl })),
    [
      { name: SEAT_PROVIDER_IDS[0], type: "anthropic", wireApi: undefined, baseUrl: `${GATEWAY}/ai-gateway/anthropic` },
      { name: SEAT_PROVIDER_IDS[1], type: "openai", wireApi: "responses", baseUrl: `${GATEWAY}/ai-gateway/openai/v1` },
      { name: SEAT_PROVIDER_IDS[2], type: "openai", wireApi: "completions", baseUrl: `${GATEWAY}/ai-gateway/openai/v1` },
    ],
  );
  // A row with a Copilot catalog id makes the runtime ignore ug's provider for it.
  assert.deepEqual(
    models.map(({ id, wireModel, name }) => [id, wireModel, name]),
    [
      ["claude-sonnet-4.5", "claude-sonnet-4.5", `Claude Sonnet 4.5${SEAT_LABEL_SUFFIX}`],
      ["databricks.gpt-5.5", "gpt-5.5", `GPT-5.5${SEAT_LABEL_SUFFIX}`],
      ["databricks.gpt-4.1", "gpt-4.1", "GPT-4.1 (Copilot via Databricks)"],
    ],
  );
  assert.equal(models.find((model) => model.id === "databricks.gpt-4.1").maxOutputTokens, undefined);
  assert.equal(models[0].maxOutputTokens, 32000);
  const appRows = app.flatMap((entry) => entry.models);
  assert.deepEqual(appRows.map((row) => row.modelId), models.map((model) => model.id));
  assert.equal(JSON.stringify(app).includes("gho_"), false);
  assert.deepEqual(app.map((entry) => entry.provider.settings.headersJson), ["{}", "{}", "{}"]);
});

test("the provider ids match the ones Python's revert owns", () => {
  assert.deepEqual(SEAT_PROVIDER_IDS, [
    "3c626340-c16a-56fb-b7d4-8b71b6e97884",
    "b78d67b6-9aa1-574a-9aa1-2a81dd6653bb",
    "e4e0262e-4ba9-5af8-817e-290eae2dded5",
  ]);
});

test("each wired provider sends the GitHub token and the gateway's routing headers", () => {
  const { providers } = seatRows(CATALOG, RELAY);
  const [wired] = seatWireProviders(providers, { relay: RELAY, apiHost: API_HOST, githubToken: GH_TOKEN, sessionHeaders: { "session-id": "s1" } })("dbx-1");
  assert.equal(wired.bearerToken, GH_TOKEN);
  assert.deepEqual(wired.headers, {
    "session-id": "s1",
    "x-databricks-use-coding-agent-mode": "true",
    "databricks-model-provider-service": MPS,
    "x-databricks-github-copilot-api-host": API_HOST,
    "x-databricks-ai-gateway-token": "Bearer dbx-1",
  });
});

function serveOptions(overrides = {}) {
  const stateDir = mkdtempSync(join(tmpdir(), "ug-seat-"));
  let minted = 0;
  return {
    config: { seatRelay: RELAY, ghPath: "/opt/gh", app: { ownedProviderIds: ["databricks-claude"] } },
    token: async () => `dbx-${++minted}`,
    stateDir,
    run: fakeGh(),
    fetchImpl: fakeFetch(),
    ...overrides,
  };
}

test("serving syncs the relay's models to the session and refreshes the Databricks token", async () => {
  const s = session();
  const ghCalls = [];
  const options = serveOptions({ run: fakeGh(undefined, ghCalls) });
  const served = await serveSeatModels(s, options);
  try {
    assert.equal(s.syncs.length, 1);
    const [first] = s.syncs;
    assert.deepEqual(first.models.map((model) => model.id), ["claude-sonnet-4.5", "databricks.gpt-5.5", "databricks.gpt-4.1"]);
    const swap = first.providers[0].headers["x-databricks-ai-gateway-token"];
    assert.match(swap, /^Bearer dbx-\d+$/);
    assert.ok(first.providers.every((provider) => provider.bearerToken === GH_TOKEN && provider.headers["x-databricks-ai-gateway-token"] === swap));
    assert.deepEqual(served.rowsConfig.app.ownedProviderIds, ["databricks-claude", ...SEAT_PROVIDER_IDS]);
    assert.equal(served.account.login, "Octo");
    assert.equal(await served.current, null);

    // A later sync, as before the token expires, has a new Databricks token and asks gh again.
    assert.equal(await served.sync.refresh("expiry"), true);
    assert.notEqual(s.syncs.at(-1).providers[0].headers["x-databricks-ai-gateway-token"], swap);
    assert.equal(ghCalls.length, 2);

    const files = [readFileSync(join(options.stateDir, CATALOG_FILE), "utf8"), readFileSync(join(options.stateDir, CHECKED_FILE), "utf8")].join("");
    assert.equal(files.includes(GH_TOKEN), false);
    assert.equal(files.includes("dbx-"), false);
  } finally {
    served.sync.stop();
  }
});

test("a later start syncs from the saved catalog before checking GitHub, and withdraws when GitHub disagrees", async () => {
  const options = serveOptions();
  const first = await serveSeatModels(session(), options);
  first.sync.stop();

  const fetchCalls = [];
  const s = session();
  const served = await serveSeatModels(s, { ...options, fetchImpl: fakeFetch({}, fetchCalls) });
  served.sync.stop();
  assert.equal(s.syncs.length, 1);
  assert.equal(await served.current, null);
  assert.deepEqual(fetchCalls.map((call) => call.url), ["https://api.github.com/user", `${GATEWAY}/ai-gateway/v1/models`]);

  // gh now hands out a token GitHub says is someone else's: the synced providers are taken back.
  const other = session();
  const swapped = { run: fakeGh({ "github.com": { Octo: GH_TOKEN } }), fetchImpl: fakeFetch({ users: { [GH_TOKEN]: "mallory" } }) };
  await assert.rejects(serveSeatModels(other, { ...options, ...swapped }), (error) => {
    assert.equal(error.code, "gh_other_account");
    assert.equal(error.account.login, "Octo");
    return true;
  });
  assert.deepEqual(other.syncs.at(-1), { providers: [], models: [] });
});

test("a failure carries the app's account and names the relay in the chat's message", async () => {
  const s = session();
  await assert.rejects(serveSeatModels(s, serveOptions({ run: fakeGh({}) })), (error) => {
    assert.ok(error instanceof SeatError);
    assert.deepEqual([error.code, error.account.login, error.account.host], ["gh_no_account", "Octo", "github.com"]);
    return true;
  });
  assert.equal(s.syncs.length, 0);
  assert.equal(
    seatFailure(MPS, "the GitHub CLI isn't signed in as Octo."),
    `Databricks: GitHub Copilot models through ${MPS} aren't available: the GitHub CLI isn't signed in as Octo.`,
  );
});

test("a gh that loses the account later is reported, and the session keeps its last providers", async () => {
  const accounts = { "github.com": { Octo: GH_TOKEN } };
  const errors = [];
  const s = session();
  const served = await serveSeatModels(s, serveOptions({ run: fakeGh(accounts), onError: (error) => errors.push(error.code) }));
  try {
    delete accounts["github.com"].Octo;
    assert.equal(await served.sync.refresh("expiry"), false);
    assert.deepEqual(errors, ["gh_no_account"]);
    assert.equal(s.syncs.length, 1);
  } finally {
    served.sync.stop();
  }
});

test("the relay's model list failing says so", async () => {
  const options = serveOptions({ fetchImpl: fakeFetch({ modelsStatus: 403 }) });
  await assert.rejects(serveSeatModels(session(), options), { code: "models_failed", message: /answered 403 .*denied/ });
});

test("the recorded gh is used while it exists, else the first in gh's standard folders, else PATH's", () => {
  const present = new Set(["/opt/homebrew/bin/gh", "/usr/local/bin/gh"]);
  const exists = (path) => present.has(path);
  const config = { ghPath: "/usr/local/bin/gh", ghDirs: ["/opt/homebrew/bin", "/usr/local/bin"] };
  assert.equal(resolveGh(config, { exists, platform: "darwin" }), "/usr/local/bin/gh");
  assert.equal(resolveGh({ ...config, ghPath: "/gone/gh" }, { exists, platform: "darwin" }), "/opt/homebrew/bin/gh");
  assert.equal(resolveGh({ ghPath: null, ghDirs: ["/opt/homebrew/bin"] }, { exists, platform: "darwin" }), "/opt/homebrew/bin/gh");
  assert.equal(resolveGh({ ghDirs: ["C:\\Program Files\\GitHub CLI"] }, { exists: (path) => path.endsWith("gh.exe"), platform: "win32" }).endsWith("gh.exe"), true);
  assert.equal(resolveGh({}, { exists }), "gh");
});

test("a missing gh is told the OS's install command, and every fix ends with a new chat", async () => {
  const missing = async () => {
    throw Object.assign(new Error("spawn gh ENOENT"), { code: "ENOENT" });
  };
  await assert.rejects(githubToken(account, { run: missing, install: "Install it with `brew install gh`" }), (error) => {
    assert.match(error.message, /isn't installed\. Install it with `brew install gh`, run `gh auth login --hostname github\.com` as Octo, then start a new chat\.$/);
    return true;
  });
  await assert.rejects(githubToken(account, { run: fakeGh({}) }), { message: /then start a new chat\.$/ });
});

test("a Databricks token that fails while gh runs is a seat failure, not an unhandled rejection", async () => {
  const unhandled = [];
  const listener = (reason) => unhandled.push(reason);
  process.on("unhandledRejection", listener);
  try {
    const options = serveOptions({ config: { seatRelay: RELAY, loginHint: "Sign in to Databricks." } });
    (await serveSeatModels(session(), options)).sync.stop();
    const slowGh = async (argv) => {
      await new Promise((resolve) => setTimeout(resolve, 20));
      return fakeGh()(argv);
    };
    const failing = { ...options, run: slowGh, token: async () => Promise.reject(Object.assign(new Error("no token"), { code: 1 })) };
    await assert.rejects(serveSeatModels(session(), failing));
    await new Promise((resolve) => setTimeout(resolve, 20));
    assert.deepEqual(unhandled, []);
  } finally {
    process.off("unhandledRejection", listener);
  }
});

test("GitHub not answering the re-check keeps serving the confirmed token", async () => {
  const options = serveOptions();
  (await serveSeatModels(session(), options)).sync.stop();
  const offline = async (url, init) => {
    if (String(url).endsWith("/user")) throw Object.assign(new TypeError("fetch failed"), { cause: { code: "ENOTFOUND" } });
    return fakeFetch()(url, init);
  };
  const s = session();
  const served = await serveSeatModels(s, { ...options, fetchImpl: offline });
  served.sync.stop();
  assert.equal(s.syncs.length, 1);
  assert.equal(s.syncs[0].providers[0].bearerToken, GH_TOKEN);
});

test("a changed model list is synced before the saved one's sync stops, and a broken one keeps it", async () => {
  const options = serveOptions();
  (await serveSeatModels(session(), options)).sync.stop();

  const s = session();
  const grown = [...CATALOG, { id: "gpt-5.9", name: "GPT-5.9", capabilities: { type: "chat" }, supported_endpoints: ["/responses"], policy: { state: "enabled" } }];
  const served = await serveSeatModels(s, { ...options, fetchImpl: fakeFetch({ catalog: grown }) });
  const next = await served.current;
  served.sync.stop();
  next.sync.stop();
  assert.equal(s.syncs.length, 2);
  assert.ok(s.syncs[1].models.some((model) => model.id === "databricks.gpt-5.9"));
  assert.ok(next.rowsConfig.app.providers.flatMap((entry) => entry.models).some((row) => row.modelId === "databricks.gpt-5.9"));
  assert.match(readFileSync(join(options.stateDir, CATALOG_FILE), "utf8"), /gpt-5\.9/);

  const t = session();
  const emptied = await serveSeatModels(t, { ...options, fetchImpl: fakeFetch({ catalog: [] }) });
  assert.equal(await emptied.current, null);
  emptied.sync.stop();
  assert.equal(t.syncs.length, 1);
  assert.match(readFileSync(join(options.stateDir, CATALOG_FILE), "utf8"), /gpt-5\.9/);
});

test("a saved catalog is only reused for the same workspace", async () => {
  const options = serveOptions();
  (await serveSeatModels(session(), options)).sync.stop();
  const calls = [];
  const other = { ...RELAY, gatewayBase: "https://other.example.com" };
  const fetchImpl = async (url, init) => {
    calls.push(String(url));
    if (String(url) === "https://other.example.com/ai-gateway/v1/models") return Response.json({ data: CATALOG });
    return fakeFetch()(url, init);
  };
  const served = await serveSeatModels(session(), { ...options, config: { ...options.config, seatRelay: other }, fetchImpl });
  served.sync.stop();
  assert.ok(calls.includes("https://other.example.com/ai-gateway/v1/models"));
  assert.equal(await served.current, null);
});

test("a later sync checks the token with GitHub again, even one confirmed before", async () => {
  const options = serveOptions();
  (await serveSeatModels(session(), options)).sync.stop();
  const users = { [GH_TOKEN]: "octo" };
  const fetchCalls = [];
  const s = session();
  const served = await serveSeatModels(s, { ...options, fetchImpl: fakeFetch({ users }, fetchCalls) });
  try {
    const checks = () => fetchCalls.filter((call) => call.url.endsWith("/user")).length;
    const before = checks();
    delete users[GH_TOKEN];
    assert.equal(await served.sync.refresh("rejected"), false);
    assert.equal(checks(), before + 1);
    assert.equal(s.syncs.length, 1);
  } finally {
    served.sync.stop();
  }
});

test("a later sync keeps the GitHub token when GitHub doesn't answer its check, so the Databricks token still rotates", async () => {
  let offline = false;
  const fetchImpl = async (url, init) => {
    if (offline && String(url).endsWith("/user")) return new Response("{}", { status: 503 });
    return fakeFetch()(url, init);
  };
  const errors = [];
  const s = session();
  const served = await serveSeatModels(s, serveOptions({ fetchImpl, onError: (error) => errors.push(error.code) }));
  try {
    offline = true;
    assert.equal(await served.sync.refresh("expiry"), true);
    assert.equal(s.syncs.length, 2);
    assert.equal(s.syncs[1].providers[0].bearerToken, GH_TOKEN);
    assert.notEqual(s.syncs[1].providers[0].headers["x-databricks-ai-gateway-token"], s.syncs[0].providers[0].headers["x-databricks-ai-gateway-token"]);
    assert.deepEqual(errors, []);
  } finally {
    served.sync.stop();
  }
});

test("a gh that hangs says so instead of asking for a new sign-in", async () => {
  const hangs = async () => {
    throw Object.assign(new Error("timed out"), { code: "TIMEOUT" });
  };
  await assert.rejects(githubToken(account, { run: hangs }), { code: "gh_timeout", message: /didn't answer within 15 s/ });
});
