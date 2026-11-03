import React, { useEffect, useId, useRef, useState } from 'react';
import { cn } from '../lib/cn';

/* -------------------------------------------------------------------------- */
/* Measurement                                                                 */
/* -------------------------------------------------------------------------- */

export function useMeasuredWidth<T extends HTMLElement = HTMLDivElement>(fallback = 600) {
  const ref = useRef<T>(null);
  const [width, setWidth] = useState(() =>
    typeof window !== 'undefined' ? Math.max(220, Math.min(fallback, window.innerWidth - 36)) : fallback
  );
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const initial = el.clientWidth;
    if (initial > 40) setWidth(Math.round(initial));
    if (typeof ResizeObserver === 'undefined') return;
    const obs = new ResizeObserver((entries) => {
      const w = entries[0]?.contentRect.width ?? 0;
      if (w > 40) setWidth(Math.round(w));
    });
    obs.observe(el);
    return () => obs.disconnect();
  }, []);
  return { ref, width };
}

export function niceStep(raw: number): number {
  if (raw <= 0 || !Number.isFinite(raw)) return 1;
  const magnitude = 10 ** Math.floor(Math.log10(raw));
  return [1, 2, 2.5, 5, 10].map((m) => m * magnitude).find((s) => s >= raw) ?? magnitude;
}

export function niceTicks(min: number, max: number, count = 5): number[] {
  if (!Number.isFinite(min) || !Number.isFinite(max) || min >= max) return [min];
  const step = niceStep((max - min) / count);
  const first = Math.ceil(min / step) * step;
  const out: number[] = [];
  for (let v = first; v <= max + step * 0.001; v += step) {
    if (v >= min && v <= max) out.push(v);
  }
  return out.length ? out : [min, (min + max) / 2, max];
}

const TONE_HEX = {
  up: '#2ebd85',
  down: '#f05262',
  accent: '#5c8dff',
  warn: '#f0aa3c',
  neutral: '#a4a4af',
} as const;

export type ChartTone = keyof typeof TONE_HEX;
export const toneHex = (t: ChartTone) => TONE_HEX[t];

/* -------------------------------------------------------------------------- */
/* Sparkline                                                                   */
/* -------------------------------------------------------------------------- */

export const Sparkline: React.FC<{
  values: number[];
  tone?: ChartTone;
  height?: number;
  className?: string;
  fill?: boolean;
  baseline?: number;
}> = ({ values, tone = 'accent', height = 28, className, fill = true, baseline }) => {
  const gid = useId().replace(/:/g, '');
  const pts = values.length >= 2 ? values : [values[0] ?? 0, values[0] ?? 0];
  let min = Math.min(...pts);
  let max = Math.max(...pts);
  if (baseline !== undefined) {
    min = Math.min(min, baseline);
    max = Math.max(max, baseline);
  }
  if (max - min < 1e-9) {
    max += 1;
    min -= 1;
  }
  const W = 100;
  const H = height;
  const pad = 2;
  const coords = pts.map((v, i) => {
    const x = (i / (pts.length - 1)) * W;
    const y = pad + (1 - (v - min) / (max - min)) * (H - pad * 2);
    return [x, y] as const;
  });
  const line = coords.map(([x, y], i) => `${i ? 'L' : 'M'}${x.toFixed(2)},${y.toFixed(2)}`).join('');
  const area = `${line}L${W},${H}L0,${H}Z`;
  const color = TONE_HEX[tone];
  const last = coords[coords.length - 1];

  return (
    <svg
      viewBox={`0 0 ${W} ${H}`}
      preserveAspectRatio="none"
      className={cn('block w-full overflow-visible', className)}
      style={{ height }}
    >
      <defs>
        <linearGradient id={`sg-${gid}`} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={color} stopOpacity="0.22" />
          <stop offset="100%" stopColor={color} stopOpacity="0" />
        </linearGradient>
      </defs>
      {baseline !== undefined && (
        <line
          x1="0"
          x2={W}
          y1={pad + (1 - (baseline - min) / (max - min)) * (H - pad * 2)}
          y2={pad + (1 - (baseline - min) / (max - min)) * (H - pad * 2)}
          stroke="rgb(255 255 255 / 0.12)"
          strokeDasharray="2 2"
          vectorEffect="non-scaling-stroke"
        />
      )}
      {fill && <path d={area} fill={`url(#sg-${gid})`} />}
      <path
        d={line}
        fill="none"
        stroke={color}
        strokeWidth="1.5"
        strokeLinejoin="round"
        vectorEffect="non-scaling-stroke"
      />
      {last && (
        <circle cx={last[0]} cy={last[1]} r="1.6" fill={color} vectorEffect="non-scaling-stroke" />
      )}
    </svg>
  );
};

