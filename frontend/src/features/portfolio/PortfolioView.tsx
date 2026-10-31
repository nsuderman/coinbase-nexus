import React, { useMemo, useState } from 'react';
import { Database, RotateCcw } from 'lucide-react';
import type { Nexus } from '../../hooks/useNexus';
import { cn } from '../../lib/cn';
import { clockTime, formatPct, formatPrice, formatUsd } from '../../lib/format';
import { Badge, Button, Empty, Panel, Segmented, Stat } from '../../ui/primitives';
import { AreaChart, Ring, SplitBar } from '../../ui/charts';
import { PositionsTable } from '../trade/PositionsTable';

type LedgerFilter = 'ALL' | 'CLOSED' | 'OPEN';

const PnlBars: React.FC<{ rows: { label: string; value: number; sub?: string }[] }> = ({ rows }) => {
  const max = Math.max(1, ...rows.map((r) => Math.abs(r.value)));
  if (!rows.length) return <Empty title="No closed trades yet" />;
  return (
    <div className="space-y-2.5">
      {rows.map((r) => (
        <div key={r.label} className="grid grid-cols-[minmax(0,140px)_1fr_80px] items-center gap-3">
          <div className="min-w-0">
            <div className="truncate text-xs text-fg">{r.label}</div>
            {r.sub && <div className="truncate text-2xs text-fg-4">{r.sub}</div>}
          </div>
          <div className="relative h-4">
            <div className="absolute inset-y-0 left-1/2 w-px bg-line-strong" />
            <div
              className={cn(
                'absolute inset-y-0.5 rounded-sm transition-all duration-500',
                r.value >= 0 ? 'left-1/2 bg-up/70' : 'right-1/2 bg-down/70'
              )}
              style={{ width: `${(Math.abs(r.value) / max) * 50}%` }}
            />
          </div>
          <span className={cn('num text-right text-xs font-medium', r.value >= 0 ? 'text-up' : 'text-down')}>
            {formatUsd(r.value, { sign: true })}
          </span>
        </div>
      ))}
    </div>
  );
};

