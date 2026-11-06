import React, { useState } from 'react';
import { Sparkles, X } from 'lucide-react';
import type { Nexus } from '../../hooks/useNexus';
import { useNow } from '../../hooks/useNow';
import { cn } from '../../lib/cn';
import { formatPct, formatPrice, formatTimeWithClock, formatUsd, timeAgo } from '../../lib/format';
import { Badge, Button, Empty, IconButton, Panel } from '../../ui/primitives';
import { CoinMark } from '../../shell/MarketSwitcher';
import { SparkDetailModal } from './SparkDetailModal';

/** Progress of mark price between stop (0%) and target/trail reference (100%). */
const bracketProgress = (side: string, entry: number, mark: number, sl: number, tp: number) => {
  const effTp =
    tp > 0
      ? tp
      : side === 'LONG'
        ? Math.max(mark * 1.008, entry * 1.03)
        : Math.min(mark * 0.992, entry * 0.97);
  const lo = side === 'LONG' ? sl : effTp;
  const hi = side === 'LONG' ? effTp : sl;
  const span = Math.max(1e-9, hi - lo);
  const pct = ((mark - lo) / span) * 100;
  const entryPct = ((entry - lo) / span) * 100;
  return {
    mark: Math.max(0, Math.min(100, side === 'LONG' ? pct : 100 - pct)),
    entry: Math.max(0, Math.min(100, side === 'LONG' ? entryPct : 100 - entryPct)),
  };
};

function parseSparkSummary(raw?: string, sparkEvaluatedAt?: number): { badge: string; text: string; evaluatedAt?: number } {
  if (!raw) return { badge: 'Spark AI', text: 'Monitoring live order flow', evaluatedAt: sparkEvaluatedAt };
  try {
    if (raw.startsWith('{')) {
      const data = JSON.parse(raw);
      const v = String(data.verdict || 'HOLD').toUpperCase();
      const conf = data.confidence ? `${Math.round(data.confidence)}%` : '';
      const pat = data.pattern ? ` · ${String(data.pattern).replace(/_/g, ' ')}` : '';
      return {
        badge: `${v} ${conf}`.trim(),
        text: `[${v} ${conf}${pat}]: ${data.summary || data.thesis || ''}`,
        evaluatedAt: Number(data.evaluated_at) || sparkEvaluatedAt,
      };
    }
  } catch {}
  if (raw.startsWith('[')) {
    const sp = raw.split(']');
    return {
      badge: sp[0].replace('[', ''),
      text: raw,
      evaluatedAt: sparkEvaluatedAt,
    };
  }
  return { badge: 'Spark AI', text: raw, evaluatedAt: sparkEvaluatedAt };
}

