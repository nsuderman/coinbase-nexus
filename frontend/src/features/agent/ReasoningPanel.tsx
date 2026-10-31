import React, { useEffect, useMemo, useRef } from 'react';
import { ArrowDownRight, ArrowUpRight, Play } from 'lucide-react';
import type { Nexus } from '../../hooks/useNexus';
import type { SparkDecision } from '../../types';
import { useNow } from '../../hooks/useNow';
import { cn } from '../../lib/cn';
import { timeAgo } from '../../lib/format';
import { Badge, Button, Dot, Panel, Skeleton, type Tone } from '../../ui/primitives';
import { Ring } from '../../ui/charts';
import { CoinMark } from '../../shell/MarketSwitcher';

/* Extract fields from a *partial* JSON stream so the card fills in live. */
function parsePartial(text: string): Partial<SparkDecision> {
  const str = (k: string) => {
    const m = text.match(new RegExp(`"${k}"\\s*:\\s*"((?:[^"\\\\]|\\\\.)*)`));
    return m ? m[1].replace(/\\"/g, '"').replace(/\\n/g, ' ') : undefined;
  };
  const num = (k: string) => {
    const m = text.match(new RegExp(`"${k}"\\s*:\\s*(-?[\\d.]+)`));
    return m ? Number(m[1]) : undefined;
  };
  return {
    regime: str('regime'),
    product_id: str('product_id'),
    action: str('action') as SparkDecision['action'] | undefined,
    conviction: num('conviction'),
    recommended_leverage: num('recommended_leverage'),
    stop_loss_pct: num('stop_loss_pct'),
    take_profit_pct: num('take_profit_pct'),
    thesis: str('thesis'),
    risk_notes: str('risk_notes'),
  };
}

const actionTone = (a?: string): Tone =>
  a === 'LONG' ? 'up' : a === 'SHORT' ? 'down' : a === 'CLOSE' ? 'warn' : 'neutral';

const SPARK_STATUS: Record<string, { label: string; tone: Tone }> = {
  EXECUTED: { label: 'Executed by auto-pilot', tone: 'up' },
  PENDING: { label: 'Awaiting next cycle', tone: 'accent' },
  BELOW_THRESHOLD: { label: 'Below conviction gate', tone: 'neutral' },
  IN_POSITION: { label: 'Already holding this market', tone: 'neutral' },
  HOLD: { label: 'Hold — no trade', tone: 'neutral' },
  STALE: { label: 'Expired (older than 45s)', tone: 'neutral' },
  NO_POSITION: { label: 'Close signal, no position', tone: 'neutral' },
  REJECTED: { label: 'Rejected by risk checks', tone: 'down' },
};

export const ReasoningPanel: React.FC<{ nexus: Nexus }> = ({ nexus }) => {
  const now = useNow(1000);
  const { evalStream, decisions, scanner, cycle, spark } = nexus;
  const streaming = evalStream.active;
  const latest = decisions[0];
  const live = useMemo(() => parsePartial(evalStream.text), [evalStream.text]);
  const d: Partial<SparkDecision> = streaming ? live : latest || {};
  const market = scanner.find((s) => s.product_id === d.product_id);
  const rawText = streaming ? evalStream.text : nexus.lastEvalText;
  const consoleRef = useRef<HTMLPreElement>(null);

  useEffect(() => {
    if (consoleRef.current) consoleRef.current.scrollTop = consoleRef.current.scrollHeight;
  }, [rawText]);

  const sparkStatus =
    !streaming && latest && cycle?.spark?.id === latest.id
      ? SPARK_STATUS[cycle.spark.status]
      : latest?.executed
      ? SPARK_STATUS.EXECUTED
      : undefined;

  const rr =
    d.take_profit_pct && d.stop_loss_pct ? d.take_profit_pct / d.stop_loss_pct : undefined;
  const tradable = !streaming && latest && (latest.action === 'LONG' || latest.action === 'SHORT');

  return (
    <Panel
      title="Reasoning"
      description="DGX Spark decision stream"
      actions={
        <>
          {streaming ? (
            <Badge tone="accent">
              <Dot tone="accent" pulse />
              Streaming
            </Badge>
          ) : latest ? (
            <span className="text-2xs text-fg-3">{timeAgo(latest.created_at, now)}</span>
          ) : null}
          <Button size="sm" onClick={nexus.triggerEval} disabled={streaming}>
            <Play />
            Evaluate now
          </Button>
        </>
      }
      bodyClassName="grid gap-4 md:grid-cols-[minmax(0,1fr)_minmax(0,0.85fr)]"
    >
      {/* Structured decision */}
      <div className="min-w-0">
        {!streaming && !latest ? (
          <div className="space-y-3">
            <Skeleton className="h-10 w-2/3" />
            <Skeleton className="h-16 w-full" />
            <Skeleton className="h-8 w-full" />
          </div>
        ) : (
          <>
            <div className="flex items-center gap-3">
              <Ring
                value={d.conviction ?? 0}
                size={52}
                stroke={4}
                tone={actionTone(d.action) === 'down' ? 'down' : actionTone(d.action) === 'up' ? 'up' : 'accent'}
              >
                <span className="num text-sm font-semibold text-fg">
                  {d.conviction !== undefined ? d.conviction.toFixed(0) : '··'}
                </span>
              </Ring>
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-2">
                  <span
                    className={cn(
                      'rounded px-2 py-0.5 text-sm font-semibold',
                      d.action === 'LONG' && 'bg-up/15 text-up',
                      d.action === 'SHORT' && 'bg-down/15 text-down',
                      d.action === 'CLOSE' && 'bg-warn/15 text-warn',
                      (!d.action || d.action === 'HOLD') && 'bg-white/[0.06] text-fg-2'
                    )}
                  >
                    {d.action || '…'}
                  </span>
                  {market && <CoinMark symbol={market.root_symbol} size={20} />}
                  <span className="truncate text-sm font-medium text-fg">
                    {market?.display_name || d.product_id || 'Selecting market…'}
                  </span>
                </div>
                <div className="mt-1 truncate text-xs text-fg-3">
                  {d.regime || (streaming ? 'Classifying regime…' : '')}
                </div>
              </div>
            </div>

            <p className="mt-3 min-h-[60px] text-sm leading-relaxed text-fg-2">
              {d.thesis || (streaming ? '' : '—')}
              {streaming && (
                <span className="ml-0.5 inline-block h-4 w-[2px] translate-y-0.5 animate-caret bg-accent" />
              )}
            </p>

            <div className="mt-3 grid grid-cols-2 gap-px overflow-hidden rounded-md border border-line bg-line sm:grid-cols-4">
              {[
                ['Leverage', d.recommended_leverage !== undefined ? `${d.recommended_leverage}x` : '—'],
                ['Stop', d.stop_loss_pct !== undefined ? `${d.stop_loss_pct}%` : '—'],
                ['Target', d.take_profit_pct !== undefined ? `${d.take_profit_pct}%` : '—'],
                ['Reward : risk', rr ? `${rr.toFixed(1)} : 1` : '—'],
              ].map(([k, v]) => (
                <div key={k} className="bg-panel px-2.5 py-2">
                  <div className="label">{k}</div>
                  <div className="num mt-0.5 text-sm font-medium text-fg">{v}</div>
                </div>
              ))}
            </div>

            {d.risk_notes && (
              <p className="mt-3 text-xs leading-relaxed text-fg-3">
                <span className="text-fg-2">Risk · </span>
                {d.risk_notes}
              </p>
            )}

            {!streaming && latest && (
              <div className="mt-3 flex items-center justify-between gap-2 border-t border-line pt-3">
                <div className="flex min-w-0 items-center gap-2 text-xs">
                  {sparkStatus ? (
                    <Badge tone={sparkStatus.tone}>{sparkStatus.label}</Badge>
                  ) : (
                    <Badge>Advisory</Badge>
                  )}
                  <span className="num truncate text-fg-4">
                    {(latest.latency_ms / 1000).toFixed(1)}s · {latest.completion_tokens} tok
                  </span>
                </div>
                {tradable && (
                  <Button
                    size="sm"
                    variant={latest.action === 'LONG' ? 'up' : 'down'}
                    onClick={() =>
                      nexus.openOrder(latest.product_id, latest.action as 'LONG' | 'SHORT', {
                        leverage: latest.recommended_leverage,
                        stop_loss_pct: latest.stop_loss_pct,
                        take_profit_pct: latest.take_profit_pct,
                        rationale: `[DGX Spark ${latest.conviction.toFixed(0)}%] ${latest.thesis}`,
                      })
                    }
                  >
                    {latest.action === 'LONG' ? <ArrowUpRight /> : <ArrowDownRight />}
                    Execute {latest.action.toLowerCase()}
                  </Button>
                )}
              </div>
            )}
          </>
        )}
      </div>

      {/* Raw token stream */}
      <div className="flex min-w-0 flex-col overflow-hidden rounded-md border border-line bg-canvas">
        <div className="flex h-8 items-center justify-between border-b border-line px-3 text-2xs text-fg-3">
          <span className="flex items-center gap-1.5">
            <Dot tone={streaming ? 'accent' : 'neutral'} pulse={streaming} />
            Token stream
          </span>
          <span className="num">
            {rawText.length} chars · {(spark?.tokens_per_sec ?? 0).toFixed(0)} tok/s
          </span>
        </div>
        <pre
          ref={consoleRef}
          className="h-[232px] overflow-y-auto whitespace-pre-wrap break-words px-3 py-2.5 font-mono text-[11px] leading-[18px] text-fg-3"
        >
          {rawText ? (
            <>
              {rawText}
              {streaming && <span className="animate-caret text-accent">▍</span>}
            </>
          ) : (
            <span className="text-fg-4">
              Output appears here as Spark streams its next decision.
            </span>
          )}
        </pre>
      </div>
    </Panel>
  );
};
