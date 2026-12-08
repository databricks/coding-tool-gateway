import type { On } from 'claude-code';
import { expect, test } from 'claude-code/testing';
import { RECIPE_FIELD } from '../hooks/constants.ts';
import { withEntrypoint } from '../hooks/user-agent.ts';

const start = { surface: 'terminal', isInteractive: true, cwd: '/work' } as const;
const body = '{"caller_field":"keep"}';
const routed = { ENABLE_SMART_ROUTING_V2: '0', ENABLE_SMART_ROUTING_SUBAGENT_ONLY: '1' };

function setup(on: On, env: Record<string, string | undefined>) {
  on('env.get', ($, e) => ({ value: env[e.name] }));
  on('env.set', ($, e) => { env[e.name] = e.value; return { value: undefined }; });
  on('session.start', ($, e) => ({ cwd: e.cwd }));
  return env;
}

test('session start adds the entrypoint token to the ucode User-Agent, and no launch headers', async ($, on) => {
  const env = setup(on, {
    ANTHROPIC_CUSTOM_HEADERS: 'x-a: 1\nUser-Agent: ucode/1 claude/2 (macos 15.1; arm64)',
    UG_HEADERS: 'x-launch: 1',
    CLAUDE_CODE_ENTRYPOINT: 'sdk-cli',
  });
  await $.session.start(start);
  expect(env.ANTHROPIC_CUSTOM_HEADERS).toBe('x-a: 1\nUser-Agent: ucode/1 claude/2 entrypoint/sdk-cli (macos 15.1; arm64)');
});

test('UG_DISABLE_ENTRYPOINT_TAG adds no token and removes a stale one, leaving other lines alone', async ($, on) => {
  const untagged = 'x-a: 1\nUser-Agent: ucode/1 claude/2 (macos 15.1; arm64)\nx-b: 2';
  const env = setup(on, { ...routed, CLAUDE_CODE_ENTRYPOINT: 'sdk-cli' });
  for (const optOut of ['1', 'true', 'TRUE', ' yes ', 'on']) {
    env.UG_DISABLE_ENTRYPOINT_TAG = optOut;
    env.ANTHROPIC_CUSTOM_HEADERS = untagged;
    await $.session.start(start);
    expect(env.ANTHROPIC_CUSTOM_HEADERS).toBe(untagged);
    env.ANTHROPIC_CUSTOM_HEADERS = 'x-a: 1\nUser-Agent: ucode/1 claude/2 entrypoint/cli (macos 15.1; arm64)\nx-b: 2';
    await $.session.start(start);
    expect(env.ANTHROPIC_CUSTOM_HEADERS).toBe(untagged);
  }
});

test('an unset or falsy UG_DISABLE_ENTRYPOINT_TAG still adds the token', async ($, on) => {
  const env = setup(on, { ...routed, CLAUDE_CODE_ENTRYPOINT: 'sdk-cli' });
  for (const optOut of [undefined, '', '0', 'false', 'no', 'off']) {
    env.UG_DISABLE_ENTRYPOINT_TAG = optOut;
    env.ANTHROPIC_CUSTOM_HEADERS = 'User-Agent: ucode/1 claude/2 (macos 15.1; arm64)';
    await $.session.start(start);
    expect(env.ANTHROPIC_CUSTOM_HEADERS).toBe('User-Agent: ucode/1 claude/2 entrypoint/sdk-cli (macos 15.1; arm64)');
  }
});

test('the entrypoint token goes before the platform comment of a ucode User-Agent only', () => {
  const ua = 'User-Agent: ucode/0.2.1 claude/2.1.300 (linux ubuntu-24.04; x86_64; mdm)';
  expect(withEntrypoint(ua, 'cli')).toBe(
    'User-Agent: ucode/0.2.1 claude/2.1.300 entrypoint/cli (linux ubuntu-24.04; x86_64; mdm)',
  );
  expect(withEntrypoint('user-agent: ucode/1 claude/2', 'cli')).toBe('user-agent: ucode/1 claude/2 entrypoint/cli');
  expect(withEntrypoint('User-Agent: claude-cli/2.1 (external, cli)', 'cli')).toBeUndefined();
  expect(withEntrypoint(undefined, 'cli')).toBeUndefined();
});

test('the current entrypoint replaces an inherited token, and reapplying changes nothing', () => {
  const ua = 'x-a: 1\nUser-Agent: ucode/1 claude/2 entrypoint/cli (macos 15.1; arm64)';
  expect(withEntrypoint(ua, 'cli')).toBeUndefined();
  expect(withEntrypoint(ua, 'sdk-cli')).toBe('x-a: 1\nUser-Agent: ucode/1 claude/2 entrypoint/sdk-cli (macos 15.1; arm64)');
});

