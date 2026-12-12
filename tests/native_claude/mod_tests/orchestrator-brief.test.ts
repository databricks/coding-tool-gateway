import { expect, mock, test } from 'claude-code/testing';
import { registerSubagentRouting, routeAgentStream, servingRootModel } from '../hooks/subagent-routing.ts';
import { canReviewRewrittenSpawn, hasReviewGate } from '../hooks/routing-state.ts';

const originalInput = { prompt: 'inspect the parser', description: 'Inspect parser', subagent_type: 'Explore', model: 'sonnet' };

async function reviewedStreamInput(engine: any, input: Record<string, unknown>, id: string): Promise<any> {
  async function* source() {
    yield { kind: 'tool', index: 0, id, name: 'Agent' };
    yield { kind: 'input', index: 0, json: JSON.stringify(input) };
    yield { kind: 'stop' };
  }
  const routing = { ...engine, reviewableSpawn: async () => true, reviewableRewrite: async () => true, routingEnabled: async () => true };
  const chunks: any[] = [];
  for await (const chunk of routeAgentStream(routing, {}, source())) chunks.push(chunk);
  return JSON.parse(chunks.find((chunk) => chunk.kind === 'input').json);
}

test('an incomplete review guard fails closed', () => {
  expect(canReviewRewrittenSpawn(undefined)).toBe(false);
  expect(canReviewRewrittenSpawn({ serverReview: undefined } as any)).toBe(false);
});

test('a missing review guard leaves the original stream unchanged', async () => {
  const chunks = [
    { kind: 'tool', index: 0, id: 'guard-missing', name: 'Agent' },
    { kind: 'input', index: 0, json: JSON.stringify(originalInput) },
  ];
  async function* original() { for (const chunk of chunks) yield chunk; }
  const received = [];
  for await (const chunk of routeAgentStream({}, {}, original())) received.push(chunk);
  expect(received).toEqual(chunks);
});

test('a missing review guard preserves a source stream failure', async () => {
  async function* original() { throw new Error('source failed'); }
  let message = '';
  try {
    for await (const _chunk of routeAgentStream({}, {}, original())) { /* consume */ }
  } catch (error) {
    message = String(error);
  }
  expect(message).toContain('source failed');
});

test('an unavailable review environment keeps the original prompt', async () => {
  const handlers: Record<string, any> = {};
  const capture = ((event: string, ...args: any[]) => {
    if (event === 'tool.call') handlers[event] = args.at(-1);
  }) as any;
  registerSubagentRouting(capture, { routeCommand: ['/bin/ug'], ENABLE_SUBAGENT_MODEL_IN_MAIN_TUI: '0' } as any);
  const engine = {
    session: { id: async () => 'session-1', model: async () => 'root' },
    env: { get: async (name: string) => {
      if (['CLAUDE_CODE_AUTO_MODE_SERVER', 'CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC',
        'DISABLE_TELEMETRY', 'DO_NOT_TRACK'].includes(name)) {
        throw new Error('environment unavailable');
      }
      return undefined;
    } },
    process: { run: async () => ({ exitCode: 0, stderr: '', stdout: JSON.stringify({
      model: 'system.ai.claude-sonnet-5', rationale: 'Small task',
      prompt: 'fix the parser\n\nParent note: inspect the parser',
    }) }) },
    clock: { now: () => 0, every: () => ({ cancel() {} }) },
    ui: { invalidate() {}, log() {} },
  };
  let forwarded: any;
  await handlers['tool.call'](engine,
    { tool: 'Agent', tool_use_id: 'guard-error', ...originalInput },
    async (event: any) => { forwarded = event; return { result: 'ok' }; });
  expect(forwarded.prompt).toBe(originalInput.prompt);
});

test('the local review receives the composed brief from the stream', async () => {
  const handlers: Record<string, any> = {};
  const capture = ((event: string, ...args: any[]) => {
    if (event === 'tool.call') handlers[event] = args.at(-1);
  }) as any;
  registerSubagentRouting(capture, { routeCommand: ['/bin/ug'], ENABLE_SUBAGENT_MODEL_IN_MAIN_TUI: '1' } as any);
  const engine = {
    session: { id: async () => 'session-1', model: async () => 'root' },
    env: { get: async () => undefined },
    process: { run: async () => ({ exitCode: 0, stderr: '', stdout: JSON.stringify({
      model: 'system.ai.claude-sonnet-5', rationale: 'Small task',
      prompt: 'fix the parser\n\nParent note: inspect the parser',
    }) }) },
    clock: { now: () => 0, every: () => ({ cancel() {} }) },
    ui: { invalidate() {}, log() {} },
  };
  const reviewed = await reviewedStreamInput(engine, originalInput, 'approved-brief');
  expect(reviewed.prompt).toBe('fix the parser\n\nParent note: inspect the parser');
  let forwarded: any;
  await handlers['tool.call'](engine, { tool: 'Agent', tool_use_id: 'approved-brief', ...reviewed },
    async (event: any) => { forwarded = event; return { result: 'ok' }; });
  expect(forwarded.prompt).toBe(reviewed.prompt);
});

