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
// The launch model is read once, at session start — routing off included — and kept in the
// store under the session id, so neither a `/model` switch nor a plugin reload changes it.
interface LaunchModel { value?: string; read?: boolean; gate?: boolean }

async function captureLaunchModel($: EngineInterface, launch: LaunchModel): Promise<void> {
  if (launch.read) return;
  launch.read = true;
  try {
    const model = await $.session.model();
    // An Auto alias's real target is the routing mod's held main model, not readable here.
    if (typeof model === 'string' && model && !isAutoModel(model)) launch.value = model;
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
  if (flags === null) return;
  const current = await $.env.get('CLAUDE_CODE_EXTRA_BODY');
  let recipe: string;
  if (isRoutingEnabled(flags)) {
    const configured = await $.env.get('SMART_ROUTER_NAME');
    recipe = typeof configured === 'string' && configured.trim() ? configured : DEFAULT_RECIPE;
  } else {
    // Only replace a recipe that is already there: a session that never routed keeps its body.
    try {
      const body = JSON.parse(current ?? '{}');
      if (!body || typeof body !== 'object' || Array.isArray(body) || !(RECIPE_FIELD in body)) {
        return;
      }
    } catch {
      return;
    }
    recipe = DISABLED_RECIPE;
  }
  const fields: Record<string, unknown> = {[RECIPE_FIELD]: recipe};
  // Only a gated launch sends the field: a nested one drops the gated parent's value (which
  // older gateways reject outright) instead of forwarding it, and the JSON merge below
  // omits the undefined entry. An ungated, unrouted body never reaches here.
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
      // A plugin reload reruns register with fresh closure state and replays session.start;
      // the store — keyed by session id, like the routing mod's own state — keeps the first
      // capture, so a `/model` switch since then cannot stand in for the launch model. The
      // empty string marks a capture that found no model.
      const key = `launch-model:${await $.session.id()}`;
      const saved = await $.store.get(key);
      if (typeof saved === 'string') {
        launch.read = true;
        launch.value = saved || undefined;
      } else {
        await captureLaunchModel($, launch);
        await $.store.set(key, launch.value ?? '');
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
