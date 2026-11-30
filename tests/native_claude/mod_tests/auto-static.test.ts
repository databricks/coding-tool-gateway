import type { On } from 'claude-code';
import { expect, mock, test } from 'claude-code/testing';
import { UNSUPPORTED_MODEL_LIST_WARNING, VALIDATION_FAILED_WARNING } from '../hooks/constants.ts';

// The static catalog mode: configure kept `replaceBuiltInOptions: true` and the
// native session model IS the catalog's single Auto row (the default variant alias).
// Native keeps that row selected for every main model, so /model checks Auto; the
// mod holds the main model (`staticModel` names the row, as the launch passes it).
const MAIN = 'system.ai.claude-sonnet-5';
const OTHER = 'system.ai.claude-haiku-4-5';
const DEFAULT_ALIAS = 'ug-auto-111111111111-claude-sonnet-5';
const OTHER_ALIAS = 'ug-auto-222222222222-claude-haiku-4-5';
const DESCRIPTION = 'Delivers frontier-model quality at lower cost through Smart Routing.';
const AUTO = {
  model: DEFAULT_ALIAS,
  mainModel: MAIN,
  storeKey: 'main-model-static',
  description: DESCRIPTION,
  staticModel: DEFAULT_ALIAS,
  preferSaved: true,
  models: [
    { model: MAIN, label: 'Sonnet 5', autoModel: DEFAULT_ALIAS },
    { model: OTHER, label: 'Haiku 4.5', autoModel: OTHER_ALIAS },
  ],
};
const OPTIONS = {
  ENABLE_SMART_ROUTING_V2: '0',
  ENABLE_SMART_ROUTING_SUBAGENT_ONLY: '1',
  ENABLE_SMART_ROUTER_ORCHESTRATOR: '0',
  ENABLE_SMART_ROUTER_AUTO_MODE: '1',
  autoPicker: JSON.stringify(AUTO),
  unset: [],
};
const START = { surface: 'terminal', isInteractive: true, cwd: '/work' } as const;

// The engine answers everything the Auto flow reads; the native session model is
// the static Auto row's alias, as a replacement picker's selected row resolves to.
function staticCatalogSession($: any, on: On, initial: string, saved?: string, contextTokens = 0) {
  let selected = initial;
  const store: Record<string, unknown> = saved ? { [AUTO.storeKey]: saved } : {};
  const commands: { command: string; args: string }[] = [];
  const env: Record<string, string | undefined> = {
    UCODE_AGENT_LABELS_DIR: '/plugin-data',
    ENABLE_SMART_ROUTING_V2: '0',
    ENABLE_SMART_ROUTING_SUBAGENT_ONLY: '1',
    ENABLE_SMART_ROUTER_ORCHESTRATOR: '0',
    ENABLE_SMART_ROUTER_AUTO_MODE: '1',
    UCODE_SMART_ROUTER_PYTHON: '/ug/python',
    UCODE_SESSION_ENV_FILE: '/session/env.json',
  };
  const writes: string[] = [];
  const runs: readonly string[][] = [];
  const opened: string[] = [];
  const closed: string[] = [];
  const toasts: string[] = [];
  const chooser: {
    beforeModel?: () => Promise<void>;
    beforeOpen?: () => Promise<void>;
    beforeClose?: () => void;
    beforeStore?: () => void;
    validate?: () => Promise<string>;
    disable?: (argv: readonly string[]) => Promise<string | void>;
    enable?: () => Promise<string | void>;
    toast?: () => void;
    beforeCommand?: () => Promise<void>;
    afterCommand?: (model: string, origin?: {kind: string; name?: string}) => Promise<void>;
  } = {};
  on('env.get', ($, e) => ({ value: env[e.name] }));
  on('env.set', ($, e) => {
    writes.push(e.name);
    env[e.name] = e.value;
    return { value: undefined };
  });
  on('session.model', async () => { await chooser.beforeModel?.(); return {value:selected}; });
  on('session.usage', () => ({ value: { context: { window: 200000, tokens: contextTokens } } }));
  on('settings.read', () => ({
    value: { modelOverrides: { [DEFAULT_ALIAS]: MAIN, [OTHER_ALIAS]: OTHER } },
  }));
  on('store.get', ($, e) => ({ value: store[e.key] }));
  on('session.id', () => ({ value: 'auto-static-session' }));
  on('fs.exists', () => ({ value: false }));
  on('store.set', ($, e) => {
    chooser.beforeStore?.();
    store[e.key] = e.value;
    return { value: undefined };
  });
  const files: Record<string, string> = {};
  on('fs.read', ($, e) => ({ value: files[e.path] ?? '{}' }));
  on('process.run', async ($, e) => {
    runs.push(e.argv);
    const error = e.argv.includes('--disable-smart-routing') ? await chooser.disable?.(e.argv)
      : e.argv.includes('--enable-smart-routing') ? await chooser.enable?.() : undefined;
    if (error) return {value:{exitCode:1, stderr:error, stdout:''}};
    const stdout = e.argv.includes('auto-validation-mod') ? await chooser.validate?.() ?? ''
      : e.argv.includes('--inspect-target') ? '{"message_id":"m1"}' : '';
    return { value: { exitCode: 0, stderr: '', stdout } };
  });
  on('command.register', () => ({ value: undefined }));
  on('command.run', async ($, e) => {
    commands.push({ command: e.command, args: e.args });
    await chooser.beforeCommand?.();
    // Native /model <id> selects that model and appends its confirmation.
    if (e.command === 'model' && e.args) selected = e.args;
    if (e.command === 'model' && e.args) await chooser.afterCommand?.(e.args, e.origin);
    return { value: { ref: 1, text: '' } };
  });
  on('ui.open', async ($, e) => {
    if (e.id === 'auto-models') await chooser.beforeOpen?.();
    opened.push(e.id);
    return { value: { isPlaced: true } };
  });
  on('ui.close', ($, e) => {
    closed.push(e.id);
    chooser.beforeClose?.();
    return { value: undefined };
  });
  on('ui.render', {component:'Pane'}, ($, e) => $.ui.resolve(e).Box({children:[]}));
  on('ui.toast', ($, e) => { toasts.push(e.text); chooser.toast?.(); return {value:undefined}; });
  on('ui.invalidate', () => ({ value: undefined }));
  const clock = mock.clock(on);
  on('session.start', () => ({ cwd: '/work' }));
  on('session.end', () => ({sessionId:'session'}));
  return {
    env, writes, runs, opened, closed, toasts, store, commands, clock, chooser, files,
    async picker() {
      return $.ui.mount({
        plugin:'ug-smart-router', component:'Pane', requestId:'auto-models', surface:'terminal',
        props:{title:'Auto mode: Choose your main model', isFocused:true, bodyColumns:80, placement:'inline', scroll:{offset:0,bodyRows:8}, view:{}},
      });
    },
    async choose(model: string) {
      const picker = await this.picker();
      const select = await picker.find({type:'Select'});
      await picker.select({key:select.props.key, value:model});
      await picker.unmount();
    },
    selected: () => selected,
    setSelected: (model: string) => { selected = model; },
  };
}

