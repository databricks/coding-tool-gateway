import type { On } from 'claude-code';
import { expect, test } from 'claude-code/testing';

const OPTIONS = { debugChatEnabled: '1', isaacExecutable: '/isaac', ENABLE_SMART_ROUTING_SUBAGENT_ONLY: '1' };
const USAGE = { input_tokens: 20, output_tokens: 10, cache_read_input_tokens: 0, cache_creation_input_tokens: 0 };
const PANE = {
  plugin: 'ug-smart-router', surface: 'terminal', component: 'Pane', requestId: 'smart-router-debug',
  props: { title: 'Smart Router debug', isFocused: true, bodyColumns: 80, placement: 'dock', scroll: { offset: 0, bodyRows: 20 }, view: {} },
} as const;

function signal() {
  let resolve!: () => void;
  const ready = new Promise<void>(done => { resolve = done; });
  return { ready, resolve };
}

function engine(on: On) {
  const saved: Record<string, any> = {};
  const captures: any[] = [];
  const results: any[] = [];
  const forbidden: string[] = [];
  const finished = [signal(), signal(), signal()];
  let captureGate: Promise<void> | undefined;
  let checkpointGate: Promise<void> | undefined;
  let rejectResult = false;
  let rejectAcknowledgment = false;
  const captureStarted = signal();
  const checkpointStarted = signal();
  const failedSave = signal();
  on('session.id', () => ({ value: 'session-1' }));
  on('session.end', () => ({ sessionId: 'session-1' }));
  on('session.model', () => ({ value: 'sonnet' }));
  on('env.get', ($, e) => ({ value: e.name === 'ENABLE_SMART_ROUTING_SUBAGENT_ONLY' ? '1' : undefined }));
  on('env.set', ($, e) => { forbidden.push(e.name); return { value: undefined }; });
  on('prompt.submit', () => { forbidden.push('prompt.submit'); return { text: '' }; });
  on('command.run', ($, e) => { forbidden.push(e.command); return {}; });
  on('store.get', ($, e) => ({ value: saved[e.key] }));
  on('store.set', async ($, e) => {
    if (e.value?.executing) { checkpointStarted.resolve(); await checkpointGate; }
    if (rejectAcknowledgment && e.value?.revision && !e.value.pending) throw new Error('write denied');
    saved[e.key] = structuredClone(e.value);
    return { value: undefined };
  });
  on('store.delete', ($, e) => { delete saved[e.key]; return { value: undefined }; });
  on('ui.open', () => ({ value: { isPlaced: true } }));
  on('ui.close', () => ({ value: undefined }));
  on('ui.invalidate', () => {
    const s = saved['smart-router-debug:session-1'];
    if (s?.revision && !s.pending && !s.executing) finished[s.revision - 1]?.resolve();
    if (s?.pending && results.length && (rejectResult || rejectAcknowledgment)) failedSave.resolve();
    return { value: undefined };
  });
  on('process.run', async ($, e) => {
    let value: unknown;
    if (e.argv.includes('--inspect-target')) value = { message_id: 'original-task' };
    else if (e.argv.includes('--debug-start')) {
      captures.push(e);
      captureStarted.resolve();
      await captureGate;
      value = { schema_version: 1, feedback_id: e.argv[e.argv.indexOf('--feedback-id') + 1], status: 'queued',
        context: 'task.jsonl:7: The user required tests; the child did not run them. Routing succeeded.' };
    } else if (e.argv.includes('--debug-result')) {
      const body = JSON.parse(e.init?.stdin ?? 'null');
      results.push({ id: e.argv[e.argv.indexOf('--debug-result') + 1], ...body });
      if (rejectResult) return { value: { exitCode: 1, stdout: '', stderr: 'offline' } };
      value = { schema_version: 1, feedback_id: results.at(-1).id, revision: body.revision, status: 'queued' };
    } else throw new Error('Unexpected process');
    return { value: { exitCode: 0, stdout: JSON.stringify(value), stderr: '' } };
  });
  return { saved, captures, results, forbidden, finished, captureStarted, checkpointStarted, failedSave,
    blockCapture: (gate: Promise<void>) => { captureGate = gate; },
    blockCheckpoint: (gate: Promise<void>) => { checkpointGate = gate; },
    rejectResult: (value: boolean) => { rejectResult = value; },
    rejectAcknowledgment: (value: boolean) => { rejectAcknowledgment = value; } };
}

test('debug in Auto returns while capture runs, reuses evidence and never changes the main session', { options: {
  ...OPTIONS, ENABLE_SMART_ROUTER_AUTO_MODE: '1',
  autoPicker: JSON.stringify({ model: 'auto', mainModel: 'sonnet', storeKey: 'main', description: 'Auto',
    models: [{ model: 'sonnet', autoModel: 'auto', label: 'Sonnet' }] }),
} }, async ($, on) => {
  const host = engine(on);
  const release = signal();
  host.blockCapture(release.ready);
  const requests: any[] = [];
  on('model.complete', ($, e) => { requests.push(e); return { value: { isAnswered: true, text: 'The test requirement was omitted (task.jsonl:7).', usage: USAGE } }; });
  await $.command.run({ command: 'smart-router', args: 'debug Why were tests skipped?' });
  await host.captureStarted.ready;
  expect(requests).toEqual([]);
  expect(host.captures[0].argv).toContain('original-task');
  release.resolve();
  await host.finished[0].ready;

  expect(host.results[0].status).toBe('completed');
  expect(host.results[0].schema_version).toBe(2);
  expect(host.results[0].question).toBe('Why were tests skipped?');
  expect(requests[0].model).toBe('sonnet');
  expect(requests[0].prompt).toContain('task.jsonl:7');
  const form = await $.ui.mount(PANE);
  await form.input({ key: 'question', text: 'What should I check next?' });
  await host.finished[1].ready;
  expect(host.captures.length).toBe(1);
  expect(host.results.map(r => r.id)).toEqual([host.results[0].id, host.results[0].id]);
  expect(host.results.map(r => r.revision)).toEqual([1, 2]);
  expect(host.results[1].question).toBe('What should I check next?');
  expect(host.results[1].result).toContain('The test requirement was omitted (task.jsonl:7).');
  expect(requests[1].prompt).toContain('Why were tests skipped?');
  expect(host.forbidden).toEqual([]);
  await form.unmount();
});

