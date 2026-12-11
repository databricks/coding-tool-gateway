import type { On } from 'claude-code';
import { expect, test } from 'claude-code/testing';
import { register } from '../hooks/register.ts';

type Run = { argv: readonly string[]; stdin: unknown };

function switchEngine(
  runs: Run[],
  { model = 'switched-model', withPython = true }: { model?: string; withPython?: boolean } = {},
) {
  const env: Record<string, string | undefined> = {
    UCODE_SMART_ROUTER_PYTHON: withPython ? '/ug/python' : undefined,
    UCODE_SESSION_ENV_FILE: undefined,
    ENABLE_SMART_ROUTING_V2: '1',
    ENABLE_SMART_ROUTING_SUBAGENT_ONLY: '0',
    ENABLE_SMART_ROUTER_ORCHESTRATOR: '1',
  };
  return {
    session: { model: async () => model, id: async () => 'session-1' },
    env: { get: async (name: string) => env[name] },
    process: {
      run: async (argv: readonly string[], init: { stdin: unknown }) => {
        runs.push({ argv, stdin: init.stdin });
      },
    },
    runs,
  };
}

function modelSetEvent(model: string) {
  return {
    door: 'command', origin: { kind: 'engine' }, uuid: 'model-confirmation',
    message: { type: 'system', content: [{ type: 'text', text: `<local-command-stdout>Set model to \`${model}\`</local-command-stdout>` }] },
  };
}

// The command-door append handlers, driven by what they do: the root recorder is the
// handler that starts a record run, so renaming the helper it calls cannot break the
// tests. Each handler is probed once on a throwaway engine with a working environment;
// the one that records is then driven on the real engine under test.
function captureSwitchHandlers(options: Record<string, unknown>): any[] {
  const hooks: any[] = [];
  const capture = ((event: string, filter: any, handler: any) => {
    if (event === 'session.append' && filter?.door === 'command') hooks.push(handler);
  }) as On;
  register(capture, options as never);
  return hooks;
}

async function recorderHandlerFor(options: Record<string, unknown>, model: string): Promise<any> {
  const next = async () => ({ value: undefined });
  for (const handler of captureSwitchHandlers(options)) {
    const probe = switchEngine([], { model });
    try {
      await handler(probe, modelSetEvent(model), next);
    } catch {
      // A non-recorder handler may need engine parts this test does not provide.
      continue;
    }
    if (probe.runs.length > 0) return handler;
  }
  throw new Error('no command-append handler starts a record run');
}

async function recordOnModelConfirm(
  engine: any, event: any, options: Record<string, unknown>, model: string,
): Promise<void> {
  const next = async () => ({ value: undefined });
  await (await recorderHandlerFor(options, model))(engine, event, next);
}

test('a model switch records the root for this session through UG', async () => {
  const runs: Run[] = [];
  const options = { orchestratorInstructions: 'Delegate under the orchestrator.' };
  await recordOnModelConfirm(switchEngine(runs), modelSetEvent('switched-model'), options, 'switched-model');
  expect(runs).toEqual([{
    argv: ['/ug/python', '-m', 'ucode.smart_routing.orchestrator', '--agent', 'claude', '--record-root-model', 'switched-model'],
    stdin: JSON.stringify({ session_id: 'session-1' }),
  }]);
});

test('an orchestrator the session turned off records no root', async () => {
  const runs: Run[] = [];
  const engine = switchEngine(runs);
  const engineBaseGet = engine.env.get;
  // The launch python stays set so only the session gate can explain an empty record.
  engine.env.get = async (name: string) =>
    name === 'ENABLE_SMART_ROUTER_ORCHESTRATOR' ? '0' : await engineBaseGet(name);
  await recordOnModelConfirm(
    engine, modelSetEvent('switched-model'),
    { orchestratorInstructions: 'Delegate under the orchestrator.' }, 'switched-model',
  );
  expect(runs).toEqual([]);
});

test('an ineligible launch never records even with the session flag on', async () => {
  const runs: Run[] = [];
  const engine = switchEngine(runs);
  const next = async () => ({ value: undefined });
  // Every command-append handler is driven. The recorder is the first one registered
  // and calls next before its gate, so a completed first handler is proof it ran and
  // declined to record — an empty runs is not vacuous.
  const completed: boolean[] = [];
  for (const handler of captureSwitchHandlers({})) {
    try {
      await handler(engine, modelSetEvent('switched-model'), next);
      completed.push(true);
    } catch {
      // A non-recorder handler may need engine parts this test does not provide.
      completed.push(false);
    }
  }
  expect(completed[0]).toBe(true);
  expect(runs).toEqual([]);
});

