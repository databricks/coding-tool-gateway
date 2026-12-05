import type {On} from 'claude-code';

async function record($: any, phase: string, event: Record<string, any>) {
  const id = (value: unknown) => typeof value === 'string' && /^[A-Za-z0-9_-]{1,128}$/.test(value) ? value : null;
  const agent_id = id(event.agentId), turn_id = id(event.turnId), tool_use_id = id(event.tool_use_id);
  const step = Number.isInteger(event.index) && event.index >= 0 && event.index <= 1000000 ? event.index : null;
  if (!agent_id || (phase === 'spawn-returned' ? !tool_use_id : !turn_id || step === null)) return;
  try {
    const session_id = id(await $.session.id());
    if (!session_id) return;
    const {outputDirectory} = JSON.parse(await $.fs.read(`${$.plugin.root}/observer.json`));
    const key = phase === 'spawn-returned' ? tool_use_id : `${turn_id}-${step}`;
    await $.fs.write(`${outputDirectory}/${session_id}/${agent_id}-${key}-${phase}.json`, JSON.stringify({
      phase, at: Date.now() / 1000, session_id, agent_id, turn_id, tool_use_id, step,
    }));
  } catch { /* Diagnostic failure must preserve the native task. */ }
}

export function register(on: On): void {
  on('turn.step', async function* ($, event, next) {
    const source = next(event);
    await record($, 'step-entered', event);
    let first = true;
    try {
      while (true) {
        const item = await source.next();
        if (item.done) { await record($, 'step-completed', event); return item.value; }
        if (first) { first = false; await record($, 'step-first-chunk', event); }
        yield item.value;
      }
    } catch (error) {
      await record($, 'step-error', event);
      throw error;
    } finally {
      try { await source.return?.(undefined); }
      finally { await record($, 'step-closed', event); }
    }
  });
  on('agent.spawn', async ($, event, next) => {
    const result = await next(event);
    await record($, 'spawn-returned', {...event, agentId: result?.agentId});
    return result;
  });
}