test('a denied review clears the routed brief before a later spawn', async () => {
  const handlers: Record<string, any> = {};
  const capture = ((event: string, ...args: any[]) => {
    if (event === 'tool.call' || event === 'agent.spawn') handlers[event] = args.at(-1);
  }) as any;
  registerSubagentRouting(capture, { routeCommand: ['/bin/ug'], ENABLE_SUBAGENT_MODEL_IN_MAIN_TUI: '0' } as any);
  const engine = {
    session: { id: async () => 'session-1', model: async () => 'root' },
    env: { get: async () => undefined },
    process: { run: async () => ({ exitCode: 0, stderr: '', stdout: JSON.stringify({
      model: 'system.ai.claude-sonnet-5', rationale: 'Small task',
      prompt: 'fix the parser\n\nParent note: inspect the parser',
    }) }) },
    clock: { now: () => 0, every: () => ({ cancel() {} }) },
    ui: { invalidate() {}, log() {} },
  };
  const result = await handlers['tool.call'](engine,
    { tool: 'Agent', tool_use_id: 'denied-brief', ...originalInput },
    async () => ({ deny: 'not approved' }));
  expect(result.deny).toBe('not approved');
  let spawned: any;
  await handlers['agent.spawn'](engine,
    { tool_use_id: 'denied-brief', prompt: originalInput.prompt },
    async (event: any) => { spawned = event; return { agentId: 'child-1', model: event.model }; });
  expect(spawned.prompt).toBe(originalInput.prompt);
  let later: any;
  await handlers['tool.call'](engine, { tool: 'Agent', tool_use_id: 'denied-brief', ...originalInput },
    async (event: any) => { later = event; return { result: 'ok' }; });
  expect(later.prompt).toBe(originalInput.prompt);
});

test('a denied spawn clears its brief before another attempt', async ($, on) => {
  mock.clock(on);
  const spawns: any[] = [];
  on('session.id', () => ({ value: 'session-1' }));
  on('env.get', () => ({ value: undefined }));
  on('process.run', () => ({ value: { exitCode: 0, stderr: '', stdout: JSON.stringify({
    model: 'system.ai.claude-sonnet-5', rationale: 'Small task',
    prompt: 'fix the parser\n\nParent note: inspect the parser',
  }) } }));
  on('ui.log', () => ({ value: undefined }));
  on('fs.write', () => ({ value: undefined }));
  const calls: any[] = [];
  on('tool.call', ($, e) => { calls.push(e); return { result: 'ok' }; });
  on('agent.spawn', ($, e) => {
    spawns.push(e);
    return spawns.length === 1 ? { deny: 'not approved' } : { agentId: 'child-1', model: e.model };
  });
  await $.tool.call({ tool: 'Agent', tool_use_id: 'denied-spawn', ...originalInput });
  const spawn = {
    tool_use_id: 'denied-spawn', prompt: originalInput.prompt, description: originalInput.description,
    subagentType: originalInput.subagent_type, parentModel: 'claude-opus-4-8',
    provider: { plugin: 'engine', tier: 'core' as const }, background: false, fork: false,
    name: 'caller-address', permissionMode: 'default' as const, parentAgentId: 'main', cwd: '/workspace',
  };
  await $.agent.spawn(spawn);
  await $.agent.spawn(spawn);
  expect(spawns[0].prompt).toBe(originalInput.prompt);
  expect(spawns[1].prompt).toBe(originalInput.prompt);
  await $.tool.call({ tool: 'Agent', tool_use_id: 'denied-spawn', ...originalInput });
  expect(calls.at(-1).prompt).toBe(originalInput.prompt);
});

