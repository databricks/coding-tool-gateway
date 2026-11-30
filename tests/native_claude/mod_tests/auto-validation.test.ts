import type { On } from 'claude-code';
import { expect, mock, test } from 'claude-code/testing';
import {
  LOGS_DETAILS_HINT, UNSUPPORTED_MODEL_LIST_WARNING, UNSUPPORTED_ROUTER_STATE, VALIDATION_FAILED_WARNING,
  VALIDATION_TIMED_OUT_REASON,
} from '../hooks/constants.ts';

// Auto routes until the route validation rejects or fails, keeps the verdict for later Auto
// picks, and reruns a failed check when the person chooses Auto again.
const MAIN = 'system.ai.claude-sonnet-5';
const MANUAL = 'system.ai.claude-opus-5';
const AUTO_ALIAS = 'ug-auto-111111111111-claude-sonnet-5';
const AUTO = {
  model: AUTO_ALIAS, mainModel: MAIN, storeKey: 'main-model', description: 'Smart routed',
  models: [{ model: MAIN, label: 'Sonnet 5', autoModel: AUTO_ALIAS }],
};
const VALIDATE = ['/bin/ug', 'validate'];
const OPTIONS = {
  ENABLE_SMART_ROUTING_V2: '0',
  ENABLE_SMART_ROUTING_SUBAGENT_ONLY: '1',
  ENABLE_SMART_ROUTER_ORCHESTRATOR: '0',
  ENABLE_SMART_ROUTER_AUTO_MODE: '1',
  autoPicker: JSON.stringify(AUTO),
  startupValidation: '1',
  validateCommand: VALIDATE,
  logsCommand: ['/bin/ug', 'smart-router-logs'],
  unset: [],
};
const ROUTE_LISTS = { eligible_route_options: [], ineligible_route_options: [], available_route_options: [], validation_ms: 300 };
const SUPPORTED = { routing_disabled: false };
const UNSUPPORTED = { routing_disabled: true, routing_unsupported_reason: 'insufficient_eligible_options', ...ROUTE_LISTS };
const FAILED = {
  routing_disabled: true, validation_failed: true, validation_failure_reason: 'Smart Router returned an error (HTTP 503)', ...ROUTE_LISTS,
};
const RESULT_PATH = '/session/env.validation.json';
const BAND = 'unity gateway smart router';
const REENABLE = "Reenable with Auto in '/model'";
const START = { surface: 'terminal', isInteractive: true, cwd: '/work' } as const;
const ABOVE_PROMPT = { plugin: 'ug-smart-router', component: 'AbovePrompt', surface: 'terminal', props: {} } as const;

const flush = async () => {
  for (let i = 0; i < 10; i++) await new Promise((resolve) => setTimeout(resolve, 0));
};

// The engine beneath the mod. Python's result file stays pending until `publish`, and the
// toggle validator answers `validator.stdout` once `validator.gate` resolves.
function autoSession($: any, on: On, initial: string) {
  let selected = initial;
  const env: Record<string, string | undefined> = {
    ENABLE_SMART_ROUTING_V2: '0',
    ENABLE_SMART_ROUTING_SUBAGENT_ONLY: '1',
    ENABLE_SMART_ROUTER_ORCHESTRATOR: '0',
    ENABLE_SMART_ROUTER_AUTO_MODE: '1',
    UCODE_SMART_ROUTER_PYTHON: '/ug/python',
    UCODE_SESSION_ENV_FILE: '/session/env.json',
  };
  const files: Record<string, string | undefined> = { '/session/env.json': '{}' };
  const validator: { stdout: string; runs: number; gate?: Promise<void> } = { stdout: JSON.stringify(SUPPORTED), runs: 0 };
  const recorded: unknown[] = [];
  const tails: unknown[] = [];
  on('env.get', ($, e) => ({ value: env[e.name] }));
  on('env.set', ($, e) => {
    env[e.name] = e.value;
    return { value: undefined };
  });
  on('session.model', () => ({ value: selected }));
  on('session.id', () => ({ value: 'auto-validation' }));
  on('session.usage', () => ({ value: { context: { window: 200000, tokens: 0 } } }));
  on('settings.read', () => ({ value: { modelOverrides: { [AUTO_ALIAS]: MAIN } } }));
  on('store.get', () => ({ value: undefined }));
  on('fs.exists', () => ({ value: false }));
  on('fs.read', ($, e) => {
    const value = files[e.path];
    if (value === undefined) throw new Error('pending');
    return { value };
  });
  on('process.run', async ($, e) => {
    if (e.argv[1] === VALIDATE[1]) {
      validator.runs++;
      await validator.gate;
      return { value: { exitCode: 0, stderr: '', stdout: validator.stdout } };
    }
    if (e.argv[1] === 'smart-router-logs') {
      const source = e.argv.at(-1);
      recorded.push(source === '-' ? JSON.parse(e.init?.stdin ?? 'null') : source);
    }
    return { value: { exitCode: 0, stderr: '', stdout: '' } };
  });
  on('command.register', () => ({ value: undefined }));
  on('ui.open', () => ({ value: { isPlaced: true } }));
  on('ui.close', () => ({ value: undefined }));
  on('agent.list', () => ({ value: [] }));
  on('session.start', () => ({ cwd: '/work' }));
  on('turn.step', async function* ($, e) {
    return { turnId: e.turnId, index: e.index, answer: '', toolUses: [], stopReason: 'end_turn', usage: null };
  });
  on('ui.render', { component: 'AbovePrompt' }, ($, e) => $.ui.resolve(e).Text({ children: ['host content'] }));
  on('ui.render', { component: 'PromptHint' }, ($, e) => {
    tails.push(e.props.tail);
    return $.ui.resolve(e).Text({ children: ['hint'] });
  });
  const clock = mock.clock(on);
  return {
    env, files, validator, recorded, clock,
    routed: () => env.ENABLE_SMART_ROUTING_SUBAGENT_ONLY === '1',
    // A native model switch reaches the mod at the next main-agent step.
    async select(model: string) {
      selected = model;
      const stream = $.turn.step({ turnId: 'turn', index: 0, messageCount: 1, model });
      for (let item = await stream.next(); !item.done; item = await stream.next()) {}
      await flush();
    },
    async publish(result: object) {
      files[RESULT_PATH] = JSON.stringify(result);
      await clock.advance(100);
      await flush();
    },
    async hint() {
      tails.length = 0;
      await $.ui.mount({ ...ABOVE_PROMPT, component: 'PromptHint', props: { tail: '' } });
      return tails.at(-1);
    },
  };
}

