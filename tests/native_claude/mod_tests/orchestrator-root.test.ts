import type { On } from 'claude-code';
import { expect, test } from 'claude-code/testing';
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