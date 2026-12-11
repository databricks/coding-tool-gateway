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
  };
}

function modelSetEvent(model: string) {
  return {
    door: 'command', origin: { kind: 'engine' }, uuid: 'model-confirmation',
    message: { type: 'system', content: [{ type: 'text', text: `<local-command-stdout>Set model to \`${model}\`</local-command-stdout>` }] },
  };
}

// The command-door append handler that records a model switch as the session's root.
function captureSwitchHook(options: Record<string, unknown>) {
  const hooks: any[] = [];
  const capture = ((event: string, filter: any, handler: any) => {
    if (event === 'session.append' && filter?.door === 'command') hooks.push(handler);
  }) as On;
  register(capture, options as never);
  const switchHook = hooks.find(hook => String(hook).includes('recordOrchestratorRoot'));
  expect(typeof switchHook).toBe('function');
  return switchHook;
}

test('a model switch records the root for this session through UG', async () => {
  const runs: Run[] = [];
  const switchHook = captureSwitchHook({ orchestratorInstructions: 'Delegate under the orchestrator.' });
  await switchHook(switchEngine(runs), modelSetEvent('switched-model'), async () => ({ value: undefined }));
  expect(runs).toEqual([{
    argv: ['/ug/python', '-m', 'ucode.smart_routing.orchestrator', '--agent', 'claude', '--record-root-model', 'switched-model'],
    stdin: JSON.stringify({ session_id: 'session-1' }),
  }]);
});

test('an orchestrator the session turned off records no root', async () => {
  const runs: Run[] = [];
  const switchHook = captureSwitchHook({ orchestratorInstructions: 'Delegate under the orchestrator.' });
  const engine = switchEngine(runs);
  const engineBaseGet = engine.env.get;
  // The launch python stays set so only the session gate can explain an empty record.
  engine.env.get = async (name: string) =>
    name === 'ENABLE_SMART_ROUTER_ORCHESTRATOR' ? '0' : await engineBaseGet(name);
  await switchHook(engine, modelSetEvent('switched-model'), async () => ({ value: undefined }));
  expect(runs).toEqual([]);
});

test('an ineligible launch never records even with the session flag on', async () => {
  const runs: Run[] = [];
  const switchHook = captureSwitchHook({});
  await switchHook(switchEngine(runs), modelSetEvent('switched-model'), async () => ({ value: undefined }));
  expect(runs).toEqual([]);
});

test('a model switch without the launch python records nothing', async () => {
  const runs: Run[] = [];
  const switchHook = captureSwitchHook({ orchestratorInstructions: 'Delegate under the orchestrator.' });
  await switchHook(switchEngine(runs, { withPython: false }), modelSetEvent('switched-model'), async () => ({ value: undefined }));
  expect(runs).toEqual([]);
});

test('an Auto alias records the serving main model, not the alias', async () => {
  const runs: Run[] = [];
  const auto = {
    models: [{ model: 'serving-main', label: 'Serving', autoModel: 'ug-auto-alias' }],
    mainModel: 'serving-main',
    storeKey: 'main-model',
  };
  const switchHook = captureSwitchHook({
    orchestratorInstructions: 'Delegate under the orchestrator.',
    ENABLE_SMART_ROUTER_AUTO_MODE: '1',
    autoPicker: JSON.stringify(auto),
  });
  await switchHook(switchEngine(runs, { model: 'ug-auto-alias' }), modelSetEvent('ug-auto-alias'), async () => ({ value: undefined }));
  expect(runs).toEqual([{
    argv: ['/ug/python', '-m', 'ucode.smart_routing.orchestrator', '--agent', 'claude', '--record-root-model', 'serving-main'],
    stdin: JSON.stringify({ session_id: 'session-1' }),
  }]);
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
  const switchHook = captureSwitchHook({ orchestratorInstructions: 'Delegate under the orchestrator.' });
  const done = switchHook(engine, modelSetEvent('switched-model'), async () => ({ value: undefined }));
  const winner = await Promise.race([
    done.then(() => 'resolved'),
    new Promise(resolve => setTimeout(() => resolve('still blocked'), 250)),
  ]);
  expect(winner).toBe('resolved');
  expect(runs.length).toBe(1);
  release();
});
