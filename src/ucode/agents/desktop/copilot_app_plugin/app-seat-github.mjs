import { execFile } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, readFileSync, renameSync, unlinkSync, writeFileSync } from "node:fs";
import { join } from "node:path";

import { createProviderSync } from "./app-runtime.mjs";

import {
  AI_GATEWAY_TOKEN_HEADER,
  COPILOT_API_HOST_HEADER,
  GHE_ACCOUNT_HOST,
  MODEL_PROVIDER_SERVICE_HEADER,
  copilotApiHost,
  copilotHostForStatus,
  loadSystemCertificates,
} from "./app-seat-relay.mjs";
import { childEnv } from "./ug-plugin.mjs";

// Seat-subscription (relayed) models as ug's own BYOK rows. The app signs in to GitHub itself and
// never hands an extension its credential, so the GitHub token comes from the GitHub CLI, and only
// for the account the app is signed in as: gitHubAuth.getStatus() names it without a credential.
// Each request then goes straight to the gateway's seat relay with that token in Authorization and
// a Databricks token in the swap header; the gateway passes the GitHub token on and keeps nothing.

// Python's copilot_app._ID_NAMESPACE, so both sides derive the same provider and row ids.
const ID_NAMESPACE = "6f1c2a4e-5d1b-4c39-9a57-0d2b8e7f4a11";
export const SEAT_PROVIDERS = [
  { key: "seat-claude", name: "GitHub Copilot Claude (Databricks)", wire: "anthropic" },
  { key: "seat-gpt", name: "GitHub Copilot GPT (Databricks)", wire: "responses" },
  { key: "seat-other", name: "GitHub Copilot models (Databricks)", wire: "completions" },
];
export const SEAT_LABEL_SUFFIX = " (Copilot via Databricks)";
// The gateway's seat relay accepts only these GitHub credentials.
const RELAYED_TOKEN_PREFIXES = ["gho_", "ghu_", "github_pat_"];
const GH_TIMEOUT_MS = 15_000;
const LOOKUP_TIMEOUT_MS = 15_000;
const PLACEHOLDER_KEY = "ug-placeholder-not-a-secret";
// The runtime asks for 32K output tokens and fails a turn on a model that advertises fewer.
const MIN_OUTPUT_TOKENS = 32_000;

// GitHub not answering the account check says nothing about the token.
const TRANSIENT_CHECKS = ["github_unreachable", "github_check_failed"];
// Each chat starts the extension again, which asks gh again.
const RETRY = "start a new chat";

export class SeatError extends Error {
  constructor(code, message) {
    super(message);
    this.code = code;
  }
}

// What the chat, and `ug status` from the runtime record, say when the relay's models can't be served.
export function seatFailure(providerService, reason) {
  return `Databricks: GitHub Copilot models through ${providerService} aren't available: ${reason}`;
}

