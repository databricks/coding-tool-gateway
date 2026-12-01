import type { On } from 'claude-code';

type Decision = { model: string; rationale: string; title: string };
const clean = (value: string, limit: number): string => value
  .replace(/\u001b\[[0-?]*[ -/]*[@-~]/g, '')
  .replace(/[\u0000-\u001f\u007f-\u009f]/g, ' ').replace(/\s+/g, ' ').trim().slice(0, limit);
const label = (decision: Decision): string =>
  `Smart Router · Selected: ${clean(decision.model, 240)} · Task: ${decision.title} · Reason: ${clean(decision.rationale, 1200) || 'No reason returned by router.'}`;

type RoutingState = {
  decisions: Map<string, Decision>; attempted: Set<string>;
  guards: Map<string, string>; origins: Map<string, {route_origin: string; display_guard: string}>;
};
async function hook($: any, payload: Record<string, any>, timeoutMs = 60000) {
  const config = JSON.parse(await $.fs.read(`${$.plugin.root}/hooks/cowork-display.json`));
  return $.process.run([...config.routeCommand, '--config', `${$.plugin.root}/cowork-routing.json`], {
    stdin: JSON.stringify({...payload, session_id: await $.session.id()}), timeoutMs,
  });
}
async function commandTrace($: any, phase: string, outcome: string) {
  try {
    await hook($, {hook_event_name: 'NativeCommand', command: {phase, outcome}}, 3000);
  } catch {}
}
async function registerCommand($: any, stages: Set<string>, phase: string) {
  if (stages.has(phase)) return;
  stages.add(phase);
  let outcome = 'returned';
  try {
    await $.command.register({name: 'smart-router', description: 'Inspect Cowork routing decisions', immediate: true});
  } catch { outcome = 'threw'; }
  await commandTrace($, phase, outcome);
}
async function route($: any, state: RoutingState, tool: string, id: string, input: Record<string, any>, agentId?: string, origin = 'tool-call') {
  const {decisions, attempted} = state;
  if (attempted.has(id)) return decisions.get(id);
  if (input.resume || input.subagent_type === 'fork') return;
  attempted.add(id);
  state.origins.set(id, {route_origin: origin, display_guard: state.guards.get(agentId ?? '') ?? 'stream-not-observed'});
  try {
    const result = await hook($, {
      hook_event_name: 'NativeRoute', agent_id: agentId, tool_name: tool,
      tool_use_id: id, tool_input: input, display: {phase: 'selected', ...state.origins.get(id)},
    });
    const decision = result.exitCode === 0 ? JSON.parse(result.stdout) : undefined;
    if (typeof decision?.model !== 'string' || !decision.model || typeof decision.rationale !== 'string') return;
    const record: Decision = {...decision, title: clean(typeof input.prompt === 'string' ? input.prompt : 'Subagent task', 80)};
    decisions.set(id, record);
    return record;
  } catch { return; }
}

export function register(on: On): void {
  const decisions = new Map<string, Decision>();
  const attempted = new Set<string>();
  const applied = new Set<string>();
  const guards = new Map<string, string>();
  const origins = new Map<string, {route_origin: string; display_guard: string}>();
  const rewritten = new Set<string>();
  const callLabels = new Set<string>();
  const launches = new Map<string, {model?: string; agentId?: string; deny?: string}>();
  const state = {decisions, attempted, guards, origins};
  const commandRegistrationStages = new Set<string>();

  on('session.start', async ($, event, next) => {
    await registerCommand($, commandRegistrationStages, 'session-start');
    return next(event);
  });

  on('command.run', {command: 'smart-router'}, async ($, event) => {
    await commandTrace($, 'command-run', 'handled');
    if (event.args.trim() !== 'logs') return {text: 'Usage: /smart-router logs'};
    const entries = [...decisions].map(([id, decision]) => {
      const launch = launches.get(id);
      const actual = launch?.agentId && !launch.deny && launch.model
        ? `Launched: ${clean(launch.model, 240)}` : 'Launch: not confirmed';
      return `${label(decision)}\n${actual}`;
    });
    return {text: `Smart Router logs (native command)\n\n${entries.join('\n\n') || 'No routed subagents in this task yet.'}`};
  });

  on('turn.step', async function* ($, event, next) {
    await registerCommand($, commandRegistrationStages, 'turn-step');
    // A changed call needs native local permission review, as in the CLI stream integration.
    let guard = 'guard-read-failed';
    try {
      const serverReview = await $.env.get('CLAUDE_CODE_AUTO_MODE_SERVER') === '1';
      const fallbackOff = Boolean(await $.env.get('CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC'))
        || Boolean(await $.env.get('DISABLE_TELEMETRY'))
        || ['1', 'true', 'yes', 'on'].includes(`${await $.env.get('DO_NOT_TRACK') ?? ''}`.toLowerCase().trim());
      guard = serverReview ? 'server-review' : fallbackOff ? 'local-fallback-disabled' : 'rewrite-allowed';
    } catch {}
    guards.set(event.agentId ?? '', guard);
    if (guard !== 'rewrite-allowed') return yield* next(event);
    const source = next(event);
    const held: any[] = [];
    const calls = new Map<number, {tool: string; id: string; json: string}>();
    const release = async function* () {
      const inputs = new Map<number, Record<string, any>>();
      await Promise.all([...calls].map(async ([index, call]) => {
        try {
          const input = JSON.parse(call.json);
          if (!input || typeof input !== 'object' || Array.isArray(input)) return;
          inputs.set(index, input);
          await route($, state, call.tool, call.id, input, event.agentId, 'stream');
        } catch { /* Invalid arguments remain native validation's responsibility. */ }
      }));
      const written = new Set<number>();
      for (const chunk of held) {
        const call = chunk.kind === 'input' ? calls.get(chunk.index) : undefined;
        const decision = call && decisions.get(call.id);
        const input = inputs.get(chunk.index);
        if (!call || !decision || !input) { yield chunk; continue; }
        if (written.has(chunk.index)) continue;
        written.add(chunk.index);
        rewritten.add(call.id);
        yield {...chunk, json: JSON.stringify({...input, description: label(decision)})};
      }
      held.length = 0;
      calls.clear();
    };
    try {
      while (true) {
        const item = await source.next();
        if (item.done) { yield* release(); return item.value; }
        const chunk = item.value;
        if (chunk.kind === 'tool' && (chunk.name === 'Agent' || chunk.name === 'Task')) {
          calls.set(chunk.index, {tool: chunk.name, id: chunk.id, json: ''});
        }
        if (!calls.size) { yield chunk; continue; }
        if (chunk.kind === 'input' && calls.has(chunk.index)) calls.get(chunk.index)!.json += chunk.json;
        held.push(chunk);
        if (chunk.kind === 'stop') yield* release();
      }
    } finally { await source.return?.(undefined); }
  });

  on('tool.call', {tool: ['Agent', 'Task']}, async ($, event, next) => {
    const {tool, tool_use_id, agentId, ...input} = event;
    if (tool_use_id) {
      if (typeof input.description === 'string' && input.description.startsWith('Smart Router · Selected: ')) callLabels.add(tool_use_id);
      await route($, state, tool, tool_use_id, input, agentId);
    }
    const result = await next(event);
    const decision = decisions.get(tool_use_id);
    if (!decision) return result;
    const launch = launches.get(tool_use_id);
    const noticeRequested = !result.deny && !result.isError && !callLabels.has(tool_use_id);
    if (noticeRequested) {
      try { $.ui.log(label(decision)); } catch {}
    }
    const display = {phase: 'tool-completed', ...origins.get(tool_use_id), stream_label_produced: rewritten.has(tool_use_id),
      native_call_has_label: callLabels.has(tool_use_id), native_notice_requested: noticeRequested,
      spawn_observed: Boolean(launch),
      native_launch_reported: Boolean(launch?.agentId && !launch.deny),
      tool_denied: Boolean(result.deny), tool_error: Boolean(result.isError)};
    try {
      await hook($, {hook_event_name: 'NativeDisplay', tool_use_id, display}, 3000);
    } catch {}
    try {
      await $.fs.write(`${$.plugin.root}/cowork-display-receipt-${tool_use_id}.json`,
        JSON.stringify({session: await $.session.id(), tool: tool_use_id,
          selected: decision.model, label: label(decision), launched: launch?.model,
          agent: launch?.agentId, ...display}));
    } catch {}
    return result;
  });

  on('agent.spawn', async ($, event, next) => {
    const decision = !event.resume && !event.fork && decisions.get(event.tool_use_id);
    const result = await next(decision ? {...event, model: decision.model} : event);
    if (decision) {
      applied.add(event.tool_use_id);
      launches.set(event.tool_use_id, result);
    }
    return result;
  });

  on('turn.complete', ($, event, next) => {
    if (event.isAborted) {
      for (const id of decisions.keys()) if (!applied.has(id)) decisions.delete(id);
    }
    return next(event);
  });
}
