import type { AgentInfo, EngineInterface, On, PromptOrigin } from 'claude-code';
import { expect, mock, test } from 'claude-code/testing';

const IDLE = 'UG_CLAUDE_BACKGROUND_IDLE_TIMEOUT_MS';
const CEILING = 'CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS';
const child = (id: string, extra: Partial<AgentInfo> = {}): AgentInfo => ({
  id, description: id, type: 'worker', status: 'running', ...extra,
});

function setup(on: On, settings: Record<string, string | undefined> = {}) {
  const env = { [IDLE]: '3000', ...settings };
  const state = { agents: [child('slow')], prompts: [] as string[], aborted: [] as string[], failList: false };
  const clock = mock.clock(on);
  on('env.get', (_, e) => ({ value: env[e.name] }));
  on('env.set', (_, e) => { env[e.name] = e.value; return { value: undefined }; });
  on('session.id', () => ({ value: 'wait-test' }));
  on('session.version', () => ({ value: { version: '2.1.325' } }));
  on('session.start', () => ({ cwd: '/work' }));
  on('session.end', () => ({ sessionId: 'wait-test' }));
  on('fs.exists', () => ({ value: false }));
  on('ui.invalidate', () => ({ value: undefined }));
  on('ui.log', () => ({ value: undefined }));
  on('agent.list', () => {
    if (state.failList) throw new Error('host unavailable');
    return { value: state.agents };
  });
  on('turn.start', (_, e) => ({ turnId: e.turnId }));
  on('turn.complete', (_, e) => ({ text: e.answer }));
  on('turn.abort', (_, e) => { state.aborted.push(e.turnId); return { value: undefined }; });
  on('prompt.submit', (_, e) => { state.prompts.push(e.text); return { text: e.text }; });
  on('turn.step', async function* (_, e) {
    yield { kind: 'text' as const, index: 0, text: 'progress' };
    return { turnId: e.turnId, index: e.index, answer: 'progress', toolUses: [] };
  });
  return { env, state, clock };
}

async function start($: EngineInterface, interactive = false) {
  await $.session.start({ surface: 'terminal', isInteractive: interactive, cwd: '/work' });
  await $.turn.complete({ answer: '', isAborted: false });
}

async function step($: EngineInterface, agentId?: string) {
  for await (const _ of $.turn.step({ turnId: 'turn', index: 0, messageCount: 1, model: 'claude-sonnet-4-6', agentId })) {}
}

async function inspection($: EngineInterface, text: string, origin: PromptOrigin = { kind: 'plugin', name: 'ug-smart-router' }) {
  const wrapped = `Native plugin attribution\n${text}\nNative delivery instructions`;
  try {
    await $.session.append({
      door: 'prompt', origin, uuid: 'inspection-prompt',
      message: { type: 'user', content: [{ type: 'text', text: wrapped }] },
    });
  } catch (error) {
    // The component harness runs append hooks without a transcript sink.
    if (!String(error).includes('no implementation for session.append')) throw error;
  }
  await $.turn.start({ turnId: 'inspection', text: wrapped });
}

for (const [name, settings, interactive] of [
  ['off', { [IDLE]: undefined }, false],
  ['invalid', { [IDLE]: 'NaN' }, false],
  ['interactive', {}, true],
  ['explicit finite native limit', { [CEILING]: '30000' }, false],
  ['explicit unlimited native limit', { [CEILING]: '0' }, false],
] as const) {
  test(`background supervision preserves ${name}`, async ($, on) => {
    const { env, state, clock } = setup(on, settings);
    await start($, interactive);
    await clock.advance(10_000);
    expect(env[CEILING]).toBe(settings[CEILING]);
    expect(state.prompts).toEqual([]);
  });
}

test('a quiet Bash operation keeps its deadline without waking the parent', async ($, on) => {
  const { env, state, clock } = setup(on);
  let finish!: () => void;
  on('tool.call', async () => { await new Promise<void>(resolve => { finish = resolve; }); return { result: 'done' }; });
  await start($);
  const tool = $.tool.call({ tool: 'Bash', command: 'sleep 90', timeout: 120_000, tool_use_id: 'sleep', agentId: 'slow' });
  await clock.advance(90_000);
  expect(state.prompts).toEqual([]);
  expect(Number(env[CEILING])).toBeGreaterThan(120_000);
  finish();
  await tool;
  state.agents = [];
  await clock.advance(1000);
  expect(env[CEILING]).toBeUndefined();
});

test('progress renews waiting, but a busy sibling cannot hide an inactive child', async ($, on) => {
  const { env, state, clock } = setup(on);
  state.agents = [child('slow'), child('busy')];
  await start($);
  for (let i = 0; i < 8; i++) {
    await step($, 'busy');
    await clock.advance(1000);
  }
  expect(state.prompts.length).toBe(1);
  expect(state.prompts[0]).toContain('slow');
  expect(state.prompts[0]).not.toContain('busy');
  const ceiling = env[CEILING];
  await clock.advance(20_000);
  expect(state.prompts.length).toBe(1);
  expect(env[CEILING]).toBe(ceiling);
  expect(Number(ceiling)).toBeGreaterThan(0);
});