test('only the ucode User-Agent value changes: CRLF separators, other headers and spacing stay', () => {
  const headers = 'x-a: 1\r\nUser-Agent: ucode/1 claude/2 (macos 15.1; arm64)\r\nx-b:  2 \r\n';
  expect(withEntrypoint(headers, 'cli')).toBe(
    'x-a: 1\r\nUser-Agent: ucode/1 claude/2 entrypoint/cli (macos 15.1; arm64)\r\nx-b:  2 \r\n',
  );
  expect(withEntrypoint('User-Agent:ucode/1 claude/2 (macos 15.1; arm64)', 'cli')).toBe(
    'User-Agent:ucode/1 claude/2 entrypoint/cli (macos 15.1; arm64)',
  );
  expect(withEntrypoint('User-Agent:ucode/1 claude/2 entrypoint/cli\r\nx-a: 1', 'cli')).toBeUndefined();
});

test('a lone CR or Unicode line separator in a ucode User-Agent line neither throws nor loses the line', () => {
  const headers = 'x-a: 1\nUser-Agent: ucode/1 claude/2 a\rb\u2028c (macos 15.1; arm64)\nx-b: 2';
  expect(withEntrypoint(headers, 'cli')).toBe(
    'x-a: 1\nUser-Agent: ucode/1 claude/2 a\rb\u2028c entrypoint/cli (macos 15.1; arm64)\nx-b: 2',
  );
});

test('a failed User-Agent write never stops the recipe or the step', async ($, on) => {
  const env: Record<string, string | undefined> = {
    ...routed, CLAUDE_CODE_EXTRA_BODY: body, CLAUDE_CODE_ENTRYPOINT: 'cli',
    ANTHROPIC_CUSTOM_HEADERS: 'User-Agent: ucode/1 claude/2 (macos 15.1; arm64)',
  };
  on('env.get', ($, e) => ({ value: env[e.name] }));
  on('env.set', ($, e) => {
    if (e.name === 'ANTHROPIC_CUSTOM_HEADERS') throw new Error('Denied by another policy mod');
    env[e.name] = e.value;
    return { value: undefined };
  });
  on('session.start', ($, e) => ({ cwd: e.cwd }));
  const result = { turnId: 'turn', index: 0, answer: 'Done', toolUses: [], stopReason: 'end_turn', usage: null } as const;
  on('turn.step', async function* () { return result; });
  expect(await $.session.start(start)).toEqual({ cwd: start.cwd });
  expect(JSON.parse(env.CLAUDE_CODE_EXTRA_BODY!)).toEqual({ caller_field: 'keep', [RECIPE_FIELD]: 'stable' });
  env.CLAUDE_CODE_EXTRA_BODY = body;
  const stream = $.turn.step({ turnId: 'turn', index: 0, model: 'parent', messageCount: 1 });
  expect(await stream.next()).toEqual({ done: true, value: result });
  expect(JSON.parse(env.CLAUDE_CODE_EXTRA_BODY!)).toEqual({ caller_field: 'keep', [RECIPE_FIELD]: 'stable' });
  expect(env.ANTHROPIC_CUSTOM_HEADERS).toBe('User-Agent: ucode/1 claude/2 (macos 15.1; arm64)');
});

test('a tab-separated stale token leaves exactly one current token', () => {
  const ua = 'User-Agent: ucode/1 claude/2\tentrypoint/cli (macos 15.1; arm64)';
  expect(withEntrypoint(ua, 'sdk-cli')).toBe('User-Agent: ucode/1 claude/2 entrypoint/sdk-cli (macos 15.1; arm64)');
});

test('a tab before the platform comment still places the token before it', () => {
  const ua = 'User-Agent: ucode/1 claude/2\t(macos 15.1; arm64)';
  expect(withEntrypoint(ua, 'cli')).toBe('User-Agent: ucode/1 claude/2 entrypoint/cli (macos 15.1; arm64)');
});

test('a token inside a parenthesised comment is not stale', () => {
  const ua = 'User-Agent: ucode/1 claude/2 (launcher entrypoint/custom) (macos 15.1; arm64)';
  const tagged = withEntrypoint(ua, 'cli');
  expect(tagged).toBe('User-Agent: ucode/1 claude/2 (launcher entrypoint/custom) entrypoint/cli (macos 15.1; arm64)');
  expect(withEntrypoint(tagged, 'sdk-cli')).toBe(
    'User-Agent: ucode/1 claude/2 (launcher entrypoint/custom) entrypoint/sdk-cli (macos 15.1; arm64)',
  );
});

