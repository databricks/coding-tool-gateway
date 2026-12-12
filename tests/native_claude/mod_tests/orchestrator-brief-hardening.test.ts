import { expect, test } from 'claude-code/testing';
import { registerSubagentRouting, rememberSessionUserPrompt, routeAgentStream } from '../hooks/subagent-routing.ts';

const originalInput = { prompt: 'inspect the parser', description: 'Inspect parser', subagent_type: 'Explore' };
const routedBriefText = 'fix the parser\n\nParent note: inspect the parser';

// One stream pass through the registered gate, hand-rolled so no engine turn
// machinery runs: the case observes exactly what the mod did to the streamed input.
const streamInput = async (engine: any, id: string): Promise<any> => {
  async function* source() {
    yield { kind: 'tool', index: 0, id, name: 'Agent' };
    yield { kind: 'input', index: 0, json: JSON.stringify(originalInput) };
    yield { kind: 'stop' };
  }
  const received: any[] = [];
  for await (const chunk of routeAgentStream(engine, {}, source())) received.push(chunk);
  return JSON.parse(received.find((chunk: any) => chunk.kind === 'input').json);
};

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

// The oversize task never rides an engine submission: the stream is driven directly,
// so only the mod's own cap sees the 200k request.
test('an oversize request drops its brief on the size cap alone', async () => {
  registerSubagentRouting((() => {}) as any, { routeCommand: ['/bin/ug'], ENABLE_SUBAGENT_MODEL_IN_MAIN_TUI: '1' } as any);
  rememberSessionUserPrompt('x'.repeat(200_001));
  const engine = {
    reviewableSpawn: async () => true,
    session: { id: async () => 'session-1', model: async () => 'root' },
    env: { get: async () => undefined },
    process: { run: async () => ({ exitCode: 0, stderr: '', stdout: JSON.stringify({
      model: 'system.ai.claude-sonnet-5', rationale: 'Small task',
      prompt: `${'x'.repeat(200_001)}\n\nParent note: ${originalInput.prompt}`,
    }) }) },
    clock: { now: () => 0, every: () => ({ cancel() {} }) },
    ui: { invalidate() {}, log() {} },
  };
  const input = await streamInput(engine, 'oversize-task');
  // The task matches the session's own request, so only the brief cap can reject it.
  expect(input.prompt).toBe(originalInput.prompt);
});

// No remembered request means no brief to serve: the stream keeps the model's own
// prompt, driven directly so the engine never runs a submission for it.
test('a fresh session without a remembered request keeps its own prompt', async () => {
  registerSubagentRouting((() => {}) as any, { routeCommand: ['/bin/ug'], ENABLE_SUBAGENT_MODEL_IN_MAIN_TUI: '1' } as any);
  const engine = {
    reviewableSpawn: async () => true,
    session: { id: async () => 'session-1', model: async () => 'root' },
    env: { get: async () => undefined },
    process: { run: async () => ({ exitCode: 0, stderr: '', stdout: JSON.stringify({
      model: 'system.ai.claude-sonnet-5', rationale: 'Small task', prompt: routedBriefText,
    }) }) },
    clock: { now: () => 0, every: () => ({ cancel() {} }) },
    ui: { invalidate() {}, log() {} },
  };
  const input = await streamInput(engine, 'no-remembered-task');
  expect(input.prompt).toBe(originalInput.prompt);
});

// Each opt-out control keeps the original reviewed prompt: the guard reads the
// control through the engine, so the value rides the same env the mod sees.
for (const [name, value] of [
  ['CLAUDE_CODE_AUTO_MODE_SERVER', '1'],
  ['CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC', '0'],
  ['DISABLE_TELEMETRY', '1'],
  ['DO_NOT_TRACK', ' Yes '],
] as const) {
  test(`${name} keeps the original reviewed prompt`, async () => {
    registerSubagentRouting((() => {}) as any, { routeCommand: ['/bin/ug'], ENABLE_SUBAGENT_MODEL_IN_MAIN_TUI: '1' } as any);
    rememberSessionUserPrompt('fix the parser');
    const engine = {
      reviewableSpawn: async () => true,
      session: { id: async () => 'session-1', model: async () => 'root' },
      env: { get: async (envName: string) => (envName === name ? value : undefined) },
      process: { run: async () => ({ exitCode: 0, stderr: '', stdout: JSON.stringify({
        model: 'system.ai.claude-sonnet-5', rationale: 'Small task', prompt: routedBriefText,
      }) }) },
      clock: { now: () => 0, every: () => ({ cancel() {} }) },
      ui: { invalidate() {}, log() {} },
    };
    const input = await streamInput(engine, `optout-${name}`);
    expect(input.prompt).toBe(originalInput.prompt);
  });
}
