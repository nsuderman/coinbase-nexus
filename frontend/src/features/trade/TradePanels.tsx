import React, { useEffect, useState } from 'react';
import { ArrowDownRight, ArrowUpRight, Sparkles } from 'lucide-react';
import type { Nexus } from '../../hooks/useNexus';
import type { InstrumentSnapshot, OrderbookData, MarketTradeTape } from '../../types';
import { cn } from '../../lib/cn';
import {
  formatCompact,
  formatPct,
  formatPrice,
  formatPriceBare,
  formatSigned,
  formatUsd,
} from '../../lib/format';
import { Badge, Button, Panel, Segmented } from '../../ui/primitives';
import { DivergingBar } from '../../ui/charts';
import { MarketSwitcher } from '../../shell/MarketSwitcher';

/* -------------------------------------------------------------------------- */
/* Market header                                                               */
/* -------------------------------------------------------------------------- */

export const MarketHeader: React.FC<{ nexus: Nexus; snap?: InstrumentSnapshot }> = ({
  nexus,
  snap,
}) => {
  const up = (snap?.change_24h_pct ?? 0) >= 0;
  const stats: [string, React.ReactNode][] = snap
    ? [
        ['24h range', `${formatPriceBare(snap.low_24h)} – ${formatPriceBare(snap.high_24h)}`],
        ['24h volume', `$${formatCompact(snap.quote_volume_24h || snap.volume_24h * snap.price)}`],
        ['Realized vol', `${snap.realized_vol_ann_pct.toFixed(1)}%`],
        ['Spread', `${snap.spread_bps.toFixed(1)} bps`],
        ...(snap.contract_type === 'PERP_FUTURE'
          ? ([
              ['Basis', `${formatSigned(snap.basis_bps, 1)} bps`],
              ['Funding APR', formatPct(snap.funding_apr_pct, 1)],
            ] as [string, React.ReactNode][])
          : []),
      ]
    : [];

  return (
    <div className="flex flex-wrap items-center gap-x-6 gap-y-3 rounded-lg border border-line bg-panel px-4 py-3">
      <MarketSwitcher
        variant="large"
        scanner={nexus.scanner}
        positions={nexus.portfolio?.positions ?? []}
        selectedProduct={nexus.selectedProduct}
        onSelect={nexus.selectProduct}
      />
      {snap && (
        <div className="flex items-baseline gap-2.5">
          <span className="num text-2xl font-semibold tracking-tight text-fg">{formatPrice(snap.price)}</span>
          <span className={cn('num text-sm font-medium', up ? 'text-up' : 'text-down')}>
            {formatPct(snap.change_24h_pct)}
          </span>
        </div>
      )}
      <div className="flex flex-wrap gap-x-6 gap-y-2">
        {stats.map(([k, v]) => (
          <div key={k}>
            <div className="label">{k}</div>
            <div className="num text-xs text-fg">{v}</div>
          </div>
        ))}
      </div>
      {snap && (
        <div className="ml-auto flex items-center gap-2">
          <Badge tone={snap.alpha_score >= 20 ? 'up' : snap.alpha_score <= -20 ? 'down' : 'neutral'}>
            {snap.signal.toLowerCase()} · {formatSigned(snap.alpha_score, 0)}
          </Badge>
          <Badge>{snap.regime.toLowerCase()}</Badge>
        </div>
      )}
    </div>
  );
};

/* -------------------------------------------------------------------------- */
/* Order ticket                                                                */
/* -------------------------------------------------------------------------- */