test('the static catalog Auto row activates routing and reuses its own alias as the custom option', { options: OPTIONS }, async ($, on) => {
  const { env, writes, runs } = staticCatalogSession($, on, DEFAULT_ALIAS);

  await $.session.start(START);

  // The mod re-points the process custom option at the same variant the static
  // row already shows: one Auto identity, no duplicate entry, and `/model auto`
  // switching can validate against it.
  expect(env.ANTHROPIC_CUSTOM_MODEL_OPTION).toBe(DEFAULT_ALIAS);
  expect(env.ANTHROPIC_CUSTOM_MODEL_OPTION_NAME).toBe('Auto');
  expect(env.ANTHROPIC_CUSTOM_MODEL_OPTION_DESCRIPTION).toBe(DESCRIPTION);
  expect(writes.filter((name) => name === 'ANTHROPIC_CUSTOM_MODEL_OPTION')).toHaveLength(1);
  // Selecting the Auto row routes: the flags stay on and the session controls are
  // initialized for the process.
  expect(env.ENABLE_SMART_ROUTING_SUBAGENT_ONLY).toBe('1');
  expect(runs.some((argv) => argv.includes('--enable-smart-routing'))).toBe(true);
  expect(JSON.stringify(runs)).toContain('"--enable-smart-routing"');
});

test('/model auto opens a focused Select with the current model first', { options: OPTIONS }, async ($, on) => {
  const session = staticCatalogSession($, on, DEFAULT_ALIAS);
  await $.session.start(START);
  await $.command.run({command:'model', args:'auto'});
  const picker = await session.picker();
  const select = await picker.find({type:'Select'});
  expect(select.props.options).toEqual([{value:MAIN, label:'Sonnet 5'}, {value:OTHER, label:'Haiku 4.5'}]);
  const heading = await picker.find({type:'Text'});
  expect(heading.children).toEqual(['Auto mode: Choose your main model (currently Sonnet 5).']);
  expect(select.props.autoFocus).toBe(true);
  expect(select.props.value).toBe(MAIN);
  await picker.unmount();
  expect(session.commands.filter(command => command.command === 'effort')).toEqual([]);
});

// The engine's bottom of the turn.step chain; returns the model each step sends.
function captureSteps(on: On): string[] {
  const sent: string[] = [];
  on('turn.step', async function* ($, e) {
    sent.push(e.model);
    return { turnId: e.turnId, index: e.index, answer: '', toolUses: [], stopReason: 'end_turn', usage: null };
  });
  return sent;
}

async function step($: any, model: string, agentId?: string): Promise<void> {
  const stream = $.turn.step({ turnId: 'turn', index: 0, messageCount: 1, model, agentId });
  for (let item = await stream.next(); !item.done; item = await stream.next()) {}
}

test('an unrouted subagent that inherits an Auto alias sends its real target', { options: OPTIONS }, async ($, on) => {
  staticCatalogSession($, on, DEFAULT_ALIAS);
  const sent = captureSteps(on);
  await $.session.start(START);

  // The gateway serves no Auto alias, and native settings do not map a child's model.
  await step($, OTHER_ALIAS, 'child');
  await step($, DEFAULT_ALIAS, 'child');
  await step($, 'system.ai.claude-opus-5', 'child');
  expect(sent).toEqual([OTHER, MAIN, 'system.ai.claude-opus-5']);
});

test('a fresh static Auto session starts on the saved main model', { options: OPTIONS }, async ($, on) => {
  const session = staticCatalogSession($, on, DEFAULT_ALIAS, OTHER);
  const sent = captureSteps(on);
  const hint = await hintTail($, on);
  await $.session.start(START);
  expect(await hint()).toBe('Auto (Haiku 4.5) · smart router ON');

  await step($, DEFAULT_ALIAS);
  expect(sent).toEqual([OTHER]);
  expect(session.selected()).toBe(DEFAULT_ALIAS);
  await $.command.run({ command: 'auto', args: '' });
  await session.clock.advance(0);
  expect(session.toasts).toEqual([]);
  expect((await (await session.picker()).find({type:'Select'})).props.options[0].label).toBe('Haiku 4.5');
});

test('a launch-only main model outranks the saved one', { options: { ...OPTIONS, autoPicker: JSON.stringify({ ...AUTO, preferSaved: false }) } }, async ($, on) => {
  staticCatalogSession($, on, DEFAULT_ALIAS, OTHER);
  const sent = captureSteps(on);
  await $.session.start(START);

  await step($, DEFAULT_ALIAS);
  expect(sent).toEqual([MAIN]);
});

