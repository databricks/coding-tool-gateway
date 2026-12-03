import type { EngineInterface, On } from 'claude-code';

const GRACE_MS = 60_000;
const TOOL_DELIVERY_MS = 10_000;
const MAX_INSPECTION_STEPS = 2;
const NATIVE_DEFAULT_CEILING_MS = 600_000;

type Child = { progress: number; tools: Map<string, number> };

// Only observed work moves the finite native watchdog. Inactivity checks track
// individual children, so a busy sibling cannot conceal a stalled branch.
export class WaitState {
  children = new Map<string, Child>();
  activity = new Set<string>();
  idleSince?: number;
  idleMs = 0;
  timer?: { cancel(): void };
  active = false;
  writtenCeiling?: string;
  epoch = 0;
  ticking = false;
  tickDone?: Promise<void>;
  inspectionText?: string;
  inspectionAdmitted = false;
  inspection?: { turnId: string; started: number; steps: number };
  stoppingInspection = false;
  inspected = false;
  inspectionAt?: number;

  child(id: string, now: number): Child {
    let child = this.children.get(id);
    if (!child) this.children.set(id, child = { progress: now, tools: new Map() });
    return child;
  }

  progress(id?: string): void {
    if (this.active && id) this.activity.add(id);
  }

  reset(): void {
    this.timer?.cancel();
    this.timer = undefined;
    this.epoch++;
    this.active = false;
    this.children.clear();
    this.activity.clear();
    this.idleSince = undefined;
    this.inspection = undefined;
    this.inspectionText = undefined;
    this.inspectionAdmitted = false;
    this.stoppingInspection = false;
    this.inspected = false;
    this.inspectionAt = undefined;
  }
}

export function registerBackgroundWait(on: On, state: WaitState): void {
  on('session.append', { door: 'prompt' }, ($, e, next) => {
    if (state.active && !e.agentId) {
      const content = e.message.content;
      const text = Array.isArray(content) ? content.filter(b => b.type === 'text').map(b => b.text).join('\n') : '';
      // Native wraps plugin prompts before turn.start. Bind the inspection to
      // its authenticated append, so copied text in a person's turn is untouched.
      state.inspectionAdmitted = Boolean(state.inspectionText && text.includes(state.inspectionText)
        && e.origin.kind === 'plugin' && 'name' in e.origin && e.origin.name === 'ug-smart-router');
    }
    return next(e);
  });
  on('tool.call', async ($, e, next) => {
    const epoch = state.epoch;
    const id = e.agentId;
    const key = e.tool_use_id;
    state.progress(id);
    try {
      if (state.active && id && key && e.tool === 'Bash'
          && typeof e.timeout === 'number' && Number.isSafeInteger(e.timeout) && e.timeout > 0) {
        const now = await $.clock.now();
        if (epoch === state.epoch) state.child(id, now).tools.set(key, now + e.timeout + TOOL_DELIVERY_MS);
      }
    } catch { state.reset(); }
    try { return await next(e); }
    finally {
      if (epoch === state.epoch && id) {
        if (key) state.children.get(id)?.tools.delete(key);
        state.progress(id);
      }
    }
  });
  on('turn.start', async ($, e, next) => {
    if (!e.agentId && state.active) {
      state.idleSince = undefined;
      state.stoppingInspection = false;
      try {
        state.inspection = state.inspectionAdmitted && state.inspectionText && e.text?.includes(state.inspectionText)
          ? { turnId: e.turnId, started: await $.clock.now(), steps: 0 }
          : undefined;
        state.inspectionAdmitted = false;
        if (state.inspection) state.inspectionText = undefined;
      } catch { state.reset(); }
    }
    return next(e);
  });
}

export async function* trackBackgroundStep<T extends { kind: string }, R>(
  $: EngineInterface, state: WaitState, id: string | undefined, stream: AsyncGenerator<T, R>,
): AsyncGenerator<T, R> {
  if (!state.active) return yield* stream;
  state.progress(id);
  if (!id && state.inspection && state.active) {
    if (++state.inspection.steps > MAX_INSPECTION_STEPS) {
      await stopInspection($, state);
    }
  }
  try {
    while (true) {
      const result = await stream.next();
      if (result.done) return result.value;
      if (['text', 'thinking', 'tool', 'input'].includes(result.value.kind)) state.progress(id);
      yield result.value;
    }
  } finally { await stream.return(undefined as R); }
}

