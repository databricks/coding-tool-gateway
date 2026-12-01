import {expect, test} from 'claude-code/testing';

const input = {prompt: 'Read invoice.txt', description: 'Read invoice', subagent_type: 'general-purpose', model: 'sonnet'};
const spawn = (id: string) => ({tool_use_id: id, prompt: input.prompt, description: input.description,
  subagentType: input.subagent_type, parentModel: 'parent-model', provider: {plugin: 'engine', tier: 'core' as const},
  background: false, fork: false, name: 'native-name', permissionMode: 'default' as const, cwd: '/workspace'});

for (const mode of ['normal', 'server-review', 'fallback-off', 'unavailable', 'denied', 'host-records-original', 'no-streamed-input']) {
  test(`native stream selection and permission preservation: ${mode}`, async ($, on) => {
    const requests: any[] = [];
    const forwarded: any[] = [];
    const spawns: any[] = [];
    const receipts: any[] = [];
    const notices: string[] = [];
    on('ui.log', ($, e) => { notices.push(e.text); return {value: undefined}; });
    on('env.get', ($, e) => ({value: (mode === 'server-review' && e.name === 'CLAUDE_CODE_AUTO_MODE_SERVER')
      || (mode === 'fallback-off' && e.name === 'DISABLE_TELEMETRY') ? '1' : undefined}));
    on('fs.read', () => ({value: '{"routeCommand":["/runtime/python","-m","ucode.cli","cowork-router-hook"]}'}));
    on('fs.write', ($, e) => {receipts.push(JSON.parse(e.text)); return {value: undefined};});
    on('session.id', () => ({value: 'session-one'}));
    // Only the external router process and native host are controlled; run the real module.
    on('process.run', ($, e) => {
      const payload = JSON.parse(e.init.stdin);
      requests.push(payload);
      return {value: {exitCode: 0, stderr: '', stdout: mode === 'unavailable' ? '{}' : JSON.stringify({
        model: payload.tool_use_id === 'one' ? 'system.ai.claude-haiku-5-5' : 'system.ai.claude-sonnet-5-5',
        rationale: `Clear target for ${payload.tool_use_id}.`,
      })}};
    });
    on('tool.call', ($, e) => {forwarded.push(e); return mode === 'denied' ? {deny: 'User denied'} : {result: 'Started'};});
    on('agent.spawn', ($, e) => {spawns.push(e); return {agentId: `child-${e.tool_use_id}`, model: e.model || e.parentModel};});
    on('turn.step', async function* ($, e) {
      yield {kind: 'text', index: 0, text: 'Delegating.'};
      for (const [index, id] of [[1, 'one'], [2, 'two']] as const) {
        if (mode === 'no-streamed-input') continue;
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
    const early = !['server-review', 'fallback-off', 'no-streamed-input'].includes(mode);
    expect(requests.length).toBe(early ? 2 : 0);
    for (const [index, id] of [[1, 'one'], [2, 'two']] as const) {
      const rewritten = mode === 'no-streamed-input' ? input : JSON.parse(chunks.filter(c => c.kind === 'input' && c.index === index).map(c => c.json).join(''));
      if (early && mode !== 'unavailable') {
        expect(rewritten).toEqual({...input, description: `Smart Router · Selected: ${id === 'one' ? 'system.ai.claude-haiku-5-5' : 'system.ai.claude-sonnet-5-5'} · Task: Read invoice.txt · Reason: Clear target for ${id}.`});
      } else {expect(rewritten).toEqual(input);}
      const event = {tool: 'Agent' as const, tool_use_id: id, ...(mode === 'host-records-original' ? input : rewritten)};
      const result = await $.tool.call(event);
      expect(forwarded.at(-1)).toEqual(event);
      if (mode === 'denied') {expect(result.deny).toBe('User denied'); continue;}
      await $.agent.spawn(spawn(id));
      expect(spawns.at(-1)).toEqual(mode === 'unavailable' ? spawn(id)
        : {...spawn(id), model: id === 'one' ? 'system.ai.claude-haiku-5-5' : 'system.ai.claude-sonnet-5-5'});
    }
    expect(requests.length).toBe(2);
    expect(requests.map(r => r.tool_input)).toEqual([input, input]);
    const needsNotice = ['server-review', 'fallback-off', 'host-records-original', 'no-streamed-input'].includes(mode);
    expect(notices.length).toBe(needsNotice ? 2 : 0);
    if (needsNotice) {
      expect(notices[0]).toContain('Selected: system.ai.claude-haiku-5-5');
      expect(notices[0]).toContain('Reason: Clear target for one.');
      expect(receipts[0].native_call_has_label).toBe(false);
      expect(receipts[0].native_notice_requested).toBe(true);
      expect(receipts[0].stream_label_produced).toBe(mode === 'host-records-original');
    }
    if (mode === 'denied') expect(spawns).toEqual([]);
    else if (mode !== 'unavailable') expect(receipts.map(r => r.launched)).toEqual([
      'system.ai.claude-haiku-5-5', 'system.ai.claude-sonnet-5-5']);
  });
}
