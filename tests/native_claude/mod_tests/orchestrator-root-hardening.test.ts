import { expect, test } from 'claude-code/testing';
import { register } from '../hooks/register.ts';

// Claude 2.1.290 has no transcript sink, but it still runs the hook up to next(e).
const NO_TRANSCRIPT_SINK = 'no implementation for session.append';
const OPTIONS = { orchestratorInstructions: 'Delegate under the orchestrator.', unset: [] } as const;

// The root record runs detached off the command path; wait out its chain, bounded.
// One bounded wait: a missing signal resolves the marker at the deadline, so the
// assert that follows fails on empty evidence instead of hanging the case.
const within = async <T>(signal: Promise<T>, ms = 500): Promise<T | undefined> => {
  const marker = Symbol('deadline');
  const outcome = await Promise.race([
    signal.then((value) => value, () => marker),
    new Promise((resolve) => setTimeout(() => resolve(marker), ms)),
  ]);
  return outcome === marker ? undefined : (outcome as T);
};

const settle = async () => {
  for (let i = 0; i < 40; i++) await new Promise((resolve) => setTimeout(resolve, 5));
};
async function confirmModel($: any, model: string): Promise<void> {
  try {
    await $.session.append({
      door: 'command', origin: { kind: 'engine' }, uuid: 'model-confirmation',
      message: { type: 'system', content: [{ type: 'text', text: `<local-command-stdout>Set model to \`${model}\`</local-command-stdout>` }] },
    });
  } catch (error) {
    if (!String(error).includes(NO_TRANSCRIPT_SINK)) throw error;
  }
}

// The engine surface the recorder sees: the session model, the launch interpreter and
// the process it spawns. The remaining sinks answer the model-confirmation hooks that
// share the append chain, so one unmocked sink cannot stall the dispatch.
function recordingEngine(
  on: any, model: () => string, python: () => string | undefined,
  processRun?: (e: { argv: readonly string[]; init?: { stdin?: unknown } }) => unknown,
  notice?: (text: string) => void,
) {
  const runs: { argv: readonly string[]; stdin: unknown }[] = [];
  on('session.id', () => ({ value: 'session-1' }));
  on('session.model', () => ({ value: model() }));
  on('session.usage', () => ({ value: { context: { window: 200000, tokens: 0 } } }));
  on('settings.read', () => ({ value: {} }));
  on('store.get', () => ({ value: undefined }));
  on('store.set', () => ({ value: undefined }));
  on('fs.read', () => ({ value: '{}' }));
  on('fs.exists', () => ({ value: false }));
  on('fs.write', () => ({ value: undefined }));
  on('env.get', (_$: any, e: { name: string }) => ({
    value: e.name === 'UCODE_SMART_ROUTER_PYTHON' ? python() : e.name === 'ENABLE_SMART_ROUTING_SUBAGENT_ONLY' ? '1' : undefined,
  }));
  on('env.set', () => ({ value: undefined }));
  on('process.run', async (_$: any, e: { argv: readonly string[]; init?: { stdin?: unknown } }) => {
    runs.push({ argv: e.argv, stdin: e.init?.stdin });
    if (processRun) return processRun(e) as any;
    return { value: { exitCode: 0, stderr: '', stdout: '' } };
  });
  on('ui.log', (_$: any, e: { text: string }) => { notice?.(e.text); return { value: undefined }; });
  on('ui.invalidate', () => ({ value: undefined }));
  on('ui.toast', () => ({ value: undefined }));
  on('ui.close', () => ({ value: undefined }));
  on('command.run', async () => ({ value: { ref: 1, text: '' } }));
  return runs;
}

const recordedRoot = (model: string) => ({
  argv: ['/ug/python', '-m', 'ucode.smart_routing.orchestrator', '--agent', 'claude', '--record-root-model', model],
  stdin: JSON.stringify({ session_id: 'session-1' }),
});

// The double append is driven through captured hooks, not two harness dispatches:
// the second command-door append must record nothing, and a hand-rolled engine keeps
// that second dispatch off the harness's per-append machinery entirely.
test('a non-model command append records nothing', async () => {
  const hooks: any[] = [];
  const capture = ((event: string, filter: any, handler: any) => {
    if (event === 'session.append' && filter?.door === 'command') hooks.push(handler);
  }) as any;
  register(capture, { orchestratorInstructions: 'Delegate under the orchestrator.' });
  const runs: { argv: readonly string[]; stdin: unknown }[] = [];
  let firstRecorded!: () => void;
  const recorded = new Promise<void>((resolve) => { firstRecorded = resolve; });
  const engine = {
    session: { id: async () => 'session-1', model: async () => 'switched-model' },
    env: { get: async (name: string) => name === 'UCODE_SMART_ROUTER_PYTHON' ? '/ug/python'
      : name === 'ENABLE_SMART_ROUTING_SUBAGENT_ONLY' ? '1' : undefined },
    clock: { now: () => 0, every: () => ({ cancel() {} }), after: () => ({ cancel() {} }) },
    process: { run: async (argv: readonly string[], init: { stdin: unknown }) => {
      runs.push({ argv, stdin: init.stdin });
      firstRecorded();
      return { exitCode: 0 };
    } },
    ui: { log: () => {} },
  };
  const modelEvent = { message: { content: [{ type: 'text', text: '<local-command-stdout>Set model to `switched-model`</local-command-stdout>' }] } };
  const plainEvent = { message: { content: [{ type: 'text', text: '<local-command-stdout>Command queued</local-command-stdout>' }] } };
  const next = async () => ({});
  await Promise.all(hooks.map(hook => hook(engine, modelEvent, next)));
  // The control record is waited out deterministically before the plain append runs;
  // a recorder that never lands fails the count assert at the deadline above.
  await within(recorded);
  await Promise.all(hooks.map(hook => hook(engine, plainEvent, next)));
  // A spurious second record lands within this bounded window or not at all.
  for (let i = 0; i < 40; i++) await new Promise((resolve) => setTimeout(resolve, 5));
  expect(runs).toEqual([recordedRoot('switched-model')]);
});

// The recorder's own positive case runs under OPTIONS above; this one only proves the
// gate, so an empty record is the contract, not a late one.
test('a launch without orchestration instructions records nothing', { options: { unset: [] } }, async ($, on) => {
  const runs = recordingEngine(on, () => 'switched-model', () => '/ug/python');
  await confirmModel($, 'switched-model');
  await settle();
  expect(runs).toEqual([]);
});

// A record that fails must log once and never disturb the confirmation it rode.
for (const [label, answer] of [
  ['exits nonzero', () => ({ value: { exitCode: 1, stderr: 'boom', stdout: '' } })],
  ['is rejected', () => Promise.reject(new Error('record failed'))],
] as const) {
  test(`a root record that ${label} logs once and leaves the confirmation alone`, { options: OPTIONS }, async ($, on) => {
    const logs: string[] = [];
    let logged!: () => void;
    const logReceived = new Promise<void>((resolve) => { logged = resolve; });
    const runs = recordingEngine(on, () => 'switched-model', () => '/ug/python', answer, (text) => {
      logs.push(text);
      logged();
    });
    await confirmModel($, 'switched-model');
    // The first log arrives at the deadline or not at all, and the window after it
    // holds for a late duplicate before the once assert runs.
    await within(logReceived);
    for (let i = 0; i < 20; i++) await new Promise((resolve) => setTimeout(resolve, 5));
    expect(runs).toEqual([recordedRoot('switched-model')]);
    expect(logs).toEqual(['Smart Router could not record the orchestrator root model.']);
  });
}
