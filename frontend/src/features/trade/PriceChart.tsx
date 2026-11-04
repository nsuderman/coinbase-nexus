import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Check, ChevronLeft, ChevronRight, Clock, RotateCcw, SlidersHorizontal, ZoomIn, ZoomOut } from 'lucide-react';
import type { ChartSeriesData, EnrichedCandle, Position } from '../../types';
import type { Timeframe } from '../../hooks/useNexus';
import { useNow } from '../../hooks/useNow';
import { cn } from '../../lib/cn';
import { formatPrice, formatPriceBare, formatUsd } from '../../lib/format';
import { MenuItem, Popover, Segmented, Skeleton } from '../../ui/primitives';
import { niceTicks, useMeasuredWidth } from '../../ui/charts';

const C = {
  up: '#2ebd85',
  down: '#f05262',
  tp1: '#22d3ee',
  grid: 'rgba(255,255,255,0.045)',
  axis: '#70707b',
  ema9: '#5c8dff',
  ema21: '#a395ff',
  vwap: '#f0aa3c',
  bb: 'rgba(255,255,255,0.16)',
};

type Indicator = 'ema' | 'vwap' | 'bb' | 'rsi';
type BracketKey = 'stop' | 'tp1' | 'tp2';

const roundBracketPrice = (raw: number, refPx: number): number => {
  const v = Math.max(0.00001, raw);
  if (refPx >= 1000) return Number(v.toFixed(2));
  if (refPx >= 10) return Number(v.toFixed(3));
  if (refPx >= 1) return Number(v.toFixed(4));
  return Number(v.toFixed(5));
};

interface Props {
  chartData: ChartSeriesData | null;
  timeframe: Timeframe;
  onTimeframe: (tf: Timeframe) => void;
  positions: Position[];
  onScaleIn?: (posId: string, contracts: number) => Promise<void>;
  onOpenContracts?: (productId: string, side: 'LONG' | 'SHORT', contracts: number) => Promise<void>;
  onUpdateBrackets?: (
    posId: string,
    brackets: { stop_loss?: number; take_profit?: number; tp1_price?: number }
  ) => Promise<void>;
}

