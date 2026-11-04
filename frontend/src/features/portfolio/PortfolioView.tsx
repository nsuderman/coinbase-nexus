import React, { useEffect, useMemo, useState } from 'react';
import { Database, RotateCcw, Trophy } from 'lucide-react';
import type { Nexus } from '../../hooks/useNexus';
import { cn } from '../../lib/cn';
import { clockTime, formatPct, formatPrice, formatUsd } from '../../lib/format';
import { Badge, Button, Empty, Panel, Segmented, Stat } from '../../ui/primitives';
import { AreaChart, Ring, SplitBar } from '../../ui/charts';
import { PositionsTable } from '../trade/PositionsTable';

type LedgerFilter = 'ALL' | 'CLOSED' | 'OPEN';
type EquityWindow = '15m' | '1h' | '4h' | '24h' | '7d' | 'all';

const WINDOW_SEC: Record<EquityWindow, number | null> = {
  '15m': 900,
  '1h': 3600,
  '4h': 14400,
  '24h': 86400,
  '7d': 604800,
  all: null,
};

const PnlBars: React.FC<{
  rows: { label: string; value: number; gross?: number; fees?: number; sub?: string; productId?: string }[];
  onSelectProduct?: (pid: string) => void;
}> = ({ rows, onSelectProduct }) => {
  const max = Math.max(1, ...rows.map((r) => Math.max(Math.abs(r.value), Math.abs(r.gross ?? 0), r.fees ?? 0)));
  if (!rows.length) return <Empty title="No closed trades yet" />;
  return (
    <div className="space-y-2.5">
      {rows.map((r) => (
        <div
          key={r.label}
          onClick={r.productId && onSelectProduct ? () => onSelectProduct(r.productId!) : undefined}
          className={cn(
            'grid grid-cols-[minmax(0,130px)_1fr_auto] items-center gap-3',
            r.productId && onSelectProduct && 'cursor-pointer rounded px-1.5 py-0.5 transition-colors hover:bg-white/[0.03]'
          )}
        >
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
          <div className="num text-right text-xs">
            <span className={cn('font-medium', r.value >= 0 ? 'text-up' : 'text-down')}>
              {formatUsd(r.value, { sign: true })}
            </span>
            {r.gross !== undefined && (
              <div className="text-[10px] text-fg-4">
                gross {formatUsd(r.gross, { sign: true })}
              </div>
            )}
          </div>
        </div>
      ))}
    </div>
  );
};

