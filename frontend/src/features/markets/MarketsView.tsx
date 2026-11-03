import React, { useMemo, useState } from 'react';
import { ArrowDown, ArrowUp } from 'lucide-react';
import type { Nexus } from '../../hooks/useNexus';
import type { InstrumentSnapshot } from '../../types';
import { cn } from '../../lib/cn';
import { formatPct, formatPrice, formatSigned, marketKind } from '../../lib/format';
import { Badge, Panel, Segmented } from '../../ui/primitives';
import { ConvictionBar, useMeasuredWidth } from '../../ui/charts';
import { CoinMark } from '../../shell/MarketSwitcher';
import { MarketHeatmap } from '../shared/MarketHeatmap';

/* -------------------------------------------------------------------------- */
/* Signal map: realised volatility (y) vs composite alpha (x)                  */
/* -------------------------------------------------------------------------- */

const SignalMap: React.FC<{
  scanner: InstrumentSnapshot[];
  selected: string;
  gate: number;
  onSelect: (pid: string) => void;
}> = ({ scanner, selected, gate, onSelect }) => {
  const { ref, width } = useMeasuredWidth(520);
  const H = 300;
  const pad = { l: 36, r: 12, t: 12, b: 26 };
  const plotW = Math.max(100, width - pad.l - pad.r);
  const plotH = H - pad.t - pad.b;
  const maxVol = Math.max(60, ...scanner.map((s) => s.realized_vol_ann_pct)) * 1.1;
  const x = (a: number) => pad.l + ((Math.max(-100, Math.min(100, a)) + 100) / 200) * plotW;
  const y = (v: number) => pad.t + (1 - Math.min(1, v / maxVol)) * plotH;

  return (
    <div ref={ref} className="w-full overflow-hidden">
      <svg width={width} height={H} className="block max-w-full">
        {/* gate zones */}
        <rect x={pad.l} y={pad.t} width={x(-gate) - pad.l} height={plotH} fill="rgb(240 82 98 / 0.05)" />
        <rect x={x(gate)} y={pad.t} width={pad.l + plotW - x(gate)} height={plotH} fill="rgb(46 189 133 / 0.05)" />
        {[-gate, gate].map((g) => (
          <line key={g} x1={x(g)} x2={x(g)} y1={pad.t} y2={pad.t + plotH} stroke="rgb(255 255 255 / 0.14)" strokeDasharray="3 3" />
        ))}
        <line x1={x(0)} x2={x(0)} y1={pad.t} y2={pad.t + plotH} stroke="rgb(255 255 255 / 0.08)" />
        {[0.25, 0.5, 0.75, 1].map((f) => (
          <g key={f}>
            <line x1={pad.l} x2={pad.l + plotW} y1={y(maxVol * f)} y2={y(maxVol * f)} stroke="rgb(255 255 255 / 0.04)" />
            <text x={pad.l - 6} y={y(maxVol * f) + 3.5} fill="#70707b" fontSize="10" textAnchor="end" className="num">
              {(maxVol * f).toFixed(0)}%
            </text>
          </g>
        ))}
        <text x={pad.l + 4} y={H - 8} fill="#70707b" fontSize="10.5">← Short bias</text>
        <text x={pad.l + plotW - 4} y={H - 8} fill="#70707b" fontSize="10.5" textAnchor="end">Long bias →</text>
        <text x={x(0)} y={H - 8} fill="#70707b" fontSize="10.5" textAnchor="middle">Signal (α)</text>

        {scanner.map((s) => {
          const sel = s.product_id === selected;
          const col = s.alpha_score >= gate ? '#2ebd85' : s.alpha_score <= -gate ? '#f05262' : '#a4a4af';
          const r = s.contract_type === 'PERP_FUTURE' ? 5 : 4;
          return (
            <g key={s.product_id} className="cursor-pointer" onClick={() => onSelect(s.product_id)}>
              {sel && <circle cx={x(s.alpha_score)} cy={y(s.realized_vol_ann_pct)} r={r + 5} fill="none" stroke="#ededf0" strokeOpacity="0.6" />}
              <circle
                cx={x(s.alpha_score)}
                cy={y(s.realized_vol_ann_pct)}
                r={r}
                fill={s.contract_type === 'PERP_FUTURE' ? col : 'transparent'}
                stroke={col}
                strokeWidth="1.5"
                fillOpacity="0.85"
              />
              <text
                x={x(s.alpha_score) + r + 4}
                y={y(s.realized_vol_ann_pct) + 3.5}
                fill={sel ? '#ededf0' : '#a4a4af'}
                fontSize="10.5"
              >
                {s.root_symbol}
                {s.contract_type === 'SPOT' ? '·s' : ''}
              </text>
            </g>
          );
        })}
      </svg>
      <div className="mt-2 flex items-center gap-4 text-2xs text-fg-3">
        <span className="flex items-center gap-1.5"><span className="h-2 w-2 rounded-full bg-fg-2" /> Perpetual</span>
        <span className="flex items-center gap-1.5"><span className="h-2 w-2 rounded-full border border-fg-2" /> Spot</span>
        <span>Shaded = beyond ±{gate} conviction gate</span>
      </div>
    </div>
  );
};

