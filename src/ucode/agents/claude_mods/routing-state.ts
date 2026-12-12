import { SMART_ROUTING_KEY, SUBAGENT_ONLY_KEY } from './constants.ts';

export function isRoutingEnabled(environment: Readonly<Record<string, unknown>>): boolean {
  return environment[SMART_ROUTING_KEY] === '1' || environment[SUBAGENT_ONLY_KEY] === '1';
}

type ReviewGuard = {
  serverReview: unknown;
  nonessentialTraffic: unknown;
  telemetry: unknown;
  doNotTrack: unknown;
};

// A rewritten spawn is safe only when the local verdict path is available and server review is off.
export function canReviewRewrittenSpawn(guard: ReviewGuard | undefined): boolean {
  if (!guard || !('serverReview' in guard) || !('nonessentialTraffic' in guard)
      || !('telemetry' in guard) || !('doNotTrack' in guard)) return false;
  return guard.serverReview !== '1'
    && !guard.nonessentialTraffic
    && !guard.telemetry
    && !['1', 'true', 'yes', 'on'].includes(`${guard.doNotTrack ?? ''}`.toLowerCase().trim());
}

// Both calls must require the host's permission decider before changing input.
export function hasReviewGate(original: unknown, rewritten: unknown): boolean {
  return original === 'ask' && rewritten === 'ask';
}
