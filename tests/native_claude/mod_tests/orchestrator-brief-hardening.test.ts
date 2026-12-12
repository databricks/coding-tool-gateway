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