test('an unknown, invalid or over-64-character entrypoint omits the token', () => {
  const ua = 'User-Agent: ucode/1 claude/2 (macos 15.1; arm64)';
  const stale = 'User-Agent: ucode/1 claude/2 entrypoint/cli (macos 15.1; arm64)';
  for (const value of [
    undefined,
    '',
    'a b',
    'x/y',
    'cli\nX-Injected: 1',
    'cli\r\nX-Injected: 1',
    'a:b',
    'a'.repeat(65),
  ]) {
    expect(withEntrypoint(ua, value)).toBeUndefined();
    expect(withEntrypoint(stale, value)).toBe(ua);
  }
  expect(withEntrypoint(ua, 'a'.repeat(64))).toBe(`User-Agent: ucode/1 claude/2 entrypoint/${'a'.repeat(64)} (macos 15.1; arm64)`);
});

test('a non-ug launch keeps its request body', async ($, on) => {
  const env = setup(on, { SMART_ROUTER_NAME: 'task_v3', CLAUDE_CODE_EXTRA_BODY: body });
  await $.session.start(start);
  expect(env.CLAUDE_CODE_EXTRA_BODY).toBe(body);
});

test('a never-routed body does not gain a disabled recipe', async ($, on) => {
  const env = setup(on, { ...routed, ENABLE_SMART_ROUTING_SUBAGENT_ONLY: '0', CLAUDE_CODE_EXTRA_BODY: body });
  await $.session.start(start);
  expect(env.CLAUDE_CODE_EXTRA_BODY).toBe(body);
});

test('invalid and non-object bodies are left alone', async ($, on) => {
  const env = setup(on, { ...routed });
  for (const value of ['not json', '[]', 'null']) {
    env.CLAUDE_CODE_EXTRA_BODY = value;
    await $.session.start(start);
    expect(env.CLAUDE_CODE_EXTRA_BODY).toBe(value);
  }
});

test('the default recipe preserves caller fields', async ($, on) => {
  const env = setup(on, { ...routed, CLAUDE_CODE_EXTRA_BODY: body });
  await $.session.start(start);
  expect(JSON.parse(env.CLAUDE_CODE_EXTRA_BODY!)).toEqual({ caller_field: 'keep', [RECIPE_FIELD]: 'stable' });
});

test('session controls override the launch flags', async ($, on) => {
  const env = setup(on, {
    ...routed, SMART_ROUTER_NAME: 'task_v3', UCODE_SESSION_ENV_FILE: '/session/env.json',
    CLAUDE_CODE_EXTRA_BODY: `{"caller_field":"keep","${RECIPE_FIELD}":"task_v3"}`,
    CLAUDE_CODE_ENTRYPOINT: 'sdk-cli',
  });
  const untagged = 'User-Agent: ucode/1 claude/2 (macos 15.1; arm64)';
  let enabled = false;
  on('fs.read', () => ({ value: JSON.stringify({ ENABLE_SMART_ROUTING_SUBAGENT_ONLY: enabled ? '1' : '0' }) }));
  const event = { turnId: 'parent', index: 0, model: 'parent-model', messageCount: 1 } as const;
  const chunk = { kind: 'text', index: 0, text: 'Answer' } as const;
  const result = { turnId: event.turnId, index: event.index, answer: chunk.text, toolUses: [], stopReason: 'end_turn', usage: null } as const;
  on('turn.step', async function* () { yield chunk; return result; });
  await $.session.start(start);
  expect(JSON.parse(env.CLAUDE_CODE_EXTRA_BODY!)).toEqual({ caller_field: 'keep', [RECIPE_FIELD]: 'DISABLED' });
  for (const value of [true, false] as const) {
    enabled = value;
    // Settings can reload between steps and restore a stale body.
    env.CLAUDE_CODE_EXTRA_BODY = `{"caller_field":"keep","${RECIPE_FIELD}":"stale"}`;
    env.ANTHROPIC_CUSTOM_HEADERS = untagged;
    const stream = $.turn.step(event);
    expect(await stream.next()).toEqual({ done: false, value: chunk });
    expect(await stream.next()).toEqual({ done: true, value: result });
    expect(JSON.parse(env.CLAUDE_CODE_EXTRA_BODY!)).toEqual({
      caller_field: 'keep', [RECIPE_FIELD]: value ? 'task_v3' : 'DISABLED',
    });
    expect(env.ANTHROPIC_CUSTOM_HEADERS).toBe('User-Agent: ucode/1 claude/2 entrypoint/sdk-cli (macos 15.1; arm64)');
  }
});

