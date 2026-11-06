/** Shared number / time formatters. All UI numbers should go through these. */

export const formatPrice = (p: number): string => {
  if (!p || !Number.isFinite(p)) return '—';
  if (p >= 1000)
    return (
      '$' +
      p.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
    );
  if (p >= 10) return '$' + p.toFixed(2);
  if (p >= 1) return '$' + p.toFixed(4);
  return '$' + p.toFixed(5);
};

/** Price without the currency symbol (for axes and dense tables). */
export const formatPriceBare = (p: number): string => formatPrice(p).replace('$', '');

export const formatUsd = (
  n: number,
  opts: { sign?: boolean; compact?: boolean; decimals?: number } = {}
): string => {
  if (!Number.isFinite(n)) return '—';
  const { sign = false, compact = false, decimals = 2 } = opts;
  const abs = Math.abs(n);
  let body: string;
  if (compact && abs >= 1_000_000) body = `${(abs / 1_000_000).toFixed(2)}M`;
  else if (compact && abs >= 10_000) body = `${(abs / 1_000).toFixed(1)}k`;
  else
    body = abs.toLocaleString('en-US', {
      minimumFractionDigits: decimals,
      maximumFractionDigits: decimals,
    });
  const prefix = n < 0 ? '−' : sign ? '+' : '';
  return `${prefix}$${body}`;
};

export const formatPct = (n: number, decimals = 2, sign = true): string => {
  if (!Number.isFinite(n)) return '—';
  const prefix = n < 0 ? '−' : sign && n > 0 ? '+' : '';
  return `${prefix}${Math.abs(n).toFixed(decimals)}%`;
};

export const formatSigned = (n: number, decimals = 1): string => {
  if (!Number.isFinite(n)) return '—';
  const prefix = n < 0 ? '−' : n > 0 ? '+' : '';
  return `${prefix}${Math.abs(n).toFixed(decimals)}`;
};

export const formatCompact = (n: number): string => {
  if (!Number.isFinite(n)) return '—';
  const abs = Math.abs(n);
  if (abs >= 1e9) return `${(n / 1e9).toFixed(2)}B`;
  if (abs >= 1e6) return `${(n / 1e6).toFixed(2)}M`;
  if (abs >= 1e3) return `${(n / 1e3).toFixed(1)}k`;
  return n.toFixed(0);
};

export const timeAgo = (tsSec: number, nowMs = Date.now()): string => {
  if (!tsSec) return '—';
  const s = Math.max(0, Math.round(nowMs / 1000 - tsSec));
  if (s < 5) return 'just now';
  if (s < 60) return `${s}s ago`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ago`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h}h ago`;
  return `${Math.floor(h / 24)}d ago`;
};

export const clockTime = (tsSec: number): string =>
  new Date(tsSec * 1000).toLocaleTimeString([], {
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  });

export const formatTimeWithClock = (tsSec: number, nowMs = Date.now()): string => {
  if (!tsSec) return '—';
  const clk = clockTime(tsSec);
  const ago = timeAgo(tsSec, nowMs);
  return `${clk} (${ago})`;
};

/** "BIP-20DEC30-CDE" display helpers */
export const marketKind = (contractType: string): string =>
  contractType === 'PERP_FUTURE' ? 'Perp' : 'Spot';

export const toneOf = (n: number): 'up' | 'down' | 'neutral' =>
  n > 0 ? 'up' : n < 0 ? 'down' : 'neutral';