test('observed progress extends the watchdog beyond the native floor', async ($, on) => {
  const { env, clock } = setup(on, { [IDLE]: '600000' });
  await start($);
  await clock.advance(1000);
  const first = Number(env[CEILING]);
  expect(first).toBeGreaterThanOrEqual(600_000);
  await step($, 'slow');
  await clock.advance(1000);
  expect(Number(env[CEILING])).toBeGreaterThan(first);
});

test('a waiting child is covered by its own active descendant, not unrelated work', async ($, on) => {
  const { state, clock } = setup(on);
  state.agents = [child('waiting', { status: 'waiting' }), child('worker', { parentId: 'waiting' })];
  await start($);
  for (let i = 0; i < 8; i++) { await step($, 'worker'); await clock.advance(1000); }
  expect(state.prompts).toEqual([]);
  state.agents = [];
  await clock.advance(10_000);
  expect(state.prompts).toEqual([]);
});

test('no check is sent during parent work or after the child completes', async ($, on) => {
  const { state, clock } = setup(on);
  await start($);
  await $.turn.start({ turnId: 'normal', text: 'ordinary work' });
  await clock.advance(10_000);
  expect(state.prompts).toEqual([]);
  state.agents = [];
  await $.turn.complete({ answer: 'done', isAborted: false });
  await clock.advance(10_000);
  expect(state.prompts).toEqual([]);
});

test('the automatic inspection cannot exceed two model steps or leak into a later turn', async ($, on) => {
  const { state, clock } = setup(on);
  await start($);
  await clock.advance(5000);
  await inspection($, state.prompts[0]);
  await step($);
  await step($);
  expect(state.aborted).toEqual([]);
  await step($);
  expect(state.aborted).toEqual(['inspection']);
  await $.turn.start({ turnId: 'normal', text: 'new work' });
  await step($);
  expect(state.aborted).toEqual(['inspection']);
});

test('a stalled inspection has a finite wall-clock bound', async ($, on) => {
  const { state, clock } = setup(on);
  await start($);
  await clock.advance(5000);
  await inspection($, state.prompts[0]);
  await clock.advance(60_000);
  expect(state.aborted).toEqual(['inspection']);
});

test('an automatic inspection cutoff keeps healthy children waiting beyond ten minutes', async ($, on) => {
  const { env, state, clock } = setup(on, { [IDLE]: '90000' });
  await start($);
  await clock.advance(91_000);
  await inspection($, state.prompts[0]);
  await clock.advance(60_000);
  expect(state.aborted).toEqual(['inspection']);
  await $.turn.complete({ answer: '', isAborted: true });
  for (let i = 0; i < 12; i++) {
    await step($, 'slow');
    await clock.advance(60_000);
  }
  expect(Number(env[CEILING])).toBeGreaterThan(720_000);
  expect(state.prompts.length).toBe(1);
});

test('a caller cancellation still stops supervision', async ($, on) => {
  const { env, state, clock } = setup(on);
  await start($);
  await clock.advance(5000);
  await inspection($, state.prompts[0]);
  const ceiling = env[CEILING];
  await $.turn.complete({ answer: '', isAborted: true });
  for (let i = 0; i < 12; i++) {
    await step($, 'slow');
    await clock.advance(60_000);
  }
  expect(state.aborted).toEqual([]);
  expect(env[CEILING]).toBe(ceiling);
  expect(state.prompts.length).toBe(1);
});

test('inspection text copied by a person never acquires the automatic turn limit', async ($, on) => {
  const { state, clock } = setup(on);
  await start($);
  await clock.advance(5000);
  await inspection($, state.prompts[0], { kind: 'person' });
  await step($);
  await step($);
  await step($);
  await clock.advance(60_000);
  expect(state.aborted).toEqual([]);
});

test('host failures leave a finite watchdog and clear restores it', async ($, on) => {
  const { env, state, clock } = setup(on);
  await start($);
  await clock.advance(1000);
  const ceiling = env[CEILING];
  state.failList = true;
  await clock.advance(10_000);
  expect(env[CEILING]).toBe(ceiling);
  expect(Number(ceiling)).toBeGreaterThan(0);
  expect(state.prompts).toEqual([]);
  await $.session.end({ reason: 'clear' });
  expect(env[CEILING]).toBeUndefined();
});

test('clear cancels queued timers and a new external limit is preserved', async ($, on) => {
  const { env, state, clock } = setup(on);
  await start($);
  await clock.advance(1000);
  env[CEILING] = '7000';
  await $.session.end({ reason: 'clear' });
  await clock.advance(10_000);
  expect(env[CEILING]).toBe('7000');
  expect(state.prompts).toEqual([]);
});