test('a downstream restoration of the original prompt stays restored', async ($, on) => {
  mock.clock(on);
  const spawns: any[] = [];
  on('session.id', () => ({ value: 'session-1' }));
  on('env.get', () => ({ value: undefined }));
  on('process.run', () => ({ value: { exitCode: 0, stderr: '', stdout: JSON.stringify({
    model: 'system.ai.claude-sonnet-5', rationale: 'Small task',
    prompt: 'fix the parser\n\nParent note: inspect the parser',
  }) } }));
  on('ui.log', () => ({ value: undefined }));
  on('fs.write', () => ({ value: undefined }));
  on('tool.call', () => ({ result: 'ok' }));
  on('agent.spawn', ($, e) => { spawns.push(e); return { agentId: 'child-1', model: e.model }; });
  await $.tool.call({ tool: 'Agent', tool_use_id: 'call-brief', ...originalInput });
  await $.agent.spawn({
    tool_use_id: 'call-brief', prompt: originalInput.prompt, description: originalInput.description,
    subagentType: originalInput.subagent_type, parentModel: 'claude-opus-4-8',
    provider: { plugin: 'engine', tier: 'core' as const }, background: false, fork: false,
    name: 'caller-address', permissionMode: 'default' as const, parentAgentId: 'main', cwd: '/workspace',
  });
  // The spawn carries the restored original prompt; the routed model still applies,
  // but the brief the guard reviewed never overwrites the effective input again.
  expect(spawns[0].prompt).toBe(originalInput.prompt);
  expect(spawns[0].model).toBe('system.ai.claude-sonnet-5');
});
test('a call without usable routed brief text keeps its own prompt', async ($, on) => {
  mock.clock(on);
  const calls: any[] = [];
  on('session.id', () => ({ value: 'session-1' }));
  on('env.get', () => ({ value: undefined }));
  on('ui.log', () => ({ value: undefined }));
  on('fs.write', () => ({ value: undefined }));
  on('agent.spawn', ($, e) => ({ agentId: 'child-1', model: e.model }));
  on('tool.call', ($, e) => { calls.push(e); return { result: 'ok' }; });
  const bad: Record<string, unknown>[] = [{}, { prompt: '' }, { prompt: 7 }, { prompt: 'unrelated text' }];
  on('process.run', () => ({ value: { exitCode: 0, stderr: '', stdout: JSON.stringify({
    model: 'system.ai.claude-sonnet-5', rationale: 'Small task', ...bad.shift(),
  }) } }));
  for (let call = 0; call < 4; call += 1) {
    await $.tool.call({ tool: 'Agent', tool_use_id: `call-kept-${call}`, ...originalInput });
    await $.agent.spawn({
      tool_use_id: `call-kept-${call}`, prompt: originalInput.prompt, description: originalInput.description,
      subagentType: originalInput.subagent_type, parentModel: 'claude-opus-4-8',
      provider: { plugin: 'engine', tier: 'core' as const }, background: false, fork: false,
      name: 'caller-address', permissionMode: 'default' as const, parentAgentId: 'main', cwd: '/workspace',
    });
  }
  // The spawn never substitutes the prompt, so the forwarded call is the delivery:
  // per bad shape it carries the parent's own prompt, never a broken brief.
  expect(calls.map((c) => c.prompt)).toEqual(Array(4).fill(originalInput.prompt));
});

for (const [name, value] of [
  ['CLAUDE_CODE_AUTO_MODE_SERVER', '1'],
  ['CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC', '0'],
  ['DISABLE_TELEMETRY', '1'],
  ['DO_NOT_TRACK', ' Yes '],
] as const) {
  test(`${name} keeps the original reviewed prompt`, async ($, on) => {
    mock.clock(on);
    const calls: any[] = [];
    on('session.id', () => ({ value: 'session-1' }));
    on('env.get', ($, e) => ({ value: e.name === name ? value : undefined }));
    on('process.run', () => ({ value: { exitCode: 0, stderr: '', stdout: JSON.stringify({
      model: 'system.ai.claude-sonnet-5', rationale: 'Small task',
      prompt: 'fix the parser\n\nParent note: inspect the parser',
    }) } }));
    on('ui.log', () => ({ value: undefined }));
    on('fs.write', () => ({ value: undefined }));
    on('tool.call', ($, e) => { calls.push(e); return { result: 'ok' }; });
    on('agent.spawn', ($, e) => ({ agentId: 'child-1', model: e.model }));
    await $.tool.call({ tool: 'Agent', tool_use_id: `optout-${name}`, ...originalInput });
    await $.agent.spawn({
      tool_use_id: `optout-${name}`, prompt: originalInput.prompt, description: originalInput.description,
      subagentType: originalInput.subagent_type, parentModel: 'claude-opus-4-8',
      provider: { plugin: 'engine', tier: 'core' as const }, background: false, fork: false,
      name: 'caller-address', permissionMode: 'default' as const, parentAgentId: 'main', cwd: '/workspace',
    });
    expect(calls[0].prompt).toBe(originalInput.prompt);
  });
}

