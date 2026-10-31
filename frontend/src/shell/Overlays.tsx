import React, { useEffect, useRef, useState } from 'react';
import { ArrowUp, Sparkles } from 'lucide-react';
import type { Nexus } from '../hooks/useNexus';
import type { Toast } from '../types';
import { cn } from '../lib/cn';
import { Badge, CloseButton, Dot } from '../ui/primitives';
import { Markdown } from '../ui/Markdown';

/* -------------------------------------------------------------------------- */
/* Ask Spark slide-over                                                        */
/* -------------------------------------------------------------------------- */

const PROMPTS = [
  'Which perpetual has the strongest short setup right now?',
  'Rank the top 3 long breakouts and explain the fee hurdle.',
  'Audit my open positions — should any stops move?',
  'Summarise the current market regime in 3 bullets.',
];

export const AskDrawer: React.FC<{ open: boolean; onClose: () => void; nexus: Nexus }> = ({
  open,
  onClose,
  nexus,
}) => {
  const [prompt, setPrompt] = useState('');
  const [withContext, setWithContext] = useState(true);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const bodyRef = useRef<HTMLDivElement>(null);
  const market = nexus.scanner.find((s) => s.product_id === nexus.selectedProduct);

  useEffect(() => {
    if (!open) return;
    const t = setTimeout(() => inputRef.current?.focus(), 60);
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    document.addEventListener('keydown', onKey);
    return () => {
      clearTimeout(t);
      document.removeEventListener('keydown', onKey);
    };
  }, [open, onClose]);

  useEffect(() => {
    if (bodyRef.current) bodyRef.current.scrollTop = bodyRef.current.scrollHeight;
  }, [nexus.chatStream.text]);

  if (!open) return null;

  const streaming = nexus.chatStream.active;
  const lastUser = [...nexus.chat].reverse().find((m) => m.role === 'user');
  const lastAnswer = [...nexus.chat]
    .reverse()
    .find((m) => m.role === 'assistant' && m.id !== 'welcome-spark');
  const answerIsForLast =
    lastAnswer && lastUser ? lastAnswer.ts >= lastUser.ts : Boolean(lastAnswer);

  const submit = (text: string) => {
    const t = text.trim();
    if (!t || streaming) return;
    const full =
      withContext && market ? `Regarding ${market.display_name} (${market.product_id}): ${t}` : t;
    nexus.sendChat(full);
    setPrompt('');
  };

  return (
    <div className="fixed inset-0 z-[60]">
      <div className="absolute inset-0 bg-black/50 backdrop-blur-[2px]" onClick={onClose} />
      <aside className="absolute right-0 top-0 flex h-full w-full max-w-[460px] animate-slide-in flex-col border-l border-line bg-panel shadow-pop">
        <header className="flex h-14 shrink-0 items-center justify-between border-b border-line px-4">
          <div className="flex items-center gap-2.5">
            <div className="flex h-7 w-7 items-center justify-center rounded-md bg-accent/15 text-accent">
              <Sparkles className="h-3.5 w-3.5" />
            </div>
            <div>
              <div className="text-sm font-medium text-fg">Ask Spark</div>
              <div className="flex items-center gap-1.5 text-2xs text-fg-3">
                <Dot tone={streaming ? 'accent' : nexus.spark?.online ? 'up' : 'down'} pulse={streaming} />
                {nexus.spark?.model || 'qwen3.8-flash-next'} · DGX Spark GB10
              </div>
            </div>
          </div>
          <CloseButton onClick={onClose} />
        </header>

        <div ref={bodyRef} className="flex-1 overflow-y-auto px-4 py-4">
          {!lastUser && !streaming ? (
            <div className="space-y-2">
              <div className="mb-3 text-xs text-fg-3">
                Spark sees live prices, signals, order-book imbalance and your open positions.
              </div>
              {PROMPTS.map((q) => (
                <button
                  key={q}
                  type="button"
                  onClick={() => submit(q)}
                  className="block w-full rounded-md border border-line px-3 py-2.5 text-left text-sm text-fg-2 transition-colors hover:border-line-strong hover:bg-hover hover:text-fg"
                >
                  {q}
                </button>
              ))}
            </div>
          ) : (
            <div className="space-y-4">
              {lastUser && (
                <div className="ml-auto max-w-[90%] rounded-lg bg-raised px-3 py-2 text-sm text-fg">
                  {lastUser.content}
                </div>
              )}
              <div className="text-sm leading-relaxed text-fg-2">
                {streaming ? (
                  <>
                    {nexus.chatStream.text ? (
                      <Markdown text={nexus.chatStream.text} />
                    ) : (
                      <div className="flex items-center gap-2 text-xs text-fg-3">
                        <Dot tone="accent" pulse /> Thinking…
                      </div>
                    )}
                    <span className="ml-0.5 inline-block h-4 w-[2px] translate-y-0.5 animate-caret bg-accent" />
                  </>
                ) : answerIsForLast && lastAnswer ? (
                  <>
                    <Markdown text={lastAnswer.content} />
                    <div className="num mt-3 flex items-center gap-2 text-2xs text-fg-4">
                      <span>{lastAnswer.tokens || 0} tokens</span>
                      <span>·</span>
                      <span>{((lastAnswer.latency_ms || 0) / 1000).toFixed(1)}s</span>
                    </div>
                  </>
                ) : null}
              </div>
              {!streaming && (
                <div className="flex flex-wrap gap-1.5 border-t border-line pt-3">
                  {PROMPTS.slice(0, 3).map((q) => (
                    <button
                      key={q}
                      type="button"
                      onClick={() => submit(q)}
                      className="rounded-md border border-line px-2 py-1 text-xs text-fg-3 transition-colors hover:border-line-strong hover:text-fg"
                    >
                      {q}
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>

        <footer className="shrink-0 border-t border-line p-3">
          <div className="rounded-lg border border-line bg-canvas focus-within:border-line-strong">
            <textarea
              ref={inputRef}
              value={prompt}
              rows={2}
              onChange={(e) => setPrompt(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey) {
                  e.preventDefault();
                  submit(prompt);
                }
              }}
              placeholder="Ask about a market, a setup, or your risk…"
              className="block w-full resize-none bg-transparent px-3 pt-2.5 text-sm text-fg outline-none placeholder:text-fg-4"
            />
            <div className="flex items-center justify-between px-2 pb-2">
              <button
                type="button"
                onClick={() => setWithContext((v) => !v)}
                className={cn(
                  'rounded px-1.5 py-0.5 text-2xs transition-colors',
                  withContext ? 'text-fg-2 hover:text-fg' : 'text-fg-4 line-through hover:text-fg-3'
                )}
                title="Include the selected market as context"
              >
                {market ? <Badge tone={withContext ? 'accent' : 'neutral'}>{market.display_name}</Badge> : null}
              </button>
              <button
                type="button"
                onClick={() => submit(prompt)}
                disabled={!prompt.trim() || streaming}
                className="flex h-7 w-7 items-center justify-center rounded-md bg-fg text-canvas transition disabled:opacity-30"
                aria-label="Send"
              >
                <ArrowUp className="h-4 w-4" />
              </button>
            </div>
          </div>
        </footer>
      </aside>
    </div>
  );
};

/* -------------------------------------------------------------------------- */
/* Toasts                                                                      */
/* -------------------------------------------------------------------------- */

export const Toasts: React.FC<{ toasts: Toast[]; onDismiss: (id: number) => void }> = ({
  toasts,
  onDismiss,
}) => (
  <div className="pointer-events-none fixed bottom-4 right-4 z-[70] flex w-[360px] max-w-[calc(100vw-32px)] flex-col gap-2">
    {toasts.map((t) => (
      <div
        key={t.id}
        className="pointer-events-auto flex animate-fade-in items-start gap-2.5 rounded-lg bg-raised px-3 py-2.5 shadow-pop"
      >
        <Dot
          tone={t.tone === 'up' ? 'up' : t.tone === 'down' ? 'down' : t.tone === 'warn' ? 'warn' : 'accent'}
          className="mt-[7px]"
        />
        <div className="min-w-0 flex-1 text-xs leading-relaxed text-fg-2">{t.message}</div>
        <CloseButton onClick={() => onDismiss(t.id)} className="-mr-1 -mt-0.5" />
      </div>
    ))}
  </div>
);