export async function startBackgroundWait($: EngineInterface, state: WaitState, interactive: boolean): Promise<void> {
  await endBackgroundWait($, state);
  if (interactive) return;
  const epoch = state.epoch;
  const raw = await $.env.get('UG_CLAUDE_BACKGROUND_IDLE_TIMEOUT_MS');
  if (!raw || !/^\d+$/.test(raw)) return;
  const timeout = Number(raw);
  if (!Number.isSafeInteger(timeout) || timeout < 1000) return;
  // An explicit native setting (including zero) is the caller's policy.
  if (await $.env.get('CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS') !== undefined) return;
  const [major = 0, minor = 0, patch = 0] = (await $.session.version()).version.split('.').map(Number);
  if (!(major > 2 || major === 2 && (minor > 1 || minor === 1 && patch >= 325))) return;
  if (epoch !== state.epoch) return;
  state.idleMs = timeout;
  state.active = true;
  state.timer = $.clock.every(1000, async () => {
    if (state.ticking || epoch !== state.epoch) return;
    state.ticking = true;
    try { await (state.tickDone = tick($, state, epoch)); }
    catch {
      // The last written value is finite even if the plugin or its APIs fail.
      state.reset();
      $.ui.log('Background supervision stopped; the native wait limit still applies.');
    } finally { state.ticking = false; state.tickDone = undefined; }
  });
}

async function tick($: EngineInterface, state: WaitState, epoch: number): Promise<void> {
  const now = await $.clock.now();
  const agents = await $.agent.list();
  if (epoch !== state.epoch) return;
  if (await $.env.get('CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS') !== state.writtenCeiling) {
    state.reset(); // A later caller/plugin setting takes precedence too.
    return;
  }
  if (epoch !== state.epoch) return;
  const running = new Set(agents.filter(a => a.status === 'running' || a.status === 'waiting').map(a => a.id));
  for (const id of state.children.keys()) if (!running.has(id)) state.children.delete(id);
  for (const id of running) {
    const child = state.child(id, now);
    if (state.activity.has(id)) child.progress = now;
  }
  state.activity.clear();
  if (state.inspection && now - state.inspection.started >= GRACE_MS) {
    await stopInspection($, state);
    state.inspection = undefined;
  }
  if (state.idleSince === undefined) return;
  // A waiting parent is healthy while its own child is still working. Other
  // branches retain their independent inactivity deadlines.
  const delegated = new Set(agents.filter(a => running.has(a.id)).map(a => a.parentId));
  const deadlines = [...state.children].filter(([id]) => !delegated.has(id)).map(([id, child]) => ({
    id, at: Math.max(child.progress + state.idleMs, ...child.tools.values()),
  }));
  if (!deadlines.length) {
    if (state.writtenCeiling !== undefined) await $.env.set('CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS', undefined);
    state.writtenCeiling = undefined;
    return;
  }
  const due = deadlines.filter(d => d.at <= now);
  if (due.length && !state.inspected) state.inspectionAt = now;
  // The native ceiling stops all children. Keep it beyond every justified
  // deadline so an inactive branch cannot kill a healthy sibling.
  const stopAt = Math.max(...deadlines.map(d => d.at), state.inspectionAt ?? 0) + GRACE_MS;
  const ceiling = String(Math.max(NATIVE_DEFAULT_CEILING_MS, Math.ceil(stopAt - state.idleSince)));
  if (ceiling !== state.writtenCeiling) {
    await $.env.set('CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS', ceiling);
    state.writtenCeiling = ceiling;
  }
  if (epoch !== state.epoch || state.idleSince === undefined || !due.length || state.inspected) return;
  // At most one automatic inspection per invocation. Native completion
  // notifications still deliver results normally, without polling the model.
  state.inspected = true;
  state.inspectionText = `Background work has made no observed progress within its inactivity window: ${due.map(d => d.id).join(', ')}. `
    + 'Inspect these existing agents once and report any incomplete work. If a result has arrived, use it. '
    + 'Do not restart work, spawn a monitor, or poll repeatedly. Preserve permissions, stops and the caller\'s budget. '
    + 'This inspection has at most two parent model steps and 60 seconds; the native finite wait limit remains active.';
  void $.prompt.submit({ text: state.inspectionText }).catch(() => {});
}

export async function completeBackgroundWait($: EngineInterface, state: WaitState, agentId: string | undefined, aborted: boolean): Promise<void> {
  if (!state.active) return;
  if (agentId) { state.progress(agentId); return; }
  const stoppedInspection = state.stoppingInspection;
  state.stoppingInspection = false;
  state.inspection = undefined;
  if (aborted && !stoppedInspection) { state.reset(); return; }
  const epoch = state.epoch;
  const now = await $.clock.now();
  if (epoch === state.epoch) state.idleSince = now;
}

async function stopInspection($: EngineInterface, state: WaitState): Promise<void> {
  if (!state.inspection) return;
  // Our inspection budget must not end protection for healthy children. A
  // cancellation from the caller still stops supervision in turn.complete.
  state.stoppingInspection = true;
  try { await $.turn.abort({ turnId: state.inspection.turnId }); }
  catch (error) { state.stoppingInspection = false; throw error; }
}

export async function endBackgroundWait($: EngineInterface, state: WaitState): Promise<void> {
  // Wait for an admitted write before restoring it on clear/resume/exit.
  state.timer?.cancel();
  state.epoch++;
  await state.tickDone?.catch(() => {});
  const written = state.writtenCeiling;
  state.reset();
  if (written !== undefined && await $.env.get('CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS') === written) {
    await $.env.set('CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS', undefined);
  }
  state.writtenCeiling = undefined;
}