/* -------------------------------------------------------------------------- */
/* Scanner table                                                               */
/* -------------------------------------------------------------------------- */

type SortKey = 'market' | 'price' | 'change' | 'vel' | 'rvol' | 'vol' | 'z' | 'rsi' | 'obi' | 'alpha';
type Filter = 'ALL' | 'PERP' | 'MACRO' | 'COMMODITIES' | 'SPOT' | 'GATE';

const COLS: { key: SortKey; label: string; get: (s: InstrumentSnapshot) => number | string; align?: 'right' }[] = [
  { key: 'market', label: 'Market', get: (s) => s.root_symbol },
  { key: 'price', label: 'Price', get: (s) => s.price, align: 'right' },
  { key: 'change', label: '24h', get: (s) => s.change_24h_pct, align: 'right' },
  { key: 'vel', label: '5m', get: (s) => s.velocity_5m_pct, align: 'right' },
  { key: 'rvol', label: 'RVOL', get: (s) => s.rvol ?? 1, align: 'right' },
  { key: 'vol', label: 'Volatility', get: (s) => s.realized_vol_ann_pct, align: 'right' },
  { key: 'z', label: 'Z-score', get: (s) => s.z_score, align: 'right' },
  { key: 'rsi', label: 'RSI', get: (s) => s.rsi_14, align: 'right' },
  { key: 'obi', label: 'Book OBI', get: (s) => s.obi_pct, align: 'right' },
  { key: 'alpha', label: 'Signal', get: (s) => s.alpha_score },
];

