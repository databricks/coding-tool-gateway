import { existsSync } from "node:fs";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

import { joinSession } from "@github/copilot-sdk/extension";

import { createDebugLog, redact } from "./app-debug.mjs";
import { runningUnderApp } from "./app-host.mjs";
import { removeInBackground } from "./app-remove.mjs";
import { launchRestart, tellRestart } from "./app-restart.mjs";
import { releaseHeldLocks, syncInBackground, withdrawInBackground } from "./app-rows.mjs";
import {
  SYNC_SINCE,
  isProbeSession,
  joinMode,
  joinWithModels,
  readRuntimeState,
  runtimeVersion,
  versionAtLeast,
  writeRuntimeState,
} from "./app-runtime.mjs";
import {
  clearRedirect,
  createSeatRedirect,
  keepAliveOnErrors,
  noteRedirect,
  redirectRefusedBefore,
  redirectSkipReason,
} from "./app-seat-redirect.mjs";
import { SeatError, seatFailure, serveSeatModels } from "./app-seat-github.mjs";
import { shutdownBeforeTerminating } from "./app-state.mjs";
import {
  buildProviders,
  createTokenSource,
  hintFor,
  isAuthRejection,
  loadConfig,
  withLoginHint,
  withSessionId,
} from "./ug-plugin.mjs";

const stateDir = fileURLToPath(new URL(".", import.meta.url));
const debug = createDebugLog(stateDir);
const START_ENV_NAMES = [
  "SESSION_ID",
  "COPILOT_HOME",
  "SystemRoot",
  "SYSTEMROOT",
  "PATH",
  "Path",
  "HTTP_PROXY",
  "HTTPS_PROXY",
  "ALL_PROXY",
  "NO_PROXY",
  "http_proxy",
  "https_proxy",
  "all_proxy",
  "no_proxy",
  "NODE_USE_ENV_PROXY",
  "NODE_EXTRA_CA_CERTS",
];

function startEnvironment(env) {
  const picked = {};
  for (const [name, value] of Object.entries(env)) {
    if (name.startsWith("COPILOT_") || START_ENV_NAMES.includes(name)) picked[name] = value;
  }
  return picked;
}

function configSummary(config) {
  let gatewayHost = null;
  try {
    gatewayHost = config.seatRelay?.gatewayBase ? new URL(config.seatRelay.gatewayBase).host : null;
  } catch {
    gatewayHost = "<unparsed>";
  }
  return {
    remove: config.remove === true,
    seatRelay: Boolean(config.seatRelay),
    providerService: config.seatRelay?.providerService ?? null,
    gatewayHost,
    askGitHub: config.seatRelay?.askGitHub ?? null,
    ugPath: config.ugPath ?? null,
    ugPathExists: typeof config.ugPath === "string" ? existsSync(config.ugPath) : null,
    tokenCommand: config.tokenCommand?.[0] ?? null,
    databricksPath: config.databricksPath ?? null,
    databricksPathExists: typeof config.databricksPath === "string" ? existsSync(config.databricksPath) : null,
    pathDirs: config.pathDirs ?? null,
    providers: config.providers?.length ?? 0,
    models: config.models?.length ?? 0,
    appProviders: config.app?.providers?.length ?? 0,
  };
}

debug("start", {
  platform: process.platform,
  arch: process.arch,
  node: process.version,
  ppid: process.ppid,
  cwd: process.cwd(),
  execPath: process.execPath,
  argv: process.argv,
  stateDir,
  env: startEnvironment(process.env),
});

const fatalHandlers = {};
const fatal = (kind) => (error) => {
  debug("fatal", { kind, message: String(error?.message ?? error), code: error?.code ?? null, stack: error?.stack ?? null });
  // With no other listener the process still ends the way it would have without this one. The
  // handlers go first, or the rethrow lands back here.
  if (process.listenerCount(kind) === 1) {
    for (const [name, handler] of Object.entries(fatalHandlers)) process.off(name, handler);
    process.nextTick(() => {
      throw error;
    });
  }
};
for (const kind of ["uncaughtException", "unhandledRejection"]) {
  fatalHandlers[kind] = fatal(kind);
  process.on(kind, fatalHandlers[kind]);
}
process.on("exit", (code) => {
  releaseHeldLocks();
  debug("exit", { code });
});