export const OrderTicket: React.FC<{ nexus: Nexus; snap?: InstrumentSnapshot }> = ({ nexus, snap }) => {
  const cfg = nexus.algoConfig;
  const [side, setSide] = useState<'LONG' | 'SHORT'>('LONG');
  const [notional, setNotional] = useState(2500);
  const [leverage, setLeverage] = useState(4);
  const [sl, setSl] = useState(1.35);
  const [tp, setTp] = useState(2.85);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (!cfg) return;
    setNotional(cfg.default_notional_usd ?? 2500);
    setLeverage(cfg.default_leverage ?? 4);
    setSl(cfg.stop_loss_pct ?? 1.35);
    setTp(cfg.take_profit_pct ?? 2.85);
    // only seed once config first arrives
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [Boolean(cfg)]);

  if (!snap) return <Panel title="Order" />;

  const isPerp = snap.contract_type === 'PERP_FUTURE';
  const maxLev = isPerp ? snap.max_leverage : 1;
  const lev = Math.min(leverage, maxLev);
  const feeRate = isPerp ? 0.0001 : 0.00025;
  const fee = notional * feeRate;
  const margin = notional / Math.max(1, lev);
  const entry = side === 'LONG' ? snap.best_ask || snap.price : snap.best_bid || snap.price;
  const stopPx = side === 'LONG' ? entry * (1 - sl / 100) : entry * (1 + sl / 100);
  const tgtPx = side === 'LONG' ? entry * (1 + tp / 100) : entry * (1 - tp / 100);
  const risk = notional * (sl / 100) + fee * 2;
  const reward = notional * (tp / 100) - fee * 2;
  const shortOnSpot = side === 'SHORT' && !isPerp;

  const submit = async () => {
    setSubmitting(true);
    await nexus.openOrder(snap.product_id, side, {
      notional_usd: notional,
      leverage: lev,
      stop_loss_pct: sl,
      take_profit_pct: tp,
    });
    setSubmitting(false);
  };

  return (
    <Panel
      title="Order"
      description={isPerp ? `Perpetual · up to ${maxLev}x` : 'Spot'}
      actions={<Badge>{nexus.portfolio?.trading_mode === 'LIVE' ? 'Live' : 'Paper'}</Badge>}
      bodyClassName="space-y-3.5"
    >
      <Segmented<'LONG' | 'SHORT'>
        size="md"
        value={side}
        onChange={setSide}
        className="w-full"
        options={[
          { value: 'LONG', label: 'Long', tone: 'up' },
          { value: 'SHORT', label: 'Short', tone: 'down' },
        ]}
      />

      <div>
        <div className="flex items-center justify-between">
          <span className="label">Size (USD notional)</span>
          <span className="num text-2xs text-fg-3">
            Avail {formatUsd(nexus.portfolio?.available_cash ?? 0, { compact: true })}
          </span>
        </div>
        <input
          type="number"
          value={notional}
          onChange={(e) => setNotional(Math.max(0, Number(e.target.value)))}
          className="input num mt-1"
        />
        <div className="mt-1.5 grid grid-cols-4 gap-1">
          {[1000, 2500, 5000, 10000].map((v) => (
            <button
              key={v}
              type="button"
              onClick={() => setNotional(v)}
              className={cn(
                'num h-6 rounded border text-2xs transition-colors',
                notional === v
                  ? 'border-line-strong bg-raised text-fg'
                  : 'border-line text-fg-3 hover:text-fg'
              )}
            >
              {formatUsd(v, { compact: true, decimals: 0 }).replace('.0k', 'k')}
            </button>
          ))}
        </div>
      </div>

      {isPerp && (
        <div>
          <div className="flex items-center justify-between">
            <span className="label">Leverage</span>
            <span className="num text-xs font-medium text-fg">{lev}x</span>
          </div>
          <input
            type="range"
            min={1}
            max={maxLev}
            step={0.5}
            value={lev}
            onChange={(e) => setLeverage(Number(e.target.value))}
            className="range mt-2 w-full"
          />
          <div className="num mt-1 flex justify-between text-[10px] text-fg-4">
            <span>1x</span>
            <span>{maxLev}x</span>
          </div>
        </div>
      )}

      <div className="grid grid-cols-2 gap-2">
        <label>
          <span className="label">Stop loss %</span>
          <input
            type="number"
            step={0.05}
            value={sl}
            onChange={(e) => setSl(Number(e.target.value))}
            className="input num mt-1"
          />
          <span className="num mt-1 block text-2xs text-down/80">{formatPrice(stopPx)}</span>
        </label>
        <label>
          <span className="label">Take profit %</span>
          <input
            type="number"
            step={0.05}
            value={tp}
            onChange={(e) => setTp(Number(e.target.value))}
            className="input num mt-1"
          />
          <span className="num mt-1 block text-2xs text-up/80">{formatPrice(tgtPx)}</span>
        </label>
      </div>

      <dl className="num space-y-1.5 rounded-md bg-white/[0.025] p-2.5 text-xs">
        {(
          [
            ['Entry (est.)', formatPrice(entry)],
            ['Margin', formatUsd(margin)],
            ['Fees (round trip)', formatUsd(fee * 2)],
            ['Max loss / gain', (
              <span key="rg">
                <span className="text-down">{formatUsd(-risk)}</span>
                <span className="text-fg-4"> / </span>
                <span className="text-up">{formatUsd(reward, { sign: true })}</span>
              </span>
            )],
          ] as [string, React.ReactNode][]
        ).map(([k, v]) => (
          <div key={k} className="flex justify-between gap-2">
            <dt className="text-fg-3">{k}</dt>
            <dd className="text-fg">{v}</dd>
          </div>
        ))}
      </dl>

      {shortOnSpot && (
        <p className="text-2xs text-fg-3">
          Shorts on spot route automatically to the matching perpetual contract.
        </p>
      )}

      <Button
        size="lg"
        variant={side === 'LONG' ? 'up' : 'down'}
        className="w-full"
        disabled={submitting || notional <= 0}
        onClick={submit}
      >
        {side === 'LONG' ? <ArrowUpRight /> : <ArrowDownRight />}
        {submitting ? 'Submitting…' : `${side === 'LONG' ? 'Buy / Long' : 'Sell / Short'} ${snap.root_symbol}`}
      </Button>
    </Panel>
  );
};

