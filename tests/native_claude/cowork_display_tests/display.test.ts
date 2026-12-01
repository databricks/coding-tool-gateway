import {expect, test} from 'claude-code/testing';

const input = {prompt: 'Read invoice.txt', description: 'Read invoice', subagent_type: 'general-purpose', model: 'sonnet'};
const spawn = (id: string) => ({tool_use_id: id, prompt: input.prompt, description: input.description,
  subagentType: input.subagent_type, parentModel: 'parent-model', provider: {plugin: 'engine', tier: 'core' as const},
  background: false, fork: false, name: 'native-name', permissionMode: 'default' as const, cwd: '/workspace'});

for (const mode of ['normal', 'server-review', 'fallback-off', 'unavailable', 'denied', 'host-records-original', 'no-streamed-input', 'host-no-spawn', 'receipt-write-denied', 'notice-unavailable']) {
  test(`native stream selection and permission preservation: ${mode}`, async ($, on) => {
    const host = $;
    const requests: any[] = [];
    const forwarded: any[] = [];
    const spawns: any[] = [];
    const receipts: any[] = [];
    const notices: string[] = [];
    const traces: any[] = [];
    on('ui.log', ($, e) => {
      notices.push(e.text);
      if (mode === 'notice-unavailable') throw new Error('Native notice unavailable');
      return {value: undefined};
    });
    on('env.get', ($, e) => ({value: (mode === 'server-review' && e.name === 'CLAUDE_CODE_AUTO_MODE_SERVER')
      || (mode === 'fallback-off' && e.name === 'DISABLE_TELEMETRY') ? '1' : undefined}));
    on('fs.read', () => ({value: '{"routeCommand":["/runtime/python","-m","ucode.cli","cowork-router-hook"]}'}));
    on('fs.write', ($, e) => {
      if (mode === 'receipt-write-denied') throw new Error('Read-only plugin cache');
      receipts.push(JSON.parse(e.text)); return {value: undefined};
    });
    on('session.id', () => ({value: 'session-one'}));
    // Only the external router process and native host are controlled; run the real module.
    on('process.run', ($, e) => {
      const payload = JSON.parse(e.init.stdin);
      if (['NativeDisplay', 'NativeCommand'].includes(payload.hook_event_name)) {
        if (payload.hook_event_name === 'NativeDisplay') traces.push(payload);
        return {value: {exitCode: 0, stderr: '', stdout: '{}'}};
      }
      requests.push(payload);
      return {value: {exitCode: 0, stderr: '', stdout: mode === 'unavailable' ? '{}' : JSON.stringify({
        model: payload.tool_use_id === 'one' ? 'system.ai.claude-haiku-5-5' : 'system.ai.claude-sonnet-5-5',
        rationale: `Clear target for ${payload.tool_use_id}.`,
      })}};
    });
    on('tool.call', async (_context, e) => {
      forwarded.push(e);
      if (mode === 'denied') return {deny: 'User denied'};
      if (mode !== 'host-no-spawn') await host.agent.spawn(spawn(e.tool_use_id));
      return {result: 'Started'};
    });
    on('agent.spawn', ($, e) => {spawns.push(e); return {agentId: `child-${e.tool_use_id}`, model: e.model || e.parentModel};});
    on('turn.step', async function* ($, e) {
      yield {kind: 'text', index: 0, text: 'Delegating.'};
      for (const [index, id] of [[1, 'one'], [2, 'two']] as const) {
        if (['no-streamed-input', 'host-no-spawn', 'notice-unavailable'].includes(mode)) continue;
        yield {kind: 'tool', index, id, name: 'Agent'};
        yield {kind: 'input', index, json: JSON.stringify(input).slice(0, 20)};
        yield {kind: 'input', index, json: JSON.stringify(input).slice(20)};
      }
      yield {kind: 'stop', stopReason: 'tool_use', usage: null};
      return {turnId: e.turnId, index: e.index, answer: 'Delegating.', toolUses: [], stopReason: 'tool_use', usage: null};
    });
    const stream = $.turn.step({turnId: 'parent', index: 0, model: 'parent-model', messageCount: 1});
    const chunks: any[] = [];
    let item = await stream.next();
    while (!item.done) {chunks.push(item.value); item = await stream.next();}
    expect(item.value.answer).toBe('Delegating.');
    const early = !['server-review', 'fallback-off', 'no-streamed-input', 'host-no-spawn', 'notice-unavailable'].includes(mode);
    expect(requests.length).toBe(early ? 2 : 0);
    for (const [index, id] of [[1, 'one'], [2, 'two']] as const) {
      const rewritten = ['no-streamed-input', 'host-no-spawn', 'notice-unavailable'].includes(mode) ? input : JSON.parse(chunks.filter(c => c.kind === 'input' && c.index === index).map(c => c.json).join(''));
      if (early && mode !== 'unavailable') {
        expect(rewritten).toEqual({...input, description: `Smart Router · Selected: ${id === 'one' ? 'system.ai.claude-haiku-5-5' : 'system.ai.claude-sonnet-5-5'} · Task: Read invoice.txt · Reason: Clear target for ${id}.`});
      } else {expect(rewritten).toEqual(input);}
      const event = {tool: 'Agent' as const, tool_use_id: id, ...(mode === 'host-records-original' ? input : rewritten)};
      const result = await $.tool.call(event);
      expect(forwarded.at(-1)).toEqual(event);
      if (mode === 'denied') {expect(result.deny).toBe('User denied'); continue;}
      if (mode !== 'host-no-spawn') expect(spawns.at(-1)).toEqual(mode === 'unavailable' ? spawn(id)
          : {...spawn(id), model: id === 'one' ? 'system.ai.claude-haiku-5-5' : 'system.ai.claude-sonnet-5-5'});
    }
    expect(requests.length).toBe(2);
    expect(requests.map(r => r.tool_input)).toEqual([input, input]);
    const needsNotice = ['server-review', 'fallback-off', 'host-records-original', 'no-streamed-input', 'host-no-spawn', 'notice-unavailable'].includes(mode);
    expect(notices.length).toBe(needsNotice ? 2 : 0);
    if (needsNotice) {
      expect(notices[0]).toContain('Selected: system.ai.claude-haiku-5-5');
      expect(notices[0]).toContain('Reason: Clear target for one.');
      expect(receipts[0].native_call_has_label).toBe(false);
      expect(receipts[0].native_notice_requested).toBe(true);
      expect(receipts[0].stream_label_produced).toBe(mode === 'host-records-original');
    }
    if (mode !== 'unavailable') {
      expect(traces.map(t => t.tool_use_id)).toEqual(['one', 'two']);
      expect(traces[0].display.native_notice_requested).toBe(needsNotice);
      expect(traces[0].display.spawn_observed).toBe(!['denied', 'host-no-spawn'].includes(mode));
      expect(traces[0].display.tool_denied).toBe(mode === 'denied');
      expect(traces.every(t => t.tool_input === undefined)).toBe(true);
    }
    if (mode === 'denied') expect(spawns).toEqual([]);
    else if (!['unavailable', 'host-no-spawn', 'receipt-write-denied'].includes(mode)) expect(receipts.map(r => r.launched)).toEqual([
      'system.ai.claude-haiku-5-5', 'system.ai.claude-sonnet-5-5']);
    const logs = await $.command.run({command: 'smart-router', args: 'logs'});
    if (mode === 'unavailable') {
      expect(logs.text).toContain('No routed subagents in this task yet.');
    } else {
      for (const [id, model] of [['one', 'haiku'], ['two', 'sonnet']]) {
        expect(logs.text).toContain(`Selected: system.ai.claude-${model}-5-5`);
        expect(logs.text).toContain(`Reason: Clear target for ${id}.`);
      }
      if (['denied', 'host-no-spawn'].includes(mode)) {
        expect(logs.text).toContain('Launch: not confirmed');
        expect(logs.text).not.toContain('Launched:');
      } else {
        expect(logs.text).toContain('Launched: system.ai.claude-haiku-5-5');
        expect(logs.text).toContain('Launched: system.ai.claude-sonnet-5-5');
      }
    }
  });
}

