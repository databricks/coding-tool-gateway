import type { On } from 'claude-code';
import { expect, mock, test } from 'claude-code/testing';
import { register } from '../hooks/register.ts';

test('a model switch records the root for this session through UG', async () => {
  const runs: { argv: readonly string[]; stdin: unknown }[] = [];
  const logs: string[] = [];
  const engine = {
    session: { model: async () => 'switched-model', id: async () => 'session-1' },
    env: { get: async () => '/ug/python' },
    process: { run: async (argv: readonly string[], init: { stdin: unknown }) => { runs.push({ argv, stdin: init.stdin }); return { exitCode: 0 }; } },
    ui: { log: (message: string) => logs.push(message) },
  };
  const hooks: any[] = [];
  const capture = ((event: string, filter: any, handler: any) => {
    if (event === 'session.append' && filter?.door === 'command') hooks.push(handler);
  }) as On;
  register(capture, { orchestratorInstructions: 'Delegate under the orchestrator.' });
  const switchHook = hooks.find(hook => String(hook).includes('recordOrchestratorRoot'));
  expect(typeof switchHook).toBe('function');
  await switchHook(engine, {
    door: 'command', origin: { kind: 'engine' }, uuid: 'model-confirmation',
    message: { type: 'system', content: [{ type: 'text', text: '<local-command-stdout>Set model to `switched-model`</local-command-stdout>' }] },
  }, async () => ({ value: undefined }));
  await new Promise(resolve => setTimeout(resolve, 0));
  expect(logs).toEqual([]);
  expect(runs).toEqual([{
    argv: ['/ug/python', '-m', 'ucode.smart_routing.orchestrator', '--agent', 'claude', '--record-root-model', 'switched-model'],
    stdin: JSON.stringify({ session_id: 'session-1' }),
  }]);
});


test('an Auto alias records the serving main model, not the alias', async () => {
  const runs: { argv: readonly string[]; stdin: unknown }[] = [];
  const logs: string[] = [];
  const engine = {
    session: { model: async () => 'ug-auto-alias', id: async () => 'session-1' },
    env: { get: async () => '/ug/python' },
    process: { run: async (argv: readonly string[], init: { stdin: unknown }) => {
      runs.push({ argv, stdin: init.stdin });
      return { exitCode: 0 };
    } },
    ui: { log: (message: string) => logs.push(message) },
  };
  const hooks: any[] = [];
  const capture = ((event: string, filter: any, handler: any) => {
    if (event === 'session.append' && filter?.door === 'command') hooks.push(handler);
  }) as On;
  register(capture, {
    orchestratorInstructions: 'Delegate under the orchestrator.',
    ENABLE_SMART_ROUTER_AUTO_MODE: '1',
    autoPicker: JSON.stringify({
      models: [{ model: 'serving-main', label: 'Serving', autoModel: 'ug-auto-alias' }],
      mainModel: 'serving-main',
      storeKey: 'main-model',
    }),
  });
  const switchHook = hooks.find(hook => String(hook).includes('recordOrchestratorRoot'));
  expect(typeof switchHook).toBe('function');
  await switchHook(engine, {
    door: 'command', origin: { kind: 'engine' }, uuid: 'model-confirmation',
    message: { type: 'system', content: [{ type: 'text', text: '<local-command-stdout>Set model to `ug-auto-alias`</local-command-stdout>' }] },
  }, async () => ({ value: undefined }));
  await new Promise(resolve => setTimeout(resolve, 0));
  expect(logs).toEqual([]);
  // The session reports the picker alias; the record carries the serving main model.
  expect(runs).toEqual([{
    argv: ['/ug/python', '-m', 'ucode.smart_routing.orchestrator', '--agent', 'claude', '--record-root-model', 'serving-main'],
    stdin: JSON.stringify({ session_id: 'session-1' }),
  }]);
});
test('model confirmations return immediately and publications remain ordered', async () => {
  const hooks: any[] = [];
  const capture = ((event: string, filter: any, handler: any) => {
    if (event === 'session.append' && filter?.door === 'command') hooks.push(handler);
  }) as On;
  register(capture, { orchestratorInstructions: 'Delegate under the orchestrator.' });
  let model = 'A';
  let stored = '';
  let releaseFirst!: (value: string) => void;
  const firstModel = new Promise<string>(resolve => { releaseFirst = resolve; });
  const pending: { model: string; resolve: () => void }[] = [];
  const logs: string[] = [];
  const engine = {
    session: { model: async () => model === 'A' ? firstModel : model, id: async () => 's1' },
    env: { get: async () => '/ug/python' },
    process: { run: (argv: string[]) => new Promise(resolve => pending.push({
      model: argv.at(-1)!, resolve: () => { stored = argv.at(-1)!; resolve({exitCode: 0}); },
    })) },
    ui: { log: (message: string) => logs.push(message) },
  };
  const event = { message: { content: [{ type: 'text', text: '<local-command-stdout>Set model to `model`</local-command-stdout>' }] } };
  let callbacksCompleted = 0;
  const first = Promise.all(hooks.map(hook => hook(engine, event, async () => ({})))).then(() => { callbacksCompleted++; });
  await new Promise(resolve => setTimeout(resolve, 0));
  model = 'B';
  const second = Promise.all(hooks.map(hook => hook(engine, event, async () => ({})))).then(() => { callbacksCompleted++; });
  await new Promise(resolve => setTimeout(resolve, 0));
  expect(callbacksCompleted).toBe(2);
  expect(pending.length).toBe(0);
  releaseFirst('A');
  await new Promise(resolve => setTimeout(resolve, 0));
  expect(pending.length).toBe(1);
  pending[0].resolve();
  await new Promise(resolve => setTimeout(resolve, 0));
  expect(pending.length).toBe(2);
  pending[1].resolve();
  await Promise.all([first, second]);
  expect(stored).toBe('B');
  expect(logs).toEqual([]);
});


