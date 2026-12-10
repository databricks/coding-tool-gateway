import {expect, test} from 'claude-code/testing';

const input = {prompt: 'Read invoice.txt', description: 'Read invoice', subagent_type: 'general-purpose', model: 'sonnet'};
const spawn = (id: string) => ({tool_use_id: id, prompt: input.prompt, description: input.description,
  subagentType: input.subagent_type, parentModel: 'parent-model', provider: {plugin: 'engine', tier: 'core' as const},
  background: false, fork: false, name: 'native-name', permissionMode: 'default' as const, cwd: '/workspace'});

test('native smart-router skill toggles this session without forwarding to inference', async ($, on) => {
  let enabled = true;
  const actions: string[] = [];
  const env: Record<string, string> = {};
  on('session.id', () => ({value: 'session-one'}));
  on('fs.read', () => ({value: '{"routeCommand":["/runtime/python","-m","ucode.cli","cowork-router-hook"]}'}));
  on('env.set', ($, e) => {env[e.name] = e.value; return {value: undefined};});
  on('process.run', ($, e) => {
    const payload = JSON.parse(e.init.stdin);
    expect(payload.hook_event_name).toBe('NativeControl');
    expect(payload.session_id).toBe('session-one');
    actions.push(payload.action);
    if (payload.action !== 'status') enabled = payload.action === 'on';
    return {value: {exitCode: 0, stderr: '', stdout: JSON.stringify({enabled,
      controls_path: '/session/one.cowork.json', router_name: 'task_v3', text: `Smart Router is ${enabled ? 'on' : 'off'}`})}};
  });
  for (const action of ['off', 'on', 'off']) {
    const result = await $.command.run({command: 'smart-router', args: action});
    expect(result.text).toBe(`Smart Router is ${action}`);
    expect(env.ENABLE_SMART_ROUTING_SUBAGENT_ONLY).toBe(action === 'on' ? '1' : '0');
    expect(env.UCODE_SESSION_ENV_FILE).toBe('/session/one.cowork.json');
    expect(env.SMART_ROUTER_NAME).toBe('task_v3');
  }
  expect((await $.command.run({command: 'smart-router', args: 'off because reasons'})).text).toContain('Usage:');
  expect(actions).toEqual(['off', 'on', 'off']);
  expect(env.CLAUDE_CODE_EXTRA_BODY).toBeUndefined();
});

test('logs use the local Cowork reader and native command output without inference', async ($, on) => {
  const runs: string[][] = [];
  let response: any = {exitCode: 0, stderr: '', stdout: '| ID | Model |\n| --- | --- |\n| abcd1234 | sonnet |\n'};
  on('session.id', () => ({value: 'session-one'}));
  on('fs.read', () => ({value: '{"logsCommand":["/runtime/python","-m","ucode.cli","smart-router-logs","--harness","cowork"]}'}));
  on('process.run', ($, e) => {
    runs.push(e.argv);
    if (response instanceof Error) throw response;
    return {value: response};
  });
  const list = await $.command.run({command: 'smart-router', args: 'logs'});
  expect(list.text).toBe('| ID | Model |\n| --- | --- |\n| abcd1234 | sonnet |');
  await $.command.run({command: 'smart-router', args: 'logs --id abcd1234'});
  expect(runs).toEqual([
    ['/runtime/python', '-m', 'ucode.cli', 'smart-router-logs', '--harness', 'cowork', '--session', 'session-one', '--format', 'markdown'],
    ['/runtime/python', '-m', 'ucode.cli', 'smart-router-logs', '--harness', 'cowork', '--session', 'session-one', '--format', 'markdown', '--decision', 'abcd1234'],
  ]);
  expect((await $.command.run({command: 'smart-router', args: 'logs --id invalid; command'})).text).toContain('Usage:');
  expect(runs.length).toBe(2);
  response = {exitCode: 1, stderr: '', stdout: 'error: decision not found\n'};
  expect((await $.command.run({command: 'smart-router', args: 'logs --id ffff'})).text).toBe('error: decision not found');
  for (const failure of [
    {exitCode: 1, stderr: 'Reader crashed', stdout: ''},
    {exitCode: 0, stderr: '', stdout: 'partial output', isStdoutTruncated: true},
    new Error('Reader timed out'),
  ]) {
    response = failure;
    expect((await $.command.run({command: 'smart-router', args: 'logs'})).text).toContain('Retry the command');
  }
});