test('an interrupted follow-up keeps its question when the saved investigation resumes', { options: OPTIONS }, async ($, on) => {
  const host = engine(on);
  host.saved['smart-router-debug:session-1'] = {
    id: '10000000-0000-4000-8000-000000000001', sessionId: 'session-1', turnId: 'original-task',
    model: 'sonnet', question: 'Why were tests skipped?', history: 'The first answer.',
    revision: 1, executing: true, executingQuestion: 'Which test should have run?',
    environment: { CLAUDE_CODE_SESSION_ID: 'session-1' },
  };
  on('model.complete', () => ({ value: { isAnswered: true, text: 'Check the requested test.', usage: USAGE } }));
  await $.command.run({ command: 'smart-router', args: 'debug What now?' });
  await host.finished[2].ready;
  expect(host.results.map(r => [r.revision, r.status, r.question])).toEqual([
    [2, 'failed', 'Which test should have run?'], [3, 'completed', 'What now?'],
  ]);
  expect(host.captures.length).toBe(1);
});

for (const boundary of ['capture', 'checkpoint', 'session resume']) {
test(`closing during ${boundary} still queues feedback and a cancelled result without inference`, { options: OPTIONS }, async ($, on) => {
  const host = engine(on);
  const release = signal();
  if (boundary !== 'checkpoint') host.blockCapture(release.ready);
  else host.blockCheckpoint(release.ready);
  let calls = 0;
  on('model.complete', () => { calls++; return { value: { isAnswered: true, text: 'Unexpected answer', usage: USAGE } }; });
  await $.command.run({ command: 'smart-router', args: 'debug Why was this slow?' });
  await (boundary !== 'checkpoint' ? host.captureStarted.ready : host.checkpointStarted.ready);
  const form = await $.ui.mount(PANE);
  if (boundary === 'session resume') {
    await $.session.end({ reason: 'resume' });
    await $.command.run({ command: 'smart-router', args: 'debug Continue the investigation' });
  } else await form.press({ key: 'close' });
  release.resolve();
  await host.finished[0].ready;
  expect(host.captures.length).toBe(1);
  expect(calls).toBe(0);
  expect(host.results[0].status).toBe('cancelled');
  expect(host.forbidden).toEqual([]);
  if (boundary === 'session resume') {
    await $.command.run({ command: 'smart-router', args: 'debug Continue after cancellation' });
    await host.finished[1].ready;
    expect(host.captures.length).toBe(1);
    expect(host.results.map(r => r.revision)).toEqual([1, 2]);
    expect(host.results.map(r => r.id)).toEqual([host.results[0].id, host.results[0].id]);
    expect(host.results[1].status).toBe('completed');
  }
  await form.unmount();
});
}

test('a failed diagnostic call is submitted without automatic model retries', { options: OPTIONS }, async ($, on) => {
  const host = engine(on);
  let calls = 0;
  on('model.complete', () => { calls++; return { value: { isAnswered: false, reason: 'api-error', status: 429, error: 'rate_limit', usage: USAGE } }; });
  await $.command.run({ command: 'smart-router', args: 'debug Did the route fail?' });
  await host.finished[0].ready;
  expect(calls).toBe(1);
  expect(host.results[0].status).toBe('failed');
  expect(host.forbidden).toEqual([]);
});

test('debug is inert without preview opt-in', async ($, on) => {
  const calls: string[] = [];
  on('process.run', () => { calls.push('process'); return { value: { exitCode: 0, stdout: '', stderr: '' } }; });
  on('model.complete', () => { calls.push('model'); return { value: { isAnswered: true, text: '', usage: USAGE } }; });
  const result = await $.command.run({ command: 'smart-router', args: 'debug question' });
  expect(result.text).toContain('Usage:');
  expect(calls).toEqual([]);
});

for (const failure of ['result enqueue', 'acknowledgment checkpoint']) {
test(`retrying after a failed ${failure} preserves its ID, revision and answer without new inference`, { options: OPTIONS }, async ($, on) => {
  const host = engine(on);
  if (failure === 'result enqueue') host.rejectResult(true);
  else host.rejectAcknowledgment(true);
  let calls = 0;
  on('model.complete', () => { calls++; return { value: { isAnswered: true, text: 'Evidence is insufficient.', usage: USAGE } }; });
  await $.command.run({ command: 'smart-router', args: 'debug Is this expected?' });
  await host.failedSave.ready;
  host.rejectResult(false);
  host.rejectAcknowledgment(false);
  const form = await $.ui.mount(PANE);
  await form.press({ key: 'retry-result' });
  await host.finished[0].ready;
  expect(host.results.length).toBe(2);
  expect(host.results[0]).toEqual(host.results[1]);
  expect(host.results[0].status).toBe('completed');
  expect(host.results[0].result).toContain('Evidence is insufficient.');
  expect(calls).toBe(1);
  expect(host.captures.length).toBe(1);
  await form.unmount();
});
}