const MAIN = 'system.ai.claude-sonnet-5';
const OTHER = 'system.ai.claude-haiku-4-5';
const DEFAULT_ALIAS = 'ug-auto-111111111111-claude-sonnet-5';
const OTHER_ALIAS = 'ug-auto-222222222222-claude-haiku-4-5';
const DESCRIPTION = 'Delivers frontier-model quality at lower cost through Smart Routing.';
const AUTO = {
  model: DEFAULT_ALIAS,
  mainModel: MAIN,
  storeKey: 'main-model-static',
  description: DESCRIPTION,
  staticModel: DEFAULT_ALIAS,
  preferSaved: true,
  models: [
    { model: MAIN, label: 'Sonnet 5', autoModel: DEFAULT_ALIAS },
    { model: OTHER, label: 'Haiku 4.5', autoModel: OTHER_ALIAS },
  ],
};
const OPTIONS = {
  ENABLE_SMART_ROUTING_V2: '0',
  ENABLE_SMART_ROUTING_SUBAGENT_ONLY: '1',
  ENABLE_SMART_ROUTER_ORCHESTRATOR: '0',
  ENABLE_SMART_ROUTER_AUTO_MODE: '1',
  autoPicker: JSON.stringify(AUTO),
  unset: [],
};
const START = { surface: 'terminal', isInteractive: true, cwd: '/work' } as const;