async function drawn(ui: any): Promise<string> {
  return JSON.stringify(await ui.drawn());
}

function expectWarning(shown: string, warning: string | undefined) {
  for (const text of [UNSUPPORTED_MODEL_LIST_WARNING, VALIDATION_FAILED_WARNING]) {
    expect(shown.includes(text)).toBe(text === warning);
  }
  if (warning) expect(shown).toContain(`${warning} ${LOGS_DETAILS_HINT}`);
}

const startupCases = [
  { name: 'a supported list turns routing on', result: SUPPORTED, warning: undefined },
  { name: 'an unsupported list keeps routing off and warns', result: UNSUPPORTED, warning: UNSUPPORTED_MODEL_LIST_WARNING },
  { name: 'a failed check keeps routing off and warns', result: FAILED, warning: VALIDATION_FAILED_WARNING },
];

for (const { name, result, warning } of startupCases) {
  test(`starting on Auto, ${name}`, { options: OPTIONS }, async ($, on) => {
    const session = autoSession($, on, AUTO_ALIAS);
    const ui = await $.ui.mount(ABOVE_PROMPT);
    await $.session.start(START);
    // Routing is on and the band stays held until the check settles.
    expect(session.routed()).toBe(true);
    expect(await drawn(ui)).not.toContain(BAND);

    await session.publish(result);
    const shown = await drawn(ui);
    expect(shown).toContain(BAND);
    expectWarning(shown, warning);
    expect(session.routed()).toBe(!warning);
    expect(await session.hint()).toBe(`Auto (Sonnet 5) · smart router ${warning ? UNSUPPORTED_ROUTER_STATE : 'ON'}`);
    expect(session.recorded).toEqual(warning ? [RESULT_PATH] : []);

    // Each main-agent step resyncs Auto; it must not turn a disabled list back on.
    await session.select(AUTO_ALIAS);
    expect(session.routed()).toBe(!warning);
    expect(session.validator.runs).toBe(0);
    await ui.unmount();
  });
}

test('starting on Auto without a result after 11 seconds fails closed and records a timeout', { options: OPTIONS }, async ($, on) => {
  const session = autoSession($, on, AUTO_ALIAS);
  const ui = await $.ui.mount(ABOVE_PROMPT);
  await $.session.start(START);
  expect(session.routed()).toBe(true);
  await session.clock.advance(11000);
  await flush();
  expectWarning(await drawn(ui), VALIDATION_FAILED_WARNING);
  expect(session.routed()).toBe(false);
  expect(session.recorded).toEqual([expect.objectContaining({
    routing_disabled: true, validation_failed: true, validation_failure_reason: VALIDATION_TIMED_OUT_REASON,
  })]);
  await ui.unmount();
});

for (const { name, result, failed } of [
  { name: 'unsupported', result: UNSUPPORTED, failed: false },
  { name: 'failed', result: FAILED, failed: true },
]) {
  test(`starting on a manual model keeps a ${name} check quiet`, { options: OPTIONS }, async ($, on) => {
    const session = autoSession($, on, MANUAL);
    const ui = await $.ui.mount(ABOVE_PROMPT);
    await $.session.start(START);
    await session.publish(result);
    const shown = await drawn(ui);
    expect(shown).toContain(BAND);
    expectWarning(shown, undefined);
    // An unsupported list cannot be fixed by choosing Auto, so the band offers no way back.
    expect(shown.includes(REENABLE)).toBe(failed);
    expect(await session.hint()).toBe('smart router OFF');
    expect(session.recorded).toEqual([RESULT_PATH]);
    await ui.unmount();
  });
}