let config;
try {
  config = loadConfig(new URL("./config.json", import.meta.url));
} catch (error) {
  debug("fatal", { kind: "config", message: String(error?.message ?? error), code: error?.code ?? null });
  throw error;
}
debug("config", configSummary(config));

const syncOptions = { stateDir };
const logSyncFailure = (message) => {
  debug("log", { message });
  console.error(message);
};
// The extension can start before the app publishes its WebSocket endpoint.
const RETRY_DELAYS_MS = [2_000, 5_000, 10_000];
const PROXIED_MESSAGE =
  "Databricks: this session's GitHub Copilot models aren't going through Unity Gateway, because a proxy " +
  "setting could route the relay's loopback requests through the proxy.";
const RESYNCED_MESSAGE = "Databricks: the gateway rejected the session's Databricks token, so it has a new one now. Send the message again.";
// A 401 on a seat row can be the gateway's, for the Databricks token, or GitHub's, for gh's.
const SEAT_RESYNCED_MESSAGE = "Databricks: this chat's credentials were rejected, so it has new ones now. Send the message again.";
const seatRejectedAgain = (providerService, login) =>
  `Databricks: GitHub Copilot models through ${providerService} were rejected again. Check that the GitHub CLI is signed in as ${login} (\`gh auth status\`) and that \`ug status\` shows no problem, then start a new chat.`;
const SEAT_REFUSED_MESSAGE =
  "Databricks: this session's GitHub Copilot models aren't going through Unity Gateway, because this " +
  "version of the GitHub Copilot app doesn't let ug's plugin redirect them. Use `ug copilot` or VS Code instead.";

async function withRetries(attempt) {
  let result = await attempt();
  for (const ms of RETRY_DELAYS_MS) {
    if (!["not_running", "failed"].includes(result)) break;
    await delay(ms);
    result = await attempt();
  }
  return result;
}