test('an intervening hook edit is not replaced by the recorded brief', async ($, on) => {
  mock.clock(on);
  const spawns: any[] = [];
  on('session.id', () => ({ value: 'session-1' }));
  on('env.get', () => ({ value: undefined }));
  on('process.run', () => ({ value: { exitCode: 0, stderr: '', stdout: JSON.stringify({
    model: 'system.ai.claude-sonnet-5', rationale: 'Small task',
    prompt: 'fix the parser\n\nParent note: inspect the parser',
  }) } }));
  on('ui.log', () => ({ value: undefined }));
  on('fs.write', () => ({ value: undefined }));
  on('tool.call', () => ({ result: 'ok' }));
  on('agent.spawn', ($, e) => { spawns.push(e); return { agentId: 'child-1', model: e.model }; });
  await $.tool.call({ tool: 'Agent', tool_use_id: 'edited-brief', ...originalInput });
  await $.agent.spawn({
    tool_use_id: 'edited-brief', prompt: 'edited by a later hook', description: originalInput.description,
    subagentType: originalInput.subagent_type, parentModel: 'claude-opus-4-8',
    provider: { plugin: 'engine', tier: 'core' as const }, background: false, fork: false,
    name: 'caller-address', permissionMode: 'default' as const, parentAgentId: 'main', cwd: '/workspace',
  });
  expect(spawns[0].prompt).toBe('edited by a later hook');
});


test('Auto keeps the original call prompt under local review', async () => {
  const handlers: Record<string, any> = {};
  const capture = ((event: string, ...args: any[]) => {
    if (event === 'tool.call') handlers[event] = args.at(-1);
  }) as any;
  const auto = {
    models: [{ autoModel: 'ug-auto-test', model: 'root', label: 'Root' }],
    model: 'ug-auto-test', mainModel: 'root', storeKey: 'model', description: 'Auto',
  };
  registerSubagentRouting(capture, { routeCommand: ['/bin/ug'], ENABLE_SUBAGENT_MODEL_IN_MAIN_TUI: '0' } as any, auto);
  const engine = {
    session: { id: async () => 'session-1', model: async () => 'ug-auto-test' },
    env: { get: async (name: string) => name === 'ENABLE_SMART_ROUTING_SUBAGENT_ONLY' ? '1' : undefined },
    process: { run: async () => ({ exitCode: 0, stderr: '', stdout: JSON.stringify({
      model: 'sonnet', rationale: '', prompt: 'fix the parser\n\nParent note: inspect the parser',
    }) }) },
    clock: { now: () => 0, every: () => ({ cancel() {} }) },
    ui: { invalidate() {}, log() {} },
  };
  let forwarded: any;
  await handlers['tool.call'](engine,
    { tool: 'Agent', tool_use_id: 'auto-reviewed', ...originalInput },
    async (event: any) => { forwarded = event; return { result: 'ok' }; });
  expect(forwarded.prompt).toBe(originalInput.prompt);
  expect(forwarded.model).toBe(originalInput.model);
});

test('an explicit model keeps its selection when a composed brief is forwarded', async () => {
  const handlers: Record<string, any> = {};
  const capture = ((event: string, ...args: any[]) => {
    if (event === 'tool.call' || event === 'agent.spawn') handlers[event] = args.at(-1);
  }) as any;
  registerSubagentRouting(capture, { routeCommand: ['/bin/ug'], ENABLE_SUBAGENT_MODEL_IN_MAIN_TUI: '1' } as any);
  const engine = {
    session: { id: async () => 'session-1', model: async () => 'root' },
    env: { get: async () => undefined },
    process: { run: async () => ({ exitCode: 0, stderr: '', stdout: JSON.stringify({
      model: 'opus', rationale: '', prompt: 'fix the parser\n\nParent note: inspect the parser',
    }) }) },
    clock: { now: () => 0, every: () => ({ cancel() {} }) },
    ui: { invalidate() {}, log() {} },
  };
  const reviewed = await reviewedStreamInput(engine, originalInput, 'explicit-reviewed');
  let forwarded: any;
  await handlers['tool.call'](engine,
    { tool: 'Agent', tool_use_id: 'explicit-reviewed', ...reviewed },
    async (event: any) => { forwarded = event; return { result: 'ok' }; });
  expect(forwarded.prompt).toBe('fix the parser\n\nParent note: inspect the parser');
  expect(forwarded.model).toBe('sonnet');
  let launched: any;
  await handlers['agent.spawn'](engine, { tool_use_id: 'explicit-reviewed', model: 'sonnet' },
    async (event: any) => { launched = event; return { agentId: 'child-1', model: event.model }; });
  expect(launched.model).toBe('opus');
});