test('a model switch without the launch python records nothing', async () => {
  const runs: Run[] = [];
  await recordOnModelConfirm(
    switchEngine(runs, { withPython: false }), modelSetEvent('switched-model'),
    { orchestratorInstructions: 'Delegate under the orchestrator.' }, 'switched-model',
  );
  expect(runs).toEqual([]);
});

test('an Auto alias records the serving main model, not the alias', async () => {
  const runs: Run[] = [];
  const auto = {
    models: [{ model: 'serving-main', label: 'Serving', autoModel: 'ug-auto-alias' }],
    mainModel: 'serving-main',
    storeKey: 'main-model',
  };
  await recordOnModelConfirm(
    switchEngine(runs, { model: 'ug-auto-alias' }), modelSetEvent('ug-auto-alias'),
    {
      orchestratorInstructions: 'Delegate under the orchestrator.',
      ENABLE_SMART_ROUTER_AUTO_MODE: '1',
      autoPicker: JSON.stringify(auto),
    },
    'ug-auto-alias',
  );
  expect(runs).toEqual([{
    argv: ['/ug/python', '-m', 'ucode.smart_routing.orchestrator', '--agent', 'claude', '--record-root-model', 'serving-main'],
    stdin: JSON.stringify({ session_id: 'session-1' }),
  }]);
});

test('a non-model command append records nothing', async () => {
  const runs: Run[] = [];
  const options = { orchestratorInstructions: 'Delegate under the orchestrator.' };
  const handler = await recorderHandlerFor(options, 'switched-model');
  await handler(switchEngine(runs), {
    door: 'command', origin: { kind: 'engine' }, uuid: 'plain-command',
    message: { type: 'system', content: [{ type: 'text', text: '<local-command-stdout>compacted 3 turns</local-command-stdout>' }] },
  }, async () => ({ value: undefined }));
  expect(runs).toEqual([]);
});

test('a later record waits for a slow earlier interpreter', async () => {
  const runs: Run[] = [];
  let releaseFirst!: () => void;
  const firstStarted = new Promise<void>(resolve => { releaseFirst = resolve; });
  const engine = switchEngine(runs);
  let started = 0;
  engine.process.run = async (argv: readonly string[], init: { stdin: unknown }) => {
    started += 1;
    runs.push({ argv, stdin: init.stdin });
    if (started === 1) await firstStarted;
  };
  const options = { orchestratorInstructions: 'Delegate under the orchestrator.' };
  const next = async () => ({ value: undefined });
  const handler = await recorderHandlerFor(options, 'switched-model');
  await handler(engine, modelSetEvent('old-main'), next);
  await handler(engine, modelSetEvent('fresh-main'), next);
  // Only the first interpreter has started; the second record waits for its chain link.
  expect(runs.length).toBe(1);
  releaseFirst();
  // One macrotask lets the chained second record start and push its run.
  await new Promise(resolve => setTimeout(resolve, 0));
  expect(runs.map(run => run.argv[run.argv.length - 1])).toEqual(['old-main', 'fresh-main']);
});

test('a static Auto variant records the variant\'s fresh main model', async () => {
  const runs: Run[] = [];
  const auto = {
    models: [{ model: 'previous-main', label: 'Previous', autoModel: 'ug-auto-alias' }],
    mainModel: 'previous-main',
    variant: 'fresh-main',
    staticModel: 'ug-auto-alias',
    storeKey: 'main-model',
  };
  await recordOnModelConfirm(
    switchEngine(runs, { model: 'ug-auto-alias' }), modelSetEvent('ug-auto-alias'),
    {
      orchestratorInstructions: 'Delegate under the orchestrator.',
      ENABLE_SMART_ROUTER_AUTO_MODE: '1',
      autoPicker: JSON.stringify(auto),
    },
    'ug-auto-alias',
  );
  expect(runs.map(run => run.argv[run.argv.length - 1])).toEqual(['fresh-main']);
});

test('a model confirmation does not wait for the record interpreter', async () => {
  const runs: Run[] = [];
  let release!: () => void;
  const started = new Promise<void>(resolve => { release = resolve; });
  const engine = switchEngine(runs);
  engine.process.run = async (argv: readonly string[], init: { stdin: unknown }) => {
    runs.push({ argv, stdin: init.stdin });
    await started;
  };
  // The run never resolves before release(), so awaiting the handler's own promise
  // here proves the confirmation path does not wait on the interpreter startup.
  await recordOnModelConfirm(
    engine, modelSetEvent('switched-model'),
    { orchestratorInstructions: 'Delegate under the orchestrator.' }, 'switched-model',
  );
  expect(runs.length).toBe(1);
  release();
});
