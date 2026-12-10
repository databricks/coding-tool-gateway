export const UG_PLUGIN_NAME = 'ug';
export const UG_SKILL_PREFIX = `${UG_PLUGIN_NAME}:`;
// Omnigent matches SMART_ROUTER_CMDS[0] exactly; keep the bare name first.
export const SMART_ROUTER_CMDS = ['smart-router', `${UG_SKILL_PREFIX}smart-router`];
export const SMART_ROUTER_ORCHESTRATOR_CMDS = ['smart-router-orchestrator', `${UG_SKILL_PREFIX}smart-router-orchestrator`];

export function pluginSkillPath(name: string, directory: string): string | boolean {
  if (!name.startsWith(UG_SKILL_PREFIX)) return true;
  const skill = name.slice(UG_SKILL_PREFIX.length);
  if (!directory || ![SMART_ROUTER_CMDS[0], SMART_ROUTER_ORCHESTRATOR_CMDS[0]].includes(skill)) return false;
  return `${directory}/skills/${skill}/SKILL.md`;
}

export function pluginSkill(name: string, text: string): boolean {
  text = text.replace(/\r\n/g, '\n');
  return !text.includes('\ufffd') && text.startsWith(`---\nname: ${name.slice(UG_SKILL_PREFIX.length)}\n`);
}
