import React from 'react';
import type { Nexus } from '../../hooks/useNexus';
import type { CandidateStatus } from '../../types';
import { useNow } from '../../hooks/useNow';
import { cn } from '../../lib/cn';
import { timeAgo } from '../../lib/format';
import { Badge, Empty, Panel, type Tone } from '../../ui/primitives';
import { ConvictionBar } from '../../ui/charts';
import { CoinMark } from '../../shell/MarketSwitcher';

export const CANDIDATE_STATUS: Record<CandidateStatus, { label: string; tone: Tone }> = {
  EXECUTED: { label: 'Executed', tone: 'up' },
  ELIGIBLE: { label: 'Eligible', tone: 'accent' },
  BELOW_THRESHOLD: { label: 'Below gate', tone: 'neutral' },
  LOW_LIQUIDITY: { label: 'Wide spread / thin', tone: 'neutral' },
  REGIME_CHOP: { label: 'HMM Chop · blocked', tone: 'neutral' },
  REGIME_MISMATCH: { label: 'HMM counter-trend', tone: 'neutral' },
  COOLDOWN: { label: 'Cooldown', tone: 'neutral' },
  IN_POSITION: { label: 'Holding', tone: 'accent' },
  STRATEGY_OFF: { label: 'Strategy off', tone: 'neutral' },
  SPOT_NO_SHORT: { label: 'Spot · can’t short', tone: 'neutral' },
  SPOT_DISABLED: { label: 'Spot disabled', tone: 'neutral' },
  PAUSED: { label: 'Paused', tone: 'warn' },
  CAPACITY: { label: 'At capacity', tone: 'warn' },
  REJECTED: { label: 'Rejected', tone: 'down' },
  NO_PRICE: { label: 'No price', tone: 'neutral' },
};

