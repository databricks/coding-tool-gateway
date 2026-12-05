import {expect, test} from 'claude-code/testing';

for (const outcome of ['complete', 'error-before-chunk', 'error-after-chunk', 'capture-error', 'early-return', 'parent', 'invalid-id']) {
  test(`CI observer preserves native streams and excludes content: ${outcome}`, async ($, on) => {
    const events: any[] = [];
    on('session.id', () => ({value: 'session-one'}));
    on('fs.read', () => ({value: '{"outputDirectory":"/evidence/events"}'}));
    on('fs.write', ($, e) => {
      expect(e.path.startsWith('/evidence/events/session-one/')).toBe(true);
      events.push(JSON.parse(e.text));
      if (outcome === 'capture-error') throw new Error('private capture failure');
      return {value: undefined};
    });
    on('turn.step', async function* ($, e) {
      if (outcome === 'error-before-chunk') throw new Error('private source error');
      yield {kind: 'text', index: 0, text: 'private output'};
      if (outcome === 'error-after-chunk') throw new Error('private source error');
      return {turnId: e.turnId, index: e.index, answer: 'private answer', toolUses: [], stopReason: 'end_turn', usage: null};
    });
    const source = $.turn.step({turnId: outcome === 'invalid-id' ? 'private id' : 'turn-one', index: 2,
      ...(outcome === 'parent' ? {} : {agentId: 'child-one'}), model: 'parent-model', messageCount: 1});
    const chunks: any[] = [];
    let caught: unknown;
    let finished: any;
    try {
      if (outcome === 'early-return') {chunks.push((await source.next()).value); await source.return(undefined);}
      else while (true) {
        const item = await source.next();
        if (item.done) {finished = item.value; break;}
        chunks.push(item.value);
      }
    } catch (error) {caught = error;}
    expect(Boolean(caught)).toBe(outcome.startsWith('error-'));
    if (caught) expect(`${caught}`).toContain('HooksError');
    if (!caught && outcome !== 'early-return') expect(finished).toEqual({
      turnId: outcome === 'invalid-id' ? 'private id' : 'turn-one', index: 2,
      answer: 'private answer', toolUses: [], stopReason: 'end_turn', usage: null,
    });
    expect(events.map(e => e.phase)).toEqual(['parent', 'invalid-id'].includes(outcome) ? [] : [
      'step-entered', ...(outcome === 'error-before-chunk' ? [] : ['step-first-chunk']),
      ...(outcome === 'early-return' ? [] : [outcome.startsWith('error-') ? 'step-error' : 'step-completed']), 'step-closed',
    ]);
    expect(events.every(e => e.session_id === 'session-one' && e.agent_id === 'child-one' && e.turn_id === 'turn-one' && e.step === 2)).toBe(true);
    expect(JSON.stringify(events)).not.toContain('private');
    expect(chunks.map(c => c.text)).toEqual(outcome === 'error-before-chunk' ? [] : ['private output']);
  });
}

for (const mode of ['launched', 'denied', 'missing-tool', 'invalid-tool']) {
  test(`CI observer preserves native spawn results: ${mode}`, async ($, on) => {
    const records: any[] = [];
    const native = mode === 'denied' ? {deny: 'private denial'} : {agentId: 'child-one', model: 'child-model'};
    on('session.id', () => ({value: 'session-one'}));
    on('fs.read', () => ({value: '{"outputDirectory":"/evidence/events"}'}));
    on('fs.write', ($, e) => {records.push(JSON.parse(e.text)); return {value: undefined};});
    on('agent.spawn', () => native);
    const result = await $.agent.spawn({tool_use_id: mode === 'missing-tool' ? '' : mode === 'invalid-tool' ? 'private id' : 'tool-one',
      prompt: 'private assignment', description: 'private description', subagentType: 'general-purpose',
      parentModel: 'parent-model', provider: {plugin: 'engine', tier: 'core'}, background: false,
      fork: false, name: 'child', permissionMode: 'default', cwd: '/workspace'});
    expect(result).toEqual(native);
    expect(records.length).toBe(mode === 'launched' ? 1 : 0);
    if (records.length) expect(records[0].tool_use_id).toBe('tool-one');
    expect(JSON.stringify(records)).not.toContain('private');
  });
}