test('the shared review predicate honors every control', () => {
  const guard = { serverReview: '', nonessentialTraffic: '', telemetry: '', doNotTrack: '' };
  expect(canReviewRewrittenSpawn(guard)).toBe(true);
  expect(canReviewRewrittenSpawn({ ...guard, serverReview: '1' })).toBe(false);
  expect(canReviewRewrittenSpawn({ ...guard, nonessentialTraffic: '1' })).toBe(false);
  expect(canReviewRewrittenSpawn({ ...guard, telemetry: '1' })).toBe(false);
  expect(canReviewRewrittenSpawn({ ...guard, doNotTrack: 'yes' })).toBe(false);
  expect(canReviewRewrittenSpawn(undefined)).toBe(false);
});

async function routedRoot(selected: string, auto?: any): Promise<unknown> {
  const handlers: Record<string, any> = {};
  const capture = ((event: string, ...args: any[]) => {
    if (event === 'tool.call') handlers[event] = args.at(-1);
  }) as any;
  registerSubagentRouting(capture, { routeCommand: ['/bin/ug'], ENABLE_SUBAGENT_MODEL_IN_MAIN_TUI: '0' } as any, auto);
  let payload: any;
  const engine = {
    session: { id: async () => 'session-1', model: async () => selected },
    env: { get: async (name: string) => name === 'ENABLE_SMART_ROUTING_SUBAGENT_ONLY' ? '1' : undefined },
    process: { run: async (_argv: readonly string[], init: {stdin: string}) => {
      payload = JSON.parse(init.stdin);
      return { exitCode: 0, stderr: '', stdout: JSON.stringify({ model: 'child', rationale: '' }) };
    } },
    clock: { now: () => 0, every: () => ({ cancel() {} }) },
    ui: { invalidate() {}, log() {} },
  };
  await handlers['tool.call'](engine, {tool:'Agent', tool_use_id:'root-test', prompt:'work', subagent_type:'worker'}, async () => ({}));
  return payload.root_model;
}

test('a spawn passes the current native root to routing', async () => {
  expect(await routedRoot('current-root')).toBe('current-root');
});

test('an Auto spawn passes the saved serving root to routing', async () => {
  const auto = { staticModel:'ug-auto-row', variant:'saved-main', models:[{autoModel:'ug-auto-row', model:'default-main'}] };
  expect(await routedRoot('ug-auto-row', auto)).toBe('saved-main');
});


test('unresolved Auto aliases are never used as serving roots', () => {
  const auto = { model: 'ug-auto-known', mainModel: 'real', storeKey: 'main', description: 'Auto', models: [{ autoModel: 'ug-auto-known', model: 'real', label: 'Real' }] };
  expect(servingRootModel('ug-auto-known', auto)).toBe('real');
  expect(servingRootModel('ug-auto-unknown', auto)).toBe(null);
  expect(servingRootModel('ug-auto-unknown')).toBe(null);
  expect(servingRootModel('real', auto)).toBe('real');
});

test('a brief must end with the complete delimited parent assignment', async () => {
  const handlers: Record<string, any> = {};
  const capture = ((event: string, ...args: any[]) => {
    if (event === 'tool.call') handlers[event] = args.at(-1);
  }) as any;
  registerSubagentRouting(capture, { routeCommand: ['/bin/ug'], ENABLE_SUBAGENT_MODEL_IN_MAIN_TUI: '1' } as any);
  const engine = {
    session: { id: async () => 'session-1', model: async () => 'root' },
    env: { get: async () => undefined },
    process: { run: async () => ({ exitCode: 0, stderr: '', stdout: JSON.stringify({
      model: 'sonnet', rationale: '', prompt: 'please fix it elsewhere\n\nParent note: unrelated',
    }) }) },
    clock: { now: () => 0, every: () => ({ cancel() {} }) },
    ui: { invalidate() {}, log() {} },
  };
  const reviewed = await reviewedStreamInput(engine, { prompt: 'fix it', subagent_type: 'worker' }, 'boundary');
  expect(reviewed.prompt).toBe('fix it');
});