export const PositionsTable: React.FC<{
  nexus: Nexus;
  compact?: boolean;
  onOpenMarket?: (pid: string) => void;
}> = ({ nexus, compact, onOpenMarket }) => {
  const selectOrOpen = onOpenMarket ?? nexus.selectProduct;
  const now = useNow(5000);
  const [confirmFlatten, setConfirmFlatten] = useState(false);
  const [confirmCloseId, setConfirmCloseId] = useState<string | null>(null);
  const [confirmScaleId, setConfirmScaleId] = useState<string | null>(null);
  const [confirmCancelOrderId, setConfirmCancelOrderId] = useState<string | null>(null);
  const [coolOnCancel, setCoolOnCancel] = useState(true);
  const [sparkModalPos, setSparkModalPos] = useState<any>(null);
  const positions = nexus.portfolio?.positions ?? [];
  const openOrders = nexus.portfolio?.open_orders ?? [];
  const upnl = nexus.portfolio?.unrealized_pnl ?? 0;
  const grossUpnl = nexus.portfolio?.gross_unrealized_pnl ?? upnl;
  const openFees = (nexus.portfolio?.open_entry_fees ?? 0) * 2;
  const holdUsd = nexus.portfolio?.open_orders_hold_usd ?? 0;
  const mh = nexus.portfolio?.cfm_margin_health;
  const isLive = nexus.portfolio?.trading_mode === 'LIVE';
  const ovCrit =
    isLive &&
    positions.length > 0 &&
    mh &&
    (mh.active_window === 'OVERNIGHT' || mh.minutes_to_overnight <= 60) &&
    (mh.overnight_level === 'MARGIN_LEVEL_TYPE_LIQUIDATION' || mh.overnight_liq_buffer_pct <= 0);
  const sparkPick = mh?.spark_derisk_pick;
  const targetPos = positions.length
    ? (sparkPick
        ? positions.find((p) => p.product_id === sparkPick.close_product_id)
        : undefined) ?? [...positions].sort((a, b) => a.notional_usd - b.notional_usd)[0]
    : null;

  return (
    <Panel
      title={openOrders.length ? `Positions (${positions.length}) · Open Orders (${openOrders.length})` : 'Positions'}
      description={
        positions.length || openOrders.length ? (
          <span className="inline-flex flex-wrap items-center gap-2">
            {positions.length > 0 && (
              <span className={cn('num', upnl >= 0 ? 'text-up' : 'text-down')}>
                {formatUsd(upnl, { sign: true })} net unrealized
                {openFees > 0 && (
                  <span className="ml-1.5 text-fg-4">
                    (Gross {formatUsd(grossUpnl, { sign: true })} · −{formatUsd(openFees)} 2x fees)
                  </span>
                )}
              </span>
            )}
            {isLive && mh && positions.length > 0 && (
              <span className="num text-2xs text-fg-3">
                · Intraday Buffer{' '}
                <span className={mh.intraday_liq_buffer_pct > 50 ? 'text-up' : 'text-warn'}>
                  {mh.intraday_liq_buffer_pct.toFixed(0)}%
                </span>{' '}
                ({formatUsd(mh.intraday_maintenance_margin, { decimals: 0 })} maint) · Overnight Buffer{' '}
                <span className={mh.overnight_liq_buffer_pct > 25 ? 'text-up' : 'text-down font-semibold'}>
                  {mh.overnight_liq_buffer_pct.toFixed(0)}%
                </span>{' '}
                ({formatUsd(mh.overnight_maintenance_margin, { decimals: 0 })} maint)
              </span>
            )}
            {openOrders.length > 0 && (
              <span className="num text-warn">
                {openOrders.length} resting limit ({formatUsd(holdUsd, { decimals: 0 })} hold)
              </span>
            )}
          </span>
        ) : undefined
      }
      actions={
        positions.length ? (
          confirmFlatten ? (
            <div className="flex items-center gap-1.5">
              <Button
                size="xs"
                variant="secondary"
                onClick={() => {
                  setConfirmFlatten(false);
                  nexus.flattenAll();
                }}
                className="border-down/50 bg-down/15 text-down hover:bg-down/25"
              >
                Confirm close all ({positions.length})
              </Button>
              <Button size="xs" variant="ghost" onClick={() => setConfirmFlatten(false)}>
                Cancel
              </Button>
            </div>
          ) : (
            <Button
              size="xs"
              variant="ghost"
              onClick={() => setConfirmFlatten(true)}
              className="text-down hover:text-down"
            >
              Close all
            </Button>
          )
        ) : null
      }
      flush
    >
      {ovCrit && mh && (
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-down/30 bg-down/10 px-4 py-2 text-xs text-fg">
          <div className="space-y-0.5">
            <div>
              <span className="font-semibold text-down">
                {mh.minutes_to_overnight > 0
                  ? `Overnight margin rates begin in ${mh.minutes_to_overnight}m:`
                  : 'Overnight margin rates active:'}
              </span>{' '}
              Overnight maintenance margin ({formatUsd(mh.overnight_maintenance_margin)}) exceeds current account equity (
              {formatUsd(nexus.portfolio?.total_equity ?? 0)}
              {`, buffer ${mh.overnight_liq_buffer_pct.toFixed(0)}%`}). Auto-Guardian will de-risk{' '}
              <span className="font-semibold text-fg">
                {sparkPick ? sparkPick.close_display_name : targetPos?.display_name ?? '1 contract'}
              </span>{' '}
              at 2:45 PM CT.
            </div>
            {sparkPick && (
              <div className="text-2xs text-fg-2">
                <span className="font-semibold text-accent">DGX Spark Review ({sparkPick.conviction.toFixed(0)}% conf):</span>{' '}
                Close <span className="font-medium text-fg">{sparkPick.close_display_name}</span> &amp; keep{' '}
                <span className="font-medium text-fg">{sparkPick.keep_display_name}</span> — {sparkPick.thesis}
              </div>
            )}
          </div>
          {targetPos && (
            <Button
              size="xs"
              variant="secondary"
              onClick={() => nexus.closePosition(targetPos.id)}
              className="border-down/40 text-down hover:bg-down/20"
            >
              Trim {targetPos.display_name} now
            </Button>
          )}
        </div>
      )}
      {!positions.length && !openOrders.length ? (
        <div className="p-4">
          <Empty
            title="No open positions or resting orders"
            hint="Place an order from the ticket, or let auto-pilot take high-conviction setups."
          />
        </div>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[760px] text-left text-xs">
            <thead className="text-2xs text-fg-3">
              <tr className="border-b border-line">
                <th className="px-4 py-2 font-medium">Market</th>
                <th className="px-3 py-2 text-right font-medium">Size</th>
                <th className="px-3 py-2 text-right font-medium">Entry / Mark</th>
                <th className="px-3 py-2 font-medium">Stop ··· Target</th>
                <th className="px-3 py-2 text-right font-medium">Net PnL</th>
                {!compact && <th className="px-3 py-2 font-medium">Opened by</th>}
                <th className="px-4 py-2" />
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {openOrders.map((o) => {
                const root = o.product_id.split('-')[0];
                const createdSec = o.created_time ? Date.parse(o.created_time) / 1000 : now / 1000;
                return (
                  <tr
                    key={o.order_id}
                    className="cursor-pointer bg-warn/[0.03] transition-colors hover:bg-warn/[0.06]"
                    onClick={() => selectOrOpen(o.product_id)}
                  >
                    <td className="px-4 py-2.5">
                      <div className="flex items-center gap-2.5">
                        <CoinMark
                          symbol={nexus.scanner.find((s) => s.product_id === o.product_id)?.root_symbol || root}
                          size={22}
                        />
                        <div>
                          <div className="flex items-center gap-1.5">
                            <span className="text-sm font-medium text-fg">{o.display_name}</span>
                            <Badge tone={o.position_side === 'LONG' ? 'up' : 'down'}>
                              {o.position_side === 'LONG' ? 'Buy / Long' : 'Sell / Short'}
                            </Badge>
                            <Badge tone="warn">Pending Limit</Badge>
                          </div>
                          <div className="text-2xs text-fg-4">
                            {o.contracts} contract{o.contracts === 1 ? '' : 's'} · {timeAgo(createdSec, now)}
                          </div>
                        </div>
                      </div>
                    </td>
                    <td className="num px-3 py-2.5 text-right">
                      <div className="text-fg">{formatUsd(o.notional_usd, { decimals: 0 })}</div>
                      <div className="text-2xs text-warn">{formatUsd(o.hold_usd, { decimals: 2 })} hold</div>
                    </td>
                    <td className="num px-3 py-2.5 text-right">
                      <div className="text-warn">Limit {formatPrice(o.limit_price)}</div>
                      <div className="text-fg-2">Mark {formatPrice(o.mark_price)}</div>
                    </td>
                    <td className="px-3 py-2.5">
                      <div className="text-2xs text-fg-3">
                        Post-Only Maker Limit ({o.completion_pct.toFixed(0)}% filled)
                      </div>
                      <div className="text-[10px] text-fg-4">Waiting on Coinbase book</div>
                    </td>
                    <td className="num px-3 py-2.5 text-right">
                      <div className="font-medium text-warn">Resting</div>
                      <div className="text-2xs text-fg-4">{o.side} GTC</div>
                    </td>
                    {!compact && (
                      <td className="max-w-[220px] px-3 py-2.5">
                        <div className="truncate text-fg-2">coinbase clob limit</div>
                        <div className="truncate text-2xs text-fg-4">Order #{o.order_id.slice(0, 8)}</div>
                      </td>
                    )}
                    <td className="px-4 py-2.5" onClick={(e) => e.stopPropagation()}>
                      <div className="flex justify-end gap-1">
                        {confirmCancelOrderId === o.order_id ? (
                          <div className="flex items-center gap-2">
                            <label
                              className="inline-flex cursor-pointer select-none items-center gap-1 text-2xs text-fg-2"
                              title="When checked, blocks the algo from re-ordering this ticker for 2 hours"
                            >
                              <input
                                type="checkbox"
                                checked={coolOnCancel}
                                onChange={(e) => setCoolOnCancel(e.target.checked)}
                                className="h-3 w-3 rounded border-line bg-bg-2 accent-amber-400"
                              />
                              <span>Cool 2h</span>
                            </label>
                            <Button
                              size="xs"
                              variant="secondary"
                              onClick={() => {
                                setConfirmCancelOrderId(null);
                                nexus.cancelOrder(o.order_id, coolOnCancel);
                              }}
                              className="border-down/50 bg-down/15 text-down hover:bg-down/25"
                            >
                              Confirm cancel
                            </Button>
                            <Button size="xs" variant="ghost" onClick={() => setConfirmCancelOrderId(null)}>
                              Keep
                            </Button>
                          </div>
                        ) : (
                          <IconButton
                            label="Cancel resting limit order"
                            size="sm"
                            onClick={() => {
                              setCoolOnCancel(true);
                              setConfirmCancelOrderId(o.order_id);
                            }}
                            className="hover:text-down"
                          >
                            <X />
                          </IconButton>
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })}
              {positions.map((p) => {
                const prog = bracketProgress(p.side, p.entry_price, p.mark_price, p.stop_loss, p.take_profit);
                const root = p.product_id.split('-')[0];
                const isGold = p.product_id.startsWith('PAU') || p.product_id.startsWith('GOL');
                const isMacro = ['TEK', 'AIP', 'DEF', 'US5', 'MC', 'GLD', 'SLV', 'OIL', 'COP', 'NAT', 'ugi'].some((k) =>
                  p.product_id.startsWith(k)
                );
                const isChopScalp = p.strategy_id === 'CHOP_RANGE_SCALP';
                const qty = p.base_quantity || (p.contracts || 1) * (p.contract_size || 1);
                const entryFeeUsd =
                  p.entry_fee_usd && p.entry_fee_usd > 0 ? p.entry_fee_usd : p.entry_price * qty * 0.0011;
                const rtFeeUsd =
                  p.round_trip_fee_usd && p.round_trip_fee_usd > 0
                    ? p.round_trip_fee_usd
                    : entryFeeUsd + p.entry_price * qty * 0.0011;
                const roundTripFeePct =
                  p.entry_price > 0 && qty > 0 ? rtFeeUsd / (p.entry_price * qty) : 0.0022;
                const feeBePx =
                  qty > 0
                    ? p.side === 'LONG'
                      ? p.entry_price + rtFeeUsd / qty
                      : p.entry_price - rtFeeUsd / qty
                    : p.entry_price;
                const feeBeProg = bracketProgress(p.side, feeBePx, p.mark_price, p.stop_loss, p.take_profit).entry;
                const aboveFeeBe =
                  p.side === 'LONG' ? p.mark_price >= feeBePx : p.mark_price <= feeBePx;
                const tp1Pct = isChopScalp ? 0.0065 : isMacro ? 0.0120 : 0.0155;
                const defaultTp1Px =
                  p.side === 'LONG'
                    ? p.entry_price * (1 + tp1Pct)
                    : p.entry_price * (1 - tp1Pct);
                const hasCustomTp1 = Boolean(p.tp1_price && p.tp1_price > 0);
                const tp1Px = hasCustomTp1 ? p.tp1_price! : defaultTp1Px;
                const tp1Prog = bracketProgress(p.side, tp1Px, p.mark_price, p.stop_loss, p.take_profit).entry;
                const slLocked =
                  p.side === 'LONG' ? p.stop_loss > p.entry_price : p.stop_loss < p.entry_price;
                const lockedMovePct =
                  p.entry_price > 0
                    ? p.side === 'LONG'
                      ? ((p.stop_loss - p.entry_price) / p.entry_price) * 100
                      : ((p.entry_price - p.stop_loss) / p.entry_price) * 100
                    : 0;
                const posOpenTrades = nexus.trades.filter(
                  (t) =>
                    t.product_id === p.product_id &&
                    t.action.startsWith('OPEN_') &&
                    t.created_at >= p.opened_at - 120
                );
                const pyramidTrades = posOpenTrades.filter((t) =>
                  t.rationale?.includes('Pyramid Add-On')
                );
                const initTrade = posOpenTrades.find(
                  (t) => !t.rationale?.includes('Pyramid Add-On')
                );
                const pyramidContracts = pyramidTrades.reduce(
                  (sum, t) => sum + (t.contracts || 0),
                  0
                );
                const lastPyramidPx = pyramidTrades[0]?.price;
                return (
                  <tr
                    key={p.id}
                    className="cursor-pointer transition-colors hover:bg-white/[0.02]"
                    onClick={() => selectOrOpen(p.product_id)}
                  >
                    <td className="px-4 py-2.5">
                      <div className="flex items-center gap-2.5">
                        <CoinMark symbol={nexus.scanner.find((s) => s.product_id === p.product_id)?.root_symbol || root} size={22} />
                        <div>
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="text-sm font-medium text-fg">{p.display_name}</span>
                            <Badge tone={p.side === 'LONG' ? 'up' : 'down'}>
                              {p.side === 'LONG' ? 'Long' : 'Short'} {p.leverage}x
                            </Badge>
                            {pyramidContracts > 0 && (
                              <Badge
                                tone="accent"
                                className="cursor-help"
                              >
                                <span
                                  title={
                                    initTrade && lastPyramidPx
                                      ? `Initial ${initTrade.contracts}x @ ${formatPrice(initTrade.price)} + Pyramid +${pyramidContracts}x @ ${formatPrice(lastPyramidPx)} → Avg ${formatPrice(p.entry_price)}`
                                      : `Averaged up +${pyramidContracts}x @ ${lastPyramidPx ? formatPrice(lastPyramidPx) : ''}`
                                  }
                                >
                                  Pyramided +{pyramidContracts}x
                                </span>
                              </Badge>
                            )}
                            {slLocked && (
                              <Badge tone="up">
                                1.0R Locked · {isMacro ? '0.65%' : '0.85%'} HWM Trail
                              </Badge>
                            )}
                            {p.spark_rationale && (() => {
                              const sInfo = parseSparkSummary(p.spark_rationale, p.spark_evaluated_at);
                              return (
                                <button
                                  type="button"
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    setSparkModalPos(p);
                                  }}
                                  className="inline-flex cursor-pointer select-none items-center gap-1 rounded bg-amber-500/15 px-1.5 py-0.5 font-mono text-[10px] text-amber-400 border border-amber-500/30 hover:border-amber-400 hover:bg-amber-500/25 transition-all"
                                  title={`Click to view full DGX Spark AI analysis (Reviewed: ${sInfo.evaluatedAt ? formatTimeWithClock(sInfo.evaluatedAt, now) : 'Recently'})`}
                                >
                                  <Sparkles className="h-2.5 w-2.5 text-amber-400" />
                                  <span>{sInfo.badge}</span>
                                </button>
                              );
                            })()}
                          </div>
                          <div className="text-2xs text-fg-4">
                            {timeAgo(p.opened_at, now)}
                            {pyramidContracts > 0 && initTrade && lastPyramidPx && (
                              <span className="ml-1.5 text-accent/90">
                                · {initTrade.contracts}x @ {formatPrice(initTrade.price)} + {pyramidContracts}x @ {formatPrice(lastPyramidPx)}
                              </span>
                            )}
                          </div>
                        </div>
                      </div>
                    </td>
                    <td className="num px-3 py-2.5 text-right">
                      <div className="text-fg">
                        {p.contracts ? `${p.contracts}x · ` : ''}
                        {formatUsd(p.notional_usd, { decimals: 0 })}
                      </div>
                      <div className="text-2xs text-fg-4">{formatUsd(p.margin_used_usd, { decimals: 0 })} margin</div>
                    </td>
                    <td className="num px-3 py-2.5 text-right">
                      <div className="text-fg-2">{formatPrice(p.entry_price)}</div>
                      <div className="text-fg">{formatPrice(p.mark_price)}</div>
                    </td>
                    <td className="px-3 py-2.5">
                      <div className="relative h-1.5 w-44 rounded-full bg-gradient-to-r from-down/40 via-white/10 to-up/40">
                        <span
                          className="absolute top-1/2 h-2.5 w-px -translate-y-1/2 bg-fg-3"
                          style={{ left: `${prog.entry}%` }}
                          title={`Entry ${formatPrice(p.entry_price)}`}
                        />
                        {!slLocked && (
                          <span
                            className={cn(
                              'absolute top-1/2 h-3 w-0.5 -translate-y-1/2',
                              aboveFeeBe ? 'bg-emerald-400' : 'bg-amber-400'
                            )}
                            style={{ left: `${feeBeProg}%` }}
                            title={`Fee Breakeven (Entry + Exit Fees · ${(roundTripFeePct * 100).toFixed(2)}%): ${formatPrice(feeBePx)}${aboveFeeBe ? ' ✓ Cleared' : ''}`}
                          />
                        )}
                        {!slLocked && (
                          <span
                            className="absolute top-1/2 h-2.5 w-0.5 -translate-y-1/2 bg-cyan-400"
                            style={{ left: `${tp1Prog}%` }}
                            title={
                              isChopScalp
                                ? `Fee-Lock Trigger (+0.65% → locks SL at +0.30%): ${formatPrice(tp1Px)}`
                                : hasCustomTp1
                                ? `Custom TP1 (50% Scale-Out): ${formatPrice(tp1Px)}`
                                : `1.0R Fee-BE Lock (+${(tp1Pct * 100).toFixed(2)}% → locks SL at +0.32%): ${formatPrice(tp1Px)}`
                            }
                          />
                        )}
                        <span
                          className={cn(
                            'absolute top-1/2 h-2.5 w-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-panel',
                            aboveFeeBe ? 'bg-up' : 'bg-fg'
                          )}
                          style={{ left: `${prog.mark}%` }}
                          title={`Mark ${formatPrice(p.mark_price)}`}
                        />
                      </div>
                      <div className="num mt-1 flex w-44 items-center justify-between text-[10px] text-fg-4">
                        <span className={slLocked ? 'font-semibold text-up' : ''} title={slLocked ? 'Profit-Locked Trailing Stop' : 'Stop-Loss'}>
                          {slLocked ? '🔒 ' : ''}{formatPrice(p.stop_loss)}
                        </span>
                        {!slLocked && (
                          <span
                            className={cn(
                              'font-medium',
                              aboveFeeBe ? 'text-emerald-300' : 'text-amber-300/95'
                            )}
                            title={`Fee Breakeven (Both Sides · ${(roundTripFeePct * 100).toFixed(2)}%): ${formatPrice(feeBePx)}`}
                          >
                            {aboveFeeBe ? '✓BE ' : 'BE '}{formatPrice(feeBePx)}
                          </span>
                        )}
                        {!slLocked && (
                          <span
                            className="text-cyan-300/90"
                            title={
                              isChopScalp
                                ? 'Fee-Lock Trigger (+0.65%)'
                                : hasCustomTp1
                                ? 'Custom TP1 (50% Scale-Out)'
                                : `1.0R Fee-BE Lock (+${(tp1Pct * 100).toFixed(2)}%)`
                            }
                          >
                            1R {formatPrice(tp1Px)}
                          </span>
                        )}
                        <span
                          className="text-up/90"
                          title={
                            p.take_profit > 0
                              ? `Target Ceiling: ${formatPrice(p.take_profit)} (Uncaps at 1.0R into ${isMacro ? '0.65%' : '0.85%'} HWM Trail)`
                              : `Uncapped Runner · Trailing ${isMacro ? '0.65%' : '0.85%'} behind HWM`
                          }
                        >
                          {p.take_profit > 0 ? formatPrice(p.take_profit) : `Trail ${isMacro ? '0.65%' : '0.85%'}`}
                        </span>
                      </div>
                    </td>
                    <td
                      className="num px-3 py-2.5 text-right"
                      title={
                        p.gross_unrealized_pnl !== undefined && p.round_trip_fee_usd !== undefined
                          ? `Net of 2x Fees · Gross ${formatUsd(p.gross_unrealized_pnl, { sign: true })} − Fees ${formatUsd(p.round_trip_fee_usd)}`
                          : 'Net of Entry + Exit Fees'
                      }
                    >
                      <div className={cn('font-medium', p.unrealized_pnl >= 0 ? 'text-up' : 'text-down')}>
                        {formatUsd(p.unrealized_pnl, { sign: true })}
                      </div>
                      <div className={cn('text-2xs', p.unrealized_pnl_pct >= 0 ? 'text-up/70' : 'text-down/70')}>
                        {formatPct(p.unrealized_pnl_pct)} net
                      </div>
                    </td>
                    {!compact && (
                      <td className="max-w-[260px] px-3 py-2.5">
                        <div className="flex items-center justify-between gap-1">
                          <span className="truncate text-fg-2 font-medium">
                            {p.strategy_id.replace(/_/g, ' ').toLowerCase()}
                          </span>
                          {p.spark_conviction > 0 && (
                            <span className="shrink-0 text-[10px] text-fg-4 font-mono">
                              {p.spark_conviction.toFixed(0)}%
                            </span>
                          )}
                        </div>
                        {(() => {
                          const sInfo = parseSparkSummary(p.spark_rationale, p.spark_evaluated_at);
                          return (
                            <div
                              onClick={(e) => {
                                e.stopPropagation();
                                setSparkModalPos(p);
                              }}
                              className="mt-1 flex cursor-pointer select-none flex-col gap-1 rounded bg-bg-2/80 px-2.5 py-1.5 text-2xs text-fg-3 border border-line/50 hover:border-amber-500/40 hover:bg-amber-500/5 transition-all group"
                              title="Click to view full DGX Spark AI institutional analysis & thesis"
                            >
                              <div className="flex items-start gap-1.5">
                                <Sparkles className="h-3 w-3 shrink-0 text-amber-400 mt-0.5 group-hover:scale-110 transition-transform" />
                                <span className="line-clamp-2 text-fg-3 font-mono text-[11px] leading-tight group-hover:text-fg-1 transition-colors">
                                  {sInfo.text}
                                </span>
                              </div>
                              {sInfo.evaluatedAt ? (
                                <div className="text-[10px] text-fg-4 font-mono pl-4.5 flex items-center gap-1">
                                  <span className="text-amber-400/80 font-semibold">Reviewed:</span>
                                  <span>{formatTimeWithClock(sInfo.evaluatedAt, now)}</span>
                                </div>
                              ) : null}
                            </div>
                          );
                        })()}
                      </td>
                    )}
                    <td className="px-4 py-2.5" onClick={(e) => e.stopPropagation()}>
                      <div className="flex justify-end gap-1">
                        {confirmCloseId === p.id ? (
                          <div className="flex items-center gap-2">
                            <label
                              className="inline-flex cursor-pointer select-none items-center gap-1 text-2xs text-fg-2"
                              title="When checked, blocks the algo from re-entering this ticker for 2 hours"
                            >
                              <input
                                type="checkbox"
                                checked={coolOnCancel}
                                onChange={(e) => setCoolOnCancel(e.target.checked)}
                                className="h-3 w-3 rounded border-line bg-bg-2 accent-amber-400"
                              />
                              <span>Cool 2h</span>
                            </label>
                            <Button
                              size="xs"
                              variant="secondary"
                              onClick={() => {
                                setConfirmCloseId(null);
                                nexus.closePosition(p.id, coolOnCancel);
                              }}
                              className="border-down/50 bg-down/15 text-down hover:bg-down/25"
                            >
                              Confirm close
                            </Button>
                            <Button size="xs" variant="ghost" onClick={() => setConfirmCloseId(null)}>
                              Cancel
                            </Button>
                          </div>
                        ) : confirmScaleId === p.id ? (
                          (() => {
                            const csize = p.contract_size || 1;
                            const oldC = p.contracts || 1;
                            const oldQty = p.base_quantity || oldC * csize;
                            const newQty = oldQty + csize;
                            const oldNotional = oldQty * p.mark_price;
                            const addNotional = csize * p.mark_price;
                            const newNotional = oldNotional + addNotional;
                            const addMargin = addNotional / (p.leverage || 4);
                            const newMargin = (p.margin_used_usd || oldNotional / (p.leverage || 4)) + addMargin;
                            const newAvg = (p.entry_price * oldQty + p.mark_price * csize) / newQty;
                            const addRtFee = (addNotional * 0.00095 + 0.11) * 2;
                            const newRtFee = rtFeeUsd + addRtFee;
                            const newFeeBe =
                              p.side === 'LONG' ? newAvg + newRtFee / newQty : newAvg - newRtFee / newQty;
                            const slDistPct =
                              p.stop_loss > 0 && p.entry_price > 0
                                ? Math.abs(p.entry_price - p.stop_loss) / p.entry_price
                                : 0.0125;
                            const newSl =
                              p.side === 'LONG' ? newAvg * (1 - slDistPct) : newAvg * (1 + slDistPct);
                            return (
                              <div className="flex flex-col items-end gap-1 rounded-md border border-accent/40 bg-bg-2 p-2 text-[10px] shadow-md">
                                <div className="num flex flex-wrap items-center justify-end gap-x-2.5 gap-y-0.5 text-fg-2">
                                  <span>
                                    Contracts <strong className="text-accent">{oldC}x → {oldC + 1}x</strong>
                                  </span>
                                  <span>
                                    Notional <strong className="text-fg">{formatUsd(oldNotional, { decimals: 0 })} → {formatUsd(newNotional, { decimals: 0 })}</strong> (+{formatUsd(addNotional, { decimals: 0 })})
                                  </span>
                                  <span>
                                    Margin <strong className="text-fg">{formatUsd(p.margin_used_usd, { decimals: 0 })} → {formatUsd(newMargin, { decimals: 0 })}</strong> (+{formatUsd(addMargin, { decimals: 0 })})
                                  </span>
                                </div>
                                <div className="num flex flex-wrap items-center justify-end gap-x-2.5 gap-y-0.5 text-fg-2">
                                  <span>
                                    Avg <strong className="text-fg">{formatPrice(p.entry_price)} → {formatPrice(newAvg)}</strong>
                                  </span>
                                  <span>
                                    Fee BE <strong className="text-amber-300">{formatPrice(feeBePx)} → {formatPrice(newFeeBe)}</strong> ({formatUsd(newRtFee)} fees)
                                  </span>
                                  <span>
                                    SL <strong className="text-down">{formatPrice(p.stop_loss)} → {formatPrice(newSl)}</strong>
                                  </span>
                                </div>
                                <div className="mt-0.5 flex items-center gap-1.5">
                                  <Button
                                    size="xs"
                                    variant="secondary"
                                    onClick={() => {
                                      setConfirmScaleId(null);
                                      nexus.scaleInPosition(p.id, 1);
                                    }}
                                    className="border-accent bg-accent font-bold text-bg hover:opacity-90"
                                  >
                                    Confirm Add +1x ({formatUsd(addMargin, { decimals: 0 })} Margin)
                                  </Button>
                                  <Button size="xs" variant="ghost" onClick={() => setConfirmScaleId(null)}>
                                    Cancel
                                  </Button>
                                </div>
                              </div>
                            );
                          })()
                        ) : (
                          <div className="flex items-center gap-1.5">
                            <button
                              type="button"
                              title={`Preview adding +1 contract (${formatUsd(p.mark_price * (p.contract_size || 1), { decimals: 0 })} notional) & update Entry/SL/TP`}
                              onClick={() => {
                                setConfirmCloseId(null);
                                setConfirmScaleId(p.id);
                              }}
                              className="rounded border border-accent/40 bg-accent/15 px-2 py-1 text-[11px] font-semibold text-accent transition-colors hover:bg-accent/25"
                            >
                              +1x
                            </button>
                            <IconButton
                              label="Close position"
                              size="sm"
                              onClick={() => {
                                setConfirmScaleId(null);
                                setCoolOnCancel(true);
                                setConfirmCloseId(p.id);
                              }}
                              className="hover:text-down"
                            >
                              <X />
                            </IconButton>
                          </div>
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      <SparkDetailModal
        isOpen={!!sparkModalPos}
        position={sparkModalPos}
        onClose={() => setSparkModalPos(null)}
        onPositionUpdated={(updated) => {
          setSparkModalPos(updated);
        }}
      />
    </Panel>
  );
};