/* -------------------------------------------------------------------------- */
/* Signal breakdown                                                            */
/* -------------------------------------------------------------------------- */

export const SignalPanel: React.FC<{
  snap?: InstrumentSnapshot;
  onAsk: () => void;
}> = ({ snap, onAsk }) => {
  if (!snap) return null;
  const factors: [string, number][] = [
    ['Momentum', snap.factors.momentum_impulse],
    ['Order-book imbalance', snap.factors.orderflow_obi],
    ['Tape aggression', snap.factors.tape_aggression],
    ['Mean reversion (z)', snap.factors.mean_reversion_z],
    ['Perp basis & carry', snap.factors.perp_basis_carry],
    ['Volatility regime', snap.factors.volatility_expansion],
  ];
  return (
    <Panel
      title="Signal"
      description="Factor attribution"
      actions={
        <Button size="xs" variant="ghost" onClick={onAsk}>
          <Sparkles />
          Ask Spark
        </Button>
      }
      bodyClassName="space-y-3"
    >
      <div className="flex items-end justify-between">
        <div>
          <div className="label">Composite alpha</div>
          <div
            className={cn(
              'num text-2xl font-semibold tracking-tight',
              snap.alpha_score >= 0 ? 'text-up' : 'text-down'
            )}
          >
            {formatSigned(snap.alpha_score, 1)}
          </div>
        </div>
        <div className="text-right text-xs text-fg-3">
          <div>{snap.signal.toLowerCase()}</div>
          <div className="text-fg-4">{snap.dominant_strategy.replace(/_/g, ' ').toLowerCase()}</div>
        </div>
      </div>
      <DivergingBar value={snap.alpha_score} />
      <div className="space-y-2 pt-1">
        {factors.map(([k, v]) => (
          <div key={k} className="grid grid-cols-[1fr_88px_36px] items-center gap-2">
            <span className="truncate text-xs text-fg-2">{k}</span>
            <DivergingBar value={v} />
            <span className={cn('num text-right text-2xs', v >= 0 ? 'text-up' : 'text-down')}>
              {formatSigned(v, 0)}
            </span>
          </div>
        ))}
      </div>
      <div className="grid grid-cols-3 gap-2 border-t border-line pt-3">
        {(
          [
            ['RSI 14', snap.rsi_14.toFixed(0)],
            ['Z-score', `${formatSigned(snap.z_score, 2)}σ`],
            ['5m velocity', formatPct(snap.velocity_5m_pct)],
          ] as [string, string][]
        ).map(([k, v]) => (
          <div key={k}>
            <div className="label">{k}</div>
            <div className="num text-xs text-fg">{v}</div>
          </div>
        ))}
      </div>
    </Panel>
  );
};

