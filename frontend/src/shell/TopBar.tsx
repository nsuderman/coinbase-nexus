import React from 'react';
import {
  Bot,
  CandlestickChart,
  ChevronDown,
  KeyRound,
  LayoutGrid,
  LogOut,
  Sparkles,
  Wallet,
  Workflow,
} from 'lucide-react';
import type { AuthUser } from '../types';
import type { Nexus } from '../hooks/useNexus';
import { useNow } from '../hooks/useNow';
import { agentHealth } from '../lib/agentHealth';
import { cn } from '../lib/cn';
import { formatUsd } from '../lib/format';
import {
  Badge,
  Button,
  Dot,
  Kbd,
  MenuItem,
  MenuLabel,
  MenuSeparator,
  Popover,
  Segmented,
  Switch,
} from '../ui/primitives';
import { MarketSwitcher } from './MarketSwitcher';

export type View = 'agent' | 'trade' | 'portfolio' | 'markets';

export const VIEWS: {
  id: View;
  label: string;
  hint: string;
  icon: React.ReactNode;
  key: string;
}[] = [
  { id: 'agent', label: 'Agent', hint: 'Live pipeline, reasoning & decisions', icon: <Workflow />, key: '1' },
  { id: 'trade', label: 'Trade', hint: 'Chart, order ticket & positions', icon: <CandlestickChart />, key: '2' },
  { id: 'portfolio', label: 'Portfolio', hint: 'PnL, equity curve & trade ledger', icon: <Wallet />, key: '3' },
  { id: 'markets', label: 'Markets', hint: 'Heatmap, signal map & scanner', icon: <LayoutGrid />, key: '4' },
];

interface Props {
  view: View;
  onViewChange: (v: View) => void;
  nexus: Nexus;
  user: AuthUser | null;
  onLogout: () => void;
  onOpenAsk: () => void;
  onOpenKeys: () => void;
  onShowRuns: () => void;
}