export const PriceChart: React.FC<Props> = ({
  chartData,
  timeframe,
  onTimeframe,
  positions,
  onScaleIn,
  onOpenContracts,
  onUpdateBrackets,
}) => {
  const { ref, width } = useMeasuredWidth(900);
  const svgRef = useRef<SVGSVGElement | null>(null);
  const [style, setStyle] = useState<'candles' | 'line'>('candles');
  const [ind, setInd] = useState<Record<Indicator, boolean>>({
    ema: true,
    vwap: true,
    bb: true,
    rsi: true,
  });
  const [hover, setHover] = useState<{ idx: number; y: number } | null>(null);
  const [visibleCount, setVisibleCount] = useState<number | null>(null);
  const [panOffset, setPanOffset] = useState<number>(0);
  const [isDragging, setIsDragging] = useState<boolean>(false);
  const [fitBracket, setFitBracket] = useState<boolean>(true);
  const [scalingBusy, setScalingBusy] = useState<boolean>(false);
  const [pendingAction, setPendingAction] = useState<
    | { mode: 'scale'; contracts: number }
    | { mode: 'open'; side: 'LONG' | 'SHORT'; contracts: number }
    | null
  >(null);
  const [draggingBracket, setDraggingBracket] = useState<{
    field: BracketKey;
    label: string;
    oldPrice: number;
    currentPrice: number;
  } | null>(null);
  const [pendingBracket, setPendingBracket] = useState<{
    field: BracketKey;
    label: string;
    oldPrice: number;
    newPrice: number;
    inputText: string;
    remove?: boolean;
  } | null>(null);
  const dragRef = useRef<{ startX: number; startOffset: number; step: number } | null>(null);
  const nowMs = useNow(1000);
  const candleCountdown = useMemo(() => {
    const tfSec =
      timeframe === '1m'
        ? 60
        : timeframe === '5m'
        ? 300
        : timeframe === '15m'
        ? 900
        : timeframe === '1h'
        ? 3600
        : timeframe === '1d'
        ? 86400
        : 604800;
    const nowSec = Math.floor(nowMs / 1000);
    const remSec = Math.max(0, tfSec - (nowSec % tfSec));
    const hrs = Math.floor(remSec / 3600);
    const mins = Math.floor((remSec % 3600) / 60);
    const secs = remSec % 60;
    const pad = (n: number) => String(n).padStart(2, '0');
    return hrs > 0 ? `${pad(hrs)}:${pad(mins)}:${pad(secs)}` : `${pad(mins)}:${pad(secs)}`;
  }, [nowMs, timeframe]);
  const pos = useMemo(
    () => (chartData ? positions.find((p) => p.product_id === chartData.product_id) : undefined),
    [positions, chartData?.product_id]
  );

  const totalBars = chartData?.candles?.length ?? 0;
  const defaultVisible = Math.max(40, Math.min(100, Math.floor(Math.max(200, width - 72) / 9)));
  const activeCount = Math.max(
    18,
    Math.min(Math.max(18, totalBars), visibleCount ?? defaultVisible)
  );
  const maxOffset = Math.max(0, totalBars - activeCount);
  const clampedOffset = Math.max(0, Math.min(maxOffset, panOffset));

  // Reset pan to live right edge when product or timeframe changes
  useEffect(() => {
    setPanOffset(0);
    setHover(null);
    setPendingAction(null);
    setDraggingBracket(null);
    setPendingBracket(null);
  }, [chartData?.product_id, timeframe]);

  const zoomBy = (factor: number, anchorRatio = 0.85) => {
    if (!totalBars) return;
    const prevCount = activeCount;
    const nextCount = Math.max(18, Math.min(totalBars, Math.round(prevCount * factor)));
    if (nextCount === prevCount) return;
    const delta = prevCount - nextCount;
    const nextMaxOffset = Math.max(0, totalBars - nextCount);
    const nextOffset = Math.max(
      0,
      Math.min(nextMaxOffset, Math.round(clampedOffset + delta * (1 - anchorRatio)))
    );
    setVisibleCount(nextCount);
    setPanOffset(nextOffset);
  };

  const panByBars = (deltaBars: number) => {
    if (!totalBars) return;
    setPanOffset((prev) => Math.max(0, Math.min(maxOffset, prev + deltaBars)));
  };

  const resetView = () => {
    setVisibleCount(null);
    setPanOffset(0);
  };

  const isCustomView = clampedOffset > 0 || (visibleCount !== null && visibleCount !== defaultVisible);

  const toolbar = (
    <div className="flex flex-wrap items-center gap-1.5">
      <div className="flex items-center gap-0.5 rounded-md border border-line bg-bg-2 p-0.5">
        <button
          type="button"
          title="Pan left (older candles)"
          disabled={clampedOffset >= maxOffset}
          onClick={() => panByBars(Math.max(5, Math.round(activeCount * 0.25)))}
          className="flex h-6 items-center gap-0.5 rounded px-1.5 text-[11px] font-medium text-fg-2 transition-colors hover:bg-bg-3 hover:text-fg disabled:opacity-30"
        >
          <ChevronLeft className="h-3.5 w-3.5" />
        </button>
        <button
          type="button"
          title="Zoom out (show more candles)"
          disabled={activeCount >= totalBars}
          onClick={() => zoomBy(1.25)}
          className="flex h-6 items-center gap-0.5 rounded px-1.5 text-[11px] font-medium text-fg-2 transition-colors hover:bg-bg-3 hover:text-fg disabled:opacity-30"
        >
          <ZoomOut className="h-3.5 w-3.5" />
          <span>−</span>
        </button>
        <span className="num px-1.5 text-[10px] text-fg-3" title="Visible candles / total loaded">
          {activeCount}/{totalBars || 0}
        </span>
        <button
          type="button"
          title="Zoom in (fewer, wider candles)"
          disabled={activeCount <= 18}
          onClick={() => zoomBy(0.78)}
          className="flex h-6 items-center gap-0.5 rounded px-1.5 text-[11px] font-medium text-fg-2 transition-colors hover:bg-bg-3 hover:text-fg disabled:opacity-30"
        >
          <ZoomIn className="h-3.5 w-3.5" />
          <span>+</span>
        </button>
        <button
          type="button"
          title="Pan right (newer candles)"
          disabled={clampedOffset <= 0}
          onClick={() => panByBars(-Math.max(5, Math.round(activeCount * 0.25)))}
          className="flex h-6 items-center gap-0.5 rounded px-1.5 text-[11px] font-medium text-fg-2 transition-colors hover:bg-bg-3 hover:text-fg disabled:opacity-30"
        >
          <ChevronRight className="h-3.5 w-3.5" />
        </button>
        {isCustomView && (
          <button
            type="button"
            title="Reset zoom and snap back to live candle"
            onClick={resetView}
            className="ml-0.5 flex h-6 items-center gap-1 rounded bg-accent/15 px-1.5 text-[10px] font-medium text-accent transition-colors hover:bg-accent/25"
          >
            <RotateCcw className="h-3 w-3" />
            <span>Reset</span>
          </button>
        )}
      </div>
      <Segmented<Timeframe>
        value={timeframe}
        onChange={onTimeframe}
        options={(['1m', '5m', '15m', '1h', '1d', '1w'] as Timeframe[]).map((t) => ({ value: t, label: t }))}
      />
      <Segmented<'candles' | 'line'>
        value={style}
        onChange={setStyle}
        options={[
          { value: 'candles', label: 'Candles' },
          { value: 'line', label: 'Line' },
        ]}
      />
      {pos ? (
        <div className="flex items-center gap-1">
          {onScaleIn && (
            <div className="flex items-center gap-1 rounded-md border border-accent/40 bg-accent/10 px-1.5 py-0.5">
              <span className="num px-1 text-[11px] font-semibold text-fg">
                {pos.contracts ? `${pos.contracts}x` : formatUsd(pos.notional_usd, { decimals: 0 })}
              </span>
              <button
                type="button"
                disabled={scalingBusy}
                title={`Preview adding +1 contract (${formatUsd(pos.mark_price * (pos.contract_size || 1), { decimals: 0 })} notional) to ${pos.display_name}`}
                onClick={() =>
                  setPendingAction((prev) =>
                    prev?.mode === 'scale' && prev.contracts === 1 ? null : { mode: 'scale', contracts: 1 }
                  )
                }
                className={cn(
                  'flex h-5 items-center rounded px-1.5 text-[11px] font-semibold transition-colors disabled:opacity-40',
                  pendingAction?.mode === 'scale' && pendingAction.contracts === 1
                    ? 'bg-accent text-bg font-bold shadow-sm'
                    : 'bg-accent/25 text-accent hover:bg-accent/40'
                )}
              >
                +1x
              </button>
              <button
                type="button"
                disabled={scalingBusy}
                title={`Preview adding +2 contracts (${formatUsd(pos.mark_price * (pos.contract_size || 1) * 2, { decimals: 0 })} notional) to ${pos.display_name}`}
                onClick={() =>
                  setPendingAction((prev) =>
                    prev?.mode === 'scale' && prev.contracts === 2 ? null : { mode: 'scale', contracts: 2 }
                  )
                }
                className={cn(
                  'flex h-5 items-center rounded px-1.5 text-[11px] font-semibold transition-colors disabled:opacity-40',
                  pendingAction?.mode === 'scale' && pendingAction.contracts === 2
                    ? 'bg-accent text-bg font-bold shadow-sm'
                    : 'bg-accent/15 text-accent hover:bg-accent/30'
                )}
              >
                +2x
              </button>
            </div>
          )}
          <button
            type="button"
            title="Toggle scaling the vertical Y-axis to fit Entry, Stop-Loss, and Take-Profit target lines"
            onClick={() => setFitBracket((v) => !v)}
            className={cn(
              'flex h-7 items-center gap-1 rounded-md border px-2 text-xs transition-colors',
              fitBracket
                ? 'border-up/40 bg-up/10 text-up hover:bg-up/15'
                : 'border-line text-fg-2 hover:border-line-strong hover:text-fg'
            )}
          >
            <span>SL/TP Fit</span>
          </button>
        </div>
      ) : (
        onOpenContracts &&
        chartData && (
          <div className="flex items-center gap-1">
            <button
              type="button"
              disabled={scalingBusy}
              title={`Preview opening 1x LONG on ${chartData.snapshot.display_name} (${formatUsd(chartData.snapshot.price * (chartData.snapshot.contract_size || 1), { decimals: 0 })} notional)`}
              onClick={() =>
                setPendingAction((prev) =>
                  prev?.mode === 'open' && prev.side === 'LONG' ? null : { mode: 'open', side: 'LONG', contracts: 1 }
                )
              }
              className={cn(
                'flex h-7 items-center gap-1 rounded-md border px-2 text-xs font-semibold transition-colors disabled:opacity-40',
                pendingAction?.mode === 'open' && pendingAction.side === 'LONG'
                  ? 'border-up bg-up text-bg font-bold shadow-sm'
                  : 'border-up/40 bg-up/10 text-up hover:bg-up/20'
              )}
            >
              <span>+1x Long</span>
            </button>
            <button
              type="button"
              disabled={scalingBusy}
              title={`Preview opening 1x SHORT on ${chartData.snapshot.display_name} (${formatUsd(chartData.snapshot.price * (chartData.snapshot.contract_size || 1), { decimals: 0 })} notional)`}
              onClick={() =>
                setPendingAction((prev) =>
                  prev?.mode === 'open' && prev.side === 'SHORT' ? null : { mode: 'open', side: 'SHORT', contracts: 1 }
                )
              }
              className={cn(
                'flex h-7 items-center gap-1 rounded-md border px-2 text-xs font-semibold transition-colors disabled:opacity-40',
                pendingAction?.mode === 'open' && pendingAction.side === 'SHORT'
                  ? 'border-down bg-down text-bg font-bold shadow-sm'
                  : 'border-down/40 bg-down/10 text-down hover:bg-down/20'
              )}
            >
              <span>+1x Short</span>
            </button>
          </div>
        )
      )}
      <Popover
        align="right"
        width="w-52"
        trigger={({ toggle, open }) => (
          <button
            type="button"
            onClick={toggle}
            className={cn(
              'flex h-7 items-center gap-1.5 rounded-md border border-line px-2 text-xs text-fg-2 transition-colors hover:border-line-strong hover:text-fg',
              open && 'border-line-strong text-fg'
            )}
          >
            <SlidersHorizontal className="h-3.5 w-3.5" />
            <span className="hidden xs:inline">Indicators</span>
          </button>
        )}
      >
        {() => (
          <>
            {(
              [
                ['ema', 'EMA 9 / 21'],
                ['bb', 'Bollinger bands (20, 2σ)'],
                ['vwap', 'VWAP'],
                ['rsi', 'RSI 14 pane'],
              ] as [Indicator, string][]
            ).map(([k, label]) => (
              <MenuItem
                key={k}
                label={label}
                right={ind[k] ? <Check className="h-3.5 w-3.5 text-fg" /> : <span className="h-3.5 w-3.5" />}
                onClick={() => setInd((s) => ({ ...s, [k]: !s[k] }))}
              />
            ))}
          </>
        )}
      </Popover>
    </div>
  );

  const geom = useMemo(() => {
    if (!chartData?.candles?.length) return null;
    const padL = 0;
    const padR = 72;
    const plotW = Math.max(200, width - padL - padR);
    const total = chartData.candles.length;
    const endIdx = Math.max(1, total - clampedOffset);
    const startIdx = Math.max(0, endIdx - activeCount);
    const bars: EnrichedCandle[] = chartData.candles.slice(startIdx, endIdx);

    const priceTop = 8;
    const priceH = 320;
    const volTop = priceTop + priceH + 10;
    const volH = 52;
    const rsiTop = volTop + volH + 12;
    const rsiH = ind.rsi ? 64 : 0;
    const axisTop = (ind.rsi ? rsiTop + rsiH : volTop + volH) + 6;
    const height = axisTop + 18;

    let lo = Infinity;
    let hi = -Infinity;
    let maxVol = 1e-9;
    bars.forEach((c) => {
      if (c.low > 0) lo = Math.min(lo, c.low);
      if (c.high > 0) hi = Math.max(hi, c.high);
      if (ind.bb && c.bb_lower > 0 && c.bb_upper > 0) {
        lo = Math.min(lo, c.bb_lower);
        hi = Math.max(hi, c.bb_upper);
      }
      maxVol = Math.max(maxVol, c.volume);
    });
    const ref = chartData.snapshot.price;
    if (fitBracket && pos) {
      if (pos.entry_price > 0) {
        lo = Math.min(lo, pos.entry_price);
        hi = Math.max(hi, pos.entry_price);
      }
      if (pos.stop_loss > 0) {
        lo = Math.min(lo, pos.stop_loss);
        hi = Math.max(hi, pos.stop_loss);
      }
      if (pos.take_profit > 0) {
        lo = Math.min(lo, pos.take_profit);
        hi = Math.max(hi, pos.take_profit);
      }
    }
    if (!Number.isFinite(lo) || !Number.isFinite(hi) || hi <= lo) {
      lo = ref * 0.997;
      hi = ref * 1.003;
    }
    const span = Math.max(hi - lo, ref * 0.0006);
    const minP = lo - span * 0.08;
    const maxP = hi + span * 0.08;

    const step = plotW / bars.length;
    const x = (i: number) => padL + i * step + step / 2;
    const y = (v: number) => priceTop + priceH - ((v - minP) / (maxP - minP)) * priceH;
    const yRsi = (v: number) => rsiTop + rsiH - (Math.max(0, Math.min(100, v)) / 100) * rsiH;
    const path = (get: (c: EnrichedCandle) => number, fy = y) =>
      bars
        .map((c, i) => {
          const v = get(c);
          return v > 0 || fy === yRsi ? `${i ? 'L' : 'M'}${x(i).toFixed(1)},${fy(v).toFixed(1)}` : '';
        })
        .filter(Boolean)
        .join('');

    return {
      bars,
      padL,
      padR,
      plotW,
      priceTop,
      priceH,
      volTop,
      volH,
      rsiTop,
      rsiH,
      axisTop,
      height,
      minP,
      maxP,
      maxVol,
      step,
      x,
      y,
      yRsi,
      path,
    };
  }, [chartData, width, ind.bb, ind.rsi, activeCount, clampedOffset, fitBracket, pos]);

  if (!chartData || !geom) {
    return (
      <section ref={ref} className="min-w-0 overflow-hidden rounded-lg border border-line bg-panel">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line px-3 py-2 sm:px-4">
          <Skeleton className="h-4 w-32" />
          {toolbar}
        </div>
        <div className="p-3 sm:p-4">
          <Skeleton className="h-[420px] w-full" />
        </div>
      </section>
    );
  }

  const g = geom;
  const bars = g.bars;
  const cw = Math.max(1.5, Math.min(12, g.step * 0.62));
  const ticks = niceTicks(g.minP, g.maxP, 6);
  const last = bars[bars.length - 1];
  const insp = hover ? bars[hover.idx] : last;
  const lastUp = last.close >= last.open;
  const inRange = (v: number) => v > g.minP && v < g.maxP;
  const hoverPrice =
    hover && hover.y >= g.priceTop && hover.y <= g.priceTop + g.priceH
      ? g.minP + ((g.priceTop + g.priceH - hover.y) / g.priceH) * (g.maxP - g.minP)
      : null;
  const timeLabel = (t: number) => {
    const d = new Date(t * 1000);
    if (timeframe === '1w') {
      return d.toLocaleDateString([], { month: 'short', day: 'numeric', year: '2-digit' });
    }
    if (timeframe === '1d') {
      return d.toLocaleDateString([], { month: 'short', day: 'numeric' });
    }
    return d.toLocaleTimeString([], {
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
      ...(timeframe === '1h' ? { month: 'short', day: 'numeric' } : {}),
    });
  };
  const labelEvery = Math.max(1, Math.round(110 / g.step));
  const chg = insp.close - insp.open;

  const priceTag = (v: number, fill: string, text = '#0a0b0d', key?: string) => (
    <g key={key}>
      <rect x={g.padL + g.plotW + 4} y={g.y(v) - 9} width={g.padR - 6} height={18} rx={3} fill={fill} />
      <text
        x={g.padL + g.plotW + 10}
        y={g.y(v) + 3.5}
        fill={text}
        fontSize="10.5"
        fontWeight="600"
        className="num"
      >
        {formatPriceBare(v)}
      </text>
    </g>
  );

  return (
    <section ref={ref} className="min-w-0 overflow-hidden rounded-lg border border-line bg-panel">
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-line px-3 py-2 sm:px-4">
        <div className="num flex flex-wrap items-center gap-x-3 gap-y-0.5 text-xs text-fg-3">
          <span className="text-fg-2">{timeLabel(insp.time)}</span>
          <span
            className="inline-flex items-center gap-1 rounded border border-line bg-bg-2 px-1.5 py-0.5 text-[10px] font-medium text-fg-2"
            title={`Time remaining until current ${timeframe} candle closes`}
          >
            <Clock className="h-2.5 w-2.5 text-fg-3" />
            <span>{candleCountdown}</span>
          </span>
          <span>
            O <span className="text-fg">{formatPriceBare(insp.open)}</span>
          </span>
          <span>
            H <span className="text-fg">{formatPriceBare(insp.high)}</span>
          </span>
          <span>
            L <span className="text-fg">{formatPriceBare(insp.low)}</span>
          </span>
          <span>
            C <span className="text-fg">{formatPriceBare(insp.close)}</span>
          </span>
          <span className={chg >= 0 ? 'text-up' : 'text-down'}>
            {chg >= 0 ? '+' : ''}
            {((chg / insp.open) * 100).toFixed(2)}%
          </span>
          {ind.ema && (
            <>
              <span style={{ color: C.ema9 }}>EMA9 {formatPriceBare(insp.ema9)}</span>
              <span style={{ color: C.ema21 }}>EMA21 {formatPriceBare(insp.ema21)}</span>
            </>
          )}
          {ind.vwap && <span style={{ color: C.vwap }}>VWAP {formatPriceBare(insp.vwap)}</span>}
          {chartData.snapshot.rvol !== undefined && (
            <span
              className={cn(
                'rounded px-1.5 py-0.5 text-[10px] font-semibold',
                (chartData.snapshot.rvol ?? 1) >= 1.5
                  ? 'bg-up/15 text-up'
                  : (chartData.snapshot.rvol ?? 1) >= 0.75
                  ? 'bg-amber-500/15 text-amber-300'
                  : 'bg-white/5 text-fg-3'
              )}
              title="Aziz Relative Volume vs 20-period baseline"
            >
              RVOL {(chartData.snapshot.rvol ?? 1).toFixed(2)}x
            </span>
          )}
          {pos && (() => {
            const isGold = pos.product_id.startsWith('PAU') || pos.product_id.startsWith('GOL');
            const isMacro = ['TEK', 'AIP', 'DEF', 'US5', 'MC', 'GLD', 'SLV', 'SLR', 'GOL', 'PAU', 'OIL', 'COP', 'NAT', 'ugi'].some((k) =>
              pos.product_id.startsWith(k)
            );
            const isChopScalp = pos.strategy_id === 'CHOP_RANGE_SCALP';
            const qty = pos.base_quantity || (pos.contracts || 1) * (pos.contract_size || 1);
            const entryFeeUsd =
              pos.entry_fee_usd && pos.entry_fee_usd > 0 ? pos.entry_fee_usd : pos.entry_price * qty * 0.0011;
            const rtFeeUsd =
              pos.round_trip_fee_usd && pos.round_trip_fee_usd > 0
                ? pos.round_trip_fee_usd
                : entryFeeUsd + pos.entry_price * qty * 0.0011;
            const feeBePx =
              qty > 0
                ? pos.side === 'LONG'
                  ? pos.entry_price + rtFeeUsd / qty
                  : pos.entry_price - rtFeeUsd / qty
                : pos.entry_price;
            const aboveFeeBe =
              pos.side === 'LONG' ? pos.mark_price >= feeBePx : pos.mark_price <= feeBePx;
            const slAboveFeeBe =
              pos.side === 'LONG' ? pos.stop_loss >= feeBePx : pos.stop_loss <= feeBePx;
            const tp1Pct = isChopScalp ? 0.0065 : isGold ? 0.0095 : isMacro ? 0.0125 : 0.0165;
            const defaultTp1Px =
              isGold && pos.side === 'LONG' && pos.entry_price >= 3900 && pos.entry_price <= 3955
                ? 3960.0
                : pos.side === 'LONG'
                  ? pos.entry_price * (1 + tp1Pct)
                  : pos.entry_price * (1 - tp1Pct);
            const tp1Disabled = !(pos.tp1_price && pos.tp1_price > 0);
            const tp1Px = tp1Disabled ? 0 : pos.tp1_price!;
            const slLocked =
              pos.stop_loss > 0 &&
              (pos.side === 'LONG' ? pos.stop_loss > pos.entry_price : pos.stop_loss < pos.entry_price);
            return (
              <span className="inline-flex flex-wrap items-center gap-2 border-l border-line pl-2.5">
                <span className="text-fg-2">
                  Entry <strong className="font-semibold text-fg">{formatPrice(pos.entry_price)}</strong>
                </span>
                {!slAboveFeeBe && (
                  <span
                    className={aboveFeeBe ? 'text-emerald-300' : 'text-amber-300'}
                    title={`Exact 2x Round-Trip Fees across ${pos.contracts || 1}x contracts: ${formatUsd(rtFeeUsd)}`}
                  >
                    {aboveFeeBe ? '✓ Fee BE' : 'Fee BE'}{' '}
                    <strong className="font-semibold">{formatPrice(feeBePx)}</strong>{' '}
                    <span className="text-[10px] opacity-80">({formatUsd(rtFeeUsd)} fees)</span>
                  </span>
                )}
                {pos.stop_loss > 0 ? (
                  <button
                    type="button"
                    title="Click or drag the Stop line on the chart to adjust Stop-Loss"
                    onClick={() =>
                      setPendingBracket({
                        field: 'stop',
                        label: slLocked ? 'Locked Profit SL' : 'Stop-Loss (SL)',
                        oldPrice: pos.stop_loss,
                        newPrice: pos.stop_loss,
                        inputText: String(roundBracketPrice(pos.stop_loss, pos.entry_price)),
                      })
                    }
                    className={cn(
                      'rounded px-1 py-0.5 transition-colors hover:bg-white/5',
                      slLocked ? 'text-up' : 'text-down'
                    )}
                  >
                    {slLocked ? '🔒 Locked SL' : 'Stop'}{' '}
                    <strong className="font-semibold underline decoration-dotted underline-offset-2">
                      {formatPrice(pos.stop_loss)}
                    </strong>
                  </button>
                ) : (
                  onUpdateBrackets && (
                    <button
                      type="button"
                      onClick={() => {
                        const defSl = pos.side === 'LONG' ? pos.entry_price * (1 - (isMacro ? 0.0125 : 0.0165)) : pos.entry_price * (1 + (isMacro ? 0.0125 : 0.0165));
                        const r = roundBracketPrice(defSl, pos.entry_price);
                        setPendingBracket({
                          field: 'stop',
                          label: 'Stop-Loss (SL)',
                          oldPrice: 0,
                          newPrice: r,
                          inputText: String(r),
                        });
                      }}
                      className="rounded border border-down/40 bg-down/10 px-1.5 py-0.5 text-[10px] font-semibold text-down hover:bg-down/20"
                    >
                      + Restore Stop
                    </button>
                  )
                )}
                {!slLocked &&
                  (!tp1Disabled ? (
                    <button
                      type="button"
                      title="Click or drag the TP1 line on the chart to adjust 50% scale-out target"
                      onClick={() =>
                        setPendingBracket({
                          field: 'tp1',
                          label: isChopScalp ? 'Fee-Lock Trigger' : 'TP1 (50% Scale-Out)',
                          oldPrice: tp1Px,
                          newPrice: tp1Px,
                          inputText: String(roundBracketPrice(tp1Px, pos.entry_price)),
                        })
                      }
                      className="rounded px-1 py-0.5 text-cyan-300 transition-colors hover:bg-white/5"
                    >
                      {isChopScalp ? 'Fee-Lock (+0.65%)' : 'TP1 (50%)'}{' '}
                      <strong className="font-semibold underline decoration-dotted underline-offset-2">
                        {formatPrice(tp1Px)}
                      </strong>
                    </button>
                  ) : (
                    onUpdateBrackets && (
                      <button
                        type="button"
                        title="Add optional 50% partial profit target (TP1)"
                        onClick={() =>
                          onUpdateBrackets(pos.id, {
                            tp1_price: roundBracketPrice(defaultTp1Px, pos.entry_price),
                          })
                        }
                        className="rounded border border-cyan-400/40 bg-cyan-400/10 px-1.5 py-0.5 text-[10px] font-semibold text-cyan-300 hover:bg-cyan-400/20"
                      >
                        + Add TP1 (50%)
                      </button>
                    )
                  ))}
                {pos.take_profit > 0 ? (
                  <button
                    type="button"
                    title="Click or drag the Target line on the chart to adjust full Take-Profit target"
                    onClick={() =>
                      setPendingBracket({
                        field: 'tp2',
                        label: isChopScalp ? 'Target' : tp1Disabled ? 'Target (1.5R)' : 'TP2 (Runner)',
                        oldPrice: pos.take_profit,
                        newPrice: pos.take_profit,
                        inputText: String(roundBracketPrice(pos.take_profit, pos.entry_price)),
                      })
                    }
                    className="rounded px-1 py-0.5 text-up transition-colors hover:bg-white/5"
                  >
                    {isChopScalp ? 'Target' : tp1Disabled ? 'Target (1.5R)' : 'TP2 (Runner)'}{' '}
                    <strong className="font-semibold underline decoration-dotted underline-offset-2">
                      {formatPrice(pos.take_profit)}
                    </strong>
                  </button>
                ) : (
                  onUpdateBrackets && (
                    <button
                      type="button"
                      onClick={() => {
                        const defTp = pos.side === 'LONG' ? pos.entry_price * (1 + (isMacro ? 0.0188 : 0.0248)) : pos.entry_price * (1 - (isMacro ? 0.0188 : 0.0248));
                        const r = roundBracketPrice(defTp, pos.entry_price);
                        setPendingBracket({
                          field: 'tp2',
                          label: 'Target (1.5R)',
                          oldPrice: 0,
                          newPrice: r,
                          inputText: String(r),
                        });
                      }}
                      className="rounded border border-up/40 bg-up/10 px-1.5 py-0.5 text-[10px] font-semibold text-up hover:bg-up/20"
                    >
                      + Restore Target
                    </button>
                  )
                )}
              </span>
            );
          })()}
        </div>
        {toolbar}
      </header>

      {pendingAction &&
        (() => {
          if (pendingAction.mode === 'scale' && pos && onScaleIn) {
            const addC = pendingAction.contracts;
            const csize = pos.contract_size || chartData.snapshot.contract_size || 1;
            const oldC = pos.contracts || 1;
            const oldQty = pos.base_quantity || oldC * csize;
            const addQty = addC * csize;
            const newC = oldC + addC;
            const newQty = oldQty + addQty;
            const px = chartData.snapshot.price || pos.mark_price;
            const oldNotional = oldQty * px;
            const addNotional = addQty * px;
            const newNotional = oldNotional + addNotional;
            const lev = pos.leverage || 4;
            const oldMargin = pos.margin_used_usd || oldNotional / lev;
            const addMargin = addNotional / lev;
            const newMargin = oldMargin + addMargin;
            const oldEntryFee =
              pos.entry_fee_usd && pos.entry_fee_usd > 0 ? pos.entry_fee_usd : pos.entry_price * oldQty * 0.0011;
            const oldRtFee =
              pos.round_trip_fee_usd && pos.round_trip_fee_usd > 0
                ? pos.round_trip_fee_usd
                : oldEntryFee + px * oldQty * 0.0011;
            const addEntryFee = addNotional * 0.00095 + 0.11 * addC;
            const addRtFee = addEntryFee * 2;
            const newRtFee = oldRtFee + addRtFee;
            const newEntry = (pos.entry_price * oldQty + px * addQty) / newQty;
            const oldFeeBe =
              pos.side === 'LONG' ? pos.entry_price + oldRtFee / oldQty : pos.entry_price - oldRtFee / oldQty;
            const newFeeBe =
              pos.side === 'LONG' ? newEntry + newRtFee / newQty : newEntry - newRtFee / newQty;
            const slDistPct =
              pos.stop_loss > 0 && pos.entry_price > 0
                ? Math.abs(pos.entry_price - pos.stop_loss) / pos.entry_price
                : 0.0125;
            const tpDistPct =
              pos.take_profit > 0 && pos.entry_price > 0
                ? Math.abs(pos.take_profit - pos.entry_price) / pos.entry_price
                : 0.022;
            const isGold = pos.product_id.startsWith('PAU') || pos.product_id.startsWith('GOL');
            const isMacro = ['TEK', 'AIP', 'DEF', 'US5', 'MC', 'GLD', 'SLV', 'SLR', 'GOL', 'PAU', 'OIL', 'COP', 'NAT'].some((k) =>
              pos.product_id.startsWith(k)
            );
            const isChopScalp = pos.strategy_id === 'CHOP_RANGE_SCALP';
            const defTp1Pct = isChopScalp ? 0.0065 : isGold ? 0.0095 : isMacro ? 0.0125 : 0.0165;
            const oldTp1 =
              pos.tp1_price && pos.tp1_price > 0
                ? pos.tp1_price
                : pos.side === 'LONG'
                  ? pos.entry_price * (1 + defTp1Pct)
                  : pos.entry_price * (1 - defTp1Pct);
            const tp1DistPct =
              oldTp1 > 0 && pos.entry_price > 0 ? Math.abs(oldTp1 - pos.entry_price) / pos.entry_price : defTp1Pct;
            const newTp1 = pos.side === 'LONG' ? newEntry * (1 + tp1DistPct) : newEntry * (1 - tp1DistPct);
            const oldTp1NetUsd =
              (pos.side === 'LONG'
                ? (oldTp1 - pos.entry_price) * (oldQty * 0.5)
                : (pos.entry_price - oldTp1) * (oldQty * 0.5)) -
              oldRtFee * 0.5;
            const newTp1NetUsd =
              (pos.side === 'LONG'
                ? (newTp1 - newEntry) * (newQty * 0.5)
                : (newEntry - newTp1) * (newQty * 0.5)) -
              newRtFee * 0.5;
            const newSl = pos.side === 'LONG' ? newEntry * (1 - slDistPct) : newEntry * (1 + slDistPct);
            const newTp = pos.side === 'LONG' ? newEntry * (1 + tpDistPct) : newEntry * (1 - tpDistPct);
            const oldSlNetUsd =
              (pos.side === 'LONG'
                ? (pos.stop_loss - pos.entry_price) * oldQty
                : (pos.entry_price - pos.stop_loss) * oldQty) - oldRtFee;
            const newSlNetUsd =
              (pos.side === 'LONG' ? (newSl - newEntry) * newQty : (newEntry - newSl) * newQty) - newRtFee;
            const oldTpNetUsd =
              (pos.side === 'LONG'
                ? (pos.take_profit - pos.entry_price) * oldQty
                : (pos.entry_price - pos.take_profit) * oldQty) - oldRtFee;
            const newTpNetUsd =
              (pos.side === 'LONG' ? (newTp - newEntry) * newQty : (newEntry - newTp) * newQty) - newRtFee;

            return (
              <div className="border-b border-accent/40 bg-bg-2/95 px-3 py-3 text-xs shadow-lg sm:px-4">
                <div className="flex flex-wrap items-center justify-between gap-2 pb-2.5">
                  <div className="flex items-center gap-2">
                    <span className="rounded bg-accent/20 px-2 py-0.5 text-[11px] font-bold uppercase tracking-wide text-accent">
                      Confirm Scale-In
                    </span>
                    <span className="font-semibold text-fg">
                      Add +{addC} Contract{addC > 1 ? 's' : ''} ({addQty} {pos.display_name.split(' ')[0]}) to {pos.side}{' '}
                      {pos.display_name} @ {formatPrice(px)}
                    </span>
                  </div>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      disabled={scalingBusy}
                      onClick={async () => {
                        setScalingBusy(true);
                        try {
                          await onScaleIn(pos.id, addC);
                          setPendingAction(null);
                        } finally {
                          setScalingBusy(false);
                        }
                      }}
                      className="rounded-md border border-accent bg-accent px-3 py-1 text-xs font-bold text-bg shadow-sm transition-opacity hover:opacity-90 disabled:opacity-40"
                    >
                      {scalingBusy ? 'Submitting Order…' : `Confirm Add +${addC}x (${formatUsd(addMargin, { decimals: 0 })} Margin)`}
                    </button>
                    <button
                      type="button"
                      disabled={scalingBusy}
                      onClick={() => setPendingAction(null)}
                      className="rounded-md border border-line bg-panel px-2.5 py-1 text-xs text-fg-2 transition-colors hover:border-line-strong hover:text-fg"
                    >
                      Cancel
                    </button>
                  </div>
                </div>
                <div className="num grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-8">
                  <div className="rounded border border-line bg-panel/90 px-2.5 py-1.5">
                    <div className="text-[10px] text-fg-3">Contracts (Size)</div>
                    <div className="mt-0.5 font-semibold text-fg">
                      {oldC}x → <span className="text-accent">{newC}x</span>{' '}
                      <span className="text-[10px] text-fg-3">(+{addC}x)</span>
                    </div>
                  </div>
                  <div className="rounded border border-line bg-panel/90 px-2.5 py-1.5">
                    <div className="text-[10px] text-fg-3">Total Notional</div>
                    <div className="mt-0.5 font-semibold text-fg">
                      {formatUsd(oldNotional, { decimals: 0 })} →{' '}
                      <span className="text-accent">{formatUsd(newNotional, { decimals: 0 })}</span>
                    </div>
                    <div className="text-[10px] text-fg-3">+{formatUsd(addNotional, { decimals: 0 })} added</div>
                  </div>
                  <div className="rounded border border-line bg-panel/90 px-2.5 py-1.5">
                    <div className="text-[10px] text-fg-3">Cash Margin ({lev}x)</div>
                    <div className="mt-0.5 font-semibold text-fg">
                      {formatUsd(oldMargin, { decimals: 0 })} →{' '}
                      <span className="text-accent">{formatUsd(newMargin, { decimals: 0 })}</span>
                    </div>
                    <div className="text-[10px] text-fg-3">+{formatUsd(addMargin, { decimals: 0 })} margin</div>
                  </div>
                  <div className="rounded border border-line bg-panel/90 px-2.5 py-1.5">
                    <div className="text-[10px] text-fg-3">Avg Entry Price</div>
                    <div className="mt-0.5 font-semibold text-fg">
                      {formatPrice(pos.entry_price)} → <span className="text-accent">{formatPrice(newEntry)}</span>
                    </div>
                    <div className="text-[10px] text-fg-3">Fill @ {formatPrice(px)}</div>
                  </div>
                  <div className="rounded border border-line bg-panel/90 px-2.5 py-1.5">
                    <div className="text-[10px] text-fg-3">Fee BE &amp; 2x Fees</div>
                    <div className="mt-0.5 font-semibold text-amber-300">
                      {formatPrice(oldFeeBe)} → {formatPrice(newFeeBe)}
                    </div>
                    <div className="text-[10px] text-fg-3">
                      Fees {formatUsd(oldRtFee)} → {formatUsd(newRtFee)} (+{formatUsd(addRtFee)})
                    </div>
                  </div>
                  <div className="rounded border border-line bg-panel/90 px-2.5 py-1.5">
                    <div className="text-[10px] text-fg-3">New Stop-Loss (-{(slDistPct * 100).toFixed(2)}%)</div>
                    <div className="mt-0.5 font-semibold text-down">
                      {formatPrice(pos.stop_loss)} → {formatPrice(newSl)}
                    </div>
                    <div className="text-[10px] text-down/80">
                      Net Risk {formatUsd(oldSlNetUsd, { sign: true })} → {formatUsd(newSlNetUsd, { sign: true })}
                    </div>
                  </div>
                  <div className="rounded border border-line bg-panel/90 px-2.5 py-1.5">
                    <div className="text-[10px] text-fg-3">New TP1 (50% Out · +{(tp1DistPct * 100).toFixed(2)}%)</div>
                    <div className="mt-0.5 font-semibold text-cyan-300">
                      {formatPrice(oldTp1)} → {formatPrice(newTp1)}
                    </div>
                    <div className="text-[10px] text-cyan-300/80">
                      50% Net {formatUsd(oldTp1NetUsd, { sign: true })} → {formatUsd(newTp1NetUsd, { sign: true })}
                    </div>
                  </div>
                  <div className="rounded border border-line bg-panel/90 px-2.5 py-1.5">
                    <div className="text-[10px] text-fg-3">New TP2 (+{(tpDistPct * 100).toFixed(2)}%)</div>
                    <div className="mt-0.5 font-semibold text-up">
                      {formatPrice(pos.take_profit)} → {formatPrice(newTp)}
                    </div>
                    <div className="text-[10px] text-up/80">
                      Net Profit {formatUsd(oldTpNetUsd, { sign: true })} → {formatUsd(newTpNetUsd, { sign: true })}
                    </div>
                  </div>
                </div>
              </div>
            );
          }

          if (pendingAction.mode === 'open' && onOpenContracts) {
            const addC = pendingAction.contracts;
            const side = pendingAction.side;
            const snap = chartData.snapshot;
            const csize = snap.contract_size || 1;
            const px = snap.price;
            const qty = addC * csize;
            const notional = qty * px;
            const lev = 4;
            const margin = notional / lev;
            const entryFee = notional * 0.00095 + 0.11 * addC;
            const rtFee = entryFee * 2;
            const feeBePx = side === 'LONG' ? px + rtFee / qty : px - rtFee / qty;
            const isMacro = ['TEK', 'AIP', 'DEF', 'US5', 'MC', 'GLD', 'SLV', 'SLR', 'GOL', 'PAU', 'OIL', 'COP', 'NAT'].some(
              (k) => snap.product_id.startsWith(k)
            );
            const slPct = isMacro ? 0.0125 : 0.0165;
            const tpPct = isMacro ? 0.0188 : 0.0248;
            const slPx = side === 'LONG' ? px * (1 - slPct) : px * (1 + slPct);
            const tpPx = side === 'LONG' ? px * (1 + tpPct) : px * (1 - tpPct);
            const slNetUsd = -notional * slPct - rtFee;
            const tpNetUsd = notional * tpPct - rtFee;

            return (
              <div
                className={cn(
                  'border-b bg-bg-2/95 px-3 py-3 text-xs shadow-lg sm:px-4',
                  side === 'LONG' ? 'border-up/40' : 'border-down/40'
                )}
              >
                <div className="flex flex-wrap items-center justify-between gap-2 pb-2.5">
                  <div className="flex items-center gap-2">
                    <span
                      className={cn(
                        'rounded px-2 py-0.5 text-[11px] font-bold uppercase tracking-wide',
                        side === 'LONG' ? 'bg-up/20 text-up' : 'bg-down/20 text-down'
                      )}
                    >
                      Confirm New {side}
                    </span>
                    <span className="font-semibold text-fg">
                      Open {addC} Contract ({qty} units) {snap.display_name} @ {formatPrice(px)}
                    </span>
                  </div>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      disabled={scalingBusy}
                      onClick={async () => {
                        setScalingBusy(true);
                        try {
                          await onOpenContracts(chartData.product_id, side, addC);
                          setPendingAction(null);
                        } finally {
                          setScalingBusy(false);
                        }
                      }}
                      className={cn(
                        'rounded-md px-3 py-1 text-xs font-bold text-bg shadow-sm transition-opacity hover:opacity-90 disabled:opacity-40',
                        side === 'LONG' ? 'bg-up' : 'bg-down'
                      )}
                    >
                      {scalingBusy ? 'Submitting…' : `Confirm ${addC}x ${side === 'LONG' ? 'Long' : 'Short'} (${formatUsd(margin, { decimals: 0 })} Margin)`}
                    </button>
                    <button
                      type="button"
                      disabled={scalingBusy}
                      onClick={() => setPendingAction(null)}
                      className="rounded-md border border-line bg-panel px-2.5 py-1 text-xs text-fg-2 transition-colors hover:border-line-strong hover:text-fg"
                    >
                      Cancel
                    </button>
                  </div>
                </div>
                <div className="num grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
                  <div className="rounded border border-line bg-panel/90 px-2.5 py-1.5">
                    <div className="text-[10px] text-fg-3">Contracts</div>
                    <div className="mt-0.5 font-semibold text-fg">{addC}x ({qty} units)</div>
                  </div>
                  <div className="rounded border border-line bg-panel/90 px-2.5 py-1.5">
                    <div className="text-[10px] text-fg-3">Notional &amp; Margin</div>
                    <div className="mt-0.5 font-semibold text-fg">
                      {formatUsd(notional, { decimals: 0 })} · {formatUsd(margin, { decimals: 0 })} margin ({lev}x)
                    </div>
                  </div>
                  <div className="rounded border border-line bg-panel/90 px-2.5 py-1.5">
                    <div className="text-[10px] text-fg-3">Entry Price</div>
                    <div className="mt-0.5 font-semibold text-fg">{formatPrice(px)}</div>
                  </div>
                  <div className="rounded border border-line bg-panel/90 px-2.5 py-1.5">
                    <div className="text-[10px] text-fg-3">Fee BE &amp; 2x Fees</div>
                    <div className="mt-0.5 font-semibold text-amber-300">
                      {formatPrice(feeBePx)} ({formatUsd(rtFee)} round-trip)
                    </div>
                  </div>
                  <div className="rounded border border-line bg-panel/90 px-2.5 py-1.5">
                    <div className="text-[10px] text-fg-3">Stop-Loss (-{(slPct * 100).toFixed(2)}%)</div>
                    <div className="mt-0.5 font-semibold text-down">
                      {formatPrice(slPx)} ({formatUsd(slNetUsd, { sign: true })})
                    </div>
                  </div>
                  <div className="rounded border border-line bg-panel/90 px-2.5 py-1.5">
                    <div className="text-[10px] text-fg-3">Target (+{(tpPct * 100).toFixed(2)}%)</div>
                    <div className="mt-0.5 font-semibold text-up">
                      {formatPrice(tpPx)} ({formatUsd(tpNetUsd, { sign: true })})
                    </div>
                  </div>
                </div>
              </div>
            );
          }

          return null;
        })()}

      {pendingBracket &&
        pos &&
        onUpdateBrackets &&
        (() => {
          const qty = pos.base_quantity || (pos.contracts || 1) * (pos.contract_size || 1);
          const isTp1 = pendingBracket.field === 'tp1';
          const isTp2 = pendingBracket.field === 'tp2';
          const isRemoving = Boolean(pendingBracket.remove);
          const tp1Disabled = !(pos.tp1_price && pos.tp1_price > 0);
          const slLocked =
            pos.stop_loss > 0 &&
            (pos.side === 'LONG' ? pos.stop_loss > pos.entry_price : pos.stop_loss < pos.entry_price);
          const tp1Active = !tp1Disabled && !slLocked;
          const effQty = isTp1 ? qty * 0.5 : isTp2 && tp1Active ? qty * 0.5 : qty;
          const entryFeeUsd =
            pos.entry_fee_usd && pos.entry_fee_usd > 0 ? pos.entry_fee_usd : pos.entry_price * qty * 0.0011;
          const fullRtFee =
            pos.round_trip_fee_usd && pos.round_trip_fee_usd > 0
              ? pos.round_trip_fee_usd
              : entryFeeUsd + pos.entry_price * qty * 0.0011;
          const effFee = isTp1 ? fullRtFee * 0.5 : isTp2 && tp1Active ? fullRtFee * 0.5 : fullRtFee;
          const oldPx = pendingBracket.oldPrice;
          const newPx = pendingBracket.newPrice;
          const oldPctEntry = pos.entry_price > 0 && oldPx > 0 ? ((oldPx - pos.entry_price) / pos.entry_price) * 100 : 0;
          const newPctEntry = pos.entry_price > 0 && newPx > 0 ? ((newPx - pos.entry_price) / pos.entry_price) * 100 : 0;
          const markPx = chartData.snapshot.price || pos.mark_price;
          const newPctMark = markPx > 0 && newPx > 0 ? ((newPx - markPx) / markPx) * 100 : 0;
          const oldGross =
            pos.side === 'LONG' ? (oldPx - pos.entry_price) * effQty : (pos.entry_price - oldPx) * effQty;
          const newGross =
            pos.side === 'LONG' ? (newPx - pos.entry_price) * effQty : (pos.entry_price - newPx) * effQty;
          const oldNetUsd = oldGross - effFee;
          const newNetUsd = newGross - effFee;
          const fullTp2NetUsd =
            (pos.side === 'LONG'
              ? (pos.take_profit - pos.entry_price) * qty
              : (pos.entry_price - pos.take_profit) * qty) - fullRtFee;
          const toneCol =
            pendingBracket.field === 'stop'
              ? 'border-down/45 text-down'
              : pendingBracket.field === 'tp1'
                ? 'border-cyan-400/45 text-cyan-300'
                : 'border-up/45 text-up';

          const nudgePct = (deltaPct: number) => {
            const next = roundBracketPrice(newPx * (1 + deltaPct / 100), pos.entry_price);
            setPendingBracket((prev) =>
              prev ? { ...prev, newPrice: next, inputText: String(next), remove: false } : null
            );
          };

          const executeRemoveBracket = async () => {
            setScalingBusy(true);
            try {
              await onUpdateBrackets(pos.id, {
                ...(pendingBracket.field === 'stop' ? { stop_loss: 0 } : {}),
                ...(pendingBracket.field === 'tp1' ? { tp1_price: -1 } : {}),
                ...(pendingBracket.field === 'tp2' ? { take_profit: 0 } : {}),
              });
              setPendingBracket(null);
            } finally {
              setScalingBusy(false);
            }
          };

          return (
            <div className={cn('border-b bg-bg-2/95 px-3 py-3 text-xs shadow-lg sm:px-4', toneCol.split(' ')[0])}>
              <div className="flex flex-wrap items-center justify-between gap-2 pb-2.5">
                <div className="flex flex-wrap items-center gap-2">
                  <span
                    className={cn(
                      'rounded px-2 py-0.5 text-[11px] font-bold uppercase tracking-wide',
                      isRemoving
                        ? 'bg-down/20 text-down'
                        : pendingBracket.field === 'stop'
                          ? 'bg-down/20 text-down'
                          : pendingBracket.field === 'tp1'
                            ? 'bg-cyan-400/20 text-cyan-300'
                            : 'bg-up/20 text-up'
                    )}
                  >
                    {isRemoving ? `Confirm Remove ${pendingBracket.label}` : `Confirm ${pendingBracket.label} Move`}
                  </span>
                  <span className="font-semibold text-fg">
                    {isRemoving
                      ? isTp1
                        ? `Remove 50% scale-out on ${pos.display_name} so all ${pos.contracts || 1}x contracts ride to TP2 (${formatUsd(fullTp2NetUsd, { sign: true })})`
                        : `Remove ${pendingBracket.label} (${formatPrice(oldPx)}) on ${pos.display_name}`
                      : `${pos.display_name} (${pos.contracts || 1}x ${pos.side}) · Drag line or type exact price:`}
                  </span>
                  {!isRemoving && (
                    <div className="num flex items-center gap-1">
                      <button
                        type="button"
                        onClick={() => nudgePct(-0.25)}
                        className="rounded border border-line bg-panel px-1.5 py-0.5 text-[11px] text-fg-2 hover:border-line-strong hover:text-fg"
                      >
                        −0.25%
                      </button>
                      <input
                        type="text"
                        value={pendingBracket.inputText}
                        onChange={(e) => {
                          const raw = e.target.value;
                          const parsed = Number(raw);
                          setPendingBracket((prev) =>
                            prev
                              ? {
                                  ...prev,
                                  inputText: raw,
                                  newPrice: Number.isFinite(parsed) && parsed > 0 ? parsed : prev.newPrice,
                                }
                              : null
                          );
                        }}
                        className="num w-28 rounded border border-line-strong bg-panel px-2 py-0.5 text-xs font-bold text-fg focus:border-accent focus:outline-none"
                      />
                      <button
                        type="button"
                        onClick={() => nudgePct(0.25)}
                        className="rounded border border-line bg-panel px-1.5 py-0.5 text-[11px] text-fg-2 hover:border-line-strong hover:text-fg"
                      >
                        +0.25%
                      </button>
                    </div>
                  )}
                </div>
                <div className="flex items-center gap-2">
                  {isRemoving ? (
                    <button
                      type="button"
                      disabled={scalingBusy}
                      onClick={executeRemoveBracket}
                      className="rounded-md bg-down px-3 py-1 text-xs font-bold text-bg shadow-sm transition-opacity hover:opacity-90 disabled:opacity-40"
                    >
                      {scalingBusy ? 'Removing…' : `Confirm Remove ${pendingBracket.label}`}
                    </button>
                  ) : (
                    <>
                      <button
                        type="button"
                        disabled={scalingBusy || newPx <= 0}
                        onClick={async () => {
                          setScalingBusy(true);
                          try {
                            await onUpdateBrackets(pos.id, {
                              ...(pendingBracket.field === 'stop' ? { stop_loss: newPx } : {}),
                              ...(pendingBracket.field === 'tp1' ? { tp1_price: newPx } : {}),
                              ...(pendingBracket.field === 'tp2' ? { take_profit: newPx } : {}),
                            });
                            setPendingBracket(null);
                          } finally {
                            setScalingBusy(false);
                          }
                        }}
                        className={cn(
                          'rounded-md px-3 py-1 text-xs font-bold text-bg shadow-sm transition-opacity hover:opacity-90 disabled:opacity-40',
                          pendingBracket.field === 'stop'
                            ? 'bg-down'
                            : pendingBracket.field === 'tp1'
                              ? 'bg-cyan-400'
                              : 'bg-up'
                        )}
                      >
                        {scalingBusy ? 'Saving…' : `Confirm ${pendingBracket.label} @ ${formatPrice(newPx)}`}
                      </button>
                      {oldPx > 0 && (
                        <button
                          type="button"
                          disabled={scalingBusy}
                          onClick={() =>
                            setPendingBracket((prev) => (prev ? { ...prev, remove: true } : null))
                          }
                          className="rounded-md border border-down/50 bg-down/15 px-2.5 py-1 text-xs font-semibold text-down transition-colors hover:bg-down/25"
                        >
                          × Remove Line
                        </button>
                      )}
                    </>
                  )}
                  <button
                    type="button"
                    disabled={scalingBusy}
                    onClick={() => setPendingBracket(null)}
                    className="rounded-md border border-line bg-panel px-2.5 py-1 text-xs text-fg-2 transition-colors hover:border-line-strong hover:text-fg"
                  >
                    Cancel
                  </button>
                </div>
              </div>
              <div className="num grid grid-cols-2 gap-2 sm:grid-cols-4">
                <div className="rounded border border-line bg-panel/90 px-2.5 py-1.5">
                  <div className="text-[10px] text-fg-3">Level Price (Before → After)</div>
                  <div className="mt-0.5 font-semibold text-fg">
                    {oldPx > 0 ? formatPrice(oldPx) : 'None'} →{' '}
                    <span className={isRemoving ? 'text-down' : toneCol.split(' ')[1]}>
                      {isRemoving ? 'Removed' : formatPrice(newPx)}
                    </span>
                  </div>
                </div>
                <div className="rounded border border-line bg-panel/90 px-2.5 py-1.5">
                  <div className="text-[10px] text-fg-3">% From Avg Entry ({formatPrice(pos.entry_price)})</div>
                  <div className="mt-0.5 font-semibold text-fg">
                    {oldPctEntry >= 0 ? '+' : ''}
                    {oldPctEntry.toFixed(2)}% →{' '}
                    <span className={isRemoving ? 'text-down' : toneCol.split(' ')[1]}>
                      {isRemoving
                        ? isTp1
                          ? '100% holds for TP2'
                          : 'Off'
                        : `${newPctEntry >= 0 ? '+' : ''}${newPctEntry.toFixed(2)}%`}
                    </span>
                  </div>
                </div>
                <div className="rounded border border-line bg-panel/90 px-2.5 py-1.5">
                  <div className="text-[10px] text-fg-3">% From Live Mark ({formatPrice(markPx)})</div>
                  <div className="mt-0.5 font-semibold text-fg">
                    {isRemoving
                      ? 'Line removed from chart'
                      : `${newPctMark >= 0 ? '+' : ''}${newPctMark.toFixed(2)}% (${formatPrice(Math.abs(newPx - markPx))} away)`}
                  </div>
                </div>
                <div className="rounded border border-line bg-panel/90 px-2.5 py-1.5">
                  <div className="text-[10px] text-fg-3">
                    {isRemoving && isTp1
                      ? 'Full TP2 Net Profit (100% of Contracts)'
                      : isTp1
                        ? 'Net Profit on 50% Scale-Out (after Fees)'
                        : isTp2 && tp1Active
                          ? 'Net Profit on 50% Runner (after Fees)'
                          : 'Net PnL at Level (after 2x Fees)'}
                  </div>
                  <div className={cn('mt-0.5 font-semibold', isRemoving && isTp1 ? 'text-up' : newNetUsd >= 0 ? 'text-up' : 'text-down')}>
                    {isRemoving
                      ? isTp1
                        ? `${formatUsd(oldNetUsd + fullTp2NetUsd * 0.5, { sign: true })} combined → ${formatUsd(fullTp2NetUsd, { sign: true })} (100% at TP2)`
                        : `${formatUsd(oldNetUsd, { sign: true })} → Off`
                      : `${formatUsd(oldNetUsd, { sign: true })} → ${formatUsd(newNetUsd, { sign: true })}`}
                  </div>
                  {!isRemoving && isTp1 && pos.take_profit > 0 && (
                    <div className="mt-0.5 text-[10px] text-fg-3">
                      Total w/ TP2 Runner: {formatUsd(oldNetUsd + fullTp2NetUsd * 0.5, { sign: true })} →{' '}
                      <span className="font-semibold text-up">
                        {formatUsd(newNetUsd + fullTp2NetUsd * 0.5, { sign: true })}
                      </span>
                    </div>
                  )}
                </div>
              </div>
            </div>
          );
        })()}

      <svg
        ref={svgRef}
        width={width}
        height={g.height}
        className={cn(
          'block max-w-full select-none touch-pan-y',
          draggingBracket ? 'cursor-ns-resize' : isDragging ? 'cursor-grabbing' : 'cursor-grab'
        )}
        onDoubleClick={resetView}
        onMouseDown={(e) => {
          if (e.button !== 0 || draggingBracket) return;
          dragRef.current = {
            startX: e.clientX,
            startOffset: clampedOffset,
            step: Math.max(1.5, g.step),
          };
          setIsDragging(true);
        }}
        onMouseUp={() => {
          if (draggingBracket) {
            const rounded = roundBracketPrice(
              draggingBracket.currentPrice,
              pos?.entry_price || chartData.snapshot.price
            );
            setPendingBracket({
              field: draggingBracket.field,
              label: draggingBracket.label,
              oldPrice: draggingBracket.oldPrice,
              newPrice: rounded,
              inputText: String(rounded),
            });
            setDraggingBracket(null);
          }
          dragRef.current = null;
          setIsDragging(false);
        }}
        onMouseLeave={() => {
          if (draggingBracket) {
            const rounded = roundBracketPrice(
              draggingBracket.currentPrice,
              pos?.entry_price || chartData.snapshot.price
            );
            setPendingBracket({
              field: draggingBracket.field,
              label: draggingBracket.label,
              oldPrice: draggingBracket.oldPrice,
              newPrice: rounded,
              inputText: String(rounded),
            });
            setDraggingBracket(null);
          }
          dragRef.current = null;
          setIsDragging(false);
          setHover(null);
        }}
        onMouseMove={(e) => {
          const r = (e.currentTarget as SVGSVGElement).getBoundingClientRect();
          const localY = e.clientY - r.top;
          if (draggingBracket) {
            const clampedY = Math.max(g.priceTop + 4, Math.min(g.priceTop + g.priceH - 4, localY));
            const rawPx = g.minP + ((g.priceTop + g.priceH - clampedY) / g.priceH) * (g.maxP - g.minP);
            const nextPx = roundBracketPrice(rawPx, pos?.entry_price || chartData.snapshot.price);
            setDraggingBracket((prev) => (prev ? { ...prev, currentPrice: nextPx } : null));
            setHover({ idx: hover?.idx ?? bars.length - 1, y: localY });
            return;
          }
          if (dragRef.current) {
            const dx = e.clientX - dragRef.current.startX;
            const deltaBars = Math.round(dx / dragRef.current.step);
            const nextOffset = Math.max(
              0,
              Math.min(maxOffset, dragRef.current.startOffset + deltaBars)
            );
            setPanOffset(nextOffset);
          }
          const px = e.clientX - r.left - g.padL;
          const idx = Math.max(0, Math.min(bars.length - 1, Math.floor(px / g.step)));
          setHover({ idx, y: localY });
        }}
        onTouchStart={(e) => {
          if (e.touches.length === 1 && !draggingBracket) {
            dragRef.current = {
              startX: e.touches[0].clientX,
              startOffset: clampedOffset,
              step: Math.max(1.5, g.step),
            };
            setIsDragging(true);
          }
        }}
        onTouchMove={(e) => {
          if (e.touches.length === 1 && draggingBracket && svgRef.current) {
            const r = svgRef.current.getBoundingClientRect();
            const localY = e.touches[0].clientY - r.top;
            const clampedY = Math.max(g.priceTop + 4, Math.min(g.priceTop + g.priceH - 4, localY));
            const rawPx = g.minP + ((g.priceTop + g.priceH - clampedY) / g.priceH) * (g.maxP - g.minP);
            const nextPx = roundBracketPrice(rawPx, pos?.entry_price || chartData.snapshot.price);
            setDraggingBracket((prev) => (prev ? { ...prev, currentPrice: nextPx } : null));
            return;
          }
          if (e.touches.length === 1 && dragRef.current) {
            const dx = e.touches[0].clientX - dragRef.current.startX;
            const deltaBars = Math.round(dx / dragRef.current.step);
            const nextOffset = Math.max(
              0,
              Math.min(maxOffset, dragRef.current.startOffset + deltaBars)
            );
            setPanOffset(nextOffset);
          }
        }}
        onTouchEnd={() => {
          if (draggingBracket) {
            const rounded = roundBracketPrice(
              draggingBracket.currentPrice,
              pos?.entry_price || chartData.snapshot.price
            );
            setPendingBracket({
              field: draggingBracket.field,
              label: draggingBracket.label,
              oldPrice: draggingBracket.oldPrice,
              newPrice: rounded,
              inputText: String(rounded),
            });
            setDraggingBracket(null);
          }
          dragRef.current = null;
          setIsDragging(false);
        }}
      >
        {/* price grid + axis */}
        {ticks.map((t) => (
          <g key={t}>
            <line x1={g.padL} x2={g.padL + g.plotW} y1={g.y(t)} y2={g.y(t)} stroke={C.grid} />
            <text x={g.padL + g.plotW + 10} y={g.y(t) + 3.5} fill={C.axis} fontSize="10.5" className="num">
              {formatPriceBare(t)}
            </text>
          </g>
        ))}
        <line x1={g.padL + g.plotW} x2={g.padL + g.plotW} y1={0} y2={g.axisTop} stroke={C.grid} />

        {/* time grid */}
        {bars.map((c, i) =>
          i % labelEvery === 0 ? (
            <g key={`t${c.time}`}>
              <line x1={g.x(i)} x2={g.x(i)} y1={g.priceTop} y2={g.axisTop} stroke={C.grid} />
              <text x={g.x(i)} y={g.axisTop + 13} fill={C.axis} fontSize="10.5" textAnchor="middle" className="num">
                {timeLabel(c.time)}
              </text>
            </g>
          ) : null
        )}

        {/* Bollinger */}
        {ind.bb && (
          <>
            <path
              d={`${g.path((c) => c.bb_upper)}${bars
                .slice()
                .reverse()
                .map((c, ri) => `L${g.x(bars.length - 1 - ri).toFixed(1)},${g.y(c.bb_lower).toFixed(1)}`)
                .join('')}Z`}
              fill="rgba(255,255,255,0.025)"
            />
            <path d={g.path((c) => c.bb_upper)} fill="none" stroke={C.bb} strokeWidth="1" />
            <path d={g.path((c) => c.bb_lower)} fill="none" stroke={C.bb} strokeWidth="1" />
          </>
        )}

        {/* price */}
        {style === 'line' ? (
          <>
            <defs>
              <linearGradient id="pc-area" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stopColor={lastUp ? C.up : C.down} stopOpacity="0.18" />
                <stop offset="100%" stopColor={lastUp ? C.up : C.down} stopOpacity="0" />
              </linearGradient>
            </defs>
            <path
              d={`${g.path((c) => c.close)}L${g.x(bars.length - 1)},${g.priceTop + g.priceH}L${g.x(0)},${g.priceTop + g.priceH}Z`}
              fill="url(#pc-area)"
            />
            <path d={g.path((c) => c.close)} fill="none" stroke={lastUp ? C.up : C.down} strokeWidth="1.6" />
          </>
        ) : (
          bars.map((c, i) => {
            const up = c.close >= c.open;
            const col = up ? C.up : C.down;
            const yO = g.y(c.open);
            const yC = g.y(c.close);
            return (
              <g key={c.time}>
                <line x1={g.x(i)} x2={g.x(i)} y1={g.y(c.high)} y2={g.y(c.low)} stroke={col} strokeWidth="1" />
                <rect
                  x={g.x(i) - cw / 2}
                  y={Math.min(yO, yC)}
                  width={cw}
                  height={Math.max(1, Math.abs(yC - yO))}
                  fill={col}
                  rx={cw > 4 ? 1 : 0}
                />
              </g>
            );
          })
        )}

        {ind.ema && (
          <>
            <path d={g.path((c) => c.ema9)} fill="none" stroke={C.ema9} strokeWidth="1.2" />
            <path d={g.path((c) => c.ema21)} fill="none" stroke={C.ema21} strokeWidth="1.2" />
          </>
        )}
        {ind.vwap && (
          <path d={g.path((c) => c.vwap)} fill="none" stroke={C.vwap} strokeWidth="1.35" strokeOpacity="0.9" />
        )}

        {/* position levels */}
        {pos &&
          (() => {
            const isGold = pos.product_id.startsWith('PAU') || pos.product_id.startsWith('GOL');
            const isMacro = ['TEK', 'AIP', 'DEF', 'US5', 'MC', 'GLD', 'SLV', 'SLR', 'GOL', 'PAU', 'OIL', 'COP', 'NAT', 'ugi'].some((k) =>
              pos.product_id.startsWith(k)
            );
            const isChopScalp = pos.strategy_id === 'CHOP_RANGE_SCALP';
            const qty = pos.base_quantity || (pos.contracts || 1) * (pos.contract_size || 1);
            const entryFeeUsd =
              pos.entry_fee_usd && pos.entry_fee_usd > 0 ? pos.entry_fee_usd : pos.entry_price * qty * 0.0011;
            const rtFeeUsd =
              pos.round_trip_fee_usd && pos.round_trip_fee_usd > 0
                ? pos.round_trip_fee_usd
                : entryFeeUsd + pos.entry_price * qty * 0.0011;
            const feeBePx =
              qty > 0
                ? pos.side === 'LONG'
                  ? pos.entry_price + rtFeeUsd / qty
                  : pos.entry_price - rtFeeUsd / qty
                : pos.entry_price;
            const aboveFeeBe =
              pos.side === 'LONG' ? pos.mark_price >= feeBePx : pos.mark_price <= feeBePx;
            const tp1Pct = isChopScalp ? 0.0065 : isGold ? 0.0095 : isMacro ? 0.0125 : 0.0165;
            const defaultTp1Px =
              isGold && pos.side === 'LONG' && pos.entry_price >= 3900 && pos.entry_price <= 3955
                ? 3960.0
                : pos.side === 'LONG'
                  ? pos.entry_price * (1 + tp1Pct)
                  : pos.entry_price * (1 - tp1Pct);
            const tp1Disabled = !(pos.tp1_price && pos.tp1_price > 0);
            const baseTp1Px = tp1Disabled ? 0 : pos.tp1_price && pos.tp1_price > 0 ? pos.tp1_price : defaultTp1Px;
            const effSlPx =
              draggingBracket?.field === 'stop'
                ? draggingBracket.currentPrice
                : pendingBracket?.field === 'stop' && !pendingBracket.remove
                  ? pendingBracket.newPrice
                  : pos.stop_loss;
            const effTp1Px =
              tp1Disabled
                ? 0
                : draggingBracket?.field === 'tp1'
                  ? draggingBracket.currentPrice
                  : pendingBracket?.field === 'tp1' && !pendingBracket.remove
                    ? pendingBracket.newPrice
                    : baseTp1Px;
            const effTp2Px =
              draggingBracket?.field === 'tp2'
                ? draggingBracket.currentPrice
                : pendingBracket?.field === 'tp2' && !pendingBracket.remove
                  ? pendingBracket.newPrice
                  : pos.take_profit;
            const slLocked =
              effSlPx > 0 &&
              (pos.side === 'LONG'
                ? effSlPx > pos.entry_price
                : effSlPx < pos.entry_price);
            const slAboveFeeBe =
              effSlPx > 0 &&
              (pos.side === 'LONG'
                ? effSlPx >= feeBePx
                : effSlPx <= feeBePx);
            const tp1Active = !tp1Disabled && !slLocked && effTp1Px > 0;
            const feeBeLabel = `${aboveFeeBe ? '✓ Fee BE' : 'Fee BE'} (2x Fees · ${formatUsd(rtFeeUsd)})`;
            const levels: [string, number, string, BracketKey | null, number][] = [
              ['Entry', pos.entry_price, '#a4a4af', null, pos.entry_price],
              ...(slAboveFeeBe
                ? []
                : ([[feeBeLabel, feeBePx, aboveFeeBe ? '#34d399' : '#f59e0b', null, feeBePx]] as [string, number, string, BracketKey | null, number][])),
              [slLocked ? 'Locked Profit SL' : 'Stop', effSlPx, slLocked ? '#2ebd85' : C.down, 'stop', pos.stop_loss],
              ...(slLocked || tp1Disabled
                ? []
                : ([[isChopScalp ? 'Fee-Lock (+0.65%)' : 'TP1 (50% Out)', effTp1Px, C.tp1, 'tp1', baseTp1Px]] as [string, number, string, BracketKey | null, number][])),
              [isChopScalp ? 'Target' : tp1Active ? 'TP2 (Runner)' : 'Target (1.5R)', effTp2Px, C.up, 'tp2', pos.take_profit],
            ];
            return { levels, tp1Active, effTp1Px };
          })()
            .levels.filter(([, v]) => v > 0)
            .map(([label, v, col, dragKey, origPx]) => {
              const inside = inRange(v);
              const clampedY = inside
                ? g.y(v)
                : v >= g.maxP
                ? g.priceTop + 14
                : g.priceTop + g.priceH - 6;
              const pctFromEntry =
                pos.entry_price > 0 && label !== 'Entry'
                  ? ((v - pos.entry_price) / pos.entry_price) * 100
                  : null;
              const fullQty = pos.base_quantity || pos.contracts * (pos.contract_size || 1);
              const tp1Disabled = !(pos.tp1_price && pos.tp1_price > 0);
              const slLocked =
                pos.stop_loss > 0 &&
                (pos.side === 'LONG' ? pos.stop_loss > pos.entry_price : pos.stop_loss < pos.entry_price);
              const tp1Active = !tp1Disabled && !slLocked;
              const qty =
                dragKey === 'tp1'
                  ? fullQty * 0.5
                  : dragKey === 'tp2' && tp1Active
                    ? fullQty * 0.5
                    : fullQty;
              const grossAtV =
                pos.side === 'LONG' ? (v - pos.entry_price) * qty : (pos.entry_price - v) * qty;
              const entryFeeUsd =
                pos.entry_fee_usd && pos.entry_fee_usd > 0
                  ? pos.entry_fee_usd
                  : pos.entry_price * fullQty * 0.0011;
              const fullRtFeeUsd =
                pos.round_trip_fee_usd && pos.round_trip_fee_usd > 0
                  ? pos.round_trip_fee_usd
                  : entryFeeUsd + v * fullQty * 0.0011;
              const rtFeeUsd =
                dragKey === 'tp1'
                  ? fullRtFeeUsd * 0.5
                  : dragKey === 'tp2' && tp1Active
                    ? fullRtFeeUsd * 0.5
                    : fullRtFeeUsd;
              const netUsdAtV = grossAtV - rtFeeUsd;

              let tp1SliceNet = 0;
              if (dragKey === 'tp2' && tp1Active) {
                const isGold = pos.product_id.startsWith('PAU') || pos.product_id.startsWith('GOL');
                const isMacro = ['TEK', 'AIP', 'DEF', 'US5', 'MC', 'GLD', 'SLV', 'SLR', 'GOL', 'PAU', 'OIL', 'COP', 'NAT', 'ugi'].some((k) =>
                  pos.product_id.startsWith(k)
                );
                const isChopScalp = pos.strategy_id === 'CHOP_RANGE_SCALP';
                const tp1Pct = isChopScalp ? 0.0065 : isGold ? 0.0095 : isMacro ? 0.0125 : 0.0165;
                const defaultTp1Px =
                  isGold && pos.side === 'LONG' && pos.entry_price >= 3900 && pos.entry_price <= 3955
                    ? 3960.0
                    : pos.side === 'LONG'
                      ? pos.entry_price * (1 + tp1Pct)
                      : pos.entry_price * (1 - tp1Pct);
                const curTp1Px =
                  draggingBracket?.field === 'tp1'
                    ? draggingBracket.currentPrice
                    : pendingBracket?.field === 'tp1' && !pendingBracket.remove
                      ? pendingBracket.newPrice
                      : pos.tp1_price && pos.tp1_price > 0
                        ? pos.tp1_price
                        : defaultTp1Px;
                const tp1Gross =
                  pos.side === 'LONG'
                    ? (curTp1Px - pos.entry_price) * (fullQty * 0.5)
                    : (pos.entry_price - curTp1Px) * (fullQty * 0.5);
                tp1SliceNet = tp1Gross - fullRtFeeUsd * 0.5;
              }

              const pctStr =
                label === 'Entry'
                  ? ` (Now ${formatUsd(pos.unrealized_pnl, { sign: true })})`
                  : pctFromEntry !== null
                    ? dragKey === 'tp2' && tp1Active
                      ? ` (${pctFromEntry >= 0 ? '+' : ''}${pctFromEntry.toFixed(2)}% · ${formatUsd(tp1SliceNet + netUsdAtV, { sign: true })} total · ${formatUsd(netUsdAtV, { sign: true })} runner)`
                      : ` (${pctFromEntry >= 0 ? '+' : ''}${pctFromEntry.toFixed(2)}% · ${formatUsd(Math.abs(netUsdAtV) < 0.01 ? 0 : netUsdAtV, { sign: true })})`
                    : '';
              const isBeingDragged =
                dragKey !== null && (draggingBracket?.field === dragKey || pendingBracket?.field === dragKey);
              const startBracketDrag = (e: React.MouseEvent | React.TouchEvent) => {
                if (!dragKey || !onUpdateBrackets) return;
                e.stopPropagation();
                setPendingAction(null);
                setDraggingBracket({
                  field: dragKey,
                  label,
                  oldPrice: origPx,
                  currentPrice: v,
                });
              };
              const promptRemoveBracket = (e: React.MouseEvent | React.TouchEvent) => {
                if (!dragKey || !onUpdateBrackets) return;
                e.stopPropagation();
                setPendingAction(null);
                setDraggingBracket(null);
                setPendingBracket({
                  field: dragKey,
                  label,
                  oldPrice: origPx,
                  newPrice: origPx,
                  inputText: String(roundBracketPrice(origPx, pos.entry_price)),
                  remove: true,
                });
              };
              const fullLabelText = `${!inside ? (v >= g.maxP ? '▲ ' : '▼ ') : ''}${label} ${pos.side === 'LONG' ? '↑' : '↓'} ${formatPrice(v)}${pctStr}`;
              const minCtrlX = g.padL + Math.ceil(fullLabelText.length * 5.65) + 12;
              const ctrlX = Math.min(
                g.padL + g.plotW - 80,
                Math.max(minCtrlX, Math.round(g.padL + g.plotW * 0.33))
              );
              return (
                <g key={label} className={dragKey && onUpdateBrackets ? 'cursor-ns-resize' : undefined}>
                  <line
                    x1={g.padL}
                    x2={g.padL + g.plotW}
                    y1={clampedY}
                    y2={clampedY}
                    stroke={col}
                    strokeWidth={isBeingDragged ? '2' : '1.1'}
                    strokeDasharray={isBeingDragged ? '3 2' : inside ? '5 4' : '2 4'}
                    strokeOpacity={isBeingDragged ? '1' : inside ? '0.82' : '0.55'}
                  />
                  {dragKey && onUpdateBrackets && (
                    <>
                      <line
                        x1={g.padL}
                        x2={g.padL + g.plotW}
                        y1={clampedY}
                        y2={clampedY}
                        stroke="transparent"
                        strokeWidth="14"
                        onMouseDown={startBracketDrag}
                        onTouchStart={startBracketDrag}
                      />
                      <g
                        onMouseDown={startBracketDrag}
                        onTouchStart={startBracketDrag}
                        transform={`translate(${ctrlX}, ${clampedY - 8})`}
                      >
                        <rect
                          x={0}
                          y={0}
                          width={52}
                          height={16}
                          rx={3}
                          fill="#12141a"
                          stroke={col}
                          strokeOpacity="0.65"
                          strokeWidth="1"
                        />
                        <text
                          x={26}
                          y={11}
                          fill={col}
                          fontSize="9.5"
                          fontWeight="700"
                          textAnchor="middle"
                        >
                          ↕ Drag
                        </text>
                      </g>
                      <g
                        className="cursor-pointer"
                        onClick={promptRemoveBracket}
                        onMouseDown={(e) => e.stopPropagation()}
                        onTouchStart={promptRemoveBracket}
                        transform={`translate(${ctrlX + 56}, ${clampedY - 8})`}
                      >
                        <title>{`Remove ${label} line`}</title>
                        <rect
                          x={0}
                          y={0}
                          width={18}
                          height={16}
                          rx={3}
                          fill="#1a1215"
                          stroke="#f6465d"
                          strokeOpacity="0.75"
                          strokeWidth="1"
                        />
                        <text
                          x={9}
                          y={11.5}
                          fill="#f6465d"
                          fontSize="11"
                          fontWeight="800"
                          textAnchor="middle"
                        >
                          ×
                        </text>
                      </g>
                    </>
                  )}
                  <text
                    x={g.padL + 6}
                    y={clampedY - 4}
                    fill={col}
                    fontSize="10.5"
                    fontWeight="600"
                    onMouseDown={dragKey && onUpdateBrackets ? startBracketDrag : undefined}
                    onTouchStart={dragKey && onUpdateBrackets ? startBracketDrag : undefined}
                  >
                    {fullLabelText}
                  </text>
                </g>
              );
            })}

        {/* volume */}
        {bars.map((c, i) => {
          const h = (c.volume / g.maxVol) * g.volH;
          return (
            <rect
              key={`v${c.time}`}
              x={g.x(i) - cw / 2}
              y={g.volTop + g.volH - h}
              width={cw}
              height={Math.max(0.5, h)}
              fill={c.close >= c.open ? C.up : C.down}
              opacity="0.35"
            />
          );
        })}
        <text x={g.padL + g.plotW + 10} y={g.volTop + 10} fill={C.axis} fontSize="10">
          Vol
        </text>

        {/* RSI */}
        {ind.rsi && (
          <>
            <rect
              x={g.padL}
              y={g.yRsi(70)}
              width={g.plotW}
              height={g.yRsi(30) - g.yRsi(70)}
              fill="rgba(255,255,255,0.025)"
            />
            {[30, 70].map((lv) => (
              <g key={lv}>
                <line x1={g.padL} x2={g.padL + g.plotW} y1={g.yRsi(lv)} y2={g.yRsi(lv)} stroke={C.grid} strokeDasharray="3 3" />
                <text x={g.padL + g.plotW + 10} y={g.yRsi(lv) + 3.5} fill={C.axis} fontSize="10" className="num">
                  {lv}
                </text>
              </g>
            ))}
            <path d={g.path((c) => c.rsi ?? 50, g.yRsi)} fill="none" stroke="#c9c9d1" strokeWidth="1.2" />
            <text x={g.padL + 6} y={g.rsiTop + 10} fill={C.axis} fontSize="10" className="num">
              RSI 14 · {(insp.rsi ?? 50).toFixed(1)}
            </text>
          </>
        )}

        {/* last price + candle countdown */}
        <line
          x1={g.padL}
          x2={g.padL + g.plotW}
          y1={g.y(chartData.snapshot.price)}
          y2={g.y(chartData.snapshot.price)}
          stroke={lastUp ? C.up : C.down}
          strokeOpacity="0.55"
          strokeDasharray="2 3"
        />
        {priceTag(chartData.snapshot.price, lastUp ? C.up : C.down, '#0a0b0d', 'last')}
        <g key="last-countdown" pointerEvents="none">
          <rect
            x={g.padL + g.plotW + 4}
            y={g.y(chartData.snapshot.price) + 10}
            width={g.padR - 6}
            height={15}
            rx={3}
            fill="#171920"
            stroke={lastUp ? C.up : C.down}
            strokeOpacity="0.45"
            strokeWidth="0.8"
          />
          <text
            x={g.padL + g.plotW + 10}
            y={g.y(chartData.snapshot.price) + 20.5}
            fill="#c9c9d1"
            fontSize="9.5"
            fontWeight="600"
            className="num"
          >
            {candleCountdown}
          </text>
        </g>

        {/* crosshair */}
        {hover && (
          <g pointerEvents="none">
            <line x1={g.x(hover.idx)} x2={g.x(hover.idx)} y1={0} y2={g.axisTop} stroke="rgba(255,255,255,0.22)" strokeDasharray="3 3" />
            {hoverPrice !== null && (
              <>
                <line x1={g.padL} x2={g.padL + g.plotW} y1={hover.y} y2={hover.y} stroke="rgba(255,255,255,0.22)" strokeDasharray="3 3" />
                {priceTag(hoverPrice, '#e6e6ea', '#0a0b0d', 'hover')}
              </>
            )}
          </g>
        )}
      </svg>
    </section>
  );
};