test('a per-model Auto alias saved by an earlier version still starts Auto', { options: OPTIONS }, async ($, on) => {
  const session = staticCatalogSession($, on, OTHER_ALIAS);
  const sent = captureSteps(on);
  await $.session.start(START);

  await step($, OTHER_ALIAS);
  expect(sent).toEqual([OTHER]);
  expect(session.runs.some((argv) => argv.includes('--enable-smart-routing'))).toBe(true);
  // Reselecting Auto from /model moves native onto the static row and keeps the main model.
  await $.command.run({ command: 'model', args: 'auto' });
  expect(session.selected()).toBe(DEFAULT_ALIAS);

  await step($, DEFAULT_ALIAS);
  expect(sent).toEqual([OTHER, OTHER]);
});

function captureNotices(on: On): string[] {
  const rows: string[] = [];
  on('ui.log', ($, e) => {
    expect(e.to).toBe('transcript');
    rows.push(e.text);
    return { value: undefined };
  });
  return rows;
}

test('entering static Auto keeps the selected main model', { options: OPTIONS }, async ($, on) => {
  const session = staticCatalogSession($, on, OTHER, undefined, 1000);
  const questions: string[] = [];
  on('tool.call', {tool:'AskUserQuestion'}, ($, e) => {
    questions.push(e.questions[0].question);
    return {result:{answers:{[e.questions[0].question]:'Yes, switch model'}}};
  });
  await $.session.start(START);
  await $.command.run({command:'model', args:''});
  await $.command.run({command:'model', args:'auto'});
  await session.choose(OTHER);
  expect(questions).toEqual([]);
  expect(session.store[AUTO.storeKey]).toBe(OTHER);
});

for (const answer of ['Yes, switch model', 'No, go back', undefined]) {
  test(`changing Auto's main model with existing context requires confirmation: ${answer ?? 'dismissed'}`, { options: OPTIONS }, async ($, on) => {
    const session = staticCatalogSession($, on, DEFAULT_ALIAS, OTHER, 1000);
    const rows = captureNotices(on);
    const questions: string[] = [];
    on('tool.call', {tool:'AskUserQuestion'}, ($, e) => {
      questions.push(e.questions[0].question);
      expect(session.store[AUTO.storeKey]).toBe(OTHER);
      return {result:{answers:answer ? {[e.questions[0].question]:answer} : {}}};
    });
    await $.session.start(START);
    await $.command.run({command:'auto', args:''});
    await session.choose(MAIN);
    expect(questions).toHaveLength(1);
    expect(questions[0]).toContain('Sonnet 5');
    expect(questions[0]).toContain('full conversation');
    const accepted = answer === 'Yes, switch model';
    expect(session.store[AUTO.storeKey]).toBe(accepted ? MAIN : OTHER);
    expect(rows).toEqual([]);
    expect(session.selected()).toBe(DEFAULT_ALIAS);
    if (!accepted) {
      expect(session.closed).not.toContain('auto-models');
      await session.choose(OTHER);
    }
    expect(session.closed).toContain('auto-models');
  });
}

test('a fresh Auto model change needs no context warning', { options: OPTIONS }, async ($, on) => {
  const session = staticCatalogSession($, on, DEFAULT_ALIAS, OTHER);
  let asked = false;
  on('tool.call', {tool:'AskUserQuestion'}, ($, e) => {
    asked = true; return {result:{}};
  });
  await $.session.start(START);
  await $.command.run({command:'auto', args:''});
  await session.choose(MAIN);
  expect(asked).toBe(false);
  expect(session.store[AUTO.storeKey]).toBe(MAIN);
});

test('a confirmation overtaken by a new model command cannot save the old choice', { options: OPTIONS }, async ($, on) => {
  const session = staticCatalogSession($, on, DEFAULT_ALIAS, OTHER, 1000);
  const rows = captureNotices(on);
  let started: () => void;
  let release: () => void;
  const ready = new Promise<void>(resolve => { started = resolve; });
  on('tool.call', {tool:'AskUserQuestion'}, async ($, e) => {
    await new Promise<void>(resolve => { release = resolve; started(); });
    return {result:{answers:{[e.questions[0].question]:'Yes, switch model'}}};
  });
  await $.session.start(START);
  await $.command.run({command:'auto', args:''});
  const saving = session.choose(MAIN);
  await ready;
  await $.command.run({command:'model', args:OTHER});
  release!();
  await saving;
  expect(session.store[AUTO.storeKey]).toBe(OTHER);
  expect(session.selected()).toBe(OTHER);
  expect(rows).toEqual([]);
});

test('saving an inactive Auto preference does not warn about the running model', { options: OPTIONS }, async ($, on) => {
  const session = staticCatalogSession($, on, OTHER, OTHER, 1000);
  let asked = false;
  on('tool.call', {tool:'AskUserQuestion'}, ($, e) => {
    asked = true; return {result:{}};
  });
  await $.session.start(START);
  await $.command.run({command:'auto', args:''});
  await session.choose(MAIN);
  expect(asked).toBe(false);
  expect(session.selected()).toBe(OTHER);
  expect(session.store[AUTO.storeKey]).toBe(MAIN);
});

// The tail the mod hands the engine for the prompt hint row under the input.
async function hintTail($: any, on: On): Promise<() => Promise<unknown>> {
  const tails: unknown[] = [];
  on('agent.list', () => ({ value: [] }));
  on('ui.render', { component: 'PromptHint' }, ($, e) => {
    tails.push(e.props.tail);
    return $.ui.resolve(e).Text({ children: ['hint'] });
  });
  return async () => {
    tails.length = 0;
    await $.ui.mount({ plugin: 'ug-smart-router', surface: 'terminal', component: 'PromptHint', props: { tail: '' } } as never);
    return tails.at(-1);
  };
}