for (const mode of ['normal', 'server-review', 'gateway-alias', 'fallback-off', 'unavailable', 'denied', 'host-records-original', 'no-streamed-input', 'host-no-spawn', 'parallel-recovery']) {
  test(`native stream selection and permission preservation: ${mode}`, async ($, on) => {
    const host = $;
    const requests: any[] = [];
    const forwarded: any[] = [];
    const spawns: any[] = [];
    const traces: any[] = [];
    let statusCalls = 0;
    let releaseSecondStatus!: () => void;
    let signalSecondStatus!: () => void;
    const secondStatusStarted = new Promise<void>(resolve => { signalSecondStatus = resolve; });
    const secondStatusReleased = new Promise<void>(resolve => { releaseSecondStatus = resolve; });
    const selectedModel = (id: string) => (mode === 'gateway-alias' ? 'anthropic-aigw-77df06ea-' : '')
      + (id === 'one' ? 'system.ai.claude-haiku-5-5' : 'system.ai.claude-sonnet-5-5');
    on('env.get', ($, e) => ({value: (['server-review', 'gateway-alias'].includes(mode) && e.name === 'CLAUDE_CODE_AUTO_MODE_SERVER')
      || (mode === 'fallback-off' && e.name === 'DISABLE_TELEMETRY') ? '1' : undefined}));
    on('fs.read', () => ({value: '{"routeCommand":["/runtime/python","-m","ucode.cli","cowork-router-hook"]}'}));
    on('session.id', () => ({value: 'session-one'}));
    on('env.set', () => ({value: undefined}));
    // Only the external router process and native host are controlled; run the real module.
    on('process.run', async ($, e) => {
      const payload = JSON.parse(e.init.stdin);
      if (payload.hook_event_name === 'NativeControl') {
        if (mode !== 'parallel-recovery') return {value: {exitCode: 0, stderr: '', stdout: '{"enabled":true}'}};
        statusCalls++;
        if (statusCalls === 1) return {value: {exitCode: 0, stderr: '', stdout: '{"enabled":false}'}};
        if (statusCalls === 2) {
          await secondStatusStarted;
          setTimeout(releaseSecondStatus, 0);
          return {value: {exitCode: 0, stderr: '', stdout: '{"enabled":true}'}};
        }
        if (statusCalls === 3) {
          signalSecondStatus();
          await secondStatusReleased;
          return {value: {exitCode: 0, stderr: '', stdout: '{"enabled":true}'}};
        }
        return {value: {exitCode: 0, stderr: '', stdout: '{"enabled":false}'}};
      }
      if (payload.hook_event_name === 'NativeDisplay') {
        traces.push(payload); return {value: {exitCode: 0, stderr: '', stdout: '{}'}};
      }
      requests.push(payload);
      const model = selectedModel(payload.tool_use_id);
      // The router's reason may repeat the model; the truncated Desktop header drops that sentence.
      const repeat = mode === 'server-review' ? `Selected ${model.replace('system.ai.', '')}. ` : '';
      return {value: {exitCode: 0, stderr: '', stdout: mode === 'unavailable' ? '{}' : JSON.stringify({
        model, ...(mode === 'gateway-alias' ? {display_model: `Team ${payload.tool_use_id}`} : {}),
        rationale: `${repeat}Clear target for ${payload.tool_use_id}.`,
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
        if (['no-streamed-input', 'host-no-spawn'].includes(mode)) continue;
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
    const early = !['fallback-off', 'no-streamed-input', 'host-no-spawn'].includes(mode);
    expect(requests.length).toBe(early ? 2 : 0);
    for (const [index, id] of [[1, 'one'], [2, 'two']] as const) {
      const rewritten = ['no-streamed-input', 'host-no-spawn'].includes(mode) ? input : JSON.parse(chunks.filter(c => c.kind === 'input' && c.index === index).map(c => c.json).join(''));
      if (mode === 'gateway-alias') {
        expect(rewritten).toEqual({...input, description: `Read invoice · Team ${id}`});
      } else if (mode === 'server-review') {
        // Only the description changes, so the server-reviewed call otherwise runs as streamed.
        expect(rewritten).toEqual({...input, description: `Read invoice · ${id === 'one' ? 'claude-haiku-5-5' : 'claude-sonnet-5-5'}`});
      } else if (early && mode !== 'unavailable') {
        expect(rewritten).toEqual({...input, description: `Smart Router · Selected: ${id === 'one' ? 'system.ai.claude-haiku-5-5' : 'system.ai.claude-sonnet-5-5'} · Task: Read invoice.txt · Reason: Clear target for ${id}.`});
      } else {expect(rewritten).toEqual(input);}
      const event = {tool: 'Agent' as const, tool_use_id: id, ...(mode === 'host-records-original' ? input : rewritten)};
      const result = await $.tool.call(event);
      expect(forwarded.at(-1)).toEqual(event);
      if (mode === 'denied') {expect(result.deny).toBe('User denied'); continue;}
      // A call that runs without its label gets the CLI's launch receipt so the parent can report the routing.
      const receipt = (result.context ?? []).filter((c: string) => c.startsWith('Smart Router launch: '));
      if (['fallback-off', 'host-records-original', 'no-streamed-input'].includes(mode)) {
        expect(receipt.length).toBe(1);
        expect(receipt[0]).toContain(`"agent_id":"child-${id}"`);
        expect(receipt[0]).toContain(`"router_reason":"Clear target for ${id}."`);
      } else {expect(receipt).toEqual([]);}
      if (mode !== 'host-no-spawn') expect(spawns.at(-1)).toEqual(mode === 'unavailable' ? spawn(id)
          : {...spawn(id), model: selectedModel(id)});
    }
    expect(requests.length).toBe(2);
    if (mode === 'parallel-recovery') expect(statusCalls).toBe(3);
    expect(requests.map(r => r.tool_input)).toEqual([input, input]);
    if (mode !== 'unavailable') {
      expect(traces.map(t => t.tool_use_id)).toEqual(['one', 'two']);
      expect(traces[0].display.native_call_has_label).toBe(!['fallback-off', 'host-records-original', 'no-streamed-input', 'host-no-spawn'].includes(mode));
      expect(traces[0].display.stream_label_produced).toBe(early);
      expect(traces[0].display.spawn_observed).toBe(!['denied', 'host-no-spawn'].includes(mode));
      expect(traces[0].display.tool_denied).toBe(mode === 'denied');
      expect(traces.every(t => t.tool_input === undefined)).toBe(true);
    }
    if (mode === 'denied') expect(spawns).toEqual([]);
  });
}

test('off discards a selection still returning from the router process', async ($, on) => {
  let started!: () => void;
  let release!: () => void;
  const waiting = new Promise<void>(resolve => { started = resolve; });
  const selected = new Promise<void>(resolve => { release = resolve; });
  const launched: any[] = [];
  on('session.id', () => ({value: 'session-one'}));
  on('fs.read', () => ({value: '{"routeCommand":["/runtime/python"]}'}));
  on('env.set', () => ({value: undefined}));
  on('process.run', async ($, e) => {
    const payload = JSON.parse(e.init.stdin);
    if (payload.hook_event_name === 'NativeRoute') {
      started();
      await selected;
      return {value: {exitCode: 0, stderr: '', stdout: '{"model":"system.ai.claude-haiku-5-5","rationale":"Simple task"}'}};
    }
    return {value: {exitCode: 0, stderr: '', stdout: '{"enabled":false,"text":"Smart Router is off"}'}};
  });
  const host = $;
  on('tool.call', async ($, e) => {
    await host.agent.spawn(spawn(e.tool_use_id));
    return {result: 'Started'};
  });
  on('agent.spawn', ($, e) => {launched.push(e); return {agentId: 'child', model: e.model ?? e.parentModel};});
  const call = $.tool.call({tool: 'Agent', tool_use_id: 'one', ...input});
  await waiting;
  await $.command.run({command: 'smart-router', args: 'off'});
  release();
  await call;
  expect(launched).toEqual([spawn('one')]);
});

for (const scenario of ['recovered', 'still disabled', 'newer explicit off', 'off during recovery status', 'on during recovery status', 'off before recovery status', 'failed status can retry'] as const) {
  test(`native route selection follows recovered controls: ${scenario}`, async ($, on) => {
    const selectedModel = 'system.ai.claude-haiku-5-5';
    const actions: string[] = [];
    const launched: any[] = [];
    let statusCalls = 0;
    let explicitOff = false;
    let capturedRecoveryStatus: boolean | undefined;
    let signalRouteStarted!: () => void;
    let releaseRoute!: () => void;
    let signalRecoveryStatusStarted!: () => void;
    let releaseRecoveryStatus!: () => void;
    let signalOffStarted!: () => void;
    let releaseOff!: () => void;
    const routeStarted = new Promise<void>(resolve => { signalRouteStarted = resolve; });
    const routeReleased = new Promise<void>(resolve => { releaseRoute = resolve; });
    const recoveryStatusStarted = new Promise<void>(resolve => { signalRecoveryStatusStarted = resolve; });
    const recoveryStatusReleased = new Promise<void>(resolve => { releaseRecoveryStatus = resolve; });
    const offStarted = new Promise<void>(resolve => { signalOffStarted = resolve; });
    const offReleased = new Promise<void>(resolve => { releaseOff = resolve; });
    on('session.id', () => ({value: 'session-one'}));
    on('fs.read', () => ({value: '{"routeCommand":["/runtime/python"]}'}));
    on('env.set', () => ({value: undefined}));
    on('process.run', async ($, e) => {
      const payload = JSON.parse(e.init.stdin);
      if (payload.hook_event_name === 'NativeDisplay') return {value: {exitCode: 0, stderr: '', stdout: '{}'}};
      actions.push(`${payload.hook_event_name}:${payload.action ?? ''}`);
      if (payload.hook_event_name === 'NativeControl') {
        if (payload.action === 'status') statusCalls++;
        if (payload.action === 'off') {
          if (scenario === 'off before recovery status') {
            signalOffStarted();
            await offReleased;
          }
          explicitOff = true;
        }
        if (payload.action === 'status' && scenario === 'failed status can retry' && statusCalls === 2) {
          return {value: {exitCode: 1, stderr: 'temporary status failure', stdout: ''}};
        }
        const statusEnabled = scenario === 'failed status can retry' ? statusCalls > 2 : statusCalls > 1;
        const enabled = payload.action === 'on' || (payload.action === 'status' && statusEnabled
          && ['recovered', 'off during recovery status', 'off before recovery status', 'failed status can retry'].includes(scenario) && !explicitOff);
        if (payload.action === 'status' && statusCalls > 1
          && ['off during recovery status', 'on during recovery status', 'off before recovery status'].includes(scenario)) {
          capturedRecoveryStatus = enabled;
          signalRecoveryStatusStarted();
          await recoveryStatusReleased;
        }
        return {value: {exitCode: 0, stderr: '', stdout: JSON.stringify({enabled,
          controls_path: '/session/one.cowork.json', router_name: 'task_v3', text: `Smart Router is ${enabled ? 'on' : 'off'}`})}};
      }
      if (payload.hook_event_name === 'NativeRoute') {
        signalRouteStarted();
        if (scenario === 'newer explicit off') await routeReleased;
        return {value: {exitCode: 0, stderr: '', stdout: JSON.stringify({
          model: selectedModel, rationale: 'A focused child task.',
        })}};
      }
      throw new Error(`Unexpected hook: ${payload.hook_event_name}`);
    });
    on('turn.step', async function* (_$, e) {
      yield {kind: 'text', index: 0, text: 'Status refresh.'};
      return {turnId: e.turnId, index: e.index, answer: 'Status refreshed.', toolUses: [], stopReason: 'end_turn', usage: null};
    });
    const host = $;
    on('tool.call', async (_context, e) => {
      await host.agent.spawn(spawn(e.tool_use_id));
      return {result: 'Started'};
    });
    on('agent.spawn', ($, e) => {
      launched.push(e);
      return {agentId: 'child', model: e.model ?? e.parentModel};
    });

    const statusTurn = $.turn.step({turnId: 'status', index: 0, model: 'parent-model', messageCount: 1});
    let statusItem = await statusTurn.next();
    while (!statusItem.done) statusItem = await statusTurn.next();
    if (scenario === 'off before recovery status') {
      const offCall = $.command.run({command: 'smart-router', args: 'off'});
      await offStarted;
      const routeCall = $.tool.call({tool: 'Agent', tool_use_id: 'recovery-one', ...input});
      await recoveryStatusStarted;
      expect(capturedRecoveryStatus).toBe(true);
      releaseOff();
      await offCall;
      releaseRecoveryStatus();
      await routeCall;
      expect(statusCalls).toBe(2);
      expect(launched).toEqual([spawn('recovery-one')]);
      expect(actions).toEqual(['NativeControl:status', 'NativeControl:off', 'NativeRoute:', 'NativeControl:status']);
      return;
    }
    const routeCall = $.tool.call({tool: 'Agent', tool_use_id: 'recovery-one', ...input});
    if (scenario === 'newer explicit off') {
      await routeStarted;
      await $.command.run({command: 'smart-router', args: 'off'});
      releaseRoute();
    }
    if (scenario === 'off during recovery status' || scenario === 'on during recovery status') {
      await recoveryStatusStarted;
      expect(capturedRecoveryStatus).toBe(scenario === 'off during recovery status');
      await $.command.run({command: 'smart-router', args: scenario === 'off during recovery status' ? 'off' : 'on'});
      releaseRecoveryStatus();
    }
    if (scenario === 'failed status can retry') {
      await routeCall;
      await $.tool.call({tool: 'Agent', tool_use_id: 'recovery-two', ...input});
      expect(statusCalls).toBe(3);
      expect(launched).toEqual([spawn('recovery-one'), {...spawn('recovery-two'), model: selectedModel}]);
      return;
    }
    await routeCall;

    expect(statusCalls).toBe(2);
    if (scenario === 'recovered' || scenario === 'on during recovery status') {
      expect(launched[0]).toEqual({...spawn('recovery-one'), model: selectedModel});
      expect(actions).toEqual(scenario === 'recovered'
        ? ['NativeControl:status', 'NativeRoute:', 'NativeControl:status']
        : ['NativeControl:status', 'NativeRoute:', 'NativeControl:status', 'NativeControl:on']);
    } else {
      expect(launched).toEqual([spawn('recovery-one')]);
      expect(actions).toEqual(scenario === 'newer explicit off'
        ? ['NativeControl:status', 'NativeRoute:', 'NativeControl:off', 'NativeControl:status']
        : scenario === 'off during recovery status'
          ? ['NativeControl:status', 'NativeRoute:', 'NativeControl:status', 'NativeControl:off']
          : ['NativeControl:status', 'NativeRoute:', 'NativeControl:status']);
    }
  });
}