export const DecisionFunnel: React.FC<{ nexus: Nexus; onOpenMarket?: (pid: string) => void }> = ({
  nexus,
  onOpenMarket,
}) => {
  const now = useNow(1000);
  const c = nexus.cycle;
  const universe = c?.universe || nexus.scanner.length || 0;
  const reg = nexus.regime;
  const hmmState: 'BULL' | 'CHOP' | 'BEAR' = reg?.hmm_regime || 'CHOP';
  const probs = reg?.hmm_probs || { bull: 0.25, chop: 0.5, bear: 0.25 };
  const pBull = Math.round((probs.bull ?? 0.25) * 100);
  const pChop = Math.round((probs.chop ?? 0.5) * 100);
  const pBear = Math.max(0, 100 - pBull - pChop);

  const steps = c
    ? [
        { label: 'Markets scanned', value: universe, bar: 'bg-white/[0.14]' },
        { label: `Conviction ≥ ${c.min_conviction}`, value: c.passed_conviction, bar: 'bg-accent/55' },
        { label: 'Pass risk filters', value: c.eligible, bar: 'bg-accent' },
        { label: 'Executed this cycle', value: c.executed, bar: 'bg-up' },
      ]
    : [];

  return (
    <Panel
      title="Decision funnel"
      description="Why the agent is or isn’t trading"
      actions={
        c ? (
          <span className="num text-2xs text-fg-3">
            #{c.cycle} · {timeAgo(c.ts, now)}
          </span>
        ) : null
      }
    >
      {!c ? (
        <Empty title="Waiting for the first autonomous cycle" hint="Cycles run every ~5 seconds." />
      ) : (
        <div className="space-y-4">
          <div className="rounded-md border border-line bg-bg/60 p-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2 text-2xs">
              <div className="flex items-center gap-1.5">
                <span className="font-medium text-fg-2">1h HMM Regime (15m Entry):</span>
                <Badge tone={hmmState === 'BULL' ? 'up' : hmmState === 'BEAR' ? 'down' : 'warn'}>
                  {hmmState === 'BULL'
                    ? 'BULL · Longs only'
                    : hmmState === 'BEAR'
                    ? 'BEAR · Shorts only'
                    : 'SIDEWAYS CHOP · No new trades'}
                </Badge>
              </div>
              <span className="num text-fg-3">
                ER {(reg?.efficiency_ratio ?? 0.2).toFixed(2)} · Bull {reg?.bullish_count ?? 0} / Chop {reg?.neutral_count ?? 0} / Bear {reg?.bearish_count ?? 0}
              </span>
            </div>
            <div className="mt-2 flex h-2 w-full overflow-hidden rounded-sm bg-white/[0.04]">
              <div className="bg-up transition-all duration-500" style={{ width: `${pBull}%` }} title={`P(Bull) = ${pBull}%`} />
              <div className="bg-warn/60 transition-all duration-500" style={{ width: `${pChop}%` }} title={`P(Chop) = ${pChop}%`} />
              <div className="bg-down transition-all duration-500" style={{ width: `${pBear}%` }} title={`P(Bear) = ${pBear}%`} />
            </div>
            <div className="mt-1 flex justify-between text-2xs text-fg-3 num">
              <span className="text-up">P(Bull) {pBull}%</span>
              <span className="text-warn">P(Chop) {pChop}%</span>
              <span className="text-down">P(Bear) {pBear}%</span>
            </div>
          </div>

          <div className="space-y-2">
            {steps.map((s) => (
              <div key={s.label} className="grid grid-cols-[116px_1fr_28px] items-center gap-2.5 sm:grid-cols-[132px_1fr_28px] sm:gap-3">
                <span className="truncate text-xs text-fg-2">{s.label}</span>
                <div className="h-5 rounded-sm bg-white/[0.03]">
                  <div
                    className={cn('h-full rounded-sm transition-[width] duration-700', s.bar)}
                    style={{ width: `${universe ? Math.max(s.value ? 3 : 0, (s.value / universe) * 100) : 0}%` }}
                  />
                </div>
                <span className="num text-right text-sm font-medium text-fg">{s.value}</span>
              </div>
            ))}
          </div>

          <div className="rounded-md bg-white/[0.025] px-3 py-2 text-xs leading-relaxed text-fg-2">
            {c.outcome}
            {c.spark && (
              <div className="mt-1 text-fg-3">
                Spark’s last call:{' '}
                <span
                  className={
                    c.spark.action === 'LONG'
                      ? 'text-up'
                      : c.spark.action === 'SHORT'
                      ? 'text-down'
                      : 'text-fg-2'
                  }
                >
                  {c.spark.action} {c.spark.product_id}
                </span>{' '}
                at {c.spark.conviction.toFixed(0)}% — {c.spark.status.replace(/_/g, ' ').toLowerCase()}
              </div>
            )}
          </div>

          <div>
            <div className="mb-1.5 grid grid-cols-[minmax(0,1.15fr)_40px_minmax(0,1fr)_auto] gap-2 text-2xs text-fg-3 sm:grid-cols-[minmax(0,1fr)_52px_minmax(0,1fr)_96px] sm:gap-3">
              <span>Top candidates</span>
              <span>Side</span>
              <span>Conviction vs gate</span>
              <span className="text-right">Status</span>
            </div>
            <div className="divide-y divide-line">
              {c.candidates.slice(0, 6).map((cand) => {
                const st = CANDIDATE_STATUS[cand.status] ?? { label: cand.status, tone: 'neutral' as Tone };
                const root = cand.display_name.split(' ')[0];
                return (
                  <button
                    key={cand.product_id}
                    type="button"
                    onClick={() => (onOpenMarket ? onOpenMarket(cand.product_id) : nexus.selectProduct(cand.product_id))}
                    className="grid w-full grid-cols-[minmax(0,1.15fr)_40px_minmax(0,1fr)_auto] items-center gap-2 py-2 text-left transition-colors hover:bg-white/[0.02] sm:grid-cols-[minmax(0,1fr)_52px_minmax(0,1fr)_96px] sm:gap-3"
                  >
                    <span className="flex min-w-0 items-center gap-2">
                      <CoinMark symbol={root} size={18} />
                      <span className="truncate text-sm text-fg">{cand.display_name}</span>
                    </span>
                    <span className={cn('text-xs font-medium', cand.side === 'LONG' ? 'text-up' : 'text-down')}>
                      {cand.side === 'LONG' ? 'Long' : 'Short'}
                    </span>
                    <span className="flex items-center gap-2">
                      <ConvictionBar
                        value={cand.conviction}
                        threshold={c.min_conviction}
                        tone={cand.conviction >= c.min_conviction ? (cand.side === 'LONG' ? 'up' : 'down') : 'neutral'}
                      />
                      <span className="num w-6 shrink-0 text-right text-xs text-fg-2">
                        {cand.conviction.toFixed(0)}
                      </span>
                    </span>
                    <span className="flex justify-end">
                      <Badge tone={st.tone}>{st.label}</Badge>
                    </span>
                  </button>
                );
              })}
            </div>
          </div>
        </div>
      )}
    </Panel>
  );
};
