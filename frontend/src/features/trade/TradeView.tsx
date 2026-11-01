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
            return (
              <button
                key={p.id}
                type="button"
                onClick={() => nexus.selectProduct(p.product_id)}
                className={cn(
                  'flex items-center gap-2 rounded-md border px-2.5 py-1 text-xs transition-colors',
                  active
                    ? 'border-amber-400/60 bg-amber-400/15 text-fg shadow-sm'
                    : 'border-line bg-panel/80 text-fg-2 hover:border-line-strong hover:bg-hover'
                )}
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
                  {p.side} {p.leverage}x
                </span>
                <span className="num text-fg-3">{formatPrice(p.mark_price)}</span>
                <span className={cn('num font-semibold', up ? 'text-up' : 'text-down')}>
                  {formatUsd(p.unrealized_pnl, { sign: true })} ({formatPct(p.unrealized_pnl_pct)})
                </span>
              </button>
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
