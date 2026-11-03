import React from 'react';
import type { Nexus } from '../../hooks/useNexus';
import { MarketHeatmap } from '../shared/MarketHeatmap';
import { PositionsTable } from '../trade/PositionsTable';
import { ActivityTimeline } from './ActivityTimeline';
import { DecisionFunnel } from './DecisionFunnel';
import { KpiStrip } from './KpiStrip';
import { Pipeline } from './Pipeline';
import { ReasoningPanel } from './ReasoningPanel';
import { RunHistory } from './RunHistory';

/** Infographics-first overview of what the autonomous agent is doing right now. */
export const AgentView: React.FC<{ nexus: Nexus; onOpenMarket: (pid: string) => void }> = ({
  nexus,
  onOpenMarket,
}) => (
  <div className="space-y-4">
    <KpiStrip nexus={nexus} />
    <PositionsTable nexus={nexus} onOpenMarket={onOpenMarket} />
    <Pipeline nexus={nexus} />
    <div id="agent-runs" className="scroll-mt-20">
      <RunHistory nexus={nexus} />
    </div>
    <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
      <div className="xl:col-span-7">
        <ReasoningPanel nexus={nexus} />
      </div>
      <div className="xl:col-span-5">
        <DecisionFunnel nexus={nexus} onOpenMarket={onOpenMarket} />
      </div>
      <div className="xl:col-span-7">
        <MarketHeatmap
          scanner={nexus.scanner}
          tickDir={nexus.tickDir}
          selectedProduct={nexus.selectedProduct}
          onSelect={onOpenMarket}
        />
      </div>
      <div className="xl:col-span-5">
        <ActivityTimeline nexus={nexus} />
      </div>
    </div>
  </div>
);
