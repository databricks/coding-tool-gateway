import type { EngineInterface, On } from 'claude-code';
import {
  DEFAULT_MODEL_FIELD, DEFAULT_RECIPE, DISABLED_RECIPE, RECIPE_FIELD, envDisabled, isAutoModel,
} from './constants.ts';
import { mergeExtraBody } from './extra-body.ts';
import { isRoutingEnabled } from './routing-state.ts';

// Writes the launch's smart-router recipe into `CLAUDE_CODE_EXTRA_BODY`, which Claude's security
// default reserves to policy-tier mods and denies to the user-tier session mod. ug installs it
// beside ug-headers as the organization's mod and lists it with it in the managed prepend tier.
// A `/smart-router` toggle lands in the environment during its command, and this mod re-reads
// the flags on every turn step, so the next request carries it whatever the order of the mods.
// Only the recipe and launch-model fields in the request body are managed; other fields and
// unrouted bodies are left untouched. The mod also tags Claude's entrypoint for published
// configurations, which enable the recipe mod without the launch-header mod.

// Preserve Claude's entrypoint for gateway interaction-mode parsing.
export function withEntrypoint(headers: string | undefined, interactive: boolean | undefined, runningVersion?: string): string | undefined {
  if (headers === undefined || typeof interactive !== 'boolean') return undefined;
  const lines = headers.split(/\r?\n/);
  const index = lines.findIndex((line) => /^user-agent\s*:/i.test(line));
  if (index < 0) return undefined;
  const value = lines[index].slice(lines[index].indexOf(':') + 1).trim();
  const configuredVersion = /^ucode\/\S+ claude\/(unknown|\d[A-Za-z0-9._+-]*)(?=\s|$)/.exec(value)?.[1];
  if (!configuredVersion) return undefined;
  const owned = /(?:^|\s)claude-code\/\S+ \(external, (?:cli|sdk-cli)\)(?=\s|$)/.exec(value);
  const remaining = owned ? value.slice(0, owned.index) + value.slice(owned.index + owned[0].length) : value;
  if (/(?:^|\s)claude-(?:cli|code)\//i.test(remaining)) return undefined;
  const validVersion = /^\d[A-Za-z0-9._+-]*$/;
  const version = [runningVersion, configuredVersion].find((v) => v !== undefined && validVersion.test(v));
  if (!version) return undefined;
  const token = `claude-code/${version} (external, ${interactive ? 'cli' : 'sdk-cli'})`;
  const insertAt = /\s+\([^()]*;[^()]*\)$/.exec(value)?.index ?? value.length;
  const tagged = owned
    ? `${value.slice(0, owned.index)} ${token}${value.slice(owned.index + owned[0].length)}`
    : `${value.slice(0, insertAt)} ${token}${value.slice(insertAt)}`;
  if (tagged === value) return undefined;
  lines[index] = `User-Agent: ${tagged}`;
  return lines.join(headers.includes('\r\n') ? '\r\n' : '\n');
}

async function applyEntrypoint($: EngineInterface, interactive: boolean | undefined, version: string | undefined): Promise<void> {
  try {
    const headers = await $.env.get('ANTHROPIC_CUSTOM_HEADERS');
    const tagged = withEntrypoint(headers, interactive, version);
    if (tagged !== undefined) await $.env.set('ANTHROPIC_CUSTOM_HEADERS', tagged);
  } catch {
    // Attribution is best-effort; never block the recipe or the turn.
  }
}

interface LaunchModel { value?: string; read?: boolean; gate?: boolean }

// One stable ring key — the store is a persistent per-plugin file — keeps the newest
// sessions' snapshots without growing with sessions.
const LAUNCH_MODEL_KEY = 'launch-model';
const LAUNCH_MODEL_KEEP = 8;

interface LaunchSnapshot {id: string; model: string}

function launchSnapshots(raw: unknown): LaunchSnapshot[] {
  // Bad stored JSON reads as empty, so the next capture overwrites it.
  let value = raw;
  if (typeof raw === 'string') {
    try {
      value = JSON.parse(raw);
    } catch {
      return [];
    }
  }
  return Array.isArray(value)
    ? value.filter(
        (entry): entry is LaunchSnapshot =>
          typeof entry === 'object'
          && entry !== null
          && typeof entry.id === 'string'
          && typeof entry.model === 'string',
      )
    : [];
}

async function captureLaunchModel($: EngineInterface, launch: LaunchModel, reported: unknown): Promise<void> {
  if (launch.read) return;
  launch.read = true;
  try {
    // The launch's own model beats the session's report: first-prompt routing switches the
    // session before the mod reads it. An Auto launch's marker already carries its main
    // model; an alias with no marker is omitted rather than guessed.
    if (typeof reported === 'string' && reported && !isAutoModel(reported)) {
      launch.value = reported;
      return;
    }
    const model = await $.session.model();
    if (typeof model !== 'string' || !model) return;
    if (!isAutoModel(model)) launch.value = model;
  } catch {
    // A session that cannot report its model still starts; the field is just skipped.
  }
}

// Resolves the launch gate and, when reporting is on, the launch model: the marker, else
// the session's stored snapshot, else one capture-once session read. session.start runs
// this before the first apply; a module loaded after session.start (Cowork can) resolves
// it lazily from apply instead, so the field is neither dropped nor captured twice.
async function resolveLaunchModel(
  $: EngineInterface,
  launch: LaunchModel,
  flags?: Record<string, unknown> | null,
): Promise<void> {
  // The gate is a launch property with no mid-session writer, unlike the routing flags.
  launch.gate = !envDisabled(await $.env.get('UG_CLAUDE_SEND_DEFAULT_MODEL'));
  if (!launch.gate) return;
  // The marker is read once here and threaded through the capture. A session that is not
  // ug's never sends the field, so it neither captures nor spends a ring entry.
  const reported = await $.env.get('UG_CLAUDE_LAUNCH_MODEL');
  const knownFlags = flags === undefined ? await routingFlags($) : flags;
  if (typeof reported !== 'string' && knownFlags === null) return;
  try {
    // Keyed by session id so reloads preserve the first capture; '' records no model.
    const id = await $.session.id();
    const snapshots = launchSnapshots(await $.store.get(LAUNCH_MODEL_KEY));
    const saved = snapshots.find(snapshot => snapshot.id === id);
    // The marker names this launch's model, so it also updates a resume that kept
    // the id; without one (a reload) the snapshot keeps the first capture.
    if (typeof reported === 'string' && reported && !isAutoModel(reported)) {
      launch.read = true;
      launch.value = reported;
    } else if (saved) {
      launch.read = true;
      launch.value = saved.model || undefined;
    } else {
      await captureLaunchModel($, launch, reported);
    }
    // An unchanged newest entry skips the non-atomic read-modify-write entirely.
    const model = launch.value ?? '';
    if (snapshots[0]?.id !== id || snapshots[0].model !== model) {
      await $.store.set(LAUNCH_MODEL_KEY, JSON.stringify(
        [{id, model}, ...snapshots.filter(snapshot => snapshot.id !== id)]
          .slice(0, LAUNCH_MODEL_KEEP),
      ));
    }
  } catch {
    // A store that cannot answer still starts the session: capture plainly.
    await captureLaunchModel($, launch, reported);
  }
}

async function routingFlags($: EngineInterface): Promise<Record<string, unknown> | null> {
  // Claude's capability scanner requires literal environment-variable names.
  const environment: Record<string, unknown> = {
    ENABLE_SMART_ROUTING_V2: await $.env.get('ENABLE_SMART_ROUTING_V2'),
    ENABLE_SMART_ROUTING_SUBAGENT_ONLY: await $.env.get('ENABLE_SMART_ROUTING_SUBAGENT_ONLY'),
  };
  // No routing flags in the environment: not a ug-routed launch, so the body is not ours.
  if (!Object.values(environment).some((value) => typeof value === 'string')) return null;
  const sessionFile = await $.env.get('UCODE_SESSION_ENV_FILE');
  if (sessionFile) {
    try {
      const controls = JSON.parse(await $.fs.read(sessionFile));
      for (const key of Object.keys(environment)) {
        if (typeof controls?.[key] === 'string') environment[key] = controls[key];
      }
      if (sessionFile.endsWith('.cowork.json')) {
        environment.ENABLE_SMART_ROUTING_SUBAGENT_ONLY = controls?.ENABLE_SMART_ROUTING_SUBAGENT_ONLY === '1' ? '1' : '0';
      }
    } catch {
      if (sessionFile.endsWith('.cowork.json')) {
        environment.ENABLE_SMART_ROUTING_SUBAGENT_ONLY = '0';
      }
      // Match the routing hooks' inherited-environment fallback for unreadable controls.
    }
  }
  if (sessionFile?.endsWith('.cowork.json')) environment.ENABLE_SMART_ROUTING_V2 = '0';
  return environment;
}

async function isCowork($: EngineInterface): Promise<boolean> {
  return (await $.env.get('UCODE_SESSION_ENV_FILE'))?.endsWith('.cowork.json') === true;
}

async function childStateKey($: EngineInterface, agentId: string): Promise<string> {
  return `cowork:${await $.session.id()}:${agentId}`;
}

async function apply(
  $: EngineInterface,
  launch: LaunchModel,
  flags?: Record<string, unknown> | null,
  recordDisabledRecipe = false,
): Promise<void> {
  if (flags === undefined) flags = await routingFlags($);
  const launchModel = await $.env.get('UG_CLAUDE_LAUNCH_MODEL');
  // A ug launch carries routing flags or its launch-model marker; neither means the
  // session is not ug's, and its body is left alone. The marker is inherited by a plain
  // claude subprocess of a ug session, which counts as part of that session.
  if (flags === null && typeof launchModel !== 'string') return;
  if (launch.gate === undefined) await resolveLaunchModel($, launch, flags);
  const current = await $.env.get('CLAUDE_CODE_EXTRA_BODY');
  let body: Record<string, unknown>;
  try {
    const parsed: unknown = current ? JSON.parse(current) : {};
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return;
    body = parsed;
  } catch {
    return; // A caller body that is not a JSON object is left alone.
  }
  // The recipe: a routed session carries one, a disabled session only rewrites one already
  // there, and a body ug never routed gains none.
  let recipe: string | undefined;
  if (flags !== null && isRoutingEnabled(flags)) {
    const configured = await $.env.get('SMART_ROUTER_NAME');
    recipe = typeof configured === 'string' && configured.trim() ? configured : DEFAULT_RECIPE;
  } else if (flags !== null && recordDisabledRecipe) {
    // Explicit task controls record off even when a settings reload dropped the recipe field;
    // a session carrying only the marker never routed, so nothing is recorded for it.
    recipe = DISABLED_RECIPE;
  } else if (flags !== null && RECIPE_FIELD in body) {
    recipe = DISABLED_RECIPE;
  }
  // The model field: sent by a launch that captured one unless it opted out, and dropped
  // from any body ug manages that would keep a stale one instead.
  const fields: Record<string, unknown> = {};
  if (recipe !== undefined && body[RECIPE_FIELD] !== recipe) fields[RECIPE_FIELD] = recipe;
  if (launch.gate && launch.value) {
    if (body[DEFAULT_MODEL_FIELD] !== launch.value) fields[DEFAULT_MODEL_FIELD] = launch.value;
  } else if (DEFAULT_MODEL_FIELD in body) {
    fields[DEFAULT_MODEL_FIELD] = undefined; // Dropped by the JSON merge.
  }
  // Nothing added or removed leaves the caller's body byte-identical.
  if (Object.keys(fields).length === 0) return;
  const merged = mergeExtraBody(current, fields);
  if (merged !== current) await $.env.set('CLAUDE_CODE_EXTRA_BODY', merged);
}

export function register(on: On): void {
  const launch: LaunchModel = {};
  const mainTurns = new Map<string, Record<string, unknown>>();
  const children = new Map<string, Record<string, unknown>>();
  let currentMainTurn: string | undefined;
  let coworkInitialized = false;
  let interactive: boolean | undefined;
  let runningVersion: string | undefined;
  on('env.set', {name: 'SMART_ROUTER_NAME'}, async ($, e, next) => {
    const result = await next(e);
    // Cowork can load its module after session.start and after the policy's first turn.step.
    if (!coworkInitialized && await isCowork($)) {
      const flags = await routingFlags($);
      if (flags) {
        if (currentMainTurn) mainTurns.set(currentMainTurn, flags);
        await apply($, launch, flags, true);
        coworkInitialized = true;
      }
    }
    return result;
  });
  on('agent.spawn', async ($, e, next) => {
    if (!await isCowork($)) return next(e);
    const flags = await routingFlags($);
    const result = await next(e);
    if (flags && result.agentId && !result.deny && !e.resume) {
      children.set(result.agentId, flags);
      await $.store.set(await childStateKey($, result.agentId), flags).catch(() => undefined);
    }
    return result;
  });

  on('session.start', async ($, e, next) => {
    interactive = typeof e.isInteractive === 'boolean' ? e.isInteractive : undefined;
    try {
      runningVersion = (await $.session.version()).version;
    } catch {
      runningVersion = undefined;
    }
    await applyEntrypoint($, interactive, runningVersion);
    // Every start is a launch of its own (a resume or `/clear` re-enters here), so the
    // previous capture never leaks; a reload keeps the id and restores the snapshot below.
    launch.read = false;
    launch.value = undefined;
    await resolveLaunchModel($, launch);
    await apply($, launch);
    return next(e);
  });
  // Claude rebuilds its client per request and a settings reload resets the variable, so add the
  // recipe again before each one.
  on('turn.step', async function* ($, e, next) {
    await applyEntrypoint($, interactive, runningVersion);
    if (!e.agentId) currentMainTurn = e.turnId;
    if (await isCowork($)) {
      coworkInitialized = true;
      const states = e.agentId ? children : mainTurns;
      const key = e.agentId ?? e.turnId;
      let flags = states.get(key);
      if (!flags && e.agentId) {
        const saved = await $.store.get(await childStateKey($, e.agentId)).catch(() => undefined);
        if (saved && typeof saved === 'object' && !Array.isArray(saved)) flags = saved as Record<string, unknown>;
      }
      if (!flags) {
        flags = await routingFlags($) ?? undefined;
        if (flags && e.agentId) await $.store.set(await childStateKey($, e.agentId), flags).catch(() => undefined);
      }
      if (flags) states.set(key, flags);
      if (!e.agentId && states.size > 128) states.delete(states.keys().next().value!);
      await apply($, launch, flags ?? null, true);
    } else {
      await apply($, launch);
    }
    return yield* next(e);
  });
  on('session.end', ($, e, next) => {
    mainTurns.clear();
    children.clear();
    currentMainTurn = undefined;
    coworkInitialized = false;
    return next(e);
  });
}
