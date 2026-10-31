import React, { useState } from 'react';
import type { InstrumentSnapshot } from '../../types';
import { cn } from '../../lib/cn';
import { formatPct, formatPrice, formatSigned } from '../../lib/format';
import { Panel, Segmented } from '../../ui/primitives';

type Mode = 'signal' | 'change' | 'vol';

const UP = '46 189 133';
const DOWN = '240 82 98';
const WARN = '240 170 60';

function tileStyle(m: InstrumentSnapshot, mode: Mode): React.CSSProperties {
  let v = 0;
  let scale = 1;
  let rgb = UP;
  if (mode === 'signal') {
    v = m.alpha_score;
    scale = 70;
  } else if (mode === 'change') {
    v = m.change_24h_pct;
    scale = 6;
  } else {
    v = m.realized_vol_ann_pct;
    scale = 120;
    rgb = WARN;
  }
  const i = Math.min(1, Math.abs(v) / scale);
  const color = mode === 'vol' ? rgb : v >= 0 ? UP : DOWN;
  return {
    background: `rgb(${color} / ${0.04 + i * 0.32})`,
    boxShadow: `inset 0 0 0 1px rgb(${color} / ${0.06 + i * 0.22})`,
  };
}

export const MarketHeatmap: React.FC<{
  scanner: InstrumentSnapshot[];
  tickDir: Record<string, 'up' | 'down'>;
  selectedProduct: string;
  onSelect: (pid: string) => void;
  size?: 'md' | 'lg';
  title?: string;
}> = ({ scanner, tickDir, selectedProduct, onSelect, size = 'md', title = 'Market map' }) => {
  const [mode, setMode] = useState<Mode>('signal');
  const [showAll, setShowAll] = useState(false);
  const perpsAll = scanner.filter((s) => s.contract_type === 'PERP_FUTURE');
  const spotsAll = scanner.filter((s) => s.contract_type === 'SPOT');
  const cap = showAll ? 999 : size === 'lg' ? 32 : 18;
  const groups: { label: string; items: InstrumentSnapshot[]; total: number }[] = [
    {
      label: 'Perpetuals & futures',
      items: perpsAll.slice(0, cap),
      total: perpsAll.length,
    },
    {
      label: 'USD Spot',
      items: spotsAll.slice(0, cap),
      total: spotsAll.length,
    },
  ];
  const hiddenCount = Math.max(0, perpsAll.length - Math.min(perpsAll.length, cap)) + Math.max(0, spotsAll.length - Math.min(spotsAll.length, cap));

  return (
    <Panel
      title={title}
      description={`${scanner.length} live markets (${perpsAll.length} perps/futures · ${spotsAll.length} spot)`}
      actions={
        <Segmented<Mode>
          value={mode}
          onChange={setMode}
          options={[
            { value: 'signal', label: 'Signal' },
            { value: 'change', label: '24h' },
            { value: 'vol', label: 'Volatility' },
          ]}
        />
      }
    >
      <div className="space-y-3">
        {groups.map((g) =>
          g.items.length ? (
            <div key={g.label}>
              <div className="label mb-1.5">
                {g.label} <span className="num text-fg-4">({g.items.length} of {g.total})</span>
              </div>
              <div
                className={cn(
                  'grid gap-1.5',
                  size === 'lg'
                    ? 'grid-cols-[repeat(auto-fill,minmax(140px,1fr))]'
                    : 'grid-cols-[repeat(auto-fill,minmax(108px,1fr))]'
                )}
              >
                {g.items.map((m) => {
                  const sel = m.product_id === selectedProduct;
                  const dir = tickDir[m.product_id];
                  const metric =
                    mode === 'signal'
                      ? `${formatSigned(m.alpha_score, 0)} α`
                      : mode === 'change'
                      ? formatPct(m.change_24h_pct)
                      : `${m.realized_vol_ann_pct.toFixed(0)}% vol`;
                  return (
                    <button
                      key={m.product_id}
                      type="button"
                      onClick={() => onSelect(m.product_id)}
                      style={tileStyle(m, mode)}
                      className={cn(
                        'group relative rounded-md text-left transition-[transform,filter] hover:brightness-125',
                        size === 'lg' ? 'p-3' : 'px-2.5 py-2',
                        sel && 'outline outline-1 outline-offset-1 outline-fg/70'
                      )}
                    >
                      <div className="flex items-center justify-between gap-1">
                        <span className="truncate text-sm font-semibold text-fg">
                          {m.contract_type === 'PERP_FUTURE' ? m.display_name.replace(' PERP', '') : m.root_symbol}
                        </span>
                        <span
                          className={cn(
                            'h-0 w-0 border-x-[3.5px] border-x-transparent transition-opacity',
                            dir === 'down'
                              ? 'border-t-[4px] border-t-down'
                              : 'border-b-[4px] border-b-up',
                            !dir && 'opacity-0'
                          )}
                        />
                      </div>
                      <div className="num mt-0.5 truncate text-xs text-fg-2">{formatPrice(m.price)}</div>
                      <div className="num mt-1 truncate text-xs font-medium text-fg">{metric}</div>
                      {size === 'lg' && (
                        <div className="mt-1 truncate text-2xs text-fg-3">{m.signal.toLowerCase()}</div>
                      )}
                    </button>
                  );
                })}
              </div>
            </div>
          ) : null
        )}
        {(hiddenCount > 0 || showAll) && (
          <div className="pt-1 text-center">
            <button
              type="button"
              onClick={() => setShowAll((v) => !v)}
              className="rounded-md border border-line bg-raised px-3 py-1.5 text-xs font-medium text-fg-2 transition-colors hover:border-line-strong hover:text-fg"
            >
              {showAll ? 'Show top markets only' : `Show all ${scanner.length} markets (+${hiddenCount} more)`}
            </button>
          </div>
        )}
      </div>
    </Panel>
  );
};