/* -------------------------------------------------------------------------- */
/* Depth & tape                                                                */
/* -------------------------------------------------------------------------- */

export const DepthPanel: React.FC<{
  book?: OrderbookData;
  tape: MarketTradeTape[];
  productId: string;
}> = ({ book, tape, productId }) => {
  const asks = (book?.asks ?? []).slice(0, 8).reverse();
  const bids = (book?.bids ?? []).slice(0, 8);
  const maxSize = Math.max(1e-9, ...asks.map((a) => a.size), ...bids.map((b) => b.size));
  const prints = tape.filter((t) => t.product_id === productId).slice(0, 10);
  const obi = book?.obi_pct ?? 0;

  const Row = ({ price, size, side }: { price: number; size: number; side: 'bid' | 'ask' }) => (
    <div className="relative grid grid-cols-2 px-2 py-[3px] text-xs">
      <div
        className={cn('absolute inset-y-0 right-0', side === 'bid' ? 'bg-up/10' : 'bg-down/10')}
        style={{ width: `${(size / maxSize) * 100}%` }}
      />
      <span className={cn('num relative', side === 'bid' ? 'text-up' : 'text-down')}>
        {formatPriceBare(price)}
      </span>
      <span className="num relative text-right text-fg-2">{size.toFixed(size >= 100 ? 0 : 3)}</span>
    </div>
  );

  return (
    <Panel
      title="Order book"
      description="L2 depth & prints"
      actions={
        <Badge tone={obi >= 0 ? 'up' : 'down'}>
          OBI {formatSigned(obi, 1)}%
        </Badge>
      }
      flush
    >
      <div className="grid grid-cols-2 px-2 pb-1 pt-2 text-2xs text-fg-3">
        <span className="px-2">Price</span>
        <span className="px-2 text-right">Size</span>
      </div>
      <div>
        {asks.map((a, i) => (
          <Row key={`a${i}`} price={a.price} size={a.size} side="ask" />
        ))}
        <div className="my-1 flex items-center justify-between border-y border-line px-4 py-1.5 text-2xs text-fg-3">
          <span>Spread</span>
          <span className="num">
            {asks.length && bids.length
              ? formatPriceBare(asks[asks.length - 1].price - bids[0].price)
              : '—'}
          </span>
        </div>
        {bids.map((b, i) => (
          <Row key={`b${i}`} price={b.price} size={b.size} side="bid" />
        ))}
      </div>
      <div className="mt-2 border-t border-line px-4 pb-3 pt-2">
        <div className="label mb-1.5">Recent prints</div>
        {prints.length ? (
          <div className="space-y-0.5">
            {prints.map((t) => (
              <div key={t.trade_id} className="num grid grid-cols-3 text-xs">
                <span className={t.side === 'BUY' ? 'text-up' : 'text-down'}>{formatPriceBare(t.price)}</span>
                <span className="text-right text-fg-2">{formatUsd(t.notional_usd, { compact: true, decimals: 0 })}</span>
                <span className="text-right text-fg-4">{t.time?.slice(11, 19) || ''}</span>
              </div>
            ))}
          </div>
        ) : (
          <div className="text-xs text-fg-4">Waiting for prints…</div>
        )}
      </div>
    </Panel>
  );
};