test('each /model auto main-model save updates the hint without logging', { options: OPTIONS }, async ($, on) => {
  const session = staticCatalogSession($, on, DEFAULT_ALIAS);
  const sent = captureSteps(on);
  const rows = captureNotices(on);
  const hint = await hintTail($, on);
  await $.session.start(START);

  expect(await hint()).toBe('Auto (Sonnet 5) · smart router ON');
  for (const [model, label] of [[OTHER, 'Haiku 4.5'], [MAIN, 'Sonnet 5']] as const) {
    rows.length = 0;
    await $.command.run({ command: 'model', args: 'auto' });
    expect(rows).toEqual([]);
    session.commands.length = 0;
    await session.choose(model);
    expect(session.commands.filter(c => c.command === 'model' || c.command === 'effort')).toEqual([]);
    expect(session.env.ANTHROPIC_CUSTOM_MODEL_OPTION).toBe(DEFAULT_ALIAS);
    expect(session.env.ENABLE_SMART_ROUTING_SUBAGENT_ONLY).toBe('1');
    expect(rows).toEqual([]);
    expect(session.selected()).toBe(DEFAULT_ALIAS);
    expect(await hint()).toBe(`Auto (${label}) · smart router ON`);
    sent.length = 0;
    await step($, DEFAULT_ALIAS);
    await step($, DEFAULT_ALIAS, 'child');
    expect(sent).toEqual([model, model]);
    expect(session.store[AUTO.storeKey]).toBe(model);
  }
});

test('ending a session dismisses the chooser and keeps the model for the next launch', {options:OPTIONS}, async ($, on) => {
  const session = staticCatalogSession($, on, DEFAULT_ALIAS, OTHER);
  const rows = captureNotices(on);
  await $.session.start(START);
  await $.command.run({command:'model', args:'auto'});
  await $.session.end({reason:'prompt_input_exit'});
  expect(session.closed).toContain('auto-models');
  expect(session.store[AUTO.storeKey]).toBe(OTHER);
  expect(rows).toEqual([]);

  await $.session.start(START);
  await $.command.run({command:'auto', args:''});
  await session.choose(MAIN);
  expect(session.store[AUTO.storeKey]).toBe(MAIN);
});

test('opening /model without a pick leaves the chooser closed', { options: OPTIONS }, async ($, on) => {
  const session = staticCatalogSession($, on, DEFAULT_ALIAS);
  await $.session.start(START);
  await $.command.run({ command: 'model', args: '' });
  await session.clock.advance(0);
  const picker = await session.picker();
  expect(await picker.find({type:'Select'})).toBeUndefined();
  await picker.unmount();
});

test('a direct non-Auto model command never opens the chooser', { options: OPTIONS }, async ($, on) => {
  const session = staticCatalogSession($, on, DEFAULT_ALIAS);
  const banner = await statusBand($, on);
  await $.session.start(START);
  await $.command.run({ command: 'model', args: 'system.ai.claude-opus-5' });
  await appendNativeNotice($, 'Set model to `Opus`');
  await session.clock.advance(0);
  expect(session.opened).not.toContain('auto-models');
  expect(await banner()).toContain("Reenable with Auto in '/model'");
});

for (const stage of ['model lookup', 'pane open', 'deferred focus', 'selection'] as const) {
  test(`the chooser can be retried after ${stage} fails`, {options:OPTIONS}, async ($, on) => {
    const session = staticCatalogSession($, on, DEFAULT_ALIAS, MAIN);
    await $.session.start(START);
    const fail = async () => { throw new Error('native chooser failure'); };
    if (stage === 'model lookup') session.chooser.beforeModel = fail;
    if (stage === 'pane open') session.chooser.beforeOpen = fail;
    await $.command.run({command:'auto', args:''});
    if (stage === 'deferred focus') {
      session.chooser.beforeOpen = fail;
      await session.clock.advance(0);
    }
    if (stage === 'selection') {
      session.chooser.beforeModel = fail;
      await session.choose(OTHER);
    }
    session.chooser.beforeModel = undefined;
    session.chooser.beforeOpen = undefined;
    expect(session.toasts.at(-1)).toContain('Try /model auto');
    expect(session.closed).toContain('auto-models');
    expect(session.store[AUTO.storeKey]).toBe(MAIN);
    await $.command.run({command:'auto', args:''});
    await session.choose(OTHER);
    expect(session.store[AUTO.storeKey]).toBe(OTHER);
  });
}

test('a failed deferred refocus cannot close a newer chooser', {options:OPTIONS}, async ($, on) => {
  const session = staticCatalogSession($, on, DEFAULT_ALIAS, MAIN);
  await $.session.start(START);
  await $.command.run({command:'auto', args:''});
  let release: () => void;
  let started: () => void;
  const ready = new Promise<void>(resolve => { started = resolve; });
  session.chooser.beforeOpen = async () => {
    session.chooser.beforeOpen = undefined;
    await new Promise<void>(resolve => { release = resolve; started(); });
    throw new Error('old refocus failed');
  };
  const refocus = session.clock.advance(0);
  await ready;
  await $.command.run({command:'model', args:'auto'});
  const closeCount = session.closed.length;
  release!();
  await refocus;
  expect(session.toasts).toEqual([]);
  expect(session.closed.length).toBe(closeCount);
  await session.choose(OTHER);
  expect(session.store[AUTO.storeKey]).toBe(OTHER);
});

test('a model change while the chooser is open explains how to retry', {options:OPTIONS}, async ($, on) => {
  const session = staticCatalogSession($, on, DEFAULT_ALIAS, MAIN);
  await $.session.start(START);
  await $.command.run({command:'auto', args:''});
  session.setSelected(OTHER);
  await session.choose(OTHER);
  expect(session.toasts.at(-1)).toContain('The model changed');
  expect(session.store[AUTO.storeKey]).toBe(MAIN);
  expect(session.closed).toContain('auto-models');
});

test('a failed preference write keeps the chooser seat until a successful retry', {options:OPTIONS}, async ($, on) => {
  const session = staticCatalogSession($, on, DEFAULT_ALIAS, MAIN);
  await $.session.start(START);
  await $.command.run({command:'auto', args:''});
  session.chooser.beforeStore = () => { throw new Error('write denied'); };
  await session.choose(OTHER);
  expect(session.store[AUTO.storeKey]).toBe(MAIN);
  expect(session.closed).not.toContain('auto-models');
  session.chooser.beforeStore = undefined;
  await session.choose(OTHER);
  expect(session.store[AUTO.storeKey]).toBe(OTHER);
  expect(session.closed).toContain('auto-models');
});

