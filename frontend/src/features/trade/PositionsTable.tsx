import React from 'react';
import { Repeat, X } from 'lucide-react';
import type { Nexus } from '../../hooks/useNexus';
import { useNow } from '../../hooks/useNow';
import { cn } from '../../lib/cn';
import { formatPct, formatPrice, formatUsd, timeAgo } from '../../lib/format';
import { Badge, Button, Empty, IconButton, Panel } from '../../ui/primitives';
import { CoinMark } from '../../shell/MarketSwitcher';

/** Progress of mark price between stop (0%) and target (100%). */
const bracketProgress = (side: string, entry: number, mark: number, sl: number, tp: number) => {
  const lo = side === 'LONG' ? sl : tp;
  const hi = side === 'LONG' ? tp : sl;
  const pct = ((mark - lo) / (hi - lo)) * 100;
  const entryPct = ((entry - lo) / (hi - lo)) * 100;
  return {
    mark: Math.max(0, Math.min(100, side === 'LONG' ? pct : 100 - pct)),
    entry: Math.max(0, Math.min(100, side === 'LONG' ? entryPct : 100 - entryPct)),
  };
};

export const PositionsTable: React.FC<{ nexus: Nexus; compact?: boolean }> = ({ nexus, compact }) => {
  const now = useNow(5000);
  const positions = nexus.portfolio?.positions ?? [];
  const upnl = nexus.portfolio?.unrealized_pnl ?? 0;

  return (
    <Panel
      title="Positions"
      description={
        positions.length ? (
          <span className={cn('num', upnl >= 0 ? 'text-up' : 'text-down')}>
            {formatUsd(upnl, { sign: true })} unrealized
          </span>
        ) : undefined
      }
      actions={
        positions.length ? (
          <Button size="xs" variant="ghost" onClick={nexus.flattenAll} className="text-down hover:text-down">
            Close all
          </Button>
        ) : null
      }
      flush
    >
      {!positions.length ? (
        <div className="p-4">
          <Empty
            title="No open positions"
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
                <th className="px-3 py-2 text-right font-medium">PnL</th>
                {!compact && <th className="px-3 py-2 font-medium">Opened by</th>}
                <th className="px-4 py-2" />
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {positions.map((p) => {
                const prog = bracketProgress(p.side, p.entry_price, p.mark_price, p.stop_loss, p.take_profit);
                const root = p.product_id.split('-')[0];
                return (
                  <tr
                    key={p.id}
                    className="cursor-pointer transition-colors hover:bg-white/[0.02]"
                    onClick={() => nexus.selectProduct(p.product_id)}
                  >
                    <td className="px-4 py-2.5">
                      <div className="flex items-center gap-2.5">
                        <CoinMark symbol={nexus.scanner.find((s) => s.product_id === p.product_id)?.root_symbol || root} size={22} />
                        <div>
                          <div className="flex items-center gap-1.5">
                            <span className="text-sm font-medium text-fg">{p.display_name}</span>
                            <Badge tone={p.side === 'LONG' ? 'up' : 'down'}>
                              {p.side === 'LONG' ? 'Long' : 'Short'} {p.leverage}x
                            </Badge>
                          </div>
                          <div className="text-2xs text-fg-4">{timeAgo(p.opened_at, now)}</div>
                        </div>
                      </div>
                    </td>
                    <td className="num px-3 py-2.5 text-right">
                      <div className="text-fg">{formatUsd(p.notional_usd, { decimals: 0 })}</div>
                      <div className="text-2xs text-fg-4">{formatUsd(p.margin_used_usd, { decimals: 0 })} margin</div>
                    </td>
                    <td className="num px-3 py-2.5 text-right">
                      <div className="text-fg-2">{formatPrice(p.entry_price)}</div>
                      <div className="text-fg">{formatPrice(p.mark_price)}</div>
                    </td>
                    <td className="px-3 py-2.5">
                      <div className="relative h-1.5 w-36 rounded-full bg-gradient-to-r from-down/40 via-white/10 to-up/40">
                        <span
                          className="absolute top-1/2 h-2.5 w-px -translate-y-1/2 bg-fg-3"
                          style={{ left: `${prog.entry}%` }}
                          title="Entry"
                        />
                        <span
                          className="absolute top-1/2 h-2.5 w-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-panel bg-fg"
                          style={{ left: `${prog.mark}%` }}
                          title="Mark"
                        />
                      </div>
                      <div className="num mt-1 flex w-36 justify-between text-[10px] text-fg-4">
                        <span>{formatPrice(p.stop_loss)}</span>
                        <span>{formatPrice(p.take_profit)}</span>
                      </div>
                    </td>
                    <td className="num px-3 py-2.5 text-right">
                      <div className={cn('font-medium', p.unrealized_pnl >= 0 ? 'text-up' : 'text-down')}>
                        {formatUsd(p.unrealized_pnl, { sign: true })}
                      </div>
                      <div className={cn('text-2xs', p.unrealized_pnl_pct >= 0 ? 'text-up/70' : 'text-down/70')}>
                        {formatPct(p.unrealized_pnl_pct)} ROE
                      </div>
                    </td>
                    {!compact && (
                      <td className="max-w-[220px] px-3 py-2.5">
                        <div className="truncate text-fg-2">{p.strategy_id.replace(/_/g, ' ').toLowerCase()}</div>
                        <div className="truncate text-2xs text-fg-4" title={p.spark_rationale}>
                          {p.spark_rationale}
                        </div>
                      </td>
                    )}
                    <td className="px-4 py-2.5" onClick={(e) => e.stopPropagation()}>
                      <div className="flex justify-end gap-0.5">
                        <IconButton label="Flip side" size="sm" onClick={() => nexus.reversePosition(p.id)}>
                          <Repeat />
                        </IconButton>
                        <IconButton
                          label="Close position"
                          size="sm"
                          onClick={() => nexus.closePosition(p.id)}
                          className="hover:text-down"
                        >
                          <X />
                        </IconButton>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
};
