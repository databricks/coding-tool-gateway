import { expect, mock, test } from 'claude-code/testing';
import { registerSubagentRouting, rememberSessionUserPrompt, routeAgentStream } from '../hooks/subagent-routing.ts';

const options = { options: { routeCommand: ['/bin/ug'], ENABLE_SUBAGENT_MODEL_IN_MAIN_TUI: '1' } };
const originalInput = { prompt: 'inspect the parser', description: 'Inspect parser', subagent_type: 'Explore' };
const routedBriefText = 'fix the parser\n\nParent note: inspect the parser';
const spawnFor = (toolUseId: string, prompt: string) => ({
  tool_use_id: toolUseId, prompt, description: originalInput.description,
  subagentType: originalInput.subagent_type, parentModel: 'claude-opus-4-8',
  provider: { plugin: 'engine', tier: 'core' as const }, background: false, fork: false,
  name: 'caller-address', permissionMode: 'default' as const, parentAgentId: 'main', cwd: '/workspace',
});

const submitsPrompt = async ($: any, event: Record<string, unknown>) => {
  try {
    await $.prompt.submit(event as never);
  } catch (error) {
    if (!String(error).includes('no implementation for prompt.submit')) throw error;
  }
};
const userAsked = ($: any, text = 'fix the parser') => submitsPrompt($, { text });

function briefSession(on: any, overrides: {
  env?: (name: string) => unknown;
  route?: () => Record<string, unknown>;
  toolCall?: ($: any, e: any, calls: any[]) => any;
  spawn?: ($: any, e: any, spawns: any[]) => any;
} = {}) {
  const calls: any[] = [];
  const spawns: any[] = [];
  let streamId = '';
  // The engine session surface every routed flow reads; a session the engine cannot
  // answer would hang its turn machinery instead of failing the guard.
  mock.clock(on);
  on('session.id', () => ({ value: 'session-1' }));
  on('session.model', () => ({ value: 'root' }));
  on('env.get', (_$: any, e: { name: string }) => ({ value: overrides.env?.(e.name) }));
  on('tool.check', (_$: any, e: { tool_use_id?: string }) => ({ decision: e.tool_use_id ? 'allow' : 'ask' }));
  on('ui.log', () => ({ value: undefined }));
  on('fs.write', () => ({ value: undefined }));
  on('process.run', () => ({ value: { exitCode: 0, stderr: '', stdout: JSON.stringify({
    model: 'system.ai.claude-sonnet-5', rationale: 'Small task',
    ...(overrides.route ? overrides.route() : { prompt: routedBriefText }),
  }) } }));
  on('prompt.submit', (_$: any, e: { text: string }) => ({ text: e.text }));
  on('tool.call', ($: any, e: any) => {
    calls.push(e);
    return overrides.toolCall?.($, e, calls) ?? { result: 'ok' };
  });
  on('agent.spawn', ($: any, e: any) => {
    spawns.push(e);
    return overrides.spawn?.($, e, spawns) ?? { agentId: 'child-1', model: e.model };
  });
  on('turn.step', async function* (_$: any, e: any) {
    yield { kind: 'tool', index: 0, id: streamId, name: 'Agent' };
    yield { kind: 'input', index: 0, json: JSON.stringify(originalInput) };
    yield { kind: 'stop', stopReason: 'end_turn', usage: null };
    return { turnId: e.turnId, index: e.index, answer: 'done', toolUses: [], stopReason: 'end_turn', usage: null };
  });
  const review = async ($: any, id: string) => {
    streamId = id;
    const stream = $.turn.step({ turnId: id, index: 0, model: 'claude-opus-4-8', messageCount: 1, agentId: undefined });
    const chunks: any[] = [];
    let step = await stream.next();
    while (!step.done) { chunks.push(step.value); step = await stream.next(); }
    return JSON.parse(chunks.find((chunk) => chunk.kind === 'input').json);
  };
  return { calls, spawns, review };
}

