import React from 'react';
import { Star } from 'lucide-react';
import type { Nexus } from '../../hooks/useNexus';
import { cn } from '../../lib/cn';
import { formatPct, formatPrice, formatUsd } from '../../lib/format';
import { CoinMark } from '../../shell/MarketSwitcher';
import { PositionsTable } from './PositionsTable';
import { PriceChart } from './PriceChart';
import { DepthPanel, MarketHeader, OrderTicket, SignalPanel } from './TradePanels';

export const TradeView: React.FC<{ nexus: Nexus; onAskAbout: (pid: string) => void }> = ({
  nexus,
  onAskAbout,
}) => {
  const [confirmScaleId, setConfirmScaleId] = React.useState<string | null>(null);
  const snap =
    nexus.scanner.find((s) => s.product_id === nexus.selectedProduct) ?? nexus.chartData?.snapshot;
  const positions = nexus.portfolio?.positions ?? [];

  return (
    <div className="space-y-4">
      {positions.length > 0 && (
        <div className="flex flex-wrap items-center gap-2 rounded-lg border border-amber-500/25 bg-amber-500/[0.04] px-3 py-2">
          <span className="flex items-center gap-1.5 pr-1 text-2xs font-semibold uppercase tracking-wider text-amber-400">
            <Star className="h-3.5 w-3.5 fill-amber-400 text-amber-400" />
            Active Trades ({positions.length})
          </span>
          {positions.map((p) => {
            const active = p.product_id === nexus.selectedProduct;
            const root =
              nexus.scanner.find((s) => s.product_id === p.product_id)?.root_symbol ||
              p.product_id.split('-')[0];
            const up = p.unrealized_pnl >= 0;
            const csize = p.contract_size || 1;
            const oldC = p.contracts || 1;
            const oldQty = p.base_quantity || oldC * csize;
            const addNotional = csize * p.mark_price;
            const addMargin = addNotional / (p.leverage || 4);
            const newAvg = (p.entry_price * oldQty + p.mark_price * csize) / (oldQty + csize);
            return (
              <div
                key={p.id}
                className={cn(
                  'flex items-center gap-1.5 rounded-md border px-2 py-1 text-xs transition-colors',
                  active
                    ? 'border-amber-400/60 bg-amber-400/15 text-fg shadow-sm'
                    : 'border-line bg-panel/80 text-fg-2 hover:border-line-strong hover:bg-hover'
                )}
              >
                <button
                  type="button"
                  onClick={() => nexus.selectProduct(p.product_id)}
                  className="flex items-center gap-2 text-left"
                >
                  <Star className="h-3 w-3 shrink-0 fill-amber-400 text-amber-400" />
                  <CoinMark symbol={root} size={18} />
                  <span className="font-medium text-fg">{p.display_name}</span>
                  <span
                    className={cn(
                      'rounded px-1 py-0.5 text-[10px] font-semibold',
                      p.side === 'LONG' ? 'bg-up/15 text-up' : 'bg-down/15 text-down'
                    )}
                  >
                    {p.contracts ? `${p.contracts}x ` : ''}{p.side} {p.leverage}x
                  </span>
                  <span className="num text-fg-3">{formatPrice(p.mark_price)}</span>
                  <span className={cn('num font-semibold', up ? 'text-up' : 'text-down')}>
                    {formatUsd(p.unrealized_pnl, { sign: true })} ({formatPct(p.unrealized_pnl_pct)})
                  </span>
                </button>
                {confirmScaleId === p.id ? (
                  <div
                    className="ml-1 flex flex-wrap items-center gap-1.5 rounded border border-accent/50 bg-bg-2 px-2 py-1 text-[10px] shadow-md"
                    onClick={(e) => e.stopPropagation()}
                  >
                    <span className="num text-fg-2">
                      Size <strong className="text-accent">{oldC}x→{oldC + 1}x</strong> · +{formatUsd(addNotional, { decimals: 0 })} notional (+{formatUsd(addMargin, { decimals: 0 })} margin) · Avg{' '}
                      <strong className="text-fg">{formatPrice(p.entry_price)}→{formatPrice(newAvg)}</strong>
                    </span>
                    <button
                      type="button"
                      onClick={() => {
                        setConfirmScaleId(null);
                        nexus.scaleInPosition(p.id, 1);
                      }}
                      className="rounded bg-accent px-2 py-0.5 font-semibold text-bg hover:opacity-90"
                    >
                      Confirm +1x
                    </button>
                    <button
                      type="button"
                      onClick={() => setConfirmScaleId(null)}
                      className="rounded border border-line px-1.5 py-0.5 text-fg-3 hover:text-fg"
                    >
                      Cancel
                    </button>
                  </div>
                ) : (
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      setConfirmScaleId(p.id);
                    }}
                    title={`Preview adding +1 contract to ${p.display_name} (${formatUsd(addNotional, { decimals: 0 })} notional)`}
                    className="ml-0.5 rounded border border-accent/40 bg-accent/15 px-1.5 py-0.5 text-[10px] font-semibold text-accent transition-colors hover:bg-accent/25"
                  >
                    +1x
                  </button>
                )}
              </div>
            );
          })}
        </div>
      )}
      <MarketHeader nexus={nexus} snap={snap} />
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-[minmax(0,1fr)_320px] 2xl:grid-cols-[minmax(0,1fr)_300px_320px]">
        <div className="min-w-0 space-y-4">
          <PriceChart
            chartData={nexus.chartData}
            timeframe={nexus.timeframe}
            onTimeframe={nexus.setTimeframe}
            positions={nexus.portfolio?.positions ?? []}
            onScaleIn={nexus.scaleInPosition}
            onUpdateBrackets={nexus.updatePositionBrackets}
            onOpenContracts={(pid, side, contracts) => {
              const s = nexus.scanner.find((x) => x.product_id === pid) ?? nexus.chartData?.snapshot;
              const unitNotional = (s?.price || 0) * (s?.contract_size || 1);
              return nexus.openOrder(pid, side, {
                notional_usd: unitNotional > 0 ? unitNotional * contracts : undefined,
                rationale: `Manual Chart +${contracts}x ${side} Setup`,
              });
            }}
          />
          <PositionsTable nexus={nexus} />
        </div>
        <div className="hidden min-w-0 space-y-4 2xl:block">
          <DepthPanel book={nexus.chartData?.orderbook} tape={nexus.tape} productId={nexus.selectedProduct} />
        </div>
        <div className="min-w-0 space-y-4">
          <OrderTicket nexus={nexus} snap={snap} />
          <SignalPanel snap={snap} onAsk={() => onAskAbout(nexus.selectedProduct)} />
          <div className="2xl:hidden">
            <DepthPanel book={nexus.chartData?.orderbook} tape={nexus.tape} productId={nexus.selectedProduct} />
          </div>
        </div>
      </div>
    </div>
  );
};