async function appendNativeNotice($: any, text: string) {
  try {
    await $.session.append({
      door:'command', origin:{kind:'engine'}, uuid:'notice',
      message:{type:'system',content:[{type:'text',text:`<local-command-stdout>${text}</local-command-stdout>`}]},
    });
    return true;
  } catch (error) {
    // 2.1.290 has no transcript sink. It still runs the hook up to next(e).
    if (!String(error).includes('no implementation for session.append')) throw error;
    return false;
  }
}

for (const accepted of [false, true]) {
  test(`a per-model Auto switch ${accepted ? 'saves the accepted' : 'restores the kept'} alias`, {
    options:{...OPTIONS, autoPicker:JSON.stringify({...AUTO, staticModel:undefined})},
  }, async ($, on) => {
    on('command.run', {command:'model'}, () => {
      if (accepted) session.setSelected(OTHER_ALIAS);
      return {text:'Auto mode: Subagents smart routed.'};
    });
    const session = staticCatalogSession($, on, DEFAULT_ALIAS, MAIN);
    await $.session.start(START);
    await $.command.run({command:'auto', args:''});
    await session.choose(OTHER);
    expect(session.env.ANTHROPIC_CUSTOM_MODEL_OPTION).toBe(accepted ? OTHER_ALIAS : DEFAULT_ALIAS);
    expect(session.store[AUTO.storeKey]).toBe(accepted ? OTHER : MAIN);
  });
}

test('a manual model confirmation disables routing when closing either pane fails', {options:OPTIONS}, async ($, on) => {
  const session = staticCatalogSession($, on, DEFAULT_ALIAS);
  const messages: string[] = [];
  on('session.append', {door:'command'}, ($, e, next) => {
    messages.push(e.message.content[0].text);
    return next(e);
  });
  await $.session.start(START);
  await $.command.run({command:'model', args:MAIN});
  session.chooser.beforeClose = () => { throw new Error('pane already dismissed'); };
  const text = `Set model to \`${MAIN}\``;
  await appendNativeNotice($, text);
  expect(messages).toEqual([`<local-command-stdout>${text}</local-command-stdout>`]);
  expect(session.env.ENABLE_SMART_ROUTING_SUBAGENT_ONLY).toBe('0');
});

test('a native request to pick again leaves the reservation for the next pick', {options:OPTIONS}, async ($, on) => {
  const session = staticCatalogSession($, on, DEFAULT_ALIAS, MAIN);
  await $.session.start(START);
  await $.command.run({command:'model', args:''});
  const hasTranscript = await appendNativeNotice($, 'The model changed while you were confirming; pick again');
  expect(session.closed).not.toContain('auto-models');
  if (hasTranscript) {
    await appendNativeNotice($, `Set model to \`${DEFAULT_ALIAS}\``);
    await session.choose(OTHER);
    expect(session.store[AUTO.storeKey]).toBe(OTHER);
  }
});

const LARGE_AUTO = {
  ...AUTO,
  models: Array.from({length:12}, (_, index) => index < 2 ? AUTO.models[index] : {
    model:`system.ai.model-${index}`, label:`Model ${index}`, autoModel:`ug-auto-model-${index}`,
  }),
};

test('one Select includes the entire catalog and saves the last model', {
  options:{...OPTIONS, autoPicker:JSON.stringify(LARGE_AUTO)},
}, async ($, on) => {
  const session = staticCatalogSession($, on, DEFAULT_ALIAS, OTHER);
  await $.session.start(START);
  await $.command.run({command:'auto', args:''});
  const picker = await session.picker();
  const select = await picker.find({type:'Select'});
  expect(select.props.options.map((row: {label:string}) => row.label))
    .toEqual(['Haiku 4.5', 'Sonnet 5', ...Array.from({length:10}, (_, index) => `Model ${index + 2}`)]);
  await picker.select({key:select.props.key, value:'system.ai.model-11'});
  expect(session.store[AUTO.storeKey]).toBe('system.ai.model-11');
  await picker.unmount();
});

test('models with identical labels can be selected by their distinct IDs', {
  options:{...OPTIONS, autoPicker:JSON.stringify({...AUTO, models:AUTO.models.map(row => ({...row, label:'Shared'}))})},
}, async ($, on) => {
  const session = staticCatalogSession($, on, DEFAULT_ALIAS);
  await $.session.start(START);
  await $.command.run({command:'auto', args:''});
  const picker = await session.picker();
  const select = await picker.find({type:'Select'});
  expect(select.props.options).toEqual([
    {value:MAIN, label:`Shared (${MAIN})`}, {value:OTHER, label:`Shared (${OTHER})`},
  ]);
  await picker.select({key:select.props.key, value:OTHER});
  expect(session.store[AUTO.storeKey]).toBe(OTHER);
  await picker.unmount();
});

for (const interrupt of ['model', 'end'] as const) {
  test(`a selection overtaken by ${interrupt} cannot save a stale model`, {options:OPTIONS}, async ($, on) => {
    const session = staticCatalogSession($, on, DEFAULT_ALIAS, MAIN);
    let release: () => void;
    let started: () => void;
    const ready = new Promise<void>(resolve => { started = resolve; });
    await $.session.start(START);
    await $.command.run({command:'auto', args:''});
    session.chooser.beforeModel = async () => {
      session.chooser.beforeModel = undefined;
      await new Promise<void>(resolve => { release = resolve; started(); });
    };
    const saving = session.choose(OTHER);
    await ready;
    session.chooser.beforeClose = () => { throw new Error('pane already dismissed'); };
    if (interrupt === 'model') await $.command.run({command:'model', args:MAIN});
    else await $.session.end({reason:'prompt_input_exit'});
    release!();
    await saving;
    expect(session.store[AUTO.storeKey]).toBe(MAIN);
  });
}

