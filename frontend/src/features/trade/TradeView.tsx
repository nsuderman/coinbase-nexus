import React from 'react';
import type { Nexus } from '../../hooks/useNexus';
import { PositionsTable } from './PositionsTable';
import { PriceChart } from './PriceChart';
import { DepthPanel, MarketHeader, OrderTicket, SignalPanel } from './TradePanels';

export const TradeView: React.FC<{ nexus: Nexus; onAskAbout: (pid: string) => void }> = ({
  nexus,
  onAskAbout,
}) => {
  const snap =
    nexus.scanner.find((s) => s.product_id === nexus.selectedProduct) ?? nexus.chartData?.snapshot;

  return (
    <div className="space-y-4">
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
