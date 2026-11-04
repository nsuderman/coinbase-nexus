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

interface Props {
  chartData: ChartSeriesData | null;
  timeframe: Timeframe;
  onTimeframe: (tf: Timeframe) => void;
  positions: Position[];
  onScaleIn?: (posId: string, contracts: number) => Promise<void>;
  onOpenContracts?: (productId: string, side: 'LONG' | 'SHORT', contracts: number) => Promise<void>;
}

export const PriceChart: React.FC<Props> = ({
  chartData,
  timeframe,
  onTimeframe,
  positions,
  onScaleIn,
  onOpenContracts,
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
            const isMacro = ['TEK', 'AIP', 'DEF', 'US5', 'MC', 'GLD', 'SLV', 'OIL', 'COP', 'NAT', 'ugi'].some((k) =>
              pos.product_id.startsWith(k)
            );
            const isChopScalp = pos.strategy_id === 'CHOP_RANGE_SCALP';
            const entryFeeRate =
              pos.entry_fee_usd && pos.notional_usd > 0 ? pos.entry_fee_usd / pos.notional_usd : 0.0011;
            const roundTripFeePct = entryFeeRate + 0.0011;
            const feeBePx =
              pos.side === 'LONG'
                ? pos.entry_price * (1 + roundTripFeePct)
                : pos.entry_price * (1 - roundTripFeePct);
            const aboveFeeBe =
              pos.side === 'LONG' ? pos.mark_price >= feeBePx : pos.mark_price <= feeBePx;
            const slAboveFeeBe =
              pos.side === 'LONG' ? pos.stop_loss >= feeBePx : pos.stop_loss <= feeBePx;
            const tp1Pct = isChopScalp ? 0.0065 : isGold ? 0.005919 : isMacro ? 0.0075 : 0.0090;
            const tp1Px =
              isGold && pos.side === 'LONG' && pos.entry_price >= 3900 && pos.entry_price <= 3955
                ? 3960.0
                : pos.side === 'LONG'
                  ? pos.entry_price * (1 + tp1Pct)
                  : pos.entry_price * (1 - tp1Pct);
            const slLocked =
              pos.side === 'LONG' ? pos.stop_loss > pos.entry_price : pos.stop_loss < pos.entry_price;
            return (
              <span className="inline-flex flex-wrap items-center gap-2 border-l border-line pl-2.5">
                <span className="text-fg-2">
                  Entry <strong className="font-semibold text-fg">{formatPrice(pos.entry_price)}</strong>
                </span>
                {!slAboveFeeBe && (
                  <span className={aboveFeeBe ? 'text-emerald-300' : 'text-amber-300'}>
                    {aboveFeeBe ? '✓ Fee BE' : 'Fee BE'} <strong className="font-semibold">{formatPrice(feeBePx)}</strong>
                  </span>
                )}
                <span className={slLocked ? 'text-up' : 'text-down'}>
                  {slLocked ? '🔒 Locked SL' : 'Stop'} <strong className="font-semibold">{formatPrice(pos.stop_loss)}</strong>
                </span>
                {!slLocked && (
                  <span className="text-cyan-300">
                    {isChopScalp ? 'Fee-Lock (+0.65%)' : 'TP1 (50%)'} <strong className="font-semibold">{formatPrice(tp1Px)}</strong>
                  </span>
                )}
                <span className="text-up">
                  {isChopScalp ? 'Target' : 'TP2 (Runner)'} <strong className="font-semibold">{formatPrice(pos.take_profit)}</strong>
                </span>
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
            const addNotional = addQty * px;
            const lev = pos.leverage || 4;
            const addMargin = addNotional / lev;
            const addFee = addNotional * 0.0011;
            const newEntry = (pos.entry_price * oldQty + px * addQty) / newQty;
            const slDistPct =
              pos.stop_loss > 0 && pos.entry_price > 0
                ? Math.abs(pos.entry_price - pos.stop_loss) / pos.entry_price
                : 0.0125;
            const tpDistPct =
              pos.take_profit > 0 && pos.entry_price > 0
                ? Math.abs(pos.take_profit - pos.entry_price) / pos.entry_price
                : 0.022;
            const newSl = pos.side === 'LONG' ? newEntry * (1 - slDistPct) : newEntry * (1 + slDistPct);
            const newTp = pos.side === 'LONG' ? newEntry * (1 + tpDistPct) : newEntry * (1 - tpDistPct);
            const newSlNetUsd =
              (pos.side === 'LONG' ? (newSl - newEntry) * newQty : (newEntry - newSl) * newQty) -
              (newEntry + newSl) * newQty * 0.0011;
            const newTpNetUsd =
              (pos.side === 'LONG' ? (newTp - newEntry) * newQty : (newEntry - newTp) * newQty) -
              (newEntry + newTp) * newQty * 0.0011;

            return (
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-accent/35 bg-accent/[0.08] px-3 py-2 text-xs sm:px-4">
                <div className="num flex flex-wrap items-center gap-x-3 gap-y-1">
                  <span className="font-semibold text-accent">
                    Confirm Scale-In (+{addC}x {pos.side} @ {formatPrice(px)}):
                  </span>
                  <span className="text-fg-2">
                    Size <strong className="text-fg">{oldC}x → {newC}x</strong>{' '}
                    <span className="text-fg-3">
                      (+{formatUsd(addNotional, { decimals: 0 })} notional · +{formatUsd(addMargin, { decimals: 0 })} margin · {formatUsd(addFee)} fee)
                    </span>
                  </span>
                  <span className="text-fg-2">
                    Avg Entry <strong className="text-fg">{formatPrice(pos.entry_price)} → {formatPrice(newEntry)}</strong>
                  </span>
                  <span className="text-down">
                    New Stop <strong className="font-semibold">{formatPrice(newSl)}</strong>{' '}
                    <span>({formatUsd(newSlNetUsd, { sign: true })})</span>
                  </span>
                  <span className="text-up">
                    New Target <strong className="font-semibold">{formatPrice(newTp)}</strong>{' '}
                    <span>({formatUsd(newTpNetUsd, { sign: true })})</span>
                  </span>
                </div>
                <div className="flex items-center gap-1.5">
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
                    className="rounded border border-accent bg-accent px-2.5 py-1 text-xs font-semibold text-bg transition-opacity hover:opacity-90 disabled:opacity-40"
                  >
                    {scalingBusy ? 'Submitting…' : `Confirm +${addC}x`}
                  </button>
                  <button
                    type="button"
                    disabled={scalingBusy}
                    onClick={() => setPendingAction(null)}
                    className="rounded border border-line bg-bg-2 px-2 py-1 text-xs text-fg-2 transition-colors hover:border-line-strong hover:text-fg"
                  >
                    Cancel
                  </button>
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
            const fee = notional * 0.0011;
            const isMacro = ['TEK', 'AIP', 'DEF', 'US5', 'MC', 'GLD', 'SLV', 'SLR', 'GOL', 'PAU', 'OIL', 'COP', 'NAT'].some(
              (k) => snap.product_id.startsWith(k)
            );
            const slPct = isMacro ? 0.0125 : 0.0165;
            const tpPct = isMacro ? 0.022 : 0.0285;
            const slPx = side === 'LONG' ? px * (1 - slPct) : px * (1 + slPct);
            const tpPx = side === 'LONG' ? px * (1 + tpPct) : px * (1 - tpPct);
            const slNetUsd = -notional * slPct - fee * 2;
            const tpNetUsd = notional * tpPct - fee * 2;

            return (
              <div
                className={cn(
                  'flex flex-wrap items-center justify-between gap-2 border-b px-3 py-2 text-xs sm:px-4',
                  side === 'LONG' ? 'border-up/35 bg-up/[0.08]' : 'border-down/35 bg-down/[0.08]'
                )}
              >
                <div className="num flex flex-wrap items-center gap-x-3 gap-y-1">
                  <span className={cn('font-semibold', side === 'LONG' ? 'text-up' : 'text-down')}>
                    Confirm New {addC}x {side} {snap.display_name} @ {formatPrice(px)}:
                  </span>
                  <span className="text-fg-2">
                    Notional <strong className="text-fg">{formatUsd(notional, { decimals: 0 })}</strong>{' '}
                    <span className="text-fg-3">
                      ({formatUsd(margin, { decimals: 0 })} margin @ {lev}x · {formatUsd(fee)} fee)
                    </span>
                  </span>
                  <span className="text-down">
                    Stop (-{(slPct * 100).toFixed(2)}%){' '}
                    <strong className="font-semibold">{formatPrice(slPx)}</strong>{' '}
                    <span>({formatUsd(slNetUsd, { sign: true })})</span>
                  </span>
                  <span className="text-up">
                    Target (+{(tpPct * 100).toFixed(2)}%){' '}
                    <strong className="font-semibold">{formatPrice(tpPx)}</strong>{' '}
                    <span>({formatUsd(tpNetUsd, { sign: true })})</span>
                  </span>
                </div>
                <div className="flex items-center gap-1.5">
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
                      'rounded px-2.5 py-1 text-xs font-semibold text-bg transition-opacity hover:opacity-90 disabled:opacity-40',
                      side === 'LONG' ? 'bg-up' : 'bg-down'
                    )}
                  >
                    {scalingBusy ? 'Submitting…' : `Confirm ${addC}x ${side === 'LONG' ? 'Long' : 'Short'}`}
                  </button>
                  <button
                    type="button"
                    disabled={scalingBusy}
                    onClick={() => setPendingAction(null)}
                    className="rounded border border-line bg-bg-2 px-2 py-1 text-xs text-fg-2 transition-colors hover:border-line-strong hover:text-fg"
                  >
                    Cancel
                  </button>
                </div>
              </div>
            );
          }

          return null;
        })()}

      <svg
        ref={svgRef}
        width={width}
        height={g.height}
        className={cn(
          'block max-w-full select-none touch-pan-y',
          isDragging ? 'cursor-grabbing' : 'cursor-grab'
        )}
        onDoubleClick={resetView}
        onMouseDown={(e) => {
          if (e.button !== 0) return;
          dragRef.current = {
            startX: e.clientX,
            startOffset: clampedOffset,
            step: Math.max(1.5, g.step),
          };
          setIsDragging(true);
        }}
        onMouseUp={() => {
          dragRef.current = null;
          setIsDragging(false);
        }}
        onMouseLeave={() => {
          dragRef.current = null;
          setIsDragging(false);
          setHover(null);
        }}
        onMouseMove={(e) => {
          const r = (e.currentTarget as SVGSVGElement).getBoundingClientRect();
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
          setHover({ idx, y: e.clientY - r.top });
        }}
        onTouchStart={(e) => {
          if (e.touches.length === 1) {
            dragRef.current = {
              startX: e.touches[0].clientX,
              startOffset: clampedOffset,
              step: Math.max(1.5, g.step),
            };
            setIsDragging(true);
          }
        }}
        onTouchMove={(e) => {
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
            const isMacro = ['TEK', 'AIP', 'DEF', 'US5', 'MC', 'GLD', 'SLV', 'OIL', 'COP', 'NAT', 'ugi'].some((k) =>
              pos.product_id.startsWith(k)
            );
            const isChopScalp = pos.strategy_id === 'CHOP_RANGE_SCALP';
            const entryFeeRate =
              pos.entry_fee_usd && pos.notional_usd > 0 ? pos.entry_fee_usd / pos.notional_usd : 0.0011;
            const roundTripFeePct = entryFeeRate + 0.0011;
            const feeBePx =
              pos.side === 'LONG'
                ? pos.entry_price * (1 + roundTripFeePct)
                : pos.entry_price * (1 - roundTripFeePct);
            const aboveFeeBe =
              pos.side === 'LONG' ? pos.mark_price >= feeBePx : pos.mark_price <= feeBePx;
            const tp1Pct = isChopScalp ? 0.0065 : isGold ? 0.005919 : isMacro ? 0.0075 : 0.0090;
            const tp1Px =
              isGold && pos.side === 'LONG' && pos.entry_price >= 3900 && pos.entry_price <= 3955
                ? 3960.0
                : pos.side === 'LONG'
                  ? pos.entry_price * (1 + tp1Pct)
                  : pos.entry_price * (1 - tp1Pct);
            const slLocked =
              pos.side === 'LONG'
                ? pos.stop_loss > pos.entry_price
                : pos.stop_loss < pos.entry_price;
            const slAboveFeeBe =
              pos.side === 'LONG'
                ? pos.stop_loss >= feeBePx
                : pos.stop_loss <= feeBePx;
            const levels: [string, number, string][] = [
              ['Entry', pos.entry_price, '#a4a4af'],
              ...(slAboveFeeBe
                ? []
                : ([[aboveFeeBe ? '✓ Fee BE (2x Fees)' : 'Fee BE (2x Fees)', feeBePx, aboveFeeBe ? '#34d399' : '#f59e0b']] as [string, number, string][])),
              [slLocked ? 'Locked Profit SL' : 'Stop', pos.stop_loss, slLocked ? '#2ebd85' : C.down],
              ...(slLocked
                ? []
                : ([[isChopScalp ? 'Fee-Lock (+0.65%)' : 'TP1 (50% Out)', tp1Px, C.tp1]] as [string, number, string][])),
              [isChopScalp ? 'Target' : 'TP2 (Runner)', pos.take_profit, C.up],
            ];
            return levels;
          })()
            .filter(([, v]) => v > 0)
            .map(([label, v, col]) => {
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
              const qty = pos.base_quantity || pos.contracts * (pos.contract_size || 1);
              const grossAtV =
                pos.side === 'LONG' ? (v - pos.entry_price) * qty : (pos.entry_price - v) * qty;
              const entryFeeUsd =
                pos.entry_fee_usd && pos.entry_fee_usd > 0
                  ? pos.entry_fee_usd
                  : pos.entry_price * qty * 0.0011;
              const exitFeeUsd = v * qty * 0.0011;
              const netUsdAtV = grossAtV - entryFeeUsd - exitFeeUsd;
              const pctStr =
                label === 'Entry'
                  ? ` (Now ${formatUsd(pos.unrealized_pnl, { sign: true })})`
                  : pctFromEntry !== null
                    ? ` (${pctFromEntry >= 0 ? '+' : ''}${pctFromEntry.toFixed(2)}% · ${formatUsd(Math.abs(netUsdAtV) < 0.01 ? 0 : netUsdAtV, { sign: true })})`
                    : '';
              return (
                <g key={label}>
                  <line
                    x1={g.padL}
                    x2={g.padL + g.plotW}
                    y1={clampedY}
                    y2={clampedY}
                    stroke={col}
                    strokeDasharray={inside ? '5 4' : '2 4'}
                    strokeOpacity={inside ? '0.8' : '0.55'}
                  />
                  <text
                    x={g.padL + 6}
                    y={clampedY - 4}
                    fill={col}
                    fontSize="10.5"
                    fontWeight="600"
                  >
                    {!inside ? (v >= g.maxP ? '▲ ' : '▼ ') : ''}
                    {label} {pos.side === 'LONG' ? '↑' : '↓'} {formatPrice(v)}
                    {pctStr}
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