test('direct /model auto keeps the entry model without a cache warning', {options:OPTIONS}, async ($, on) => {
  const session = staticCatalogSession($, on, OTHER, undefined, 1000);
  const rows = captureNotices(on);
  let warned = false;
  on('tool.call', {tool:'AskUserQuestion'}, ($, e) => {
    warned = true;
    return {result:{answers:{}}};
  });
  await $.session.start(START);
  await $.command.run({command:'model', args:'auto'});
  await session.choose(OTHER);
  expect(warned).toBe(false);
  expect(session.store[AUTO.storeKey]).toBe(OTHER);
  expect(session.opened).toContain('auto-models');
  expect(rows).toEqual([]);
});

const VALIDATION_OPTIONS = {...OPTIONS, startupValidation:'1', validateCommand:['/ug', 'claude-router-hook', 'auto-validation-mod']};
const VALIDATION_FILE = '/session/env.validation.json';
const FAILED_CHECK = {routing_disabled:true, validation_failed:true};

async function statusBand($: any, on: On) {
  on('ui.render', {component:'AbovePrompt'}, ($, e) => $.ui.resolve(e).Text({children:['host content']}));
  return async () => {
    const view = await $.ui.mount({plugin:'ug-smart-router', component:'AbovePrompt', surface:'terminal', props:{}});
    const shown = JSON.stringify(await view.drawn());
    await view.unmount();
    return shown;
  };
}

for (const disabled of [false, true]) {
  test(`Auto reuses a completed startup verdict with routing ${disabled ? 'denied' : 'allowed'}`, {options:VALIDATION_OPTIONS}, async ($, on) => {
    const logs = captureNotices(on);
    const session = staticCatalogSession($, on, DEFAULT_ALIAS, OTHER);
    captureSteps(on);
    const banner = await statusBand($, on);
    expect(await banner()).not.toContain('unity gateway smart router');
    session.files[VALIDATION_FILE] = JSON.stringify({routing_disabled:disabled});
    await $.session.start(START);
    await session.clock.advance(0);
    expect(session.selected()).toBe(disabled ? OTHER : DEFAULT_ALIAS);
    await step($, session.selected());
    expect(session.env.ENABLE_SMART_ROUTING_SUBAGENT_ONLY).toBe(disabled ? '0' : '1');
    if (disabled) {
      await appendNativeNotice($, 'Set model to `Haiku`');
      const reply = await $.command.run({command:'model', args:'auto'});
      expect(reply.text).toBe(undefined);
    }
    const shown = await banner();
    expect(shown.includes(UNSUPPORTED_MODEL_LIST_WARNING)).toBe(disabled);
    expect(shown).not.toContain('Reenable');
    expect(logs).toEqual([]);
    expect(session.runs.filter(argv => argv.includes('auto-validation-mod')).length).toBe(0);
  });
}

test('Auto selection shares a pending startup failure without starting a retry', {options:VALIDATION_OPTIONS}, async ($, on) => {
  on('ui.log', () => ({ value:undefined }));
  const session = staticCatalogSession($, on, MAIN);
  captureSteps(on);
  await $.session.start(START);
  await $.command.run({command:'model', args:'auto'});
  await appendNativeNotice($, 'Set model to `Auto`');
  session.files[VALIDATION_FILE] = JSON.stringify(FAILED_CHECK);
  await session.clock.advance(100);
  await session.clock.advance(0);
  expect(session.selected()).toBe(MAIN);
  expect(session.env.ENABLE_SMART_ROUTING_SUBAGENT_ONLY).toBe('0');
  expect(session.runs.filter(argv => argv.includes('auto-validation-mod')).length).toBe(0);
});

for (const {manual, supported} of [{manual:false, supported:false}, {manual:true, supported:false}, {manual:false, supported:true}]) {
  test(`Auto retries a completed startup failure asynchronously (${manual ? 'new manual choice' : supported ? 'supported retry' : 'failed retry with picker open'})`, {options:VALIDATION_OPTIONS}, async ($, on) => {
    const logs = captureNotices(on);
    on('turn.complete', () => ({ text:'' }));
    const session = staticCatalogSession($, on, MAIN);
    captureSteps(on);
    const banner = await statusBand($, on);
    let finish: (text: string) => void = () => {};
    const retry = new Promise<string>(resolve => {finish = resolve;});
    session.chooser.validate = () => retry;
    session.files[VALIDATION_FILE] = JSON.stringify(FAILED_CHECK);
    await $.session.start(START);
    expect(await banner()).toContain(VALIDATION_FAILED_WARNING);
    await $.command.run({command:'model', args:'auto'});
    await appendNativeNotice($, 'Set model to `Auto`');
    expect(session.selected()).toBe(DEFAULT_ALIAS);
    await step($, DEFAULT_ALIAS);
    expect(session.runs.filter(argv => argv.includes('auto-validation-mod')).length).toBe(1);
    if (manual) await $.command.run({command:'model', args:OTHER});
    else if (!supported) await $.command.run({command:'model', args:''});
    finish(JSON.stringify(supported ? {routing_disabled:false} : FAILED_CHECK));
    await session.clock.advance(0);
    await step($, session.selected());
    await $.turn.complete({answer:''});
    await session.clock.advance(0);
    await step($, session.selected());
    expect(session.selected()).toBe(manual ? OTHER : supported ? DEFAULT_ALIAS : MAIN);
    expect(session.env.ENABLE_SMART_ROUTING_SUBAGENT_ONLY).toBe(supported ? '1' : '0');
    const shown = await banner();
    expect(shown.includes(VALIDATION_FAILED_WARNING)).toBe(!supported);
    expect(shown).not.toContain('Reenable');
    expect(logs).toEqual([]);
    expect(session.runs.filter(argv => argv.includes('auto-validation-mod')).length).toBe(1);
  });
}