/* -------------------------------------------------------------------------- */
/* Bars & gauges                                                               */
/* -------------------------------------------------------------------------- */

/** 0..100 bar with optional threshold tick. */
export const ConvictionBar: React.FC<{
  value: number;
  threshold?: number;
  tone?: ChartTone;
  className?: string;
}> = ({ value, threshold, tone = 'accent', className }) => {
  const v = Math.max(0, Math.min(100, value));
  return (
    <div className={cn('relative h-1.5 w-full rounded-full bg-white/[0.06]', className)}>
      <div
        className="absolute inset-y-0 left-0 rounded-full transition-[width] duration-500"
        style={{ width: `${v}%`, background: TONE_HEX[tone] }}
      />
      {threshold !== undefined && (
        <div
          className="absolute -top-1 -bottom-1 w-px bg-fg-2"
          style={{ left: `${Math.max(0, Math.min(100, threshold))}%` }}
          title={`Threshold ${threshold}`}
        />
      )}
    </div>
  );
};

/** -100..100 bar centred on zero. */
export const DivergingBar: React.FC<{ value: number; max?: number; className?: string }> = ({
  value,
  max = 100,
  className,
}) => {
  const pct = Math.min(100, (Math.abs(value) / max) * 100) / 2;
  const positive = value >= 0;
  return (
    <div className={cn('relative h-1.5 w-full rounded-full bg-white/[0.06]', className)}>
      <div className="absolute inset-y-[-2px] left-1/2 w-px bg-white/20" />
      <div
        className="absolute inset-y-0 rounded-full transition-all duration-500"
        style={{
          left: positive ? '50%' : `${50 - pct}%`,
          width: `${pct}%`,
          background: positive ? TONE_HEX.up : TONE_HEX.down,
        }}
      />
    </div>
  );
};

/** Donut gauge 0..100. */
export const Ring: React.FC<{
  value: number;
  size?: number;
  stroke?: number;
  tone?: ChartTone;
  children?: React.ReactNode;
}> = ({ value, size = 44, stroke = 4, tone = 'accent', children }) => {
  const r = (size - stroke) / 2;
  const c = 2 * Math.PI * r;
  const v = Math.max(0, Math.min(100, value));
  return (
    <div className="relative inline-flex shrink-0" style={{ width: size, height: size }}>
      <svg width={size} height={size} className="-rotate-90">
        <circle
          cx={size / 2}
          cy={size / 2}
          r={r}
          fill="none"
          stroke="rgb(255 255 255 / 0.07)"
          strokeWidth={stroke}
        />
        <circle
          cx={size / 2}
          cy={size / 2}
          r={r}
          fill="none"
          stroke={TONE_HEX[tone]}
          strokeWidth={stroke}
          strokeLinecap="round"
          strokeDasharray={c}
          strokeDashoffset={c * (1 - v / 100)}
          style={{ transition: 'stroke-dashoffset 600ms ease' }}
        />
      </svg>
      {children && (
        <div className="absolute inset-0 flex items-center justify-center">{children}</div>
      )}
    </div>
  );
};

/** Two-sided split bar (e.g. long vs short exposure). */
export const SplitBar: React.FC<{
  left: number;
  right: number;
  leftTone?: ChartTone;
  rightTone?: ChartTone;
  className?: string;
}> = ({ left, right, leftTone = 'up', rightTone = 'down', className }) => {
  const total = left + right;
  const lp = total > 0 ? (left / total) * 100 : 50;
  return (
    <div className={cn('flex h-1.5 w-full gap-0.5 overflow-hidden rounded-full', className)}>
      {total <= 0 ? (
        <div className="h-full w-full bg-white/[0.06]" />
      ) : (
        <>
          <div
            className="h-full rounded-l-full transition-all duration-500"
            style={{ width: `${lp}%`, background: TONE_HEX[leftTone] }}
          />
          <div
            className="h-full flex-1 rounded-r-full transition-all duration-500"
            style={{ background: TONE_HEX[rightTone] }}
          />
        </>
      )}
    </div>
  );
};

