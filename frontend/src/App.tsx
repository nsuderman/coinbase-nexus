import React, { useCallback, useEffect, useState } from 'react';
import type { AuthStateResponse } from './types';
import { useNexus } from './hooks/useNexus';
import { TopBar, VIEWS, type View } from './shell/TopBar';
import { AskDrawer, Toasts } from './shell/Overlays';
import { LoginScreen } from './shell/LoginScreen';
import { CoinbaseKeysModal } from './shell/CoinbaseKeysModal';
import { AgentView } from './features/agent/AgentView';
import { TradeView } from './features/trade/TradeView';
import { PortfolioView } from './features/portfolio/PortfolioView';
import { MarketsView } from './features/markets/MarketsView';

const VIEW_KEY = 'nexus.view';

export const App: React.FC = () => {
  const [auth, setAuth] = useState<AuthStateResponse | null>(null);
  const [authLoading, setAuthLoading] = useState(true);

  useEffect(() => {
    fetch('/api/auth/me')
      .then((r) => r.json())
      .then((d: AuthStateResponse) => setAuth(d))
      .catch(() => {})
      .finally(() => setAuthLoading(false));
  }, []);

  const authed = Boolean(auth?.authenticated);
  const nexus = useNexus(authed);

  const [view, setViewState] = useState<View>(() => {
    const saved = localStorage.getItem(VIEW_KEY) as View | null;
    return saved && VIEWS.some((v) => v.id === saved) ? saved : 'agent';
  });
  const setView = useCallback((v: View) => {
    setViewState(v);
    localStorage.setItem(VIEW_KEY, v);
    window.scrollTo({ top: 0 });
  }, []);

  const [askOpen, setAskOpen] = useState(false);
  const [keysOpen, setKeysOpen] = useState(false);

  // Only reveal the app name once signed in; logged-out visitors just see "Sign in".
  useEffect(() => {
    const label = VIEWS.find((v) => v.id === view)?.label;
    document.title = authed ? `${label} · Nexus` : 'Sign in';
  }, [authed, view]);

  // Global shortcuts: 1–4 switch workspace, "/" opens Ask Spark
  useEffect(() => {
    if (!authed) return;
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement;
      if (el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.isContentEditable)) return;
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      const v = VIEWS.find((x) => x.key === e.key);
      if (v) {
        setView(v.id);
        return;
      }
      if (e.key === '/') {
        e.preventDefault();
        setAskOpen(true);
      }
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [authed, setView]);

  const openMarket = useCallback(
    (pid: string) => {
      nexus.selectProduct(pid);
      setView('trade');
    },
    [nexus.selectProduct, setView]
  );

  const askAbout = useCallback(
    (pid: string) => {
      const m = nexus.scanner.find((s) => s.product_id === pid);
      nexus.sendChat(
        `Analyze ${m ? `${m.display_name} (${pid})` : pid} right now: alpha, z-score, RSI, order-book imbalance, tape delta and volatility. Long, short or stand aside — with leverage, stop and target?`
      );
      setAskOpen(true);
    },
    [nexus.scanner, nexus.sendChat]
  );

  const logout = async () => {
    await fetch('/api/auth/logout', { method: 'POST' }).catch(() => {});
    setAuth((a) => (a ? { ...a, authenticated: false, user: null } : a));
  };

  if (authLoading) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-canvas">
        <div className="h-1 w-24 overflow-hidden rounded-full bg-white/[0.06]">
          <div className="h-full w-1/3 animate-pulse rounded-full bg-fg-3" />
        </div>
      </div>
    );
  }

  if (!authed) {
    return <LoginScreen />;
  }

  return (
    <div className="min-h-screen bg-canvas">
      <TopBar
        view={view}
        onViewChange={setView}
        nexus={nexus}
        user={auth?.user ?? null}
        onLogout={logout}
        onOpenAsk={() => setAskOpen(true)}
        onOpenKeys={() => setKeysOpen(true)}
        onShowRuns={() => {
          setView('agent');
          setTimeout(
            () => document.getElementById('agent-runs')?.scrollIntoView({ behavior: 'smooth', block: 'start' }),
            60
          );
        }}
      />

      <main className="mx-auto max-w-[1680px] px-4 py-4">
        {view === 'agent' && <AgentView nexus={nexus} onOpenMarket={openMarket} />}
        {view === 'trade' && <TradeView nexus={nexus} onAskAbout={askAbout} />}
        {view === 'portfolio' && <PortfolioView nexus={nexus} onOpenMarket={openMarket} />}
        {view === 'markets' && <MarketsView nexus={nexus} onOpenMarket={openMarket} />}
      </main>

      <AskDrawer open={askOpen} onClose={() => setAskOpen(false)} nexus={nexus} />
      <CoinbaseKeysModal
        isOpen={keysOpen}
        onClose={() => setKeysOpen(false)}
        currentMode={nexus.portfolio?.trading_mode || 'PAPER'}
        onModeChange={(nextMode) => nexus.updateConfig({ trading_mode: nextMode })}
        onSaved={() => nexus.toast('Coinbase settings saved', 'up')}
      />
      <Toasts toasts={nexus.toasts} onDismiss={nexus.dismissToast} />
    </div>
  );
};