export function uuid5(name, namespace = ID_NAMESPACE) {
  const bytes = createHash("sha1")
    .update(Buffer.from(namespace.replace(/-/g, ""), "hex"))
    .update(name, "utf8")
    .digest()
    .subarray(0, 16);
  bytes[6] = (bytes[6] & 0x0f) | 0x50;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = bytes.toString("hex");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

export const providerId = (key) => uuid5(`provider/${key}`);
export const SEAT_PROVIDER_IDS = SEAT_PROVIDERS.map((spec) => providerId(spec.key));

// The GitHub host gh knows the account by: `github.com`, or a GHE.com tenant's own host. Null for
// any other host, which gets no GitHub token.
function accountHost(status) {
  const raw = typeof status?.host === "string" ? status.host : "";
  const host = raw.toLowerCase().replace(/^[a-z]+:\/\//, "").replace(/[/:].*$/, "") || "github.com";
  return host === "github.com" || GHE_ACCOUNT_HOST.test(host) ? host : null;
}

// Who the app's session is signed in as, from getStatus, which never carries the credential.
export async function seatAccount(session) {
  const status = await session.rpc.gitHubAuth.getStatus();
  const login = status?.login ?? status?.copilotUser?.login;
  if (!status?.isAuthenticated || typeof login !== "string" || !login) {
    throw new SeatError("app_signed_out", "Sign in to GitHub in the GitHub Copilot app first.");
  }
  const host = accountHost(status);
  if (!host) {
    throw new SeatError("unsupported_host", `ug's plugin supports GitHub Copilot accounts on github.com and GHE.com, not ${status.host}.`);
  }
  const listed = copilotApiHost(status.copilotUser?.endpoints?.api);
  const apiHost = listed ?? copilotHostForStatus(status);
  return {
    login,
    host,
    apiHost,
    apiHostFrom: listed ? "endpoints" : apiHost ? "plan" : null,
    plan: status.copilotPlan ?? status.copilotUser?.copilot_plan ?? null,
  };
}

export function runGh(argv, env) {
  return new Promise((resolve, reject) => {
    execFile(argv[0], argv.slice(1), { env, timeout: GH_TIMEOUT_MS }, (error, stdout, stderr) => {
      if (error) {
        const failure = new Error(String(stderr || error.message).trim().split("\n").pop());
        failure.code = error.killed ? "TIMEOUT" : error.code;
        failure.stderr = String(stderr ?? "");
        reject(failure);
        return;
      }
      resolve(String(stdout).trim());
    });
  });
}

function apiBase(host) {
  return host === "github.com" ? "https://api.github.com" : `https://api.${host}`;
}

// The GitHub CLI's token for exactly ``account``: never gh's active account when it is another
// one, and checked against GitHub, since GH_TOKEN or a stale entry can stand in for the stored one.
// gh matches `--user` case-sensitively, and GitHub logins aren't: gh's own spelling of the app's
// login, from its account list (no tokens), or null.
async function ghLogin(account, gh, env, run) {
  try {
    const listed = JSON.parse(await run([gh, "auth", "status", "--hostname", account.host, "--json", "hosts"], env));
    const logins = (listed?.hosts?.[account.host] ?? []).map((entry) => entry?.login).filter((login) => typeof login === "string");
    return logins.find((login) => login.toLowerCase() === account.login.toLowerCase()) ?? null;
  } catch {
    return null;
  }
}

// The gh configure found, or the first in gh's standard folders when it's gone or none was found,
// so a gh installed after configure works; else whichever gh the app's PATH has.
export function resolveGh(config, { exists = existsSync, platform = process.platform } = {}) {
  const name = platform === "win32" ? "gh.exe" : "gh";
  const candidates = [config.ghPath, ...(config.ghDirs ?? []).map((dir) => join(dir, name))];
  return candidates.find((path) => typeof path === "string" && path && exists(path)) ?? "gh";
}

export async function githubToken(account, { gh = "gh", env = process.env, run = runGh, fetchImpl = fetch, userAgent, checked = () => false, install } = {}) {
  const signIn = `gh auth login --hostname ${account.host}`;
  const ask = (login) => run([gh, "auth", "token", "--hostname", account.host, "--user", login], env);
  let token;
  try {
    token = await ask(account.login).catch(async (error) => {
      if (error.code === "ENOENT") throw error;
      const spelled = await ghLogin(account, gh, env, run);
      if (!spelled || spelled === account.login) throw error;
      return ask(spelled);
    });
  } catch (error) {
    if (error.code === "ENOENT") {
      throw new SeatError(
        "gh_missing",
        `the GitHub CLI (gh) isn't installed. ${install ?? "Install it from https://cli.github.com"}, run \`${signIn}\` as ${account.login}, then ${RETRY}.`,
      );
    }
    if (error.code === "TIMEOUT") {
      throw new SeatError(
        "gh_timeout",
        `the GitHub CLI didn't answer within ${GH_TIMEOUT_MS / 1000} s (it may be waiting for the keychain to unlock). Run \`gh auth status\` in a terminal, then ${RETRY}.`,
      );
    }
    if (/unknown flag:? --user/.test(`${error.stderr ?? ""} ${error.message}`)) {
      throw new SeatError(
        "gh_outdated",
        `this GitHub CLI can't pick the account to use (that needs gh 2.40 or later). Update gh, make sure it's signed in as ${account.login}, then ${RETRY}.`,
      );
    }
    throw new SeatError(
      "gh_no_account",
      `the GitHub CLI isn't signed in as ${account.login}, the account this app uses. Run \`${signIn}\` as ${account.login}, then ${RETRY}.`,
    );
  }
  if (!token) throw new SeatError("gh_no_account", `the GitHub CLI has no token for ${account.login}. Run \`${signIn}\`.`);
  if (!RELAYED_TOKEN_PREFIXES.some((prefix) => token.startsWith(prefix))) {
    throw new SeatError(
      "gh_token_kind",
      `the GitHub CLI's credential for ${account.login} is a kind the gateway doesn't accept (it takes OAuth and fine-grained tokens). Run \`${signIn} --web\` again.`,
    );
  }
  // A token GitHub already confirmed for this account skips the round trip: it would delay the
  // first sync past the chat's first model call.
  if (checked(token)) return token;
  return checkLogin(account, token, { fetchImpl, userAgent });
}

// Whether ``token`` is ``account``'s, per GitHub; throws a SeatError when it isn't.
export async function checkLogin(account, token, { fetchImpl = fetch, userAgent } = {}) {
  const signIn = `gh auth login --hostname ${account.host}`;
  let response;
  try {
    response = await fetchImpl(`${apiBase(account.host)}/user`, {
      headers: { Authorization: `Bearer ${token}`, Accept: "application/vnd.github+json", "User-Agent": userAgent ?? "ucode" },
      signal: AbortSignal.timeout(LOOKUP_TIMEOUT_MS),
    });
  } catch (error) {
    throw new SeatError("github_unreachable", `ug couldn't reach GitHub to check the GitHub CLI's account: ${error?.cause?.code ?? error?.name ?? "error"}.`);
  }
  if (response.status === 401) {
    throw new SeatError("gh_token_rejected", `GitHub rejected the GitHub CLI's token for ${account.login}. Run \`${signIn}\` again.`);
  }
  if (!response.ok) throw new SeatError("github_check_failed", `GitHub answered ${response.status} to the GitHub CLI's account check.`);
  const login = (await response.json().catch(() => ({})))?.login;
  if (typeof login !== "string" || login.toLowerCase() !== account.login.toLowerCase()) {
    throw new SeatError(
      "gh_other_account",
      `the GitHub CLI's token belongs to ${login ?? "another account"}, not ${account.login}, the account this app uses. Run \`${signIn}\` as ${account.login}, then ${RETRY}.`,
    );
  }
  return token;
}

export function seatHeaders(relay, apiHost) {
  return {
    ...(relay.headers ?? {}),
    [MODEL_PROVIDER_SERVICE_HEADER]: relay.providerService,
    [COPILOT_API_HOST_HEADER]: apiHost,
  };
}

// The relay's model list, as Copilot's own `/models` gives it.
export async function fetchSeatModels(relay, { githubToken: token, databricksToken, apiHost, fetchImpl = fetch, userAgent }) {
  const response = await fetchImpl(`${relay.gatewayBase}/ai-gateway/v1/models`, {
    headers: {
      ...seatHeaders(relay, apiHost),
      Authorization: `Bearer ${token}`,
      [AI_GATEWAY_TOKEN_HEADER]: `Bearer ${databricksToken}`,
      "User-Agent": userAgent ?? "ucode",
      Accept: "application/json",
    },
    signal: AbortSignal.timeout(LOOKUP_TIMEOUT_MS),
  });
  const text = await response.text();
  if (!response.ok) {
    let message = text.slice(0, 300);
    try {
      message = JSON.parse(text)?.message ?? JSON.parse(text)?.error?.message ?? message;
    } catch {}
    throw new SeatError("models_failed", `the gateway answered ${response.status} for ${relay.providerService}'s models: ${message}`);
  }
  const body = JSON.parse(text);
  return Array.isArray(body?.data) ? body.data : Array.isArray(body) ? body : [];
}

// Which of ug's seat providers serves a Copilot catalog model, from the endpoints it lists.
export function seatWire(model) {
  const endpoints = Array.isArray(model?.supported_endpoints) ? model.supported_endpoints : [];
  if (endpoints.includes("/v1/messages")) return "anthropic";
  if (endpoints.includes("/responses")) return "responses";
  if (endpoints.length === 0 || endpoints.includes("/chat/completions")) return "completions";
  return null;
}

// The relay passes Copilot's whole catalog through, with `model_picker_enabled` false on every
// model; the seat's own policy says which ones it may use.
function chatModel(model) {
  if (!model || typeof model.id !== "string") return false;
  return model.capabilities?.type === "chat" && model.policy?.state === "enabled";
}

// As copilot_app._own_model_id: a row with a Copilot catalog model's id gets the app's own
// settings for that model, which Claude rows want; for any other model the runtime then ignores
// ug's provider and sends the turn without its credentials.
function ownModelId(model) {
  return model.split(".").length > 2 ? model : `databricks.${model}`;
}

// ug's providers, session models and app rows for the relay's catalog.
export function seatRows(catalog, relay) {
  const base = relay.gatewayBase.replace(/\/+$/, "");
  const byWire = new Map(SEAT_PROVIDERS.map((spec) => [spec.wire, []]));
  const seen = new Set();
  for (const model of catalog) {
    const wire = chatModel(model) ? seatWire(model) : null;
    if (!wire || seen.has(model.id)) continue;
    seen.add(model.id);
    byWire.get(wire).push(model);
  }
  const providers = [];
  const models = [];
  const app = [];
  for (const spec of SEAT_PROVIDERS) {
    const listed = byWire.get(spec.wire);
    if (!listed.length) continue;
    const id = providerId(spec.key);
    const anthropic = spec.wire === "anthropic";
    const basePath = anthropic ? "/ai-gateway/anthropic" : "/ai-gateway/openai/v1";
    providers.push({
      name: id,
      type: anthropic ? "anthropic" : "openai",
      baseUrl: base + basePath,
      ...(anthropic ? {} : { wireApi: spec.wire }),
    });
    const rows = [];
    for (const model of listed) {
      const rowId = anthropic ? model.id : ownModelId(model.id);
      const { max_output_tokens: output, ...limits } = model.capabilities?.limits ?? {};
      if (output >= MIN_OUTPUT_TOKENS) limits.max_output_tokens = output;
      const vision = model.capabilities?.supports?.vision === true;
      const label = `${model.name ?? model.id}${SEAT_LABEL_SUFFIX}`;
      models.push({
        id: rowId,
        modelId: rowId,
        provider: id,
        wireModel: model.id,
        name: label,
        ...(limits.max_prompt_tokens ? { maxPromptTokens: limits.max_prompt_tokens } : {}),
        ...(limits.max_output_tokens ? { maxOutputTokens: limits.max_output_tokens } : {}),
        ...(limits.max_context_window_tokens ? { maxContextWindowTokens: limits.max_context_window_tokens } : {}),
        ...(vision ? { capabilities: { supports: { vision: true } } } : {}),
      });
      rows.push({
        id: uuid5(`model/${spec.key}/${rowId}`),
        providerId: id,
        modelId: rowId,
        wireModel: model.id,
        displayName: label,
        supportsVision: vision,
        ...(spec.wire === "responses" ? { wireApiOverride: "responses" } : {}),
        ...(limits.max_prompt_tokens ? { maxPromptTokens: limits.max_prompt_tokens } : {}),
        ...(limits.max_output_tokens ? { maxOutputTokens: limits.max_output_tokens } : {}),
      });
    }
    app.push({
      provider: {
        id,
        name: spec.name,
        kind: anthropic ? "anthropic" : "custom",
        settings: {
          baseUrl: base + basePath,
          wireApi: anthropic ? "completions" : spec.wire,
          authKind: anthropic ? "api_key" : "none",
          headersJson: "{}",
        },
      },
      secret: anthropic ? { kind: "apiKey", value: PLACEHOLDER_KEY } : null,
      models: rows,
    });
  }
  return { providers, models, app };
}

// The providers as one sync carries them: the GitHub token in Authorization, and the Databricks
// token ``databricksToken`` in the swap header, which the sync replaces before it expires.
export function seatWireProviders(providers, { relay, apiHost, githubToken: token, sessionHeaders = {} }) {
  return (databricksToken) =>
    providers.map((provider) => ({
      ...provider,
      headers: { ...sessionHeaders, ...seatHeaders(relay, apiHost), [AI_GATEWAY_TOKEN_HEADER]: `Bearer ${databricksToken}` },
      bearerToken: token,
    }));
}

// A short fingerprint of a credential for logs; never the value.
export function fingerprint(value) {
  return createHash("sha256").update(String(value)).digest("hex").slice(0, 8);
}

// The catalog fields ug's rows use, kept between extension starts: every turn of a chat starts a
// new extension, and its first model call doesn't wait for the providers, so they must be synced
// before the relay's model list could be fetched again. Holds no credential.
export const CATALOG_FILE = "seat-catalog.json";
// Which gh token GitHub last confirmed for which account, by digest; never the token.
export const CHECKED_FILE = "seat-checked.json";

function tokenDigest(token) {
  return createHash("sha256").update(token).digest("hex");
}

function readChecked(stateDir, account) {
  try {
    const saved = JSON.parse(readFileSync(join(stateDir, CHECKED_FILE), "utf8"));
    return saved?.login === account.login.toLowerCase() && saved?.host === account.host ? saved.digest : null;
  } catch {
    return null;
  }
}

function writeChecked(stateDir, account, token) {
  const path = join(stateDir, CHECKED_FILE);
  const temp = `${path}.${process.pid}.tmp`;
  try {
    writeFileSync(temp, JSON.stringify({ login: account.login.toLowerCase(), host: account.host, digest: tokenDigest(token) }));
    renameSync(temp, path);
  } catch {}
}

function trimmed(model) {
  const { type, limits, supports } = model.capabilities ?? {};
  return {
    id: model.id,
    name: model.name,
    capabilities: { type, limits, supports: { vision: supports?.vision === true } },
    supported_endpoints: model.supported_endpoints,
    policy: { state: model.policy?.state },
  };
}

function readCatalog(stateDir, key) {
  try {
    const saved = JSON.parse(readFileSync(join(stateDir, CATALOG_FILE), "utf8"));
    return saved?.key === key && Array.isArray(saved.catalog) ? saved.catalog : null;
  } catch {
    return null;
  }
}

function writeCatalog(stateDir, key, catalog) {
  const path = join(stateDir, CATALOG_FILE);
  const temp = `${path}.${process.pid}.tmp`;
  try {
    writeFileSync(temp, `${JSON.stringify({ key, catalog })}\n`);
    renameSync(temp, path);
  } catch {}
}

// Serves the relay's models in ``session``: finds the app's account, gets gh's token for it, and
// syncs ug's providers for the relay's models, from the saved catalog when there is one; the
// relay's current list follows. Resolves to the provider sync and the plugin config whose rows go
// to the app's picker, plus ``current``, which resolves to a newer such config when the list
// changed, or null. Throws a SeatError whose message the chat shows.
export async function serveSeatModels(
  session,
  { config, token, invalidate, stateDir, debug = () => {}, onError = () => {}, sessionHeaders = {}, fetchImpl = fetch, run = runGh, now = Date.now },
) {
  const started = now();
  const relay = config.seatRelay;
  // A workstation behind TLS inspection needs the system store for GitHub and the gateway.
  debug("seat.certificates", { systemStore: loadSystemCertificates() });
  const account = await seatAccount(session);
  debug("seat.account", { ...account, ms: now() - started });
  try {
    return await serveAccount(session, account, { config, token, invalidate, stateDir, debug, onError, sessionHeaders, fetchImpl, run, now, started });
  } catch (error) {
    if (error && typeof error === "object") error.account ??= account;
    throw error;
  }
}

async function serveAccount(session, account, { config, token, invalidate, stateDir, debug, onError, sessionHeaders, fetchImpl, run, now, started }) {
  const relay = config.seatRelay;
  if (!account.apiHost) {
    throw new SeatError("no_api_host", "ug couldn't tell this account's GitHub Copilot API host. Sign in to the GitHub Copilot app again.");
  }
  const known = readChecked(stateDir, account);
  const lookup = {
    gh: resolveGh(config),
    install: config.ghInstall,
    env: childEnv(config),
    run,
    fetchImpl,
    userAgent: relay.userAgent,
    checked: (value) => known !== null && tokenDigest(value) === known,
  };
  debug("seat.gh", { path: lookup.gh, recorded: lookup.gh === config.ghPath });
  const databricks = token().catch((error) => {
    throw new SeatError("no_databricks_token", config.loginHint ?? String(error?.message ?? error));
  });
  // Awaited only once the model list is fetched, which a saved catalog defers.
  databricks.catch(() => {});
  let github = await githubToken(account, lookup);
  const reused = lookup.checked(github);
  debug("seat.github", { kind: github.slice(0, 4), fp: fingerprint(github), reused, ms: now() - started });
  // A reused confirmation is checked again after the sync; the sync stops when GitHub says the
  // token is someone else's or revoked, and keeps going when GitHub just didn't answer.
  const confirmed = reused
    ? checkLogin(account, github, lookup).then(() => null, (error) => error)
    : (writeChecked(stateDir, account, github), Promise.resolve(null));
  const key = `${relay.gatewayBase} ${relay.providerService} ${account.login.toLowerCase()} ${account.apiHost}`;
  const owned = [...new Set([...(config.app?.ownedProviderIds ?? []), ...SEAT_PROVIDER_IDS])];
  const fetchCatalog = async () =>
    (await fetchSeatModels(relay, { githubToken: github, databricksToken: await databricks, apiHost: account.apiHost, fetchImpl, userAgent: relay.userAgent })).map(trimmed);
  let fresh = false;
  let catalog = readCatalog(stateDir, key);
  if (!catalog) {
    catalog = await fetchCatalog();
    fresh = true;
    writeCatalog(stateDir, key, catalog);
  }
  let checked = true;
  const serve = async (listed) => {
    const rows = seatRows(listed, relay);
    debug("seat.models", { listed: listed.length, fresh, served: rows.models.map((model) => `${model.provider.slice(0, 8)}/${model.id}`) });
    if (!rows.models.length) throw new SeatError("no_models", `${relay.providerService} has no GitHub Copilot models this account can use.`);
    const sync = createProviderSync(session, {
      providers: rows.providers,
      models: rows.models,
      token,
      invalidate,
      // gh and GitHub are asked again on each later sync, so a new `gh auth login` or a revoked
      // token shows up; only the first sync may skip GitHub for a token it confirmed before.
      wire: async (value) => {
        if (!checked) {
          try {
            github = await githubToken(account, { ...lookup, checked: () => false });
          } catch (error) {
            // A blip at GitHub mustn't hold back the Databricks token's re-sync.
            if (!TRANSIENT_CHECKS.includes(error?.code)) {
              onError(error);
              throw error;
            }
            debug("seat.recheck_skipped", { code: error.code });
          }
        }
        checked = false;
        debug("seat.wire", { fp: fingerprint(github), databricks: fingerprint(value), ms: now() - started });
        return seatWireProviders(rows.providers, { relay, apiHost: account.apiHost, githubToken: github, sessionHeaders })(value);
      },
      debug,
    });
    try {
      await sync.start();
    } catch (error) {
      sync.stop();
      throw error;
    }
    return { sync, rowsConfig: { ...config, app: { providers: rows.app, ownedProviderIds: owned } } };
  };
  const served = await serve(catalog);
  const failed = await confirmed;
  const refused = failed && !TRANSIENT_CHECKS.includes(failed.code) ? failed : null;
  if (failed && !refused) debug("seat.recheck_skipped", { code: failed.code });
  if (refused) {
    served.sync.stop();
    await Promise.resolve()
      .then(() => session.rpc.provider.sync({ providers: [], models: [] }))
      .catch(() => {});
    try {
      unlinkSync(join(stateDir, CHECKED_FILE));
    } catch {}
    throw refused;
  }
  if (reused && !failed) writeChecked(stateDir, account, github);
  // The session keeps the saved catalog's providers until the new list's are synced.
  const current = fresh
    ? Promise.resolve(null)
    : fetchCatalog()
        .then(async (listed) => {
          if (JSON.stringify(listed) === JSON.stringify(catalog)) return null;
          checked = true;
          const next = await serve(listed);
          served.sync.stop();
          writeCatalog(stateDir, key, listed);
          return next;
        })
        .catch((error) => {
          checked = false;
          debug("seat.catalog_failed", { code: error?.code ?? null, message: String(error?.message ?? error) });
          return null;
        });
  return { account, ...served, current };
}