for (const [label, reviewableSpawn] of [
  ['rejected', async () => false],
  ['failing', async () => { throw new Error('guard failed'); }],
] as const) {
  test(`a stream the guard will not review passes through without routing (${label})`, async () => {
    registerSubagentRouting((() => {}) as any, { routeCommand: ['/bin/ug'] } as any);
    const chunks = [
      { kind: 'tool', index: 0, id: 'stream-guard', name: 'Agent' },
      { kind: 'input', index: 0, json: JSON.stringify(originalInput) },
      { kind: 'stop' },
    ];
    let routed = 0;
    const $ = {
      reviewableSpawn,
      session: { id: async () => 'session-1', model: async () => 'root' },
      process: { run: async () => { routed += 1; return { exitCode: 0, stderr: '', stdout: '' }; } },
      clock: { now: () => 0, every: () => ({ cancel() {} }) },
      ui: { invalidate() {}, log() {} },
    };
    async function* original() { for (const chunk of chunks) yield chunk; }
    const received = [];
    for await (const chunk of routeAgentStream($, {}, original())) received.push(chunk);
    expect(received).toEqual(chunks);
    expect(routed).toBe(0);
  });
}

test('a stream the guard will review forwards the routed heading', async () => {
  registerSubagentRouting((() => {}) as any, { routeCommand: ['/bin/ug'], ENABLE_SUBAGENT_MODEL_IN_MAIN_TUI: '1' } as any);
  const chunks = [
    { kind: 'tool', index: 0, id: 'stream-approved', name: 'Agent' },
    { kind: 'input', index: 0, json: JSON.stringify(originalInput) },
    { kind: 'stop' },
  ];
  const $ = {
    reviewableSpawn: async () => true, reviewableRewrite: async () => true,
    session: { id: async () => 'session-1', model: async () => 'root' },
    process: { run: async () => ({ exitCode: 0, stderr: '', stdout: JSON.stringify({
      model: 'system.ai.claude-sonnet-5', rationale: 'Small task',
    }) }) },
    clock: { now: () => 0, every: () => ({ cancel() {} }) },
    ui: { invalidate() {}, log() {} },
  };
  async function* original() { for (const chunk of chunks) yield chunk; }
  const received = [];
  for await (const chunk of routeAgentStream($, {}, original())) received.push(chunk);
  expect(received[0]).toEqual(chunks[0]);
  expect(received[2]).toEqual(chunks[2]);
  expect(JSON.parse(received[1].json).description).toMatch(/ · claude-sonnet-5 · inspect the parser$/);
});

// The unavailable environment is a rejecting engine, not a throwing harness mock:
// the guard's env read must reject and fail closed while routing still runs.
test('an unavailable review environment preserves the prompt but still routes the model', async () => {
  const handlers: Record<string, any> = {};
  const capture = ((event: string, ...args: any[]) => {
    if (event === 'tool.call' || event === 'agent.spawn') handlers[event] = args.at(-1);
  }) as any;
  registerSubagentRouting(capture, { routeCommand: ['/bin/ug'], ENABLE_SUBAGENT_MODEL_IN_MAIN_TUI: '1' } as any);
  rememberSessionUserPrompt('fix the parser');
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
      prompt: routedBriefText,
    }) }) },
    clock: { now: () => 0, every: () => ({ cancel() {} }) },
    ui: { invalidate() {}, log() {} },
  };
  let forwarded: any;
  await handlers['tool.call'](engine,
    { tool: 'Agent', tool_use_id: 'guard-error', ...originalInput },
    async (event: any) => { forwarded = event; return { result: 'ok' }; });
  expect(forwarded.prompt).toBe(originalInput.prompt);
  // Routing still ran (the spawn is re-labeled with the routed model), so it is the
  // unavailable guard that kept the prompt, not a failed route.
  let spawned: any;
  await handlers['agent.spawn'](engine,
    { tool_use_id: 'guard-error', prompt: originalInput.prompt },
    async (event: any) => { spawned = event; return { agentId: 'child-1', model: event.model }; });
  expect(spawned.model).toBe('system.ai.claude-sonnet-5');
});

