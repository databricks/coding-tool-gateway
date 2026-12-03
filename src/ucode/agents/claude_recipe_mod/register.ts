import type { EngineInterface, On } from 'claude-code';
import {
  DEFAULT_MODEL_FIELD, DEFAULT_RECIPE, DISABLED_RECIPE, RECIPE_FIELD, envBool, isAutoModel,
} from './constants.ts';
import { mergeExtraBody } from './extra-body.ts';
import { isRoutingEnabled } from './routing-state.ts';

// Writes the launch's smart-router recipe into `CLAUDE_CODE_EXTRA_BODY`, which Claude's
// security default denies to the user-tier session mod; flags are re-read every turn step,
// so a `/smart-router` toggle reaches the next request. ug owns the recipe field and
// `default_model`; every other field is preserved.
// The launch model is read once, at session start — routing off included — and kept for
// reloads, so neither a `/model` switch nor a plugin reload changes it.
interface LaunchModel { value?: string; read?: boolean; gate?: boolean }

// One stable ring key — the store is a persistent per-plugin file — keeps the newest gated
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

async function captureLaunchModel($: EngineInterface, launch: LaunchModel): Promise<void> {
  if (launch.read) return;
  launch.read = true;
  try {
    const model = await $.session.model();
    if (typeof model !== 'string' || !model) return;
    if (!isAutoModel(model)) {
      launch.value = model;
      return;
    }
    // An Auto alias stands for the main model the launch reported; without one the
    // field is omitted rather than guessed.
    const reported = await $.env.get('UG_CLAUDE_LAUNCH_MODEL');
    if (typeof reported === 'string' && reported && !isAutoModel(reported)) launch.value = reported;
  } catch {
    // A session that cannot report its model still starts; the field is just skipped.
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
    } catch {
      // Match the routing hooks' inherited-environment fallback for unreadable controls.
    }
  }
  return environment;
}

async function apply($: EngineInterface, launch: LaunchModel): Promise<void> {
  const flags = await routingFlags($);
  const launchModel = await $.env.get('UG_CLAUDE_LAUNCH_MODEL');
  // A ug launch carries routing flags or its launch-model marker; neither means the
  // session is not ug's, and its body is left alone.
  if (flags === null && typeof launchModel !== 'string') return;
  const current = await $.env.get('CLAUDE_CODE_EXTRA_BODY');
  let recipe: string | undefined;
  if (flags !== null && isRoutingEnabled(flags)) {
    const configured = await $.env.get('SMART_ROUTER_NAME');
    recipe = typeof configured === 'string' && configured.trim() ? configured : DEFAULT_RECIPE;
  } else if (flags !== null) {
    // A body carrying neither of ug's fields is not ours: a session that never routed keeps
    // it. A default-model-only body is still ours to clean — the stale field would reach
    // older gateways — without gaining a recipe.
    try {
      const body = JSON.parse(current ?? '{}');
      if (!body || typeof body !== 'object' || Array.isArray(body)) return;
      if (RECIPE_FIELD in body) recipe = DISABLED_RECIPE;
      else if (!(DEFAULT_MODEL_FIELD in body)) return;
    } catch {
      return;
    }
  }
  // A non-routed ug launch never carries a recipe; only its model field is sent.
  const fields: Record<string, unknown> = {};
  if (recipe !== undefined) fields[RECIPE_FIELD] = recipe;
  // Only a gated launch sends the field; an undefined value is dropped by the JSON merge,
  // so a nested launch never forwards the parent's stale one.
  fields[DEFAULT_MODEL_FIELD] = launch.gate ? launch.value : undefined;
  let merged: string;
  try {
    merged = mergeExtraBody(current, fields);
  } catch {
    return; // A caller body that is not a JSON object is left alone.
  }
  if (merged !== current) await $.env.set('CLAUDE_CODE_EXTRA_BODY', merged);
}

export function register(on: On): void {
  const launch: LaunchModel = {};
  on('session.start', async ($, e, next) => {
    // The gate is a launch property with no mid-session writer (unlike the routing flags),
    // so it is read once here, ahead of apply's early returns, together with the model.
    launch.gate = envBool(await $.env.get('UG_CLAUDE_SEND_DEFAULT_MODEL'));
    if (launch.gate) {
      try {
        // Keyed by session id so reloads preserve the first capture; '' records no model.
        const id = await $.session.id();
        const snapshots = launchSnapshots(await $.store.get(LAUNCH_MODEL_KEY));
        const saved = snapshots.find(snapshot => snapshot.id === id);
        if (saved) {
          launch.read = true;
          launch.value = saved.model || undefined;
        } else {
          await captureLaunchModel($, launch);
          // Read-modify-write is not atomic: two simultaneous starts can drop a snapshot,
          // and that session then falls back to a plain capture on reload.
          await $.store.set(LAUNCH_MODEL_KEY, JSON.stringify(
            [{id, model: launch.value ?? ''}, ...snapshots].slice(0, LAUNCH_MODEL_KEEP),
          ));
        }
      } catch {
        // A store that cannot answer still starts the session: capture plainly.
        await captureLaunchModel($, launch);
      }
    }
    await apply($, launch);
    return next(e);
  });
  // Claude rebuilds its client per request and a settings reload resets the variable, so add the
  // recipe again before each one.
  on('turn.step', async function* ($, e, next) {
    await apply($, launch);
    return yield* next(e);
  });
}
