import React from 'react';
import type { Nexus } from '../../hooks/useNexus';
import { useNow } from '../../hooks/useNow';
import { formatPct, formatUsd, timeAgo } from '../../lib/format';
import { Ring, Sparkline, SplitBar } from '../../ui/charts';
import { Stat } from '../../ui/primitives';

export const KpiStrip: React.FC<{ nexus: Nexus }> = ({ nexus }) => {
  const now = useNow(5000);
  const p = nexus.portfolio;
  const initCap = Number(p?.initial_capital || 10000);
  const equity = nexus.equityHistory
    .map((e) => Number(e.total_equity))
    .filter((v) => Math.abs(v - initCap) < initCap * 0.85)
    .slice(-120);
  const net = p ? p.total_return_usd : 0;
  const gross = p?.gross_pnl ?? net + (p?.total_fees ?? 0);
  const last = nexus.decisions[0];

  return (
    <section className="grid grid-cols-2 gap-px overflow-hidden rounded-lg border border-line bg-line md:grid-cols-3 xl:grid-cols-6 [&>*]:bg-panel [&>*]:p-4">
      <Stat
        label="Equity"
        value={p ? formatUsd(p.total_equity) : '—'}
        sub={p ? `${formatPct(p.total_return_pct)} (${formatUsd(p.total_return_usd, { sign: true })})` : undefined}
      >
        <div className="mt-2">
          <Sparkline
            values={equity.length ? equity : [p?.total_equity ?? 0]}
            tone={(p?.total_return_pct ?? 0) >= 0 ? 'up' : 'down'}
            height={22}
            baseline={p?.initial_capital}
          />
        </div>
      </Stat>

      <Stat
        label="Net PnL (after fees)"
        value={formatUsd(net, { sign: true })}
        tone={net > 0 ? 'up' : net < 0 ? 'down' : 'neutral'}
        sub={
          p
            ? `Gross ${formatUsd(gross, { sign: true })} · Fees −${formatUsd(p.total_fees)}`
            : undefined
        }
      />

      <Stat
        label="Exposure"
        value={p ? formatUsd(p.gross_notional, { compact: true, decimals: 0 }) : '—'}
        sub={
          p
            ? `Long ${formatUsd(p.long_notional, { compact: true, decimals: 0 })} · Short ${formatUsd(p.short_notional, { compact: true, decimals: 0 })}`
            : undefined
        }
      >
        <SplitBar left={p?.long_notional ?? 0} right={p?.short_notional ?? 0} className="mt-2" />
      </Stat>

      <div className="flex items-center gap-3">
        <Ring value={p?.win_rate_pct ?? 0} tone="up" size={44}>
          <span className="num text-2xs font-semibold text-fg">{(p?.win_rate_pct ?? 0).toFixed(0)}%</span>
        </Ring>
        <Stat
          label="Win rate"
          value={`${p?.win_count ?? 0}W · ${p?.loss_count ?? 0}L`}
          sub={`PF ${p?.analytics?.profit_factor ?? 0} · ${p?.open_positions_count ?? 0} open`}
        />
      </div>

      <Stat
        label="Agent decisions"
        value={nexus.decisions.length}
        sub={
          last
            ? `${last.action} ${last.product_id.split('-')[0]} · ${timeAgo(last.created_at, now)}`
            : 'No decisions yet'
        }
      />

      <Stat
        label="DGX Spark"
        value={`${(nexus.spark?.tokens_per_sec ?? 0).toFixed(0)} tok/s`}
        sub={
          nexus.spark
            ? `${(nexus.spark.last_latency_ms / 1000).toFixed(1)}s latency · ${nexus.spark.gpu_temp_c.toFixed(0)}°C`
            : undefined
        }
      />
    </section>
  );
};