const pickCases = [
  { name: 'a supported verdict turns routing on at once', result: SUPPORTED, warning: undefined },
  { name: 'an unsupported verdict warns at once without another check', result: UNSUPPORTED, warning: UNSUPPORTED_MODEL_LIST_WARNING },
];

for (const { name, result, warning } of pickCases) {
  test(`choosing Auto later, ${name}`, { options: OPTIONS }, async ($, on) => {
    const session = autoSession($, on, MANUAL);
    const ui = await $.ui.mount(ABOVE_PROMPT);
    await $.session.start(START);
    await session.publish(result);
    await session.select(AUTO_ALIAS);
    expectWarning(await drawn(ui), warning);
    expect(session.routed()).toBe(!warning);
    expect(session.validator.runs).toBe(0);
    await ui.unmount();
  });
}

test('choosing Auto while the startup check is pending routes until that check fails', { options: OPTIONS }, async ($, on) => {
  const session = autoSession($, on, MANUAL);
  const ui = await $.ui.mount(ABOVE_PROMPT);
  await $.session.start(START);
  await session.select(AUTO_ALIAS);
  expect(session.routed()).toBe(true);
  expect(await drawn(ui)).not.toContain(BAND);
  await session.publish(FAILED);
  expect(session.routed()).toBe(false);
  expectWarning(await drawn(ui), VALIDATION_FAILED_WARNING);
  expect(session.validator.runs).toBe(0);
  await ui.unmount();
});

for (const { name, verdict, routed } of [
  { name: 'turns routing on when the rerun passes', verdict: SUPPORTED, routed: true },
  { name: 'warns again when the rerun fails', verdict: FAILED, routed: false },
]) {
  test(`choosing Auto after a failed check ${name}`, { options: OPTIONS }, async ($, on) => {
    const session = autoSession($, on, MANUAL);
    const ui = await $.ui.mount(ABOVE_PROMPT);
    await $.session.start(START);
    await session.publish(FAILED);
    let release = () => {};
    session.validator.gate = new Promise((resolve) => { release = resolve; });
    session.validator.stdout = JSON.stringify(verdict);

    // The pick routes at once; the rerun holds the band until it settles.
    await session.select(AUTO_ALIAS);
    expect(session.validator.runs).toBe(1);
    expect(session.routed()).toBe(true);
    expect(await drawn(ui)).not.toContain(BAND);

    release();
    await flush();
    const shown = await drawn(ui);
    expectWarning(shown, routed ? undefined : VALIDATION_FAILED_WARNING);
    expect(session.routed()).toBe(routed);
    expect(session.recorded).toEqual(routed ? [RESULT_PATH] : [RESULT_PATH, verdict]);
    await ui.unmount();
  });
}

for (const { name, result, reenable } of [
  { name: 'an unsupported list shows a plain OFF', result: UNSUPPORTED, reenable: false },
  { name: 'a failed check offers Auto again', result: FAILED, reenable: true },
  { name: 'a supported list offers Auto again', result: SUPPORTED, reenable: true },
]) {
  test(`switching off Auto after ${name}`, { options: OPTIONS }, async ($, on) => {
    const session = autoSession($, on, AUTO_ALIAS);
    const ui = await $.ui.mount(ABOVE_PROMPT);
    await $.session.start(START);
    await session.publish(result);
    await session.select(MANUAL);
    const shown = await drawn(ui);
    expect(shown).toContain(' OFF ');
    expectWarning(shown, undefined);
    expect(shown.includes(REENABLE)).toBe(reenable);
    expect(await session.hint()).toBe('smart router OFF');
    expect(session.routed()).toBe(false);
    expect(session.validator.runs).toBe(0);
    await ui.unmount();
  });
}

test('reselecting Auto while it is selected retries a failed check', { options: OPTIONS }, async ($, on) => {
  const session = autoSession($, on, AUTO_ALIAS);
  await $.session.start(START);
  await session.publish(FAILED);
  try {
    await $.session.append({
      door: 'command', origin: { kind: 'engine' }, uuid: 'kept',
      message: { type: 'system', content: [{ type: 'text', text: `<local-command-stdout>Kept model as \`${AUTO_ALIAS}\`</local-command-stdout>` }] },
    });
  } catch (error) {
    // 2.1.290 has no transcript sink. It still runs the hook up to next(e).
    if (!String(error).includes('no implementation for session.append')) throw error;
  }
  await flush();
  expect(session.validator.runs).toBe(1);
  expect(session.routed()).toBe(true);
});
