import React, { useMemo, useRef, useState } from 'react';
import { ChevronDown, Search, Star } from 'lucide-react';
import type { InstrumentSnapshot, Position } from '../types';
import { cn } from '../lib/cn';
import { formatPct, formatPrice, formatUsd, marketKind } from '../lib/format';
import { Segmented, useDismiss } from '../ui/primitives';

const STARRED_KEY = 'nexus.starred_markets';

interface Props {
  scanner: InstrumentSnapshot[];
  positions?: Position[];
  selectedProduct: string;
  onSelect: (productId: string) => void;
  variant?: 'compact' | 'large';
}

type Filter = 'ALL' | 'STARRED' | 'PERP' | 'MACRO' | 'SPOT';

export const MarketSwitcher: React.FC<Props> = ({
  scanner,
  positions = [],
  selectedProduct,
  onSelect,
  variant = 'compact',
}) => {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState<Filter>('ALL');
  const [cursor, setCursor] = useState(0);
  const [starred, setStarred] = useState<Set<string>>(() => {
    try {
      const raw = localStorage.getItem(STARRED_KEY);
      return raw ? new Set(JSON.parse(raw)) : new Set();
    } catch {
      return new Set();
    }
  });
  const ref = useRef<HTMLDivElement>(null);
  useDismiss(open, () => setOpen(false), [ref]);

  const toggleStar = (e: React.MouseEvent, pid: string) => {
    e.stopPropagation();
    setStarred((prev) => {
      const next = new Set(prev);
      if (next.has(pid)) next.delete(pid);
      else next.add(pid);
      try {
        localStorage.setItem(STARRED_KEY, JSON.stringify([...next]));
      } catch {}
      return next;
    });
  };

  const posByPid = useMemo(() => {
    const map = new Map<string, Position>();
    for (const p of positions) {
      map.set(p.product_id, p);
    }
    return map;
  }, [positions]);

  const current = scanner.find((s) => s.product_id === selectedProduct);
  const currentPos = posByPid.get(selectedProduct);

  const list = useMemo(() => {
    const q = query.trim().toLowerCase();
    return scanner
      .filter((m) => {
        const inPos = posByPid.has(m.product_id);
        const isStar = inPos || starred.has(m.product_id);
        if (filter === 'STARRED' && !isStar) return false;
        if (filter === 'PERP' && m.contract_type !== 'PERP_FUTURE') return false;
        if (filter === 'MACRO' && !['Macro / Index Perp', 'Commodities', 'FX / Macro'].includes(m.category || '')) return false;
        if (filter === 'SPOT' && m.contract_type !== 'SPOT') return false;
        if (!q) return true;
        return (
          m.display_name.toLowerCase().includes(q) ||
          m.product_id.toLowerCase().includes(q) ||
          m.root_symbol.toLowerCase().includes(q) ||
          (m.category || '').toLowerCase().includes(q)
        );
      })
      .sort((a, b) => {
        const aPos = posByPid.has(a.product_id) ? 1 : 0;
        const bPos = posByPid.has(b.product_id) ? 1 : 0;
        if (aPos !== bPos) return bPos - aPos;

        const aStar = starred.has(a.product_id) ? 1 : 0;
        const bStar = starred.has(b.product_id) ? 1 : 0;
        if (aStar !== bStar) return bStar - aStar;

        return a.contract_type === b.contract_type
          ? b.quote_volume_24h - a.quote_volume_24h
          : a.contract_type === 'PERP_FUTURE'
          ? -1
          : 1;
      });
  }, [scanner, query, filter, posByPid, starred]);

  const choose = (pid: string) => {
    onSelect(pid);
    setOpen(false);
    setQuery('');
  };

  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setCursor((c) => Math.min(list.length - 1, c + 1));
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      setCursor((c) => Math.max(0, c - 1));
    } else if (e.key === 'Enter' && list[cursor]) {
      e.preventDefault();
      choose(list[cursor].product_id);
    }
  };

  const up = (current?.change_24h_pct ?? 0) >= 0;

  return (
    <div ref={ref} className="relative min-w-0">
      {variant === 'large' ? (
        <button
          type="button"
          onClick={() => setOpen((o) => !o)}
          className="group flex items-center gap-3 rounded-md px-1.5 py-1 -mx-1.5 transition-colors hover:bg-hover"
        >
          <CoinMark symbol={current?.root_symbol || '—'} size={32} />
          <div className="text-left">
            <div className="flex items-center gap-2">
              {(currentPos || starred.has(selectedProduct)) && (
                <Star className="h-4 w-4 fill-amber-400 text-amber-400" />
              )}
              <span className="text-base font-semibold tracking-tight text-fg">
                {current?.display_name || 'Select market'}
              </span>
              {currentPos && (
                <span
                  className={cn(
                    'rounded px-1.5 py-0.5 text-[10px] font-semibold',
                    currentPos.side === 'LONG' ? 'bg-up/15 text-up' : 'bg-down/15 text-down'
                  )}
                >
                  {currentPos.side} · {formatUsd(currentPos.unrealized_pnl, { sign: true })}
                </span>
              )}
              <ChevronDown
                className={cn(
                  'h-4 w-4 text-fg-3 transition-transform group-hover:text-fg',
                  open && 'rotate-180'
                )}
              />
            </div>
            <div className="font-mono text-2xs text-fg-3">{selectedProduct}</div>
          </div>
        </button>
      ) : (
        <button
          type="button"
          onClick={() => setOpen((o) => !o)}
          className={cn(
            'flex h-8 min-w-0 items-center gap-1.5 rounded-md border border-line bg-panel pl-1.5 pr-1.5 transition-colors hover:border-line-strong hover:bg-hover sm:gap-2 sm:pr-2',
            open && 'border-line-strong bg-hover'
          )}
        >
          {(currentPos || starred.has(selectedProduct)) && (
            <Star className="h-3.5 w-3.5 shrink-0 fill-amber-400 text-amber-400" />
          )}
          <CoinMark symbol={current?.root_symbol || '—'} size={18} />
          <span className="truncate text-xs font-medium text-fg sm:hidden">
            {current?.root_symbol || 'Mkt'}
          </span>
          <span className="hidden truncate text-sm font-medium text-fg sm:inline">
            {current?.display_name || 'Market'}
          </span>
          <span className="num hidden text-sm text-fg-2 md:inline">
            {current ? formatPrice(current.price) : ''}
          </span>
          {current && (
            <span className={cn('num hidden text-xs md:inline', up ? 'text-up' : 'text-down')}>
              {formatPct(current.change_24h_pct)}
            </span>
          )}
          <ChevronDown className="h-3.5 w-3.5 shrink-0 text-fg-3" />
        </button>
      )}

      {open && (
        <div className="z-50 animate-fade-in rounded-lg bg-raised shadow-pop max-sm:fixed max-sm:inset-x-3 max-sm:top-[60px] max-sm:w-auto sm:absolute sm:left-0 sm:top-full sm:mt-1.5 sm:w-[410px] sm:max-w-[calc(100vw-24px)]">
          <div className="flex items-center gap-2 border-b border-line px-3">
            <Search className="h-4 w-4 shrink-0 text-fg-3" />
            <input
              autoFocus
              value={query}
              onChange={(e) => {
                setQuery(e.target.value);
                setCursor(0);
              }}
              onKeyDown={onKeyDown}
              placeholder="Search markets"
              className="h-10 w-full bg-transparent text-sm text-fg outline-none placeholder:text-fg-4"
            />
          </div>
          <div className="flex items-center justify-between px-3 py-2">
            <Segmented<Filter>
              value={filter}
              onChange={(f) => {
                setFilter(f);
                setCursor(0);
              }}
              options={[
                { value: 'ALL', label: 'All' },
                { value: 'STARRED', label: `★ (${posByPid.size + starred.size})` },
                { value: 'PERP', label: 'Perps' },
                { value: 'MACRO', label: 'Macro/Cmdty' },
                { value: 'SPOT', label: 'Spot' },
              ]}
            />
            <span className="text-2xs text-fg-3">{list.length} markets</span>
          </div>
          <div className="grid grid-cols-[1fr_auto_auto] gap-x-4 px-3 pb-1 text-2xs text-fg-3">
            <span>Market (★ Active &amp; Pinned First)</span>
            <span className="text-right">Price</span>
            <span className="w-14 text-right">24h</span>
          </div>
          <div className="max-h-[340px] overflow-y-auto px-1 pb-1">
            {list.slice(0, query.trim() ? 150 : 80).map((m, i) => {
              const sel = m.product_id === selectedProduct;
              const chUp = m.change_24h_pct >= 0;
              const activePos = posByPid.get(m.product_id);
              const isStar = Boolean(activePos) || starred.has(m.product_id);
              return (
                <button
                  key={m.product_id}
                  type="button"
                  onMouseEnter={() => setCursor(i)}
                  onClick={() => choose(m.product_id)}
                  className={cn(
                    'grid w-full grid-cols-[1fr_auto_auto] items-center gap-x-4 rounded-md px-2 py-1.5 text-left',
                    i === cursor ? 'bg-white/[0.05]' : '',
                    activePos ? 'bg-amber-500/[0.07]' : '',
                    sel && 'bg-accent/10'
                  )}
                >
                  <span className="flex min-w-0 items-center gap-2">
                    <span
                      role="button"
                      tabIndex={-1}
                      onClick={(e) => toggleStar(e, m.product_id)}
                      title={activePos ? 'Active position (auto-pinned to top)' : isStar ? 'Unpin market' : 'Star & pin to top'}
                      className="flex h-5 w-5 shrink-0 items-center justify-center rounded hover:bg-white/10"
                    >
                      <Star
                        className={cn(
                          'h-3.5 w-3.5 transition-colors',
                          isStar ? 'fill-amber-400 text-amber-400' : 'text-fg-4 hover:text-fg-2'
                        )}
                      />
                    </span>
                    <CoinMark symbol={m.root_symbol} size={22} />
                    <span className="min-w-0">
                      <span className="flex items-center gap-1.5">
                        <span className="truncate text-sm font-medium text-fg">
                          {m.contract_type === 'PERP_FUTURE' ? m.display_name : m.root_symbol}
                        </span>
                        {activePos ? (
                          <span
                            className={cn(
                              'rounded px-1.5 py-0.5 text-[10px] font-semibold',
                              activePos.side === 'LONG' ? 'bg-up/20 text-up' : 'bg-down/20 text-down'
                            )}
                          >
                            {activePos.side} {formatUsd(activePos.unrealized_pnl, { sign: true })}
                          </span>
                        ) : (
                          <span className="text-2xs text-fg-3">
                            {marketKind(m.contract_type)}
                            {m.contract_type === 'PERP_FUTURE' ? ` · ${m.max_leverage}x` : ''}
                          </span>
                        )}
                      </span>
                      <span className="block truncate font-mono text-[10px] text-fg-4">
                        {m.product_id}
                      </span>
                    </span>
                  </span>
                  <span className="num text-right text-sm text-fg">{formatPrice(m.price)}</span>
                  <span
                    className={cn('num w-14 text-right text-xs', chUp ? 'text-up' : 'text-down')}
                  >
                    {formatPct(m.change_24h_pct)}
                  </span>
                </button>
              );
            })}
            {!query.trim() && list.length > 80 && (
              <div className="px-3 py-2 text-center text-2xs text-fg-3">
                Showing top 80 by volume · type above to search all {list.length} markets
              </div>
            )}
            {!list.length && (
              <div className="px-3 py-6 text-center text-xs text-fg-3">No markets match.</div>
            )}
          </div>
        </div>
      )}
    </div>
  );
};

/* Deterministic monochrome coin glyph — no external logo assets required. */
const COIN_HUES: Record<string, number> = {
  BTC: 33,
  ETH: 230,
  SOL: 275,
  XRP: 205,
  ZEC: 45,
  SUI: 195,
  AVAX: 0,
  NEAR: 160,
  HYPE: 165,
  ONDO: 220,
};

export const CoinMark: React.FC<{ symbol: string; size?: number }> = ({ symbol, size = 24 }) => {
  const hue =
    COIN_HUES[symbol] ??
    [...symbol].reduce((acc, ch) => (acc * 31 + ch.charCodeAt(0)) % 360, 7);
  return (
    <span
      className="inline-flex shrink-0 items-center justify-center rounded-full font-semibold"
      style={{
        width: size,
        height: size,
        fontSize: Math.max(8, size * 0.36),
        background: `hsl(${hue} 55% 55% / 0.16)`,
        color: `hsl(${hue} 70% 72%)`,
        boxShadow: `inset 0 0 0 1px hsl(${hue} 60% 60% / 0.25)`,
      }}
    >
      {symbol.slice(0, symbol.length > 3 ? 2 : 3)}
    </span>
  );
};