/* -------------------------------------------------------------------------- */
/* Area chart with axes (equity curve etc.)                                    */
/* -------------------------------------------------------------------------- */

export const AreaChart: React.FC<{
  points: { t: number; v: number }[];
  height?: number;
  baseline?: number;
  formatY?: (v: number) => string;
  formatHoverY?: (v: number) => string;
  formatX?: (t: number) => string;
  formatHoverX?: (t: number) => string;
  showFooter?: boolean;
}> = ({
  points,
  height = 220,
  baseline,
  formatY = (v) => v.toFixed(0),
  formatHoverY,
  formatX,
  formatHoverX,
  showFooter = true,
}) => {
  const { ref, width } = useMeasuredWidth(640);
  const svgRef = useRef<SVGSVGElement | null>(null);
  const gid = useId().replace(/:/g, '');
  const [hover, setHover] = useState<number | null>(null);
  const [visibleCount, setVisibleCount] = useState<number | null>(null);
  const [panOffset, setPanOffset] = useState<number>(0);
  const [isDragging, setIsDragging] = useState<boolean>(false);
  const dragRef = useRef<{ startX: number; startOffset: number; step: number } | null>(null);

  const fmtHoverVal = formatHoverY ?? formatY;
  const fmtHoverTime =
    formatHoverX ??
    formatX ??
    ((t: number) =>
      new Date(t * 1000).toLocaleTimeString([], {
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
        hour12: false,
      }));

  const padL = 8;
  const padR = 84;
  const padT = 10;
  const padB = 22;
  const plotW = Math.max(50, width - padL - padR);
  const plotH = height - padT - padB;

  const allData = points.length >= 2 ? points : [];
  const totalPts = allData.length;
  const activeCount = Math.max(
    6,
    Math.min(Math.max(6, totalPts), visibleCount ?? totalPts)
  );
  const maxOffset = Math.max(0, totalPts - activeCount);
  const clampedOffset = Math.max(0, Math.min(maxOffset, panOffset));
  const endIdx = Math.max(2, totalPts - clampedOffset);
  const startIdx = Math.max(0, endIdx - activeCount);
  const data = totalPts >= 2 ? allData.slice(startIdx, endIdx) : [];
  const isCustomView = clampedOffset > 0 || (visibleCount !== null && visibleCount < totalPts);

  const resetView = () => {
    setVisibleCount(null);
    setPanOffset(0);
  };

  useEffect(() => {
    const svg = svgRef.current;
    if (!svg || totalPts < 6) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const rect = svg.getBoundingClientRect();
      const ratio = Math.max(0, Math.min(1, (e.clientX - rect.left - padL) / plotW));
      if (Math.abs(e.deltaX) > Math.abs(e.deltaY) * 0.8 || e.shiftKey) {
        const raw = Math.abs(e.deltaX) > Math.abs(e.deltaY) ? e.deltaX : e.deltaY;
        const stepPts = Math.max(1, Math.round((Math.abs(raw) / 28) * Math.max(1, activeCount / 40)));
        setPanOffset((prev) =>
          Math.max(0, Math.min(maxOffset, prev + (raw < 0 ? stepPts : -stepPts)))
        );
      } else if (Math.abs(e.deltaY) > 0) {
        const prevCount = activeCount;
        const nextCount = Math.max(
          6,
          Math.min(totalPts, Math.round(prevCount * (e.deltaY > 0 ? 1.18 : 0.84)))
        );
        if (nextCount !== prevCount) {
          const delta = prevCount - nextCount;
          const nextMax = Math.max(0, totalPts - nextCount);
          const nextOffset = Math.max(
            0,
            Math.min(nextMax, Math.round(clampedOffset + delta * (1 - ratio)))
          );
          setVisibleCount(nextCount >= totalPts ? null : nextCount);
          setPanOffset(nextOffset);
        }
      }
    };
    svg.addEventListener('wheel', onWheel, { passive: false });
    return () => svg.removeEventListener('wheel', onWheel);
  }, [totalPts, plotW, activeCount, clampedOffset, maxOffset]);
  const rawVals = data.map((p) => p.v);
  const dataMin = rawVals.length ? Math.min(...rawVals) : 0;
  const dataMax = rawVals.length ? Math.max(...rawVals) : 0;
  let min = Math.min(dataMin, baseline ?? Infinity);
  let max = Math.max(dataMax, baseline ?? -Infinity);
  if (!Number.isFinite(min) || !Number.isFinite(max)) {
    min = 0;
    max = 1;
  }
  const span = Math.max(max - min, Math.abs(max) * 0.0002, 1);
  min -= span * 0.12;
  max += span * 0.12;

  const x = (i: number) => padL + (i / Math.max(1, data.length - 1)) * plotW;
  const y = (v: number) => padT + (1 - (v - min) / (max - min)) * plotH;

  const last = data[data.length - 1];
  const activePt = hover !== null && data[hover] ? data[hover] : last;
  const refBase = baseline ?? data[0]?.v ?? 0;
  const activeDelta = activePt ? activePt.v - refBase : 0;
  const activeDeltaPct = refBase > 0 ? (activeDelta / refBase) * 100 : 0;

  const up = baseline === undefined || !last || last.v >= baseline;
  const color = up ? TONE_HEX.up : TONE_HEX.down;
  const line = data.map((p, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)},${y(p.v).toFixed(1)}`).join('');
  const area = data.length
    ? `${line}L${x(data.length - 1).toFixed(1)},${padT + plotH}L${padL},${padT + plotH}Z`
    : '';
  const ticks = niceTicks(min, max, 4);
  const xLabels =
    data.length > 1 && formatX
      ? [0, Math.floor((data.length - 1) / 2), data.length - 1].map((i) => ({
          i,
          label: formatX(data[i].t),
        }))
      : [];
  const hp = hover !== null ? data[hover] : null;
  const hpColor =
    hp && baseline !== undefined ? (hp.v >= baseline ? TONE_HEX.up : TONE_HEX.down) : color;

  return (
    <div ref={ref} className="relative w-full overflow-hidden">
      {data.length < 2 ? (
        <div
          className="flex items-center justify-center text-xs text-fg-3"
          style={{ height }}
        >
          Collecting history…
        </div>
      ) : (
        <>
          <svg
            ref={svgRef}
            width={width}
            height={height}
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
                step: Math.max(1.5, plotW / Math.max(1, data.length)),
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
              const rect = (e.currentTarget as SVGSVGElement).getBoundingClientRect();
              if (dragRef.current) {
                const dx = e.clientX - dragRef.current.startX;
                const deltaPts = Math.round(dx / dragRef.current.step);
                setPanOffset(
                  Math.max(0, Math.min(maxOffset, dragRef.current.startOffset + deltaPts))
                );
              }
              const px = e.clientX - rect.left - padL;
              const idx = Math.round((px / plotW) * (data.length - 1));
              setHover(Math.max(0, Math.min(data.length - 1, idx)));
            }}
          >
            <defs>
              <linearGradient id={`ac-${gid}`} x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stopColor={color} stopOpacity="0.18" />
                <stop offset="100%" stopColor={color} stopOpacity="0" />
              </linearGradient>
            </defs>
            {ticks.map((t) => (
              <g key={t}>
                <line
                  x1={padL}
                  x2={padL + plotW}
                  y1={y(t)}
                  y2={y(t)}
                  stroke="rgb(255 255 255 / 0.05)"
                />
                <text
                  x={padL + plotW + 8}
                  y={y(t) + 3.5}
                  fill="#8e8e99"
                  fontSize="10.5"
                  className="num"
                >
                  {formatY(t)}
                </text>
              </g>
            ))}
            {baseline !== undefined && (
              <line
                x1={padL}
                x2={padL + plotW}
                y1={y(baseline)}
                y2={y(baseline)}
                stroke="rgb(255 255 255 / 0.22)"
                strokeDasharray="3 3"
              />
            )}
            <path d={area} fill={`url(#ac-${gid})`} />
            <path d={line} fill="none" stroke={color} strokeWidth="1.5" strokeLinejoin="round" />
            {xLabels.map(({ i, label }, k) => (
              <text
                key={i}
                x={x(i)}
                y={height - 6}
                fill="#70707b"
                fontSize="10.5"
                textAnchor={k === 0 ? 'start' : k === xLabels.length - 1 ? 'end' : 'middle'}
              >
                {label}
              </text>
            ))}
            {hp && hover !== null && (
              <g>
                <line
                  x1={x(hover)}
                  x2={x(hover)}
                  y1={padT}
                  y2={padT + plotH}
                  stroke="rgb(255 255 255 / 0.28)"
                  strokeDasharray="2 2"
                />
                <line
                  x1={padL}
                  x2={padL + plotW}
                  y1={y(hp.v)}
                  y2={y(hp.v)}
                  stroke="rgb(255 255 255 / 0.14)"
                  strokeDasharray="2 2"
                />
                <circle
                  cx={x(hover)}
                  cy={y(hp.v)}
                  r="4"
                  fill={hpColor}
                  stroke="#0a0b0d"
                  strokeWidth="1.5"
                />
                <rect
                  x={padL + plotW + 3}
                  y={Math.max(2, Math.min(height - padB - 18, y(hp.v) - 9))}
                  width={padR - 5}
                  height={18}
                  rx={3}
                  fill={hpColor}
                />
                <text
                  x={padL + plotW + 7}
                  y={Math.max(2, Math.min(height - padB - 18, y(hp.v) - 9)) + 12.5}
                  fill="#0a0b0d"
                  fontSize="10"
                  fontWeight="700"
                  className="num"
                >
                  {fmtHoverVal(hp.v)}
                </text>
              </g>
            )}
          </svg>
          {showFooter && activePt && (
            <div className="mt-2 flex flex-wrap items-center justify-between gap-2 rounded-md border border-line bg-bg-2/70 px-3 py-1.5 text-xs">
              <div className="flex flex-wrap items-center gap-3">
                <span className="text-2xs uppercase tracking-wider text-fg-3">
                  {hp ? 'Hovered Equity' : 'Latest Equity'}
                </span>
                <span className="num text-sm font-semibold text-fg-1">
                  {fmtHoverVal(activePt.v)}
                </span>
                <span
                  className={cn(
                    'num rounded px-1.5 py-0.5 text-2xs font-medium',
                    activeDelta >= 0
                      ? 'bg-up/15 text-up'
                      : 'bg-down/15 text-down'
                  )}
                >
                  {activeDelta >= 0 ? '+' : '−'}
                  {fmtHoverVal(Math.abs(activeDelta)).replace(/^[+-]/, '')} (
                  {activeDelta >= 0 ? '+' : ''}
                  {activeDeltaPct.toFixed(2)}%)
                </span>
                {hp && (
                  <span className="num text-2xs text-fg-2">
                    @ {fmtHoverTime(hp.t)}
                  </span>
                )}
              </div>
              <div className="num flex flex-wrap items-center gap-3 text-2xs text-fg-3">
                {isCustomView && (
                  <button
                    type="button"
                    onClick={resetView}
                    className="rounded bg-accent/15 px-1.5 py-0.5 text-2xs font-medium text-accent transition-colors hover:bg-accent/25"
                  >
                    Reset view ({data.length}/{totalPts})
                  </button>
                )}
                <span>
                  Low <strong className="font-medium text-fg-2">{fmtHoverVal(dataMin)}</strong>
                </span>
                <span>·</span>
                <span>
                  High <strong className="font-medium text-fg-2">{fmtHoverVal(dataMax)}</strong>
                </span>
                {baseline !== undefined && (
                  <>
                    <span>·</span>
                    <span>
                      Base <strong className="font-medium text-fg-2">{fmtHoverVal(baseline)}</strong>
                    </span>
                  </>
                )}
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
};