test('the permission input is never changed after review', async () => {
  const handlers: Record<string, any> = {};
  const capture = ((event: string, ...args: any[]) => {
    if (event === 'tool.call') handlers[event] = args.at(-1);
  }) as any;
  registerSubagentRouting(capture, { routeCommand: ['/bin/ug'], ENABLE_SUBAGENT_MODEL_IN_MAIN_TUI: '0' } as any);
  const engine = {
    session: { id: async () => 'session-1', model: async () => 'root' },
    env: { get: async () => undefined },
    process: { run: async () => ({ exitCode: 0, stderr: '', stdout: JSON.stringify({
      model: 'system.ai.claude-sonnet-5', rationale: 'Small task',
      prompt: 'fix the parser\n\nParent note: inspect the parser',
    }) }) },
    clock: { now: () => 0, every: () => ({ cancel() {} }) },
    ui: { invalidate() {}, log() {} },
  };
  let forwarded: any;
  await handlers['tool.call'](engine,
    { tool: 'Agent', tool_use_id: 'already-reviewed', ...originalInput },
    async (event: any) => { forwarded = event; return { result: 'ok' }; });
  expect(forwarded.prompt).toBe(originalInput.prompt);
});

test('a routed call with no visible change keeps its original JSON', async () => {
  registerSubagentRouting((() => {}) as any, { routeCommand: ['/bin/ug'], ENABLE_SUBAGENT_MODEL_IN_MAIN_TUI: '0' } as any);
  const engine = {
    session: { id: async () => 'session-1', model: async () => 'root' },
    reviewableSpawn: async () => true, routingEnabled: async () => true,
    process: { run: async () => ({ exitCode: 0, stderr: '', stdout: JSON.stringify({ model: 'sonnet', rationale: '' }) }) },
    clock: { now: () => 0, every: () => ({ cancel() {} }) },
    ui: { invalidate() {}, log() {} },
  };
  const original = '{ "prompt": "inspect", "subagent_type": "worker" }';
  async function* source() {
    yield { kind: 'tool', index: 0, id: 'unchanged', name: 'Agent' };
    yield { kind: 'input', index: 0, json: original };
    yield { kind: 'stop' };
  }
  const chunks: any[] = [];
  for await (const chunk of routeAgentStream(engine, {}, source())) chunks.push(chunk);
  expect(chunks.find((chunk) => chunk.kind === 'input').json).toBe(original);
});

for (const [name, settings] of [
  ['tool call only', {}],
  ['server review', { CLAUDE_CODE_AUTO_MODE_SERVER: '1' }],
  ['telemetry off', { DISABLE_TELEMETRY: '1' }],
] as const) {
  test(`${name} keeps the routed model when the brief is not streamed`, async () => {
    const handlers: Record<string, any> = {};
    const capture = ((event: string, ...args: any[]) => {
      if (event === 'tool.call' || event === 'agent.spawn') handlers[event] = args.at(-1);
    }) as any;
    registerSubagentRouting(capture, { routeCommand: ['/bin/ug'], ENABLE_SUBAGENT_MODEL_IN_MAIN_TUI: '0' } as any);
    const engine = {
      session: { id: async () => 'session-1', model: async () => 'root' },
      env: { get: async (key: string) => (settings as Record<string, string>)[key] },
      process: { run: async () => ({ exitCode: 0, stderr: '', stdout: JSON.stringify({
        model: 'opus', rationale: '', prompt: 'fix the parser\n\nParent note: inspect the parser',
      }) }) },
      clock: { now: () => 0, every: () => ({ cancel() {} }) },
      ui: { invalidate() {}, log() {} },
    };
    await handlers['tool.call'](engine, { tool: 'Agent', tool_use_id: `unstreamed-${name}`, ...originalInput },
      async () => ({ result: 'ok' }));
    let launched: any;
    await handlers['agent.spawn'](engine, { tool_use_id: `unstreamed-${name}`, model: 'sonnet' },
      async (event: any) => { launched = event; return { agentId: 'child-1', model: event.model }; });
    expect(launched.model).toBe('opus');
  });
}


test('review gate requires both permission decisions to ask', () => {
  expect(hasReviewGate('ask', 'ask')).toBe(true);
  expect(hasReviewGate('allow', 'ask')).toBe(false);
  expect(hasReviewGate('ask', 'allow')).toBe(false);
  expect(hasReviewGate('allow', 'allow')).toBe(false);
  expect(hasReviewGate(undefined, undefined)).toBe(false);
});