async function main() {
  // The host check lists the processes, which on Windows can take seconds, so the relay starts
  // listening and checks for a proxy meanwhile; the session is only joined once both are known.
  const hostStarted = Date.now();
  const hostCheck = runningUnderApp({ debug }).then((host) => ({ ...host, ms: Date.now() - hostStarted }));
  if (config.remove) {
    const host = await hostCheck;
    const removal = withRetries(() => removeInBackground(config, syncOptions, logSyncFailure)).then((result) => {
      debug("remove", { result });
      return result;
    });
    if (host.app) {
      try {
        const session = await joinSession();
        debug("session.joined", { mode: "remove" });
        await clearRedirect(session);
        debug("redirect.clear", { why: "remove" });
      } catch (error) {
        logSyncFailure(`Databricks models: couldn't join the session: ${error?.message ?? error}`);
      }
    }
    await removal;
    return;
  }
  let redirect = null;
  let listening = null;
  const tokenSource = createTokenSource(config);
  const version = runtimeVersion();
  // From the runtime that refuses an extension's copilotUrl on, the relay's models are ug's own
  // rows, signed in with the GitHub CLI's token for the app's account.
  const seatRows = Boolean(config.seatRelay) && versionAtLeast(version, SYNC_SINCE) === true;
  const skip = seatRows ? "seat rows" : redirectSkipReason(config);
  const sandboxed = skip === "sandboxed";
  debug("redirect.gate", { skip });
  if (!sandboxed && !seatRows) {
    try {
      redirect = createSeatRedirect(config, {
        tokenSource,
        log: logSyncFailure,
        stateDir,
        hostCheck,
        debug,
      });
      listening = redirect?.listen().then(() => null, (error) => error) ?? null;
    } catch (error) {
      listening = Promise.resolve(error);
    }
  }
  const host = await hostCheck;
  if (!host.app) {
    // A Copilot CLI or VS Code session that loaded the app's plugin keeps its own models.
    await listening;
    await redirect?.close();
    await noteRedirect(stateDir, { redirect: "not the app", host: host.via, hostMs: host.ms });
    return;
  }
  let session;
  // session.log is async, and a rejected one must not end the extension.
  const say = (message, level = "error") =>
    Promise.resolve()
      .then(() => session.log(message, { level }))
      .catch(() => {});
  const bearerTokenProvider = withLoginHint(tokenSource, (error) => {
    const hint = hintFor(error, config);
    debug("token.hint", { code: error?.code ?? null, hinted: Boolean(session && hint) });
    if (!session || !hint) return false;
    say(hint);
    return true;
  });
  if (sandboxed) noteRedirect(stateDir, { redirect: "sandboxed", hostMs: host.ms });
  const listenError = await listening;
  if (listenError) {
    logSyncFailure(`Databricks seat relay: not started: ${listenError?.message ?? listenError}`);
    noteRedirect(stateDir, {
      redirect: "not started",
      error: String(listenError?.code ?? listenError?.message ?? listenError),
      hostMs: host.ms,
    });
    redirect = null;
  }
  shutdownBeforeTerminating(redirect ? [(ms) => redirect.shutdown(ms)] : []);
  const recorded = readRuntimeState(stateDir);
  const mode = joinMode({ version, recorded });
  const joining = Date.now();
  let runtime = null;
  const probe = isProbeSession();
  const record = (state) => probe || writeRuntimeState(stateDir, state);
  const pending = (state) => ["no_token", "sync_failed"].includes(state?.models);
  // Every chat's start writes the same record, so a sync that works replaces any pending one.
  const recordSynced = () => {
    if (!runtime) return;
    const own = pending(runtime);
    if (own) {
      runtime.models = "synced";
      delete runtime.error;
    }
    const current = readRuntimeState(stateDir);
    if (current?.time === runtime.time ? own : pending(current)) record(runtime);
  };
  const joined = await joinWithModels(joinSession, {
    providers: buildProviders(config, bearerTokenProvider),
    models: config.models ?? [],
    mode,
    token: bearerTokenProvider,
    invalidate: (rejected) => tokenSource.invalidate(rejected),
    onSynced: recordSynced,
    debug,
  });
  session = joined.session;
  debug("session.joined", {
    mode: "serve",
    join: mode,
    models: joined.models,
    runtimeVersion: version,
    ms: Date.now() - joining,
    redirect: Boolean(redirect),
  });
  runtime = {
    time: new Date().toISOString(),
    runtimeVersion: version,
    join: mode,
    models: joined.models,
    refused: joined.refused ? [joined.refused] : [],
    ...(joined.error ? { error: redact(joined.error) } : {}),
    optionsRefused:
      (mode === "options" && joined.models === "refused") || (mode === "sync" && recorded?.optionsRefused === true),
  };
  if (joined.models === "refused") logSyncFailure(`Databricks models: the GitHub Copilot app refused them: ${redact(joined.error)}`);
  if (!session) {
    record(runtime);
    await redirect?.close();
    return;
  }
  let seat = null;
  let seatMessage = null;
  const seatFailed = (error) => {
    const message = error instanceof SeatError ? error.message : `ug couldn't set them up: ${error?.message ?? error}`;
    debug("seat.failed", { code: error?.code ?? null, message: redact(message) });
    seatMessage = seatFailure(config.seatRelay.providerService, message);
    return message;
  };
  if (seatRows) {
    try {
      seat = await serveSeatModels(session, {
        config,
        token: bearerTokenProvider,
        invalidate: (rejected) => tokenSource.invalidate(rejected),
        sessionHeaders: withSessionId({}, process.env.SESSION_ID),
        stateDir,
        debug,
        onError: seatFailed,
      });
      runtime.models = "seat";
      runtime.seat = { login: seat.account.login, host: seat.account.host };
      debug("seat.served", { login: seat.account.login });
    } catch (error) {
      const message = seatFailed(error);
      runtime.models = "seat_failed";
      runtime.seat = {
        ...(error?.account ? { login: error.account.login, host: error.account.host } : {}),
        error: error?.code ?? "error",
        message: redact(message),
      };
    }
  }
  const syncRows = (rowsConfig) =>
    withRetries(() => syncInBackground(rowsConfig, syncOptions, logSyncFailure)).then((synced) => {
      debug("sync", { result: synced });
      if (synced !== "changed") return null;
      return launchRestart({ ...syncOptions, ugPath: config.ugPath }).then((launched) => {
        debug("restart", { result: launched });
        return launched;
      });
    });
  let restart;
  if (seatRows && !seat) {
    // The picker keeps seat rows an earlier chat wrote: picking one tells the chat what to fix,
    // and the first new chat after the fix serves them without the restart new rows need.
    restart = Promise.resolve(null);
  } else if (joined.models === "refused") {
    // Rows whose session has no provider for them only fail, so a runtime that refused the models
    // gets none.
    restart = withRetries(() => withdrawInBackground(config, syncOptions, logSyncFailure)).then((result) => {
      debug("withdraw", { result });
      return null;
    });
  } else {
    restart = syncRows(seat?.rowsConfig ?? config);
  }
  const toldRefusal = redirect ? redirectRefusedBefore(stateDir) : false;
  // Before anything else: the first turn's calls must already go through.
  if (redirect) {
    if (await redirect.apply(session)) keepAliveOnErrors(logSyncFailure);
    else if (redirect.state === "proxied") say(PROXIED_MESSAGE, "warning");
    else if (redirect.state === "refused") {
      runtime.refused.push(redirect.refused);
      // Every turn of a resumed chat starts a new extension, so a chat is told once.
      if (!toldRefusal) say(SEAT_REFUSED_MESSAGE);
    }
  } else if (versionAtLeast(version, SYNC_SINCE) !== true) {
    // A runtime that refuses the redirect has none to clear, and logs a refusal for each try.
    await clearRedirect(session);
    debug("redirect.clear", { why: sandboxed ? "sandboxed" : "not started" });
  }
  record(runtime);
  // A token that failed during the join had no session to show its hint in.
  bearerTokenProvider.replay();
  session.on((event) => {
    redirect?.handle(event);
    if (!isAuthRejection(event)) return;
    debug("token.invalidate", { type: event.type, statusCode: event.data?.statusCode });
    tokenSource.invalidate();
    const sync = seat?.sync ?? joined.sync;
    if (sync) {
      // The session's providers carry the rejected token until the next sync.
      const resynced = sync.refresh("rejected");
      // App 1.6 shows an extension's error-level lines in the chat, and not its warnings.
      if (event.type === "session.error") {
        resynced.then((synced) => {
          if (!synced) {
            if (seat && seatMessage) say(seatMessage);
          } else if (seat) {
            say(sync.rejectedAgain ? seatRejectedAgain(config.seatRelay.providerService, seat.account.login) : SEAT_RESYNCED_MESSAGE);
          } else {
            say(sync.rejectedAgain ? config.loginHint : RESYNCED_MESSAGE);
          }
        });
      }
      return;
    }
    // The app's own message for a 401 names Copilot's API-key settings, not Databricks sign-in. A
    // line logged before the chat's first turn isn't shown, so a seat failure is told again here.
    if (event.type === "session.error") say(seatMessage ?? config.loginHint);
  });
  // The relay's list changed since the saved one: the session and the picker get the new rows.
  const relisted = seat
    ? seat.current
        .then((next) => {
          if (!next) return null;
          seat.sync = next.sync;
          return syncRows(next.rowsConfig);
        })
        .catch((error) => {
          debug("seat.relist_failed", { message: String(error?.message ?? error) });
          return null;
        })
    : Promise.resolve(null);
  const launched = (await restart) ?? (await relisted);
  if (launched) await tellRestart(session, launched);
}

await main();