// The engine answers everything the Auto flow reads; the native session model is
// the static Auto row's alias, as a replacement picker's selected row resolves to.
function staticCatalogSession($: any, on: On, initial: string, saved?: string, contextTokens = 0) {
  let selected = initial;
  const store: Record<string, unknown> = saved ? { [AUTO.storeKey]: saved } : {};
  const commands: { command: string; args: string }[] = [];
  const env: Record<string, string | undefined> = {
    UCODE_AGENT_LABELS_DIR: '/plugin-data',
    ENABLE_SMART_ROUTING_V2: '0',
    ENABLE_SMART_ROUTING_SUBAGENT_ONLY: '1',
    ENABLE_SMART_ROUTER_ORCHESTRATOR: '0',
    ENABLE_SMART_ROUTER_AUTO_MODE: '1',
    UCODE_SMART_ROUTER_PYTHON: '/ug/python',
    UCODE_SESSION_ENV_FILE: '/session/env.json',
  };
  const writes: string[] = [];
  const runs: readonly string[][] = [];
  let completeRoot!: () => void;
  const rootRecorded = new Promise<void>(resolve => { completeRoot = resolve; });
  const opened: string[] = [];
  const closed: string[] = [];
  const toasts: string[] = [];
  const chooser: {
    beforeModel?: () => Promise<void>;
    beforeOpen?: () => Promise<void>;
    beforeClose?: () => void;
    beforeStore?: () => void;
    confirmModel?: (model: string) => Promise<void>;
    validation?: Promise<void>;
  } = {};
  on('env.get', ($, e) => ({ value: env[e.name] }));
  on('env.set', ($, e) => {
    writes.push(e.name);
    env[e.name] = e.value;
    return { value: undefined };
  });
  on('session.model', async () => { await chooser.beforeModel?.(); return {value:selected}; });
  on('session.usage', () => ({ value: { context: { window: 200000, tokens: contextTokens } } }));
  on('settings.read', () => ({
    value: { modelOverrides: { [DEFAULT_ALIAS]: MAIN, [OTHER_ALIAS]: OTHER } },
  }));
  on('store.get', ($, e) => ({ value: store[e.key] }));
  on('session.id', () => ({ value: 'auto-static-session' }));
  on('fs.exists', () => ({ value: false }));
  on('store.set', ($, e) => {
    chooser.beforeStore?.();
    store[e.key] = e.value;
    return { value: undefined };
  });
  on('fs.read', () => ({ value: '{}' }));
  on('process.run', async ($, e) => {
    runs.push(e.argv);
    if (e.argv.includes('--record-root-model')) completeRoot();
    if (e.argv[1] === 'validate') {
      await chooser.validation;
      return {value:{exitCode:0, stderr:'', stdout:JSON.stringify({routing_disabled:false})}};
    }
    return { value: { exitCode: 0, stderr: '', stdout: '' } };
  });
  on('command.register', () => ({ value: undefined }));
  on('command.run', async ($, e) => {
    commands.push({ command: e.command, args: e.args });
    // Native /model <id> selects that model and appends its confirmation.
    if (e.command === 'model' && e.args) {
      selected = e.args;
      await chooser.confirmModel?.(selected);
    }
    return { value: { ref: 1, text: '' } };
  });
  on('ui.open', async ($, e) => {
    if (e.id === 'auto-models') await chooser.beforeOpen?.();
    opened.push(e.id);
    return { value: { isPlaced: true } };
  });
  on('ui.close', ($, e) => {
    closed.push(e.id);
    chooser.beforeClose?.();
    return { value: undefined };
  });
  on('ui.render', {component:'Pane'}, ($, e) => $.ui.resolve(e).Box({children:[]}));
  on('ui.toast', ($, e) => { toasts.push(e.text); return {value:undefined}; });
  on('ui.invalidate', () => ({ value: undefined }));
  const clock = mock.clock(on);
  on('session.start', () => ({ cwd: '/work' }));
  on('session.end', () => ({sessionId:'session'}));
  return {
    env, writes, runs, opened, closed, toasts, store, commands, clock, chooser, rootRecorded,
    async picker() {
      return $.ui.mount({
        plugin:'ug-smart-router', component:'Pane', requestId:'auto-models', surface:'terminal',
        props:{title:'Auto mode: Choose your main model', isFocused:true, bodyColumns:80, placement:'inline', scroll:{offset:0,bodyRows:8}, view:{}},
      });
    },
    async choose(model: string) {
      const picker = await this.picker();
      const select = await picker.find({type:'Select'});
      await picker.select({key:select.props.key, value:model});
      await picker.unmount();
    },
    selected: () => selected,
    setSelected: (model: string) => { selected = model; },
  };
}

test('a static chooser save records the newly saved main model as the root', {
  options: { ...OPTIONS, orchestratorInstructions: 'Delegate under the orchestrator.' },
}, async ($, on) => {
  const session = staticCatalogSession($, on, DEFAULT_ALIAS);
  await $.session.start(START);
  await $.command.run({ command: 'model', args: 'auto' });
  await session.choose(OTHER);
  await session.rootRecorded;
  expect(session.runs.find((argv: readonly string[]) => argv.includes('--record-root-model')))
    .toEqual(['/ug/python', '-m', 'ucode.smart_routing.orchestrator', '--agent', 'claude', '--record-root-model', OTHER]);
});