const FeeBridge: React.FC<{ nexus: Nexus }> = ({ nexus }) => {
  const p = nexus.portfolio;
  if (!p) return null;
  const a = p.analytics;
  const net = p.total_return_usd;
  const totalFees = p.total_fees;
  const grossRealized = p.gross_realized_pnl ?? p.realized_pnl + (p.closed_fees ?? totalFees);
  const grossUnrealized = p.gross_unrealized_pnl ?? p.unrealized_pnl + (p.open_entry_fees ?? 0);
  const grossTotal = p.gross_pnl ?? grossRealized + grossUnrealized;
  const entryFees = a?.entry_fees_usd ?? p.open_entry_fees ?? totalFees / 2;
  const exitFees = a?.exit_fees_usd ?? Math.max(0, totalFees - entryFees);

  const scale = Math.max(
    1,
    Math.abs(grossRealized),
    Math.abs(grossUnrealized),
    Math.abs(grossTotal),
    totalFees,
    Math.abs(net)
  );

  const steps: {
    label: string;
    detail: string;
    value: number;
    tone: 'up' | 'down' | 'warn' | 'neutral';
  }[] = [
    {
      label: 'Closed price PnL (before fees)',
      detail: `${a?.closed_trades_count ?? p.win_count + p.loss_count} closed trades`,
      value: grossRealized,
      tone: grossRealized >= 0 ? 'up' : 'down',
    },
    {
      label: 'Open mark-to-market (before fees)',
      detail: `${p.open_positions_count} open positions`,
      value: grossUnrealized,
      tone: grossUnrealized >= 0 ? 'up' : 'down',
    },
    {
      label: 'Total Gross PnL (price gains)',
      detail: 'Pure trading alpha before exchange fees',
      value: grossTotal,
      tone: grossTotal >= 0 ? 'up' : 'down',
    },
    {
      label: 'Coinbase entry fees (4–6 bps/leg)',
      detail: `${a?.open_trades_count ?? 0} opens · avg ${formatUsd(a?.avg_fee_per_fill_usd ?? 1)}/fill`,
      value: -entryFees,
      tone: 'warn',
    },
    {
      label: 'Coinbase exit fees (4–6 bps/leg)',
      detail: `${a?.closed_trades_count ?? 0} closes`,
      value: -exitFees,
      tone: 'warn',
    },
    {
      label: 'Net PnL / Total return',
      detail: `${formatUsd(p.initial_capital, { decimals: 0 })} + (${formatUsd(grossTotal, { sign: true })} − ${formatUsd(totalFees)}) = ${formatUsd(p.total_equity)}`,
      value: net,
      tone: net >= 0 ? 'up' : 'down',
    },
  ];

  return (
    <Panel
      title="PnL & fee bridge"
      description="How gross price gains and Coinbase taker fees add up to your exact equity"
      actions={
        <Badge tone={grossTotal >= 0 ? 'up' : 'neutral'}>
          Gross {formatUsd(grossTotal, { sign: true })} − Fees {formatUsd(totalFees)} = Net {formatUsd(net, { sign: true })}
        </Badge>
      }
    >
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        <div className="space-y-2.5 lg:col-span-8">
          {steps.map((s, idx) => {
            const pct = Math.min(100, (Math.abs(s.value) / scale) * 50);
            const isTotal = idx === 2 || idx === 5;
            return (
              <div
                key={s.label}
                className={cn(
                  'grid grid-cols-[minmax(0,1.2fr)_minmax(80px,1fr)_88px] items-center gap-3 rounded-md px-2.5 py-1.5',
                  isTotal ? 'bg-white/[0.03] font-medium' : ''
                )}
              >
                <div className="min-w-0">
                  <div className="truncate text-xs text-fg">{s.label}</div>
                  <div className="truncate text-2xs text-fg-3">{s.detail}</div>
                </div>
                <div className="relative h-4">
                  <div className="absolute inset-y-0 left-1/2 w-px bg-line-strong" />
                  <div
                    className={cn(
                      'absolute inset-y-0.5 rounded-sm transition-all duration-500',
                      s.tone === 'up'
                        ? 'left-1/2 bg-up/75'
                        : s.tone === 'warn'
                        ? 'right-1/2 bg-warn/75'
                        : 'right-1/2 bg-down/75'
                    )}
                    style={{ width: `${Math.max(1.5, pct)}%` }}
                  />
                </div>
                <span
                  className={cn(
                    'num text-right text-xs font-semibold',
                    s.tone === 'up' ? 'text-up' : s.tone === 'warn' ? 'text-warn' : 'text-down'
                  )}
                >
                  {formatUsd(s.value, { sign: true })}
                </span>
              </div>
            );
          })}
        </div>

        <div className="flex flex-col justify-between rounded-md border border-line bg-canvas p-3.5 lg:col-span-4">
          <div className="space-y-3">
            <div className="label">Fee breakdown</div>
            <div className="grid grid-cols-2 gap-2">
              <div className="rounded bg-panel p-2.5">
                <div className="text-2xs text-fg-3">Entry fees</div>
                <div className="num mt-0.5 text-sm font-semibold text-warn">
                  −{formatUsd(entryFees)}
                </div>
                <div className="text-[10px] text-fg-4">
                  {formatUsd(p.open_entry_fees ?? 0)} on open positions
                </div>
              </div>
              <div className="rounded bg-panel p-2.5">
                <div className="text-2xs text-fg-3">Exit fees</div>
                <div className="num mt-0.5 text-sm font-semibold text-warn">
                  −{formatUsd(exitFees)}
                </div>
                <div className="text-[10px] text-fg-4">
                  {a?.closed_trades_count ?? 0} closed legs
                </div>
              </div>
            </div>
            <div>
              <div className="flex items-center justify-between text-2xs text-fg-3">
                <span>Entry vs exit fee split</span>
                <span className="num">{formatUsd(totalFees)} total</span>
              </div>
              <SplitBar
                left={entryFees}
                right={exitFees}
                leftTone="warn"
                rightTone="accent"
                className="mt-1.5 h-2"
              />
              <div className="num mt-1 flex justify-between text-[10px] text-fg-4">
                <span>Entry ({totalFees > 0 ? ((entryFees / totalFees) * 100).toFixed(0) : 50}%)</span>
                <span>Exit ({totalFees > 0 ? ((exitFees / totalFees) * 100).toFixed(0) : 50}%)</span>
              </div>
            </div>
          </div>
          <div className="mt-3 border-t border-line pt-2.5 text-2xs leading-relaxed text-fg-3">
            Perpetuals pay <span className="num text-fg-2">4 bps (0.04%)</span> per leg (<span className="num text-fg-2">~$1.00</span> on a $2,500 order, <span className="num text-fg-2">~$2.00</span> round-trip). Spot pays <span className="num text-fg-2">6 bps (0.06%)</span> per leg.
          </div>
        </div>
      </div>
    </Panel>
  );
};

