import React, { useEffect, useState } from 'react';
import { CheckCircle2, ExternalLink, TriangleAlert, Upload } from 'lucide-react';
import { cn } from '../lib/cn';
import { Button, CloseButton, Segmented } from '../ui/primitives';

interface Props {
  isOpen: boolean;
  onClose: () => void;
  currentMode: 'PAPER' | 'LIVE';
  onModeChange?: (nextMode: 'PAPER' | 'LIVE') => Promise<void> | void;
  onSaved: () => void;
}

export const CoinbaseKeysModal: React.FC<Props> = ({
  isOpen,
  onClose,
  currentMode,
  onModeChange,
  onSaved,
}) => {
  const [apiKeyName, setApiKeyName] = useState('');
  const [privateKey, setPrivateKey] = useState('');
  const [mode, setMode] = useState<'PAPER' | 'LIVE'>(currentMode);
  const [saving, setSaving] = useState(false);
  const [status, setStatus] = useState<any>(null);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!isOpen) return;
    setMode(currentMode);
    setError('');
    fetch('/api/coinbase/status')
      .then((r) => r.json())
      .then(setStatus)
      .catch(() => {});
  }, [isOpen]);

  useEffect(() => {
    if (!isOpen) return;
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [isOpen, onClose]);

  if (!isOpen) return null;

  const handleModeChange = async (nextMode: 'PAPER' | 'LIVE') => {
    setMode(nextMode);
    setError('');
    try {
      if (onModeChange) {
        await onModeChange(nextMode);
      } else {
        const res = await fetch('/api/config', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ trading_mode: nextMode }),
        });
        if (!res.ok) {
          const d = await res.json().catch(() => ({}));
          setError(d.detail || 'Failed to switch mode');
          return;
        }
      }
      onSaved();
    } catch (err: any) {
      setError(err.message || 'Network error switching mode');
    }
  };

  const onUpload = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = (ev) => {
      try {
        const parsed = JSON.parse(String(ev.target?.result || '{}'));
        if (parsed.name || parsed.id) setApiKeyName(parsed.name || parsed.id);
        if (parsed.privateKey) setPrivateKey(parsed.privateKey);
        setError('');
      } catch {
        setError('That file is not a valid Coinbase cdp_api_key.json.');
      }
    };
    reader.readAsText(file);
  };

  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setError('');
    try {
      const res = await fetch('/api/coinbase/credentials', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ api_key_name: apiKeyName, private_key: privateKey, trading_mode: mode }),
      });
      const data = await res.json();
      if (!res.ok) setError(data.detail || 'Failed to save credentials');
      else {
        setStatus(data);
        onSaved();
      }
    } catch (err: any) {
      setError(err.message || 'Network error');
    } finally {
      setSaving(false);
    }
  };

  const v = status?.verification;

  return (
    <div className="fixed inset-0 z-[60] flex items-center justify-center p-4">
      <div className="absolute inset-0 bg-black/60 backdrop-blur-[2px]" onClick={onClose} />
      <div className="relative w-full max-w-lg animate-fade-in rounded-xl border border-line bg-panel shadow-pop">
        <header className="flex items-start justify-between gap-4 border-b border-line px-5 py-4">
          <div>
            <h2 className="text-base font-semibold text-fg">Coinbase connection</h2>
            <p className="mt-0.5 text-xs text-fg-3">
              CDP API key used for live order routing. Market data is always live.
            </p>
          </div>
          <CloseButton onClick={onClose} />
        </header>

        <form onSubmit={save} className="space-y-4 px-5 py-4">
          {status && (
            <div
              className={cn(
                'flex items-start gap-2.5 rounded-md px-3 py-2.5 text-xs',
                v?.ok ? 'bg-up/10 text-up' : 'bg-warn/10 text-warn'
              )}
            >
              {v?.ok ? (
                <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              ) : (
                <TriangleAlert className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              )}
              <div className="min-w-0 space-y-1.5">
                <div>
                  {v?.ok
                    ? `Key verified · ${v.account_count} wallets linked`
                    : status.configured
                    ? `Key saved (${status.masked_key_name}) — ${v?.error || 'not verified'}`
                    : 'No key configured — running in paper mode.'}
                </div>
                {(v?.futures_buying_power_usd > 0 || v?.balances?.length > 0) && (
                  <div className="flex flex-wrap gap-1">
                    {v?.futures_buying_power_usd > 0 && (
                      <span className="num rounded bg-up/20 px-1.5 py-0.5 text-[10.5px] font-medium text-up">
                        CFM Futures ${Number(v.futures_buying_power_usd).toFixed(2)}
                      </span>
                    )}
                    {(v?.balances || []).slice(0, 8).map((b: any, i: number) => (
                      <span key={i} className="num rounded bg-black/20 px-1.5 py-0.5 text-[10.5px] text-fg-2">
                        {b.currency} {b.available}
                      </span>
                    ))}
                  </div>
                )}
              </div>
            </div>
          )}

          {error && <div className="rounded-md bg-down/10 px-3 py-2 text-xs text-down">{error}</div>}

          <div className="flex items-center justify-between gap-3">
            <div>
              <div className="text-sm text-fg">Execution mode</div>
              <div className="text-xs text-fg-3">Live routes real orders to Coinbase.</div>
            </div>
            <Segmented<'PAPER' | 'LIVE'>
              value={mode}
              onChange={handleModeChange}
              options={[
                { value: 'PAPER', label: 'Paper' },
                { value: 'LIVE', label: 'Live', tone: 'down' },
              ]}
            />
          </div>

          <div className="space-y-3 border-t border-line pt-4">
            <div className="flex items-center justify-between">
              <span className="text-sm text-fg">API credentials</span>
              <div className="flex items-center gap-1">
                <a
                  href="https://portal.cdp.coinbase.com/access/api"
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex h-7 items-center gap-1 rounded-md px-2 text-xs text-fg-3 transition-colors hover:bg-hover hover:text-fg"
                >
                  CDP portal <ExternalLink className="h-3 w-3" />
                </a>
                <label className="inline-flex h-7 cursor-pointer items-center gap-1.5 rounded-md border border-line px-2 text-xs text-fg-2 transition-colors hover:border-line-strong hover:text-fg">
                  <Upload className="h-3 w-3" />
                  Upload JSON
                  <input type="file" accept=".json,application/json" onChange={onUpload} className="hidden" />
                </label>
              </div>
            </div>
            <label className="block">
              <span className="label">Key name / ID</span>
              <input
                value={apiKeyName}
                onChange={(e) => setApiKeyName(e.target.value)}
                placeholder="organizations/…/apiKeys/… or key UUID"
                className="input mt-1 font-mono text-xs"
              />
            </label>
            <label className="block">
              <span className="label">Private key</span>
              <textarea
                rows={3}
                value={privateKey}
                onChange={(e) => setPrivateKey(e.target.value)}
                placeholder="Leave blank to keep the existing key"
                className="input mt-1 h-auto py-2 font-mono text-xs"
              />
            </label>
            <p className="text-2xs text-fg-4">
              Saved to the server’s .env. Grant View + Trade permissions; optionally allow-list this server’s IP.
            </p>
          </div>

          <div className="flex justify-end gap-2 border-t border-line pt-4">
            <Button variant="ghost" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" variant="primary" disabled={saving}>
              {saving ? 'Verifying…' : 'Save & verify'}
            </Button>
          </div>
        </form>
      </div>
    </div>
  );
};