export const PortfolioView: React.FC<{ nexus: Nexus }> = ({ nexus }) => {
  const p = nexus.portfolio;
  const [filter, setFilter] = useState<LedgerFilter>('ALL');
  const a = p?.analytics;

  const equityPoints = useMemo(
    () => nexus.equityHistory.map((e) => ({ t: Number(e.ts), v: Number(e.total_equity) })),
    [nexus.equityHistory]
  );

  const ledger = nexus.trades.filter((t) =>
    filter === 'CLOSED' ? t.action.startsWith('CLOSE') : filter === 'OPEN' ? t.action.startsWith('OPEN') : true
  );

  if (!p) return <Empty title="Loading portfolio…" />;

  const net = p.realized_pnl + p.unrealized_pnl;
  const utilization = Math.min(100, p.margin_utilization_pct);

  return (
    <div className="space-y-4">
      <section className="grid grid-cols-2 gap-px overflow-hidden rounded-lg border border-line bg-line md:grid-cols-3 xl:grid-cols-6 [&>*]:bg-panel [&>*]:p-4">
        <Stat label="Equity" value={formatUsd(p.total_equity)} sub={`Start ${formatUsd(p.initial_capital, { decimals: 0 })}`} />
        <Stat
          label="Total return"
          value={formatPct(p.total_return_pct)}
          tone={p.total_return_pct > 0 ? 'up' : p.total_return_pct < 0 ? 'down' : 'neutral'}
          sub={formatUsd(p.total_return_usd, { sign: true })}
        />
        <Stat
          label="Net PnL"
          value={formatUsd(net, { sign: true })}
          tone={net > 0 ? 'up' : net < 0 ? 'down' : 'neutral'}
          sub={`Realized ${formatUsd(p.realized_pnl, { sign: true })}`}
        />
        <div className="flex items-center gap-3">
          <Ring value={p.win_rate_pct} tone="up" size={44}>
            <span className="num text-2xs font-semibold">{p.win_rate_pct.toFixed(0)}%</span>
          </Ring>
          <Stat label="Win rate" value={`${p.win_count}W · ${p.loss_count}L`} sub={`Profit factor ${a?.profit_factor ?? 0}`} />
        </div>
        <Stat
          label="Expectancy"
          value={formatUsd(a?.expectancy_usd ?? 0, { sign: true })}
          sub={`Avg win ${formatUsd(a?.avg_win_usd ?? 0)} · loss ${formatUsd(a?.avg_loss_usd ?? 0)}`}
        />
        <Stat label="Fees paid" value={formatUsd(p.total_fees)} sub={`Max drawdown ${p.max_drawdown_pct.toFixed(2)}%`} />
      </section>

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <Panel
          className="xl:col-span-8"
          title="Equity curve"
          description="Sampled every autonomous cycle"
          actions={
            <Badge tone={p.total_return_pct >= 0 ? 'up' : 'down'}>{formatPct(p.total_return_pct)}</Badge>
          }
        >
          <AreaChart
            points={equityPoints}
            baseline={p.initial_capital}
            height={260}
            formatY={(v) => formatUsd(v, { compact: true, decimals: 1 }).replace('$', '')}
            formatX={(t) => new Date(t * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false })}
          />
        </Panel>

        <Panel className="xl:col-span-4" title="Risk & exposure" bodyClassName="space-y-5">
          <div>
            <div className="flex items-center justify-between text-xs">
              <span className="text-fg-2">Long vs short</span>
              <span className="num text-fg-3">
                Net {formatUsd(p.net_exposure_usd, { sign: true, compact: true })}
              </span>
            </div>
            <SplitBar left={p.long_notional} right={p.short_notional} className="mt-2 h-2" />
            <div className="num mt-1.5 flex justify-between text-2xs">
              <span className="text-up">{formatUsd(p.long_notional, { decimals: 0 })} long</span>
              <span className="text-down">{formatUsd(p.short_notional, { decimals: 0 })} short</span>
            </div>
          </div>
          <div>
            <div className="flex items-center justify-between text-xs">
              <span className="text-fg-2">Margin utilisation</span>
              <span className="num text-fg">{utilization.toFixed(1)}%</span>
            </div>
            <div className="mt-2 h-2 overflow-hidden rounded-full bg-white/[0.06]">
              <div
                className={cn('h-full rounded-full transition-all', utilization > 60 ? 'bg-warn' : 'bg-accent')}
                style={{ width: `${utilization}%` }}
              />
            </div>
            <div className="num mt-1.5 flex justify-between text-2xs text-fg-3">
              <span>{formatUsd(p.margin_used, { decimals: 0 })} used</span>
              <span>{formatUsd(p.available_cash, { decimals: 0 })} free</span>
            </div>
          </div>
          <div className="grid grid-cols-2 gap-3 border-t border-line pt-4">
            <Stat label="Open positions" value={p.open_positions_count} />
            <Stat label="Gross notional" value={formatUsd(p.gross_notional, { compact: true, decimals: 0 })} />
          </div>
        </Panel>

        <Panel className="xl:col-span-6" title="PnL by strategy">
          <PnlBars
            rows={(a?.by_strategy ?? [])
              .filter((s) => s.closed > 0)
              .sort((x, y) => y.net_pnl - x.net_pnl)
              .map((s) => ({
                label: s.strategy_id.replace(/_/g, ' ').toLowerCase(),
                value: s.net_pnl,
                sub: `${s.wins}W · ${s.losses}L · fees ${formatUsd(s.fees_usd)}`,
              }))}
          />
        </Panel>

        <Panel className="xl:col-span-6" title="PnL by market">
          <PnlBars
            rows={(a?.by_product ?? [])
              .filter((s) => s.closed > 0)
              .map((s) => ({
                label: s.display_name,
                value: s.net_pnl,
                sub: `${s.wins}/${s.closed} wins · fees ${formatUsd(s.fees_usd)}`,
              }))}
          />
        </Panel>
      </div>

      <PositionsTable nexus={nexus} />

      <Panel
        title="Trade ledger"
        description={
          <span className="inline-flex items-center gap-1">
            <Database className="h-3 w-3" /> {a?.total_executions ?? nexus.trades.length} fills stored in SQLite
          </span>
        }
        actions={
          <>
            <Segmented<LedgerFilter>
              value={filter}
              onChange={setFilter}
              options={[
                { value: 'ALL', label: 'All' },
                { value: 'CLOSED', label: 'Closes' },
                { value: 'OPEN', label: 'Entries' },
              ]}
            />
            <Button size="sm" variant="ghost" onClick={nexus.resetPortfolio} title="Reset paper account">
              <RotateCcw />
              Reset
            </Button>
          </>
        }
        flush
      >
        {!ledger.length ? (
          <div className="p-4">
            <Empty title="No fills yet" />
          </div>
        ) : (
          <div className="max-h-[440px] overflow-auto">
            <table className="w-full min-w-[880px] text-left text-xs">
              <thead className="sticky top-0 bg-panel text-2xs text-fg-3">
                <tr className="border-b border-line">
                  <th className="px-4 py-2 font-medium">Time</th>
                  <th className="px-3 py-2 font-medium">Action</th>
                  <th className="px-3 py-2 font-medium">Market</th>
                  <th className="px-3 py-2 text-right font-medium">Price</th>
                  <th className="px-3 py-2 text-right font-medium">Notional</th>
                  <th className="px-3 py-2 text-right font-medium">Fee</th>
                  <th className="px-3 py-2 text-right font-medium">Realized</th>
                  <th className="px-4 py-2 font-medium">Strategy · rationale</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {ledger.map((t) => {
                  const isClose = t.action.startsWith('CLOSE');
                  const long = t.position_side === 'LONG';
                  return (
                    <tr key={t.id} className="hover:bg-white/[0.02]">
                      <td className="num px-4 py-2 text-fg-3">{clockTime(t.created_at)}</td>
                      <td className="px-3 py-2">
                        <Badge tone={isClose ? 'neutral' : long ? 'up' : 'down'}>
                          {isClose ? 'Close' : 'Open'} {long ? 'long' : 'short'}
                        </Badge>
                      </td>
                      <td className="px-3 py-2 text-fg">{t.display_name}</td>
                      <td className="num px-3 py-2 text-right text-fg-2">{formatPrice(t.price)}</td>
                      <td className="num px-3 py-2 text-right text-fg-2">
                        {formatUsd(t.notional_usd, { decimals: 0 })} <span className="text-fg-4">{t.leverage}x</span>
                      </td>
                      <td className="num px-3 py-2 text-right text-fg-3">{formatUsd(t.fee_usd)}</td>
                      <td
                        className={cn(
                          'num px-3 py-2 text-right font-medium',
                          !isClose ? 'text-fg-4' : t.realized_pnl >= 0 ? 'text-up' : 'text-down'
                        )}
                      >
                        {isClose ? formatUsd(t.realized_pnl, { sign: true }) : '—'}
                      </td>
                      <td className="max-w-[360px] px-4 py-2">
                        <span className="text-fg-2">{t.strategy_id.replace(/_/g, ' ').toLowerCase()}</span>
                        <span className="text-fg-4"> · </span>
                        <span className="text-fg-3" title={t.rationale}>
                          {t.rationale.length > 90 ? `${t.rationale.slice(0, 90)}…` : t.rationale}
                        </span>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Panel>
    </div>
  );
};