test('Auto fallback uses a main model chosen after validation rejects during a turn', {options:VALIDATION_OPTIONS}, async ($, on) => {
  on('ui.log', () => ({ value:undefined }));
  on('turn.complete', () => ({ text:'' }));
  const session = staticCatalogSession($, on, DEFAULT_ALIAS);
  captureSteps(on);
  await $.session.start(START);
  await step($, DEFAULT_ALIAS);
  session.files[VALIDATION_FILE] = JSON.stringify(FAILED_CHECK);
  await session.clock.advance(100);
  await $.command.run({command:'auto', args:''});
  await session.choose(OTHER);
  await $.turn.complete({answer:''});
  await session.clock.advance(0);
  expect(session.selected()).toBe(OTHER);
  expect(session.env.ENABLE_SMART_ROUTING_SUBAGENT_ONLY).toBe('0');
});

for (const timeout of [false, true]) {
  test(`Auto ${timeout ? 'timeout' : 'polled verdict'} settles once when applying controls fails`, {options:VALIDATION_OPTIONS}, async ($, on) => {
    on('ui.log', () => ({value:undefined}));
    const session = staticCatalogSession($, on, MAIN);
    const hint = await hintTail($, on);
    await $.session.start(START);
    let started: () => void = () => {};
    let fail: (error: string) => void = () => {};
    const entered = new Promise<void>(resolve => {started = resolve;});
    const controls = new Promise<string>(resolve => {fail = resolve;});
    const notified = new Promise<void>(resolve => {session.chooser.toast = resolve;});
    let attempts = 0;
    session.chooser.disable = () => {attempts++; started(); return controls;};
    if (!timeout) session.files[VALIDATION_FILE] = JSON.stringify(FAILED_CHECK);
    const checking = session.clock.advance(timeout ? 11000 : 100);
    await entered;
    await session.clock.advance(500);
    expect(attempts).toBe(1);
    fail('control write failed');
    await checking;
    await notified;
    expect(session.toasts.length).toBe(1);
    expect(session.toasts[0]).toContain('Could not apply Smart Router validation');
    expect(session.toasts[0]).toContain('control write failed');
    expect(await hint()).toBe('smart router OFF');
    session.files[VALIDATION_FILE] = '{"routing_disabled":false}';
    await session.clock.advance(1000);
    expect(attempts).toBe(1);
    expect(session.toasts.length).toBe(1);
    expect(session.runs.filter(argv => argv.includes('auto-validation-mod')).length).toBe(0);
  });
}

test('Auto reports a failed retry control write and permits the next explicit retry', {options:VALIDATION_OPTIONS}, async ($, on) => {
  on('ui.log', () => ({value:undefined}));
  const session = staticCatalogSession($, on, MAIN);
  session.files[VALIDATION_FILE] = JSON.stringify(FAILED_CHECK);
  await $.session.start(START);
  session.chooser.validate = async () => JSON.stringify(FAILED_CHECK);
  const notified = new Promise<void>(resolve => {session.chooser.toast = resolve;});
  session.chooser.disable = async () => 'retry control write failed';
  await $.command.run({command:'model', args:'auto'});
  await appendNativeNotice($, 'Set model to `Auto`');
  await session.clock.advance(0);
  await notified;
  expect(session.toasts.length).toBe(1);
  expect(session.toasts[0]).toContain('Could not apply Smart Router validation');
  expect(session.toasts[0]).toContain('retry control write failed');
  expect(session.runs.filter(argv => argv.includes('auto-validation-mod')).length).toBe(1);
  session.chooser.disable = undefined;
  session.chooser.validate = async () => '{"routing_disabled":false}';
  await $.command.run({command:'model', args:'auto'});
  await appendNativeNotice($, 'Kept model as `Auto`');
  await session.clock.advance(0);
  expect(session.runs.filter(argv => argv.includes('auto-validation-mod')).length).toBe(2);
  expect(session.selected()).toBe(DEFAULT_ALIAS);
  expect(session.env.ENABLE_SMART_ROUTING_SUBAGENT_ONLY).toBe('1');
  expect(session.toasts.length).toBe(1);
});

test('a deferred Auto fallback dispatches once and restores its warning after the first prompt', {options:VALIDATION_OPTIONS}, async ($, on) => {
  const logs = captureNotices(on);
  on('prompt.submit', ($, e) => ({text:e.text}));
  on('turn.complete', () => ({text:''}));
  const session = staticCatalogSession($, on, DEFAULT_ALIAS);
  captureSteps(on);
  const banner = await statusBand($, on);
  session.files[VALIDATION_FILE] = JSON.stringify(FAILED_CHECK);
  let entered: () => void = () => {};
  let release: () => void = () => {};
  const dispatched = new Promise<void>(resolve => {entered = resolve;});
  const command = new Promise<void>(resolve => {release = resolve;});
  session.chooser.beforeCommand = () => {entered(); return command;};
  await $.session.start(START);
  await session.clock.advance(0);
  await dispatched;
  expect(await banner()).toContain(VALIDATION_FAILED_WARNING);
  await $.prompt.submit({text:'first prompt'});
  await step($, DEFAULT_ALIAS);
  await $.turn.complete({answer:''});
  expect(await banner()).not.toContain('unity gateway smart router');
  await session.clock.advance(0);
  await new Promise(resolve => setTimeout(resolve, 0));
  const calls = [...session.commands];
  release();
  await new Promise(resolve => setTimeout(resolve, 0));
  await appendNativeNotice($, 'Set model to `Sonnet`');
  expect(calls).toEqual([{command:'model', args:MAIN}]);
  expect(session.selected()).toBe(MAIN);
  expect(session.toasts).toEqual([]);
  const shown = await banner();
  expect(shown.split(VALIDATION_FAILED_WARNING).length).toBe(2);
  expect(shown).not.toContain('Reenable');
  expect(logs).toEqual([]);
});