for (const mode of ['late-load', 'startup', 'unavailable', 'diagnostics-unavailable']) {
  test(`native command registration on first parent turn: ${mode}`, async ($, on) => {
    let registrations = 0;
    const traces: any[] = [];
    on('command.register', () => {
      registrations++;
      if (mode === 'unavailable') throw new Error('Native command registration unavailable');
      return {value: undefined};
    });
    on('fs.read', () => ({value: '{"routeCommand":["/runtime/ug","cowork-router-hook"]}'}));
    on('session.id', () => ({value: 'session-one'}));
    on('process.run', (_context, event) => {
      if (mode === 'diagnostics-unavailable') throw new Error('Local diagnostics unavailable');
      traces.push(JSON.parse(event.init.stdin).command);
      return {value: {exitCode: 0, stdout: '{}', stderr: ''}};
    });
    on('env.get', (_context, event) => ({value: event.name === 'CLAUDE_CODE_AUTO_MODE_SERVER' ? '1' : undefined}));
    on('session.start', (_context, event) => ({cwd: event.cwd}));
    on('turn.step', async function* (_context, event) {
      yield {kind: 'text', index: 0, text: 'ready'};
      return {turnId: event.turnId, index: event.index, answer: 'ready', toolUses: [], stopReason: 'end_turn', usage: null};
    });
    if (mode === 'startup') await $.session.start({surface: 'terminal', isInteractive: false, cwd: '/workspace'});
    for (const index of [0, 1]) {
      const stream = $.turn.step({turnId: 'parent', index, model: 'parent-model', messageCount: 1});
      expect((await stream.next()).value.text).toBe('ready');
      expect((await stream.next()).value.answer).toBe('ready');
    }
    expect(registrations).toBe(mode === 'startup' ? 2 : 1);
    if (mode !== 'diagnostics-unavailable') expect(traces.at(-1))
      .toEqual({phase: 'turn-step', outcome: mode === 'unavailable' ? 'threw' : 'returned'});
    expect((await $.command.run({command: 'smart-router', args: 'logs'})).text)
      .toContain('No routed subagents in this task yet.');
    if (mode !== 'diagnostics-unavailable') expect(traces.at(-1))
      .toEqual({phase: 'command-run', outcome: 'handled'});
  });
}

test('native logs command has a useful empty state and rejects unsupported arguments', async ($) => {
  expect((await $.command.run({command: 'smart-router', args: 'logs'})).text)
    .toContain('No routed subagents in this task yet.');
  expect((await $.command.run({command: 'smart-router', args: 'off'})).text)
    .toBe('Usage: /smart-router logs');
});

for (const unavailable of [false, true]) {
  test(`command registration preserves native session startup: ${unavailable}`, async ($, on) => {
    on('command.register', (_context, event) => {
      if (unavailable) throw new Error('Native commands unavailable');
      expect(event.name).toBe('smart-router');
      expect(event.immediate).toBe(true);
      return {value: undefined};
    });
    const startup = {surface: 'terminal' as const, isInteractive: false, cwd: '/workspace'};
    on('session.start', (_context, event) => {expect(event).toEqual(startup); return {cwd: event.cwd};});
    expect((await $.session.start(startup)).cwd).toBe(startup.cwd);
  });
}