export const PortfolioView: React.FC<{ nexus: Nexus; onOpenMarket?: (pid: string) => void }> = ({
  nexus,
  onOpenMarket,
}) => {
  const p = nexus.portfolio;
  const [filter, setFilter] = useState<LedgerFilter>('ALL');
  const [eqWindow, setEqWindow] = useState<EquityWindow>('all');
  const [windowPoints, setWindowPoints] = useState<{ ts: number; total_equity: number }[] | null>(null);
  const a = p?.analytics;

  const firstHistTs = nexus.equityHistory[0]?.ts ?? 0;
  useEffect(() => {
    let cancelled = false;
    fetch(`/api/portfolio/equity?window=${eqWindow}&limit=400`, { credentials: 'include' })
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => {
        if (!cancelled && data && Array.isArray(data.points)) {
          setWindowPoints(data.points);
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [eqWindow, p?.initial_capital, p?.realized_pnl, nexus.trades.length, firstHistTs]);

  const equityPoints = useMemo(() => {
    const initCap = Number(p?.initial_capital || 10000);
    const base = (windowPoints && windowPoints.length ? windowPoints : nexus.equityHistory).filter(
      (e) => Math.abs(Number(e.total_equity) - initCap) < initCap * 0.25
    );
    const lastBaseTs = base.length ? Number(base[base.length - 1].ts) : 0;
    const liveTail = nexus.equityHistory.filter(
      (e) => Number(e.ts) > lastBaseTs && Math.abs(Number(e.total_equity) - initCap) < initCap * 0.25
    );
    const merged = [...base, ...liveTail];
    const wSec = WINDOW_SEC[eqWindow];
    const nowSec = merged.length ? Number(merged[merged.length - 1].ts) : Date.now() / 1000;
    const filtered = wSec ? merged.filter((e) => Number(e.ts) >= nowSec - wSec) : merged;
    return filtered.map((e) => ({ t: Number(e.ts), v: Number(e.total_equity) }));
  }, [windowPoints, nexus.equityHistory, eqWindow, p?.initial_capital]);

  const windowStats = useMemo(() => {
    if (!equityPoints.length) return { diffUsd: 0, diffPct: 0, spanSec: 0, valSpan: 0 };
    const first = equityPoints[0];
    const last = equityPoints[equityPoints.length - 1];
    const diffUsd = last.v - first.v;
    const diffPct = first.v > 0 ? (diffUsd / first.v) * 100 : 0;
    const vals = equityPoints.map((pt) => pt.v);
    const valSpan = Math.max(...vals) - Math.min(...vals);
    return { diffUsd, diffPct, spanSec: Math.max(0, last.t - first.t), valSpan };
  }, [equityPoints]);

  const ledger = nexus.trades.filter((t) =>
    filter === 'CLOSED' ? t.action.startsWith('CLOSE') : filter === 'OPEN' ? t.action.startsWith('OPEN') : true
  );

  if (!p) return <Empty title="Loading portfolio…" />;

  const net = p.total_return_usd;
  const gross = p.gross_pnl ?? net + p.total_fees;
  const utilization = Math.min(100, p.margin_utilization_pct);
  const exposureRatePct = p.total_equity > 0 ? (p.gross_notional / p.total_equity) * 100 : 0;

  return (
    <div className="space-y-4">
      {p.champions_cup && (
        <div className="rounded-lg border border-amber-500/30 bg-gradient-to-r from-amber-500/10 via-panel to-panel p-4">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line pb-3">
            <div className="flex items-center gap-2.5">
              <div className="flex h-8 w-8 items-center justify-center rounded-md bg-amber-500/20 text-amber-400">
                <Trophy className="h-4 w-4" />
              </div>
              <div>
                <div className="flex items-center gap-2 text-sm font-semibold text-fg">
                  <span>{p.champions_cup.competition_name}</span>
                  <span className="rounded bg-amber-500/20 px-1.5 py-0.5 text-2xs font-bold text-amber-300">
                    {p.champions_cup.handle}
                  </span>
                </div>
                <div className="text-2xs text-fg-3">
                  Nov 3, 6:00 PM CT (00:00 UTC Nov 4) – Nov 25, 2026 · Strictly 100% Qualifying -CDE Perpetual & Dated Futures
                </div>
              </div>
            </div>
            <div className="flex items-center gap-2">
              <Badge tone="up">100% -CDE Qualifying Mode</Badge>
              <Badge tone={p.champions_cup.status === 'ACTIVE' ? 'up' : 'warn'}>
                {p.champions_cup.status === 'PRE_START'
                  ? `Official Lock in ${Math.floor(p.champions_cup.seconds_to_start / 3600)}h ${Math.floor((p.champions_cup.seconds_to_start % 3600) / 60)}m`
                  : p.champions_cup.status}
              </Badge>
            </div>
          </div>

          <div className="mt-3 grid grid-cols-2 gap-3 md:grid-cols-4">
            <div className="rounded-md border border-line bg-canvas/80 p-3">
              <div className="flex items-center justify-between text-2xs uppercase tracking-wider text-fg-3">
                <span>PnL Notional (Realized)</span>
                {p.champions_cup.rank_notional && (
                  <span className="num rounded bg-amber-500/20 px-1.5 py-0.5 text-[10px] font-bold text-amber-300">
                    No. {p.champions_cup.rank_notional}
                  </span>
                )}
              </div>
              <div
                className={cn(
                  'num mt-1 text-lg font-bold',
                  p.champions_cup.net_pnl_usd >= 0 ? 'text-up' : 'text-down'
                )}
              >
                {formatUsd(p.champions_cup.net_pnl_usd, { sign: true })}
              </div>
              <div className="num text-2xs text-fg-3">
                Active CDE Exposure: {formatUsd(p.champions_cup.open_cde_notional_usd, { decimals: 0 })}
              </div>
            </div>

            <div className="rounded-md border border-line bg-canvas/80 p-3">
              <div className="flex items-center justify-between text-2xs uppercase tracking-wider text-fg-3">
                <span>PnL Percent (Realized)</span>
                {p.champions_cup.rank_pct && (
                  <span className="num rounded bg-amber-500/20 px-1.5 py-0.5 text-[10px] font-bold text-amber-300">
                    No. {p.champions_cup.rank_pct}
                  </span>
                )}
              </div>
              <div
                className={cn(
                  'num mt-1 text-lg font-bold',
                  p.champions_cup.return_pct >= 0 ? 'text-up' : 'text-down'
                )}
              >
                {formatPct(p.champions_cup.return_pct)}
              </div>
              <div className="num text-2xs text-fg-3">
                Baseline {formatUsd(p.champions_cup.starting_equity)} → {formatUsd(p.champions_cup.current_equity)}
              </div>
            </div>

            <div className="rounded-md border border-line bg-canvas/80 p-3">
              <div className="text-2xs uppercase tracking-wider text-fg-3">Track 3 · Qualifying -CDE Volume</div>
              <div className="num mt-1 text-lg font-bold text-fg">
                {formatUsd(p.champions_cup.qualifying_volume_usd, { decimals: 0 })}
              </div>
              <div className="num text-2xs text-fg-3">
                {p.champions_cup.qualifying_trades_count} Qualifying Fills · 0 Non-Qualifying
              </div>
            </div>

            <div className="rounded-md border border-line bg-canvas/80 p-3">
              <div className="flex items-center justify-between text-2xs uppercase tracking-wider text-fg-3">
                <span>Volume Milestone</span>
                <span className="num text-amber-300">{p.champions_cup.milestone_progress_pct}%</span>
              </div>
              <div className="num mt-1 text-lg font-bold text-amber-300">
                {formatUsd(p.champions_cup.next_volume_milestone_usd, { compact: true, decimals: 0 })} Tier
              </div>
              <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-line">
                <div
                  className="h-full rounded-full bg-amber-400 transition-all duration-500"
                  style={{ width: `${Math.max(2, p.champions_cup.milestone_progress_pct)}%` }}
                />
              </div>
            </div>
          </div>
        </div>
      )}

      <section className="grid grid-cols-2 gap-px overflow-hidden rounded-lg border border-line bg-line md:grid-cols-3 xl:grid-cols-6 [&>*]:bg-panel [&>*]:p-4">
        <Stat
          label="Equity"
          value={formatUsd(p.total_equity)}
          sub={`Start ${formatUsd(p.initial_capital, { decimals: 0 })} · Free ${formatUsd(p.available_cash, { decimals: 0 })}`}
        />
        <Stat
          label="Capital deployed · exposure"
          value={`${formatUsd(p.margin_used, { decimals: 0 })} (${p.margin_utilization_pct.toFixed(1)}%)`}
          tone="accent"
          sub={`Notional ${formatUsd(p.gross_notional, { decimals: 0 })} (${exposureRatePct.toFixed(1)}% exp) · ${p.open_positions_count} pos`}
        />
        <Stat
          label="Net PnL (after fees)"
          value={`${formatUsd(net, { sign: true })} (${formatPct(p.total_return_pct)})`}
          tone={net > 0 ? 'up' : net < 0 ? 'down' : 'neutral'}
          sub={`Realized ${formatUsd(p.realized_pnl, { sign: true })} · Open ${formatUsd(p.unrealized_pnl, { sign: true })}`}
        />
        <Stat
          label="Gross PnL · fees paid"
          value={`${formatUsd(gross, { sign: true })} / −${formatUsd(p.total_fees)}`}
          tone={gross > 0 ? 'up' : gross < 0 ? 'down' : 'neutral'}
          sub={`Gross ${formatUsd(p.gross_realized_pnl ?? 0, { sign: true })} closed · Fees −${formatUsd(a?.entry_fees_usd ?? 0)} in / −${formatUsd(a?.exit_fees_usd ?? 0)} out`}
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
      </section>

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <Panel
          className="xl:col-span-8"
          title="Equity curve"
          description={`Window Δ ${formatUsd(windowStats.diffUsd, { sign: true })} (${formatPct(windowStats.diffPct)}) · ${equityPoints.length} samples`}
          actions={
            <div className="flex flex-wrap items-center gap-2">
              <Segmented<EquityWindow>
                value={eqWindow}
                onChange={setEqWindow}
                options={[
                  { value: '15m', label: '15M' },
                  { value: '1h', label: '1H' },
                  { value: '4h', label: '4H' },
                  { value: '24h', label: '24H' },
                  { value: '7d', label: '7D' },
                  { value: 'all', label: 'ALL' },
                ]}
              />
              <Badge tone={windowStats.diffUsd >= 0 ? 'up' : 'down'}>
                {formatUsd(windowStats.diffUsd, { sign: true })} ({formatPct(windowStats.diffPct)})
              </Badge>
            </div>
          }
        >
          <AreaChart
            points={equityPoints}
            baseline={eqWindow === 'all' ? p.initial_capital : equityPoints[0]?.v ?? p.initial_capital}
            height={260}
            formatY={(v) => {
              const hasCents = Math.abs(v - Math.round(v)) > 0.01;
              if (windowStats.valSpan < 25 || hasCents) {
                return formatUsd(v, { decimals: 2 });
              }
              return formatUsd(v, { decimals: 0 });
            }}
            formatHoverY={(v) => formatUsd(v, { decimals: 2 })}
            formatHoverX={(t) =>
              new Date(t * 1000).toLocaleString([], {
                month: 'short',
                day: 'numeric',
                hour: '2-digit',
                minute: '2-digit',
                second: '2-digit',
                hour12: false,
              })
            }
            formatX={(t) => {
              const d = new Date(t * 1000);
              if (windowStats.spanSec <= 1200) {
                return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false });
              }
              if (windowStats.spanSec > 86400) {
                return d.toLocaleDateString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false });
              }
              return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false });
            }}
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
      </div>

      <PositionsTable nexus={nexus} onOpenMarket={onOpenMarket} />

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <Panel className="xl:col-span-6" title="PnL by strategy" description="Total Net PnL · Win Rate · Realized + Open uPnL">
          <PnlBars
            rows={(a?.by_strategy ?? [])
              .filter((s) => s.closed > 0 || s.entries > 0)
              .sort((x, y) => y.net_pnl - x.net_pnl)
              .map((s: any) => {
                const winRate = s.closed > 0 ? Math.round((s.wins / s.closed) * 100) : null;
                const wlBadge = s.closed > 0 ? `${s.wins}W·${s.losses}L (${winRate}%) · ` : '';
                return {
                  label: s.strategy_id === 'VCP_MINERVINI'
                    ? 'VCP Minervini (High-RVOL)'
                    : s.strategy_id === 'CHOP_RANGE_SCALP'
                    ? 'Chop Range Scalp (Liq-Sweep)'
                    : s.strategy_id === 'SPARK_NEURAL_ALPHA'
                    ? 'DGX Spark Neural Alpha'
                    : s.strategy_id === 'VOL_BREAKOUT_PERP'
                    ? 'Vol Breakout Perp'
                    : s.strategy_id.replace(/_/g, ' ').toLowerCase(),
                  value: s.net_pnl,
                  gross: s.gross_pnl,
                  fees: s.fees_usd,
                  sub: `${wlBadge}Realized ${formatUsd(s.realized_pnl ?? s.net_pnl, { sign: true })} · Open ${formatUsd(s.unrealized_pnl ?? 0, { sign: true })} · fees −${formatUsd(s.fees_usd)}`,
                };
              })}
          />
        </Panel>

        <Panel className="xl:col-span-6" title="PnL by market" description="Total Net PnL (Realized + Open uPnL) · click to open chart">
          <PnlBars
            onSelectProduct={onOpenMarket}
            rows={(a?.by_product ?? [])
              .filter((s) => s.closed > 0 || s.trades > 0)
              .map((s: any) => ({
                label: s.display_name,
                productId: s.product_id,
                value: s.net_pnl,
                gross: s.gross_pnl,
                fees: s.fees_usd,
                sub: `Realized ${formatUsd(s.realized_pnl ?? s.net_pnl, { sign: true })} · Open ${formatUsd(s.unrealized_pnl ?? 0, { sign: true })} · fees −${formatUsd(s.fees_usd)}`,
              }))}
          />
        </Panel>
      </div>

      <FeeBridge nexus={nexus} />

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
                    <tr
                      key={t.id}
                      onClick={onOpenMarket ? () => onOpenMarket(t.product_id) : undefined}
                      className={cn('hover:bg-white/[0.02]', onOpenMarket && 'cursor-pointer')}
                    >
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
