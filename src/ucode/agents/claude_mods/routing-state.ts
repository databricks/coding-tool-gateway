import type { EngineInterface } from 'claude-code';
import { SMART_ROUTING_KEY, SUBAGENT_ONLY_KEY } from './constants.ts';

export function isRoutingEnabled(environment: Readonly<Record<string, unknown>>): boolean {
  return environment[SMART_ROUTING_KEY] === '1' || environment[SUBAGENT_ONLY_KEY] === '1';
}

// A rewritten spawn is safe only when the local verdict path is available and server review is off.
export async function canReviewRewrittenSpawn($: EngineInterface): Promise<boolean> {
  try {
    return (await $.env.get('CLAUDE_CODE_AUTO_MODE_SERVER')) !== '1'
      && !await $.env.get('CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC')
      && !await $.env.get('DISABLE_TELEMETRY')
      && !['1', 'true', 'yes', 'on'].includes(`${await $.env.get('DO_NOT_TRACK') ?? ''}`.toLowerCase().trim());
  } catch {
    return false;
  }
}