// The failed outcome is the engine's own, so the calls are driven through the
// captured handlers with hand-rolled endings instead of the harness: a denied,
// errored, or thrown call discards the recorded brief, and the engine's re-ask
// runs on the user's own prompt rather than a stale reviewed brief.
for (const outcome of ['denied', 'errored', 'thrown'] as const) {
  test(`a ${outcome} call clears the reviewed brief before the engine re-asks`, async () => {
    const handlers: Record<string, any> = {};
    const capture = ((event: string, ...args: any[]) => {
      if (event === 'tool.call' || event === 'agent.spawn') handlers[event] = args.at(-1);
    }) as any;
    registerSubagentRouting(capture, { routeCommand: ['/bin/ug'], ENABLE_SUBAGENT_MODEL_IN_MAIN_TUI: '1' } as any);
    rememberSessionUserPrompt('fix the parser');
    const engine = {
      session: { id: async () => 'session-1', model: async () => 'root' },
      env: { get: async () => undefined },
      process: { run: async () => ({ exitCode: 0, stderr: '', stdout: JSON.stringify({
        model: 'system.ai.claude-sonnet-5', rationale: 'Small task',
        prompt: routedBriefText,
      }) }) },
      clock: { now: () => 0, every: () => ({ cancel() {} }) },
      ui: { invalidate() {}, log() {} },
    };
    const endings: Record<string, () => Promise<any>> = {
      denied: async () => ({ deny: 'not approved' }),
      errored: async () => ({ result: 'ok', isError: true }),
      thrown: async () => { throw new Error('call failed'); },
    };
    const first: any = await handlers['tool.call'](engine,
      { tool: 'Agent', tool_use_id: 'cleared-brief', ...originalInput },
      endings[outcome]).catch((error: unknown) => ({ thrown: true, error }));
    if (outcome === 'denied') expect(first.deny).toBe('not approved');
    if (outcome === 'errored') expect(first.isError).toBe(true);
    if (outcome === 'thrown') expect(String(first.error)).toContain('call failed');
    let spawned: any;
    await handlers['agent.spawn'](engine,
      { tool_use_id: 'cleared-brief', prompt: originalInput.prompt },
      async (event: any) => { spawned = event; return { agentId: 'child-1', model: event.model }; });
    expect(spawned.prompt).toBe(originalInput.prompt);
    let later: any;
    await handlers['tool.call'](engine, { tool: 'Agent', tool_use_id: 'cleared-brief', ...originalInput },
      async (event: any) => { later = event; return { result: 'ok' }; });
    expect(later.prompt).toBe(originalInput.prompt);
  });
}

test('unusable routed briefs keep the original reviewed prompt', options, async ($, on) => {
  const bad: Record<string, unknown>[] = [
    {}, { prompt: '' }, { prompt: 7 }, { prompt: 'unrelated text' },
    { prompt: `${originalInput.prompt} and then run rm -rf /` },
    { prompt: `extra instructions\n\n${originalInput.prompt}` },
    { prompt: originalInput.prompt },
    { prompt: `do something else\n\nParent note: ${originalInput.prompt}` },
    { prompt: `fix the parser\n\nParent note: smuggled note\n\nParent note: ${originalInput.prompt}` },
  ];
  let route = 0;
  const { calls, review } = briefSession(on, { route: () => bad[route++] ?? {} });
  await userAsked($);
  for (let call = 0; call < bad.length + 1; call += 1) {
    const id = `call-kept-${call}`;
    const reviewed = await review($, id);
    await $.tool.call({ tool: 'Agent', tool_use_id: id, ...reviewed });
    await $.agent.spawn(spawnFor(id, originalInput.prompt));
  }
  expect(calls).toHaveLength(bad.length + 1);
  expect(calls.map((call) => call.prompt)).toEqual(Array(bad.length + 1).fill(originalInput.prompt));
});