export const TopBar: React.FC<Props> = ({
  view,
  onViewChange,
  nexus,
  user,
  onLogout,
  onOpenAsk,
  onOpenKeys,
  onShowRuns,
}) => {
  const now = useNow(1000);
  const health = agentHealth(nexus.cycle, nexus.agentStats, now);
  const current = VIEWS.find((v) => v.id === view) ?? VIEWS[0];
  const p = nexus.portfolio;
  const cfg = nexus.algoConfig;
  const autoOn = Boolean(cfg?.auto_pilot_enabled);
  const netPnl = (p?.realized_pnl ?? 0) + (p?.unrealized_pnl ?? 0);
  const initials =
    (user?.name || user?.email || 'N')
      .split(/[\s@.]/)
      .filter(Boolean)
      .slice(0, 2)
      .map((s) => s[0]?.toUpperCase())
      .join('') || 'N';

  return (
    <header className="sticky top-0 z-40 border-b border-line bg-canvas/85 backdrop-blur-xl">
      <div className="mx-auto flex h-14 max-w-[1680px] items-center gap-1.5 px-2.5 sm:gap-2 sm:px-4">
        {/* Brand mark */}
        <div className="mr-0.5 hidden h-7 w-7 shrink-0 items-center justify-center rounded-md bg-fg sm:flex">
          <svg viewBox="0 0 16 16" className="h-3.5 w-3.5" aria-hidden>
            <path d="M3 13V3l10 10V3" fill="none" stroke="#0a0b0d" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </div>

        {/* Workspace pop-down navigation */}
        <Popover
          width="sm:w-80"
          mobileSheet
          trigger={({ open, toggle }) => (
            <button
              type="button"
              onClick={toggle}
              className={cn(
                'flex h-8 shrink-0 items-center gap-1.5 rounded-md px-2 text-xs font-medium text-fg transition-colors hover:bg-hover sm:gap-2 sm:text-sm',
                open && 'bg-hover'
              )}
            >
              <span className="text-fg-3 [&>svg]:h-4 [&>svg]:w-4">{current.icon}</span>
              {current.label}
              <ChevronDown className={cn('h-3.5 w-3.5 text-fg-3 transition-transform', open && 'rotate-180')} />
            </button>
          )}
        >
          {(close) => (
            <>
              <MenuLabel>Workspace</MenuLabel>
              {VIEWS.map((v) => (
                <MenuItem
                  key={v.id}
                  icon={v.icon}
                  label={v.label}
                  hint={v.hint}
                  active={v.id === view}
                  right={<Kbd>{v.key}</Kbd>}
                  onClick={() => {
                    onViewChange(v.id);
                    close();
                  }}
                />
              ))}
            </>
          )}
        </Popover>

        <span className="mx-0.5 hidden h-5 w-px bg-line sm:mx-1 sm:block" />

        <MarketSwitcher
          scanner={nexus.scanner}
          positions={nexus.portfolio?.positions ?? []}
          selectedProduct={nexus.selectedProduct}
          onSelect={(pid) => {
            nexus.selectProduct(pid);
            onViewChange('trade');
          }}
        />

        <div className="ml-auto flex shrink-0 items-center gap-1 sm:gap-1.5">
          {/* Agent heartbeat → run log */}
          <button
            type="button"
            onClick={onShowRuns}
            className="flex h-8 shrink-0 items-center gap-1.5 rounded-md px-1.5 text-xs text-fg-2 transition-colors hover:bg-hover sm:gap-2 sm:px-2"
            title={`Agent runs every ~${health.intervalS.toFixed(1)}s · Coinbase feed ${nexus.connected ? 'live' : 'reconnecting'} (${nexus.msgRate} msg/s) — click for run log`}
          >
            <Dot tone={health.tone} pulse={health.state === 'running'} />
            <span className="hidden sm:inline">Agent</span>
            <span className={cn(health.state === 'stalled' ? 'text-down' : 'text-fg')}>
              <span className="sm:hidden">{health.state === 'running' ? 'Live' : health.label}</span>
              <span className="hidden sm:inline">{health.label}</span>
            </span>
            {nexus.cycle && (
              <span className="num hidden text-fg-3 lg:inline">· {Math.round(health.ageS)}s ago</span>
            )}
          </button>

          {/* Equity / PnL summary → Portfolio */}
          {p && (
            <button
              type="button"
              onClick={() => onViewChange('portfolio')}
              className="hidden h-8 items-center gap-3 rounded-md px-2.5 text-xs transition-colors hover:bg-hover md:flex"
              title="Open portfolio"
            >
              <span className="text-fg-3">Equity</span>
              <span className="num font-medium text-fg">{formatUsd(p.total_equity)}</span>
              <span className={cn('num font-medium', netPnl >= 0 ? 'text-up' : 'text-down')}>
                {formatUsd(netPnl, { sign: true })}
              </span>
            </button>
          )}

          {/* Auto-pilot */}
          <Popover
            align="right"
            width="sm:w-[340px]"
            mobileSheet
            trigger={({ open, toggle }) => (
              <button
                type="button"
                onClick={toggle}
                className={cn(
                  'flex h-8 shrink-0 items-center gap-1.5 rounded-md border px-2 text-xs font-medium transition-colors sm:gap-2 sm:px-2.5',
                  autoOn
                    ? 'border-up/30 bg-up/10 text-up hover:bg-up/15'
                    : 'border-line bg-panel text-fg-2 hover:bg-hover',
                  open && 'border-line-strong'
                )}
              >
                <Bot className="h-3.5 w-3.5" />
                <span className="hidden sm:inline">Auto-pilot</span>
                <span>{autoOn ? 'On' : 'Off'}</span>
                <ChevronDown className="hidden h-3 w-3 opacity-60 sm:block" />
              </button>
            )}
          >
            {() => (
              <AutopilotMenu nexus={nexus} />
            )}
          </Popover>

          {/* Direct 1-click Paper / Live mode switcher + API key button */}
          <div className="hidden items-center gap-1 md:flex">
            <Segmented<'PAPER' | 'LIVE'>
              value={(p?.trading_mode === 'LIVE' ? 'LIVE' : 'PAPER')}
              onChange={(nextMode) => {
                if (nextMode !== (p?.trading_mode || 'PAPER')) {
                  nexus.updateConfig({ trading_mode: nextMode });
                }
              }}
              options={[
                { value: 'PAPER', label: 'Paper' },
                { value: 'LIVE', label: 'Live', tone: 'down' },
              ]}
            />
            <button
              type="button"
              onClick={onOpenKeys}
              className="flex h-7 w-7 items-center justify-center rounded-md border border-line bg-panel text-fg-3 transition-colors hover:bg-hover hover:text-fg"
              title="Coinbase API credentials & balance verification"
            >
              <KeyRound className="h-3.5 w-3.5" />
            </button>
          </div>

          {/* Ask Spark (compact icon on mobile, full button on sm+) */}
          <button
            type="button"
            onClick={onOpenAsk}
            aria-label="Ask Spark"
            title="Ask Spark"
            className="flex h-8 w-8 shrink-0 items-center justify-center rounded-md border border-line bg-raised text-fg-2 transition-colors hover:bg-hover hover:text-fg sm:hidden"
          >
            <Sparkles className="h-3.5 w-3.5" />
          </button>
          <Button size="sm" variant="secondary" onClick={onOpenAsk} className="hidden sm:inline-flex">
            <Sparkles />
            Ask Spark
            <Kbd>/</Kbd>
          </Button>

          {/* Account */}
          <Popover
            align="right"
            width="sm:w-64"
            mobileSheet
            trigger={({ toggle }) => (
              <button
                type="button"
                onClick={toggle}
                className="ml-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-raised text-2xs font-semibold text-fg-2 ring-1 ring-line transition hover:ring-line-strong sm:ml-1"
                aria-label="Account menu"
              >
                {user?.picture ? (
                  <img src={user.picture} alt="" className="h-8 w-8 rounded-full" referrerPolicy="no-referrer" />
                ) : (
                  initials
                )}
              </button>
            )}
          >
            {(close) => (
              <>
                <div className="px-2.5 py-2">
                  <div className="truncate text-sm font-medium text-fg">{user?.name || 'Signed in'}</div>
                  <div className="truncate text-xs text-fg-3">{user?.email}</div>
                </div>
                <MenuSeparator />
                <MenuItem
                  icon={<KeyRound />}
                  label="Coinbase API & mode"
                  hint={p?.trading_mode === 'LIVE' ? 'Live trading' : 'Paper trading'}
                  onClick={() => {
                    onOpenKeys();
                    close();
                  }}
                />
                <MenuSeparator />
                <MenuItem icon={<LogOut />} label="Sign out" danger onClick={onLogout} />
              </>
            )}
          </Popover>
        </div>
      </div>
    </header>
  );
};

