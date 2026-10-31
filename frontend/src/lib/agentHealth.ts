import type { AgentCycleReport, AgentStats } from '../types';
import type { Tone } from '../ui/primitives';

export type AgentHealth = {
  state: 'starting' | 'running' | 'monitoring' | 'stalled';
  label: string;
  tone: Tone;
  ageS: number;
  intervalS: number;
  nextInS: number;
};

const DEFAULT_INTERVAL_S = 6.5;

/** Derive liveness from the last run timestamp and the observed cadence. */
export function agentHealth(
  cycle: AgentCycleReport | null,
  stats: AgentStats | null,
  nowMs: number
): AgentHealth {
  const intervalS = stats?.avg_interval_s || cycle?.interval_s || DEFAULT_INTERVAL_S;
  if (!cycle) {
    return { state: 'starting', label: 'Starting', tone: 'neutral', ageS: 0, intervalS, nextInS: 0 };
  }
  const ageS = Math.max(0, nowMs / 1000 - cycle.ts);
  const nextInS = Math.max(0, intervalS - ageS);
  if (ageS > Math.max(30, intervalS * 4)) {
    return { state: 'stalled', label: 'Stalled', tone: 'down', ageS, intervalS, nextInS: 0 };
  }
  if (!cycle.auto_pilot) {
    return { state: 'monitoring', label: 'Monitoring only', tone: 'warn', ageS, intervalS, nextInS };
  }
  return { state: 'running', label: 'Running', tone: 'up', ageS, intervalS, nextInS };
}

export const RUN_KIND: Record<
  NonNullable<AgentCycleReport['kind']>,
  { label: string; tone: Tone; bar: string }
> = {
  trade: { label: 'Opened trade', tone: 'up', bar: 'bg-up' },
  exit: { label: 'Closed trade', tone: 'warn', bar: 'bg-warn' },
  idle: { label: 'No setup', tone: 'neutral', bar: 'bg-white/[0.16]' },
  capacity: { label: 'At capacity', tone: 'neutral', bar: 'bg-accent/50' },
  paused: { label: 'Paused', tone: 'neutral', bar: 'bg-white/[0.08]' },
  error: { label: 'Error', tone: 'down', bar: 'bg-down' },
};