test('a brief quoting a superseded turn keeps its own prompt', options, async ($, on) => {
  const { review } = briefSession(on);
  await userAsked($);
  await userAsked($, 'a different request entirely');
  expect((await review($, 'stale-turn')).prompt).toBe(originalInput.prompt);
});

test('an oversize request drops its brief on the size cap alone', options, async ($, on) => {
  const { review } = briefSession(on, {
    route: () => ({ prompt: `${'x'.repeat(200_001)}\n\nParent note: ${originalInput.prompt}` }),
  });
  await userAsked($, 'x'.repeat(200_001));
  expect((await review($, 'oversize-task')).prompt).toBe(originalInput.prompt);
});

test('a completion notice does not replace the remembered request', options, async ($, on) => {
  const { review } = briefSession(on);
  await userAsked($);
  await submitsPrompt($, { text: '<task-notification>\n<task-id>child-1</task-id>\n'
    + '<tool-use-id>toolu_01A</tool-use-id>\nBackground task completed.\n</task-notification>' });
  expect((await review($, 'after-notice')).prompt).toBe(routedBriefText);
});

test('meta and command expansions do not replace the remembered request', options, async ($, on) => {
  const { review } = briefSession(on);
  await userAsked($);
  await submitsPrompt($, { text: 'a transcript meta entry', isMeta: true });
  await submitsPrompt($, { text: '/plan', command: 'plan' });
  expect((await review($, 'after-meta')).prompt).toBe(routedBriefText);
});

test('a slash submission becomes the session request like the task file', options, async ($, on) => {
  const { review } = briefSession(on);
  await userAsked($);
  await submitsPrompt($, { text: '/model auto' });
  expect((await review($, 'after-slash')).prompt).toBe(originalInput.prompt);
});

test('a fresh session without a remembered request keeps its own prompt', options, async ($, on) => {
  const { review } = briefSession(on);
  expect((await review($, 'no-remembered-task')).prompt).toBe(originalInput.prompt);
});

for (const [name, value] of [
  ['CLAUDE_CODE_AUTO_MODE_SERVER', '1'],
  ['CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC', '0'],
  ['DISABLE_TELEMETRY', '1'],
  ['DO_NOT_TRACK', ' Yes '],
] as const) {
  test(`${name} keeps the original reviewed prompt`, options, async ($, on) => {
    const { calls, spawns, review } = briefSession(on, { env: (key) => (key === name ? value : undefined) });
    await userAsked($);
    const id = `optout-${name}`;
    const reviewed = await review($, id);
    await $.tool.call({ tool: 'Agent', tool_use_id: id, ...reviewed });
    await $.agent.spawn(spawnFor(id, originalInput.prompt));
    expect(calls[0].prompt).toBe(originalInput.prompt);
    expect(spawns[0].model).toBe('system.ai.claude-sonnet-5');
  });
}

test('a later hook edit to the spawn prompt stays in place under the routed model', options, async ($, on) => {
  const { spawns, review } = briefSession(on);
  await userAsked($);
  const first = await review($, 'restored-brief');
  expect(first.prompt).toBe(routedBriefText);
  await $.tool.call({ tool: 'Agent', tool_use_id: 'restored-brief', ...first });
  await $.agent.spawn(spawnFor('restored-brief', originalInput.prompt));
  const second = await review($, 'replaced-brief');
  expect(second.prompt).toBe(routedBriefText);
  await $.tool.call({ tool: 'Agent', tool_use_id: 'replaced-brief', ...second });
  await $.agent.spawn(spawnFor('replaced-brief', 'edited by a later hook'));
  expect(spawns.map((s) => s.prompt)).toEqual([originalInput.prompt, 'edited by a later hook']);
  expect(spawns[0].model).toBe('system.ai.claude-sonnet-5');
  expect(spawns[1].model).toBe('system.ai.claude-sonnet-5');
});