export const MarketsView: React.FC<{ nexus: Nexus; onOpenMarket: (pid: string) => void }> = ({
  nexus,
  onOpenMarket,
}) => {
  const [sort, setSort] = useState<{ key: SortKey; dir: 1 | -1 }>({ key: 'alpha', dir: -1 });
  const [filter, setFilter] = useState<Filter>('ALL');
  const [search, setSearch] = useState('');
  const [showAllRows, setShowAllRows] = useState(false);
  const gate = nexus.algoConfig?.min_alpha_score ?? 52;

  const rows = useMemo(() => {
    const col = COLS.find((c) => c.key === sort.key)!;
    const q = search.trim().toLowerCase();
    return nexus.scanner
      .filter((s) => {
        if (filter === 'PERP' && s.contract_type !== 'PERP_FUTURE') return false;
        if (filter === 'MACRO' && !['Macro / Index Perp', 'FX / Macro'].includes(s.category || '')) return false;
        if (filter === 'COMMODITIES' && s.category !== 'Commodities') return false;
        if (filter === 'SPOT' && s.contract_type !== 'SPOT') return false;
        if (filter === 'GATE' && s.conviction_abs < gate) return false;
        if (
          q &&
          !s.display_name.toLowerCase().includes(q) &&
          !s.product_id.toLowerCase().includes(q) &&
          !s.root_symbol.toLowerCase().includes(q) &&
          !(s.category || '').toLowerCase().includes(q)
        ) {
          return false;
        }
        return true;
      })
      .sort((a, b) => {
        const va = sort.key === 'alpha' ? a.alpha_score : col.get(a);
        const vb = sort.key === 'alpha' ? b.alpha_score : col.get(b);
        if (typeof va === 'string') return String(va).localeCompare(String(vb)) * sort.dir;
        return ((va as number) - (vb as number)) * sort.dir;
      });
  }, [nexus.scanner, sort, filter, gate, search]);

  const visibleRows = showAllRows || search.trim() ? rows : rows.slice(0, 60);

  const toggleSort = (key: SortKey) =>
    setSort((s) => (s.key === key ? { key, dir: (s.dir * -1) as 1 | -1 } : { key, dir: -1 }));

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <div className="xl:col-span-7">
          <MarketHeatmap
            scanner={nexus.scanner}
            tickDir={nexus.tickDir}
            selectedProduct={nexus.selectedProduct}
            onSelect={onOpenMarket}
            size="lg"
          />
        </div>
        <Panel className="xl:col-span-5" title="Signal map" description="Volatility vs directional signal (top 40)">
          <SignalMap scanner={nexus.scanner.slice(0, 40)} selected={nexus.selectedProduct} gate={gate} onSelect={onOpenMarket} />
        </Panel>
      </div>

      <Panel
        title="Scanner"
        description={`${rows.length} of ${nexus.scanner.length} markets`}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <input
              type="search"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search coin…"
              className="input h-7 w-36 text-xs sm:w-44"
            />
            <Segmented<Filter>
              value={filter}
              onChange={setFilter}
              options={[
                { value: 'ALL', label: 'All' },
                { value: 'PERP', label: 'Perps' },
                { value: 'MACRO', label: 'Indices & FX' },
                { value: 'COMMODITIES', label: 'Commodities' },
                { value: 'SPOT', label: 'Spot' },
                { value: 'GATE', label: `≥ ${gate}` },
              ]}
            />
          </div>
        }
        flush
      >
        <div className="overflow-x-auto">
          <table className="w-full min-w-[940px] text-left text-xs">
            <thead className="text-2xs text-fg-3">
              <tr className="border-b border-line">
                {COLS.map((c) => (
                  <th
                    key={c.key}
                    className={cn('px-3 py-2 font-medium first:pl-4', c.align === 'right' && 'text-right')}
                  >
                    <button
                      type="button"
                      onClick={() => toggleSort(c.key)}
                      className={cn(
                        'inline-flex items-center gap-1 transition-colors hover:text-fg',
                        sort.key === c.key && 'text-fg'
                      )}
                    >
                      {c.label}
                      {sort.key === c.key &&
                        (sort.dir === -1 ? <ArrowDown className="h-3 w-3" /> : <ArrowUp className="h-3 w-3" />)}
                    </button>
                  </th>
                ))}
                <th className="px-4 py-2" />
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {visibleRows.map((s) => {
                const sel = s.product_id === nexus.selectedProduct;
                const dir = nexus.tickDir[s.product_id];
                return (
                  <tr
                    key={s.product_id}
                    onClick={() => onOpenMarket(s.product_id)}
                    className={cn('cursor-pointer transition-colors hover:bg-white/[0.02]', sel && 'bg-accent/[0.06]')}
                  >
                    <td className="py-2.5 pl-4 pr-3">
                      <div className="flex items-center gap-2.5">
                        <CoinMark symbol={s.root_symbol} size={22} />
                        <div>
                          <div className="flex items-center gap-1.5">
                            <span className="text-sm font-medium text-fg">{s.root_symbol}</span>
                            <span className="text-2xs text-fg-3">
                              {marketKind(s.contract_type)}
                              {s.contract_type === 'PERP_FUTURE' ? ` · ${s.max_leverage}x` : ''}
                            </span>
                          </div>
                          <div className="font-mono text-[10px] text-fg-4">{s.product_id}</div>
                        </div>
                      </div>
                    </td>
                    <td className={cn('num px-3 py-2.5 text-right', dir === 'up' ? 'text-up' : dir === 'down' ? 'text-down' : 'text-fg')}>
                      {formatPrice(s.price)}
                    </td>
                    <td className={cn('num px-3 py-2.5 text-right', s.change_24h_pct >= 0 ? 'text-up' : 'text-down')}>
                      {formatPct(s.change_24h_pct)}
                    </td>
                    <td className={cn('num px-3 py-2.5 text-right', s.velocity_5m_pct >= 0 ? 'text-up' : 'text-down')}>
                      {formatPct(s.velocity_5m_pct)}
                    </td>
                    <td
                      className={cn(
                        'num px-3 py-2.5 text-right font-medium',
                        (s.rvol ?? 1) >= 1.5
                          ? 'text-up'
                          : (s.rvol ?? 1) >= 0.75
                          ? 'text-amber-300'
                          : 'text-fg-3'
                      )}
                    >
                      {(s.rvol ?? 1).toFixed(2)}x
                    </td>
                    <td className="num px-3 py-2.5 text-right text-fg-2">{s.realized_vol_ann_pct.toFixed(1)}%</td>
                    <td className={cn('num px-3 py-2.5 text-right', Math.abs(s.z_score) >= 2 ? 'text-fg' : 'text-fg-2')}>
                      {formatSigned(s.z_score, 2)}σ
                    </td>
                    <td className={cn('num px-3 py-2.5 text-right', s.rsi_14 >= 70 ? 'text-down' : s.rsi_14 <= 30 ? 'text-up' : 'text-fg-2')}>
                      {s.rsi_14.toFixed(0)}
                    </td>
                    <td className={cn('num px-3 py-2.5 text-right', s.obi_pct >= 0 ? 'text-up' : 'text-down')}>
                      {formatSigned(s.obi_pct, 1)}%
                    </td>
                    <td className="px-3 py-2.5">
                      <div className="flex w-44 items-center gap-2">
                        <ConvictionBar
                          value={s.conviction_abs}
                          threshold={gate}
                          tone={s.conviction_abs >= gate ? (s.alpha_score >= 0 ? 'up' : 'down') : 'neutral'}
                        />
                        <span
                          className={cn(
                            'num w-8 shrink-0 text-right font-medium',
                            s.alpha_score >= 0 ? 'text-up' : 'text-down'
                          )}
                        >
                          {formatSigned(s.alpha_score, 0)}
                        </span>
                      </div>
                    </td>
                    <td className="px-4 py-2.5" onClick={(e) => e.stopPropagation()}>
                      <div className="flex justify-end gap-1">
                        <button
                          type="button"
                          onClick={() => nexus.openOrder(s.product_id, 'LONG')}
                          className="h-6 rounded px-2 text-2xs font-medium text-up transition-colors hover:bg-up/10"
                        >
                          Long
                        </button>
                        <button
                          type="button"
                          onClick={() => nexus.openOrder(s.product_id, 'SHORT')}
                          className="h-6 rounded px-2 text-2xs font-medium text-down transition-colors hover:bg-down/10"
                        >
                          Short
                        </button>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        {!search.trim() && rows.length > 60 && (
          <div className="border-t border-line p-3 text-center">
            <button
              type="button"
              onClick={() => setShowAllRows((v) => !v)}
              className="rounded-md border border-line bg-raised px-3 py-1.5 text-xs font-medium text-fg-2 transition-colors hover:border-line-strong hover:text-fg"
            >
              {showAllRows ? 'Show top 60 rows' : `Show all ${rows.length} rows`}
            </button>
          </div>
        )}
      </Panel>
      {rows.length === 0 && <Badge>No markets match this filter</Badge>}
    </div>
  );
};