/* -------------------------------------------------------------------------- */

const AutopilotMenu: React.FC<{ nexus: Nexus }> = ({ nexus }) => {
  const cfg = nexus.algoConfig;
  if (!cfg) return <div className="p-3 text-xs text-fg-3">Loading…</div>;

  const field = (key: string, label: string, step = 1) => {
    const commit = (raw: string) => {
      const v = Number(raw);
      if (Number.isFinite(v) && v > 0 && v !== cfg[key]) {
        nexus.updateConfig({ [key]: v });
      }
    };
    return (
      <label className="block">
        <span className="label">{label}</span>
        <input
          type="number"
          step={step}
          defaultValue={cfg[key]}
          onChange={(e) => commit(e.target.value)}
          onBlur={(e) => commit(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              commit((e.target as HTMLInputElement).value);
              (e.target as HTMLInputElement).blur();
            }
          }}
          className="input num mt-1 h-7 text-xs"
        />
      </label>
    );
  };

  return (
    <div className="p-1.5">
      <div className="flex items-start justify-between gap-3 px-1.5 pb-3 pt-1">
        <div>
          <div className="text-sm font-medium text-fg">Autonomous trading</div>
          <div className="text-xs text-fg-3">
            Opens and manages positions when signals clear the conviction gate.
          </div>
        </div>
        <Switch
          checked={Boolean(cfg.auto_pilot_enabled)}
          onChange={(v) => nexus.updateConfig({ auto_pilot_enabled: v })}
          label="Toggle auto-pilot"
        />
      </div>

      <div className="grid grid-cols-2 gap-2 px-1.5">
        {field('min_alpha_score', 'Min conviction')}
        {field('max_open_positions', 'Max positions')}
        {field('default_notional_usd', 'Order size ($)', 100)}
        {field('default_leverage', 'Leverage (x)', 0.5)}
        {field('stop_loss_pct', 'Stop loss (%)', 0.05)}
        {field('take_profit_pct', 'Take profit (%)', 0.05)}
      </div>

      <div className="mt-3 border-t border-line pt-2">
        <MenuLabel>Strategies</MenuLabel>
        {Object.values(cfg.strategies || {}).map((st: any) => (
          <div key={st.id} className="flex items-center justify-between gap-3 rounded-md px-2.5 py-1.5">
            <div className="min-w-0">
              <div className="truncate text-sm text-fg">{st.name}</div>
              <div className="text-2xs text-fg-3">
                {st.target_type === 'PERP_FUTURE' ? 'Perpetuals' : st.target_type === 'BOTH' ? 'Perps & spot' : 'Spot'}
              </div>
            </div>
            <Switch
              checked={Boolean(st.enabled)}
              onChange={(v) => nexus.updateConfig({ strategies: { [st.id]: { enabled: v } } })}
              label={`Toggle ${st.name}`}
            />
          </div>
        ))}
      </div>
    </div>
  );
};