test('automatic retry rejection supplies a machine reason without submitting user feedback', {options:VALIDATION_OPTIONS}, async ($, on) => {
  const logs = captureNotices(on);
  const session = staticCatalogSession($, on, MAIN);
  session.env.ISAAC_SMART_ROUTER_FEEDBACK = '1';
  session.env.ISAAC_LAUNCH_MODE = undefined;
  session.files[VALIDATION_FILE] = JSON.stringify(FAILED_CHECK);
  await $.session.start(START);
  session.chooser.validate = async () => JSON.stringify(FAILED_CHECK);
  session.chooser.disable = async argv => {
    const index = argv.indexOf('--smart-router-feedback');
    return index >= 0 && (argv[index + 1]?.trim().length ?? 0) >= 16 ? undefined : 'A disable reason is required';
  };
  await $.command.run({command:'model', args:'auto'});
  await appendNativeNotice($, 'Set model to `Auto`');
  await new Promise(resolve => setTimeout(resolve, 0));
  await session.clock.advance(0);
  expect(session.selected()).toBe(MAIN);
  expect(session.env.ENABLE_SMART_ROUTING_SUBAGENT_ONLY).toBe('0');
  expect(session.toasts).toEqual([]);
  const off = session.runs.filter(argv => argv.includes('--disable-smart-routing')).at(-1)!;
  expect(off[off.indexOf('--smart-router-feedback') + 1]).toContain('Automatic Smart Router');
  expect(session.runs.some(argv => argv.includes('feedback'))).toBe(false);
  expect(logs).toEqual([]);
});

test('validation rejection during a feedback commit preserves the manual selection and successful off reply', {options:{...VALIDATION_OPTIONS, isaacExecutable:'/isaac/bin/isaac', isaacFeedbackDirectory:'/isaac/feedback'}}, async ($, on) => {
  const logs = captureNotices(on);
  const session = staticCatalogSession($, on, DEFAULT_ALIAS);
  on('session.append', {door:'command'}, async (_engine, e, next) => {
    try {
      return await next(e);
    } catch (error) {
      if (!String(error).includes('no implementation for session.append')) throw error;
      return {message:e.message, uuid:e.uuid};
    }
  });
  captureSteps(on);
  session.env.ISAAC_SMART_ROUTER_FEEDBACK = '1';
  session.env.ISAAC_LAUNCH_MODE = undefined;
  session.chooser.afterCommand = async (model, origin) => {
    if (origin?.kind !== 'plugin' || origin.name !== 'ug-smart-router') return;
    await $.session.append({door:'command', origin:{kind:'plugin',name:'ug-smart-router'}, uuid:'native-confirmation', message:{type:'system',content:[{type:'text',text:`<local-command-stdout>Set model to \`${model}\`</local-command-stdout>`}]}});
  };
  await $.session.start(START);
  await $.command.run({command:'model', args:OTHER});
  await appendNativeNotice($, 'Set model to `Haiku`');
  await session.clock.advance(0);
  await session.clock.advance(0);
  expect(session.selected()).toBe(DEFAULT_ALIAS);
  const form = await $.ui.mount({plugin:'ug-smart-router', surface:'terminal', component:'Pane', requestId:'auto-main', props:{title:'Turn Smart Router off', isFocused:true, bodyColumns:56, placement:'dock', scroll:{offset:0,bodyRows:6}, view:{}}});
  let rejected = false;
  session.chooser.disable = async () => {
    if (rejected) return;
    rejected = true;
    session.files[VALIDATION_FILE] = JSON.stringify(FAILED_CHECK);
    await session.clock.advance(100);
    await new Promise(resolve => setTimeout(resolve, 0));
  };
  await step($, DEFAULT_ALIAS);
  await form.input({key:'reason', text:'The routed model was too slow'});
  await new Promise(resolve => setTimeout(resolve, 0));
  expect(rejected).toBe(true);
  expect(session.selected()).toBe(OTHER);
  expect(session.env.ENABLE_SMART_ROUTING_SUBAGENT_ONLY).toBe('0');
  expect(logs).toContain('Smart Router is off');
  expect(logs.some(message => message.includes('Could not turn Smart Router off'))).toBe(false);
  await form.unmount();
});

for (const explicit of [false, true]) {
  test(`a failed Auto enable recovers on ${explicit ? 'an explicit selection' : 'a supported retry verdict'} without per-step retries`, {options:VALIDATION_OPTIONS}, async ($, on) => {
    on('ui.log', () => ({value:undefined}));
    const session = staticCatalogSession($, on, MAIN);
    captureSteps(on);
    session.files[VALIDATION_FILE] = JSON.stringify(FAILED_CHECK);
    await $.session.start(START);
    let attempts = 0;
    let finish: (value: string) => void = () => {};
    const retry = new Promise<string>(resolve => {finish = resolve;});
    const notified = new Promise<void>(resolve => {session.chooser.toast = resolve;});
    session.chooser.enable = async () => ++attempts === 1 ? 'enable control write failed' : undefined;
    session.chooser.validate = () => retry;
    await $.command.run({command:'model', args:'auto'});
    await appendNativeNotice($, 'Set model to `Auto`');
    await notified;
    await step($, DEFAULT_ALIAS);
    await step($, DEFAULT_ALIAS);
    expect(attempts).toBe(1);
    expect(session.env.ENABLE_SMART_ROUTING_SUBAGENT_ONLY).toBe('0');
    if (explicit) {
      await $.command.run({command:'model', args:'auto'});
      await appendNativeNotice($, 'Kept model as `Auto`');
      await new Promise(resolve => setTimeout(resolve, 0));
    }
    const beforeVerdict = session.env.ENABLE_SMART_ROUTING_SUBAGENT_ONLY;
    finish('{"routing_disabled":false}');
    await session.clock.advance(0);
    await step($, DEFAULT_ALIAS);
    expect(beforeVerdict).toBe(explicit ? '1' : '0');
    expect(session.selected()).toBe(DEFAULT_ALIAS);
    expect(session.env.ENABLE_SMART_ROUTING_SUBAGENT_ONLY).toBe('1');
    expect(attempts).toBe(2);
    expect(session.toasts.length).toBe(1);
    expect(session.runs.filter(argv => argv.includes('auto-validation-mod')).length).toBe(1);
  });
}