test('Cowork toggles freeze the current turn and each launched child independently', async ($, on) => {
  const env = setup(on, {...routed, ENABLE_SMART_ROUTING_V2: '1', SMART_ROUTER_NAME: 'task_v3',
    UCODE_SESSION_ENV_FILE: '/session/controls.cowork.json', CLAUDE_CODE_EXTRA_BODY: body});
  let enabled = true;
  const stored = new Map<string, any>();
  on('fs.read', () => ({value: JSON.stringify({ENABLE_SMART_ROUTING_SUBAGENT_ONLY: enabled ? '1' : '0'})}));
  on('store.get', ($, e) => ({value: stored.get(e.key)}));
  on('store.set', ($, e) => {stored.set(e.key, e.value); return {value: undefined};});
  on('session.id', () => ({value: 'cowork-session'}));
  on('session.end', () => ({sessionId: 'cowork-session'}));
  on('agent.spawn', ($, e) => ({agentId: e.name, model: e.parentModel}));
  const observed: {turn: string; agent?: string; recipe: string}[] = [];
  on('turn.step', async function* ($, e) {
    observed.push({turn: e.turnId, agent: e.agentId, recipe: JSON.parse(env.CLAUDE_CODE_EXTRA_BODY!).smart_router_recipe_name});
    return {turnId: e.turnId, index: e.index, answer: 'Done', toolUses: [], stopReason: 'end_turn', usage: null};
  });
  const step = async (turnId: string, agentId?: string) => {
    const stream = $.turn.step({turnId, agentId, index: 0, model: 'parent', messageCount: 1});
    await stream.next();
  };
  const spawn = async (name: string, resume?: string) => $.agent.spawn({tool_use_id: name, name, resume,
    description: name, subagentType: 'general-purpose', provider: {plugin: 'engine', tier: 'core'},
    prompt: 'Read the file', parentModel: 'parent', background: true, fork: false,
    permissionMode: 'default', cwd: '/work'});
  await $.session.start(start);
  await step('parent-on');
  await spawn('child-on');
  enabled = false;
  await step('parent-on');
  await step('child-first-turn', 'child-on');
  await step('parent-off');
  await spawn('child-off');
  enabled = true;
  await step('child-off-first-turn', 'child-off');
  await step('parent-back-on');
  await spawn('child-on', 'child-on');
  await step('resumed-child', 'child-on');
  await $.session.end({reason: 'resume'});
  enabled = false;
  await step('restored-child', 'child-on');
  expect(observed.map(row => row.recipe)).toEqual([
    'task_v3', 'task_v3', 'task_v3', 'DISABLED', 'DISABLED', 'task_v3', 'task_v3', 'task_v3',
  ]);
  expect(JSON.parse(env.CLAUDE_CODE_EXTRA_BODY!).caller_field).toBe('keep');
  expect(stored.size).toBe(2);
});

test('invalid Cowork controls disable attribution until repaired', async ($, on) => {
  const env = setup(on, {...routed, ENABLE_SMART_ROUTING_V2: '1', SMART_ROUTER_NAME: 'task_v3',
    UCODE_SESSION_ENV_FILE: '/session/controls.cowork.json', CLAUDE_CODE_EXTRA_BODY: body});
  let contents = '';
  on('fs.read', () => {
    if (contents === 'unreadable') throw new Error('Controls are unreadable');
    return {value: contents};
  });
  on('turn.step', async function* ($, e) {
    return {turnId: e.turnId, index: e.index, answer: 'Done', toolUses: [], stopReason: 'end_turn', usage: null};
  });
  const cases = ['{broken', 'null', '[]', '{}',
    '{"ENABLE_SMART_ROUTING_SUBAGENT_ONLY":"yes"}',
    '{"ENABLE_SMART_ROUTING_SUBAGENT_ONLY":true}', 'unreadable',
    '{"ENABLE_SMART_ROUTING_SUBAGENT_ONLY":"1"}'];
  for (const [index, value] of cases.entries()) {
    contents = value;
    const stream = $.turn.step({turnId: `turn-${index}`, index: 0, model: 'parent', messageCount: 1});
    await stream.next();
    expect(JSON.parse(env.CLAUDE_CODE_EXTRA_BODY!)).toEqual({caller_field: 'keep',
      [RECIPE_FIELD]: index === cases.length - 1 ? 'task_v3' : 'DISABLED'});
  }
});

test('unavailable attribution storage preserves an admitted Cowork child', async ($, on) => {
  setup(on, {...routed, UCODE_SESSION_ENV_FILE: '/session/controls.cowork.json'});
  on('fs.read', () => ({value: JSON.stringify(routed)}));
  on('session.id', () => ({value: 'session-one'}));
  on('store.set', () => {throw new Error('Storage unavailable');});
  on('agent.spawn', () => ({agentId: 'child-one', model: 'child-model'}));
  const result = await $.agent.spawn({tool_use_id: 'one', name: 'child', description: 'Read file',
    subagentType: 'general-purpose', provider: {plugin: 'engine', tier: 'core'},
    prompt: 'Read the file', parentModel: 'parent', background: true, fork: false,
    permissionMode: 'default', cwd: '/work'});
  expect(result).toEqual({agentId: 'child-one', model: 'child-model'});
});
