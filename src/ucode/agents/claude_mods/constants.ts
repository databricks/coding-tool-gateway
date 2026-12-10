import type { EngineInterface } from 'claude-code';

export const RECIPE_FIELD = 'smart_router_recipe_name';
export const DISABLED_RECIPE = 'DISABLED';
// Matches `routing.ROUTER_NAME` in Python: the recipe when a launch carried none of its own.
export const DEFAULT_RECIPE = 'stable';
export const CLI_MODULE = 'ucode.cli';
export const CLI_AGENT = 'claude';
export const UG_SKILL_PREFIX = 'ug:';
// Omnigent matches the bare smart-router command name exactly.
export const SMART_ROUTER_CMDS = ['smart-router', `${UG_SKILL_PREFIX}smart-router`];
export const SMART_ROUTER_ORCHESTRATOR_CMDS = ['smart-router-orchestrator', `${UG_SKILL_PREFIX}smart-router-orchestrator`];

export async function ownedCommand($: EngineInterface, name: string, directory: string): Promise<boolean> {
  if (!name.startsWith(UG_SKILL_PREFIX)) return true;
  const skill = name.slice(UG_SKILL_PREFIX.length);
  if (!directory || ![SMART_ROUTER_CMDS[0], SMART_ROUTER_ORCHESTRATOR_CMDS[0]].includes(skill)) return false;
  const path = `${directory}/${skill}.md`;
  try {
    const stat = await $.fs.stat(path);
    if (stat.kind !== 'file' || stat.isLink) return false;
    const text = (await $.fs.read(path)).replace(/\r\n/g, '\n');
    if (text.includes('\ufffd')) return false;
    const description = skill === SMART_ROUTER_CMDS[0] ? 'Control Unity Gateway Smart Router' : 'Use Unity Gateway Smart Router Orchestrator';
    const legacy = `---\ndescription: ${description}\n---\nUse the ${skill} skill with these arguments: $ARGUMENTS.\n`;
    return text.startsWith(`---\nug-owner: ${skill}\n`) || text === legacy;
  } catch { return false; }
}
export const ENABLE_ROUTING_FLAG = '--enable-smart-routing';
export const DISABLE_ROUTING_FLAG = '--disable-smart-routing';
// Omnigent matches the "Smart Router is on" and "Smart Router is off" replies exactly; update Omnigent if either changes.
export const SMART_ROUTER_ON_REPLY = 'Smart Router is on';
export const SMART_ROUTER_OFF_REPLY = 'Smart Router is off';
// Omnigent matches this warning exactly; update Omnigent if it changes.
export const UNSUPPORTED_MODEL_LIST_WARNING = "⚠ smart routing unsupported";
export const VALIDATION_FAILED_WARNING = "⚠ Smart Router couldn't validate this session's model list";
// Matches `route_validation.TIMED_OUT_FAILURE_REASON` in Python.
export const VALIDATION_TIMED_OUT_REASON = "Smart Router didn't respond in time";
export const LOGS_DETAILS_HINT = '(/smart-router logs for details)';
export const UNSUPPORTED_ROUTER_STATE = `ERROR ${LOGS_DETAILS_HINT}`;
export const OMNI_LAUNCH_MODE = 'omni';
export const SMART_ROUTING_KEY = 'ENABLE_SMART_ROUTING_V2';
export const SUBAGENT_ONLY_KEY = 'ENABLE_SMART_ROUTING_SUBAGENT_ONLY';
export const TRUE_ENV_VALUES: readonly string[] = ['1', 'true', 'yes', 'on'];

export function envBool(value: string | undefined): boolean {
  return TRUE_ENV_VALUES.includes((value ?? '').trim().toLowerCase());
}

export const MODEL_SET_PREFIX = '<local-command-stdout>Set model to ';
export const MODEL_KEPT_PREFIX = '<local-command-stdout>Kept model';
