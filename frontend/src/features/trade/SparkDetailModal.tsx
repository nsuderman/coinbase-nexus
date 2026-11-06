import React, { useEffect, useState } from 'react';
import {
  Activity,
  ArrowRight,
  Check,
  Clock,
  Compass,
  Copy,
  History,
  Layers,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  TrendingUp,
  Waves,
} from 'lucide-react';
import type { Position } from '../../types';
import { cn } from '../../lib/cn';
import { formatPct, formatPrice, formatTimeWithClock, formatUsd, timeAgo } from '../../lib/format';
import { Badge, Button, CloseButton } from '../../ui/primitives';

interface Props {
  isOpen: boolean;
  position: Position | null;
  onClose: () => void;
  onPositionUpdated?: (updated: Position) => void;
}

interface StructuredReport {
  summary?: string;
  delta_change?: string;
  orderflow?: string;
  structure?: string;
  risk?: string;
  thesis?: string;
  suggested_stop_pct?: number | null;
  evaluated_at?: number;
}

export const SparkDetailModal: React.FC<Props> = ({
  isOpen,
  position,
  onClose,
  onPositionUpdated,
}) => {
  const [copied, setCopied] = useState(false);
  const [reEvaluating, setReEvaluating] = useState(false);
  const [localPos, setLocalPos] = useState<Position | null>(position);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setLocalPos(position);
    setError(null);
  }, [position]);

  useEffect(() => {
    if (!isOpen) return;
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [isOpen, onClose]);

  if (!isOpen || !localPos) return null;

  const rationale = localPos.spark_rationale || '';

  // Parse structured report or string
  let verdict = 'HOLD';
  let confidence = localPos.spark_conviction || 85;
  let pattern = 'ACTIVE_MONITORING';
  let detailedNotes = rationale;
  let report: StructuredReport | null = null;

  try {
    if (rationale.startsWith('{')) {
      const data = JSON.parse(rationale);
      verdict = String(data.verdict || 'HOLD').toUpperCase();
      confidence = Number(data.confidence || 85);
      pattern = String(data.pattern || 'ACTIVE_MONITORING');
      detailedNotes = data.thesis || data.summary || rationale;
      report = {
        summary: data.summary,
        delta_change: data.delta_change,
        orderflow: data.orderflow,
        structure: data.structure,
        risk: data.risk,
        thesis: data.thesis,
        suggested_stop_pct: data.suggested_stop_pct,
        evaluated_at: Number(data.evaluated_at) || undefined,
      };
    }
  } catch {
    report = null;
  }

  if (!report) {
    const bracketMatch = rationale.match(/^\[([^\]]+)\]:\s*(.*)$/s);
    if (bracketMatch) {
      const header = bracketMatch[1];
      detailedNotes = bracketMatch[2] || rationale;

      const parts = header.split('·').map((s) => s.trim());
      if (parts.length >= 2) {
        pattern = parts[1];
        const vParts = parts[0].split(' ').map((s) => s.trim());
        verdict = vParts[0];
        const confNum = parseInt(vParts[1]?.replace('%', '') || '', 10);
        if (!isNaN(confNum)) confidence = confNum;
      } else {
        const vParts = parts[0].split(' ').map((s) => s.trim());
        verdict = vParts[0];
      }
    }
  }

  const isLong = localPos.side === 'LONG';
  const slDistPct =
    localPos.entry_price > 0 && localPos.stop_loss > 0
      ? (Math.abs(localPos.mark_price - localPos.stop_loss) / localPos.mark_price) * 100
      : 0;

  const copyNotes = () => {
    const textToCopy = report
      ? `[${verdict} ${confidence}% · ${pattern}]\n\nSummary:\n${report.summary || ''}\n\nOrder Flow:\n${report.orderflow || ''}\n\nStructure:\n${report.structure || ''}\n\nRisk Plan:\n${report.risk || ''}\n\nThesis:\n${report.thesis || ''}`
      : rationale || detailedNotes;
    navigator.clipboard.writeText(textToCopy);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  const reEvaluate = async () => {
    if (!localPos || reEvaluating) return;
    setReEvaluating(true);
    setError(null);
    try {
      const res = await fetch(`/api/orders/re-evaluate/${localPos.id}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
      });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.detail || 'Re-evaluation request failed');
      }
      if (data.position) {
        setLocalPos(data.position);
        onPositionUpdated?.(data.position);
      }
    } catch (err: any) {
      setError(err.message || 'Failed to re-evaluate with Spark');
    } finally {
      setReEvaluating(false);
    }
  };

  // Verdict tone styling
  const getVerdictStyle = (v: string) => {
    const uv = v.toUpperCase();
    if (uv.includes('CLOSE') || uv.includes('VETO')) {
      return {
        bg: 'bg-rose-500/15 border-rose-500/30 text-rose-400',
        badge: 'down' as const,
        label: uv.replace('_', ' '),
      };
    }
    if (uv.includes('TIGHTEN')) {
      return {
        bg: 'bg-amber-500/15 border-amber-500/30 text-amber-400',
        badge: 'warn' as const,
        label: 'TIGHTEN STOP',
      };
    }
    if (uv.includes('PROFIT') || uv.includes('SCALE')) {
      return {
        bg: 'bg-cyan-500/15 border-cyan-500/30 text-cyan-400',
        badge: 'accent' as const,
        label: 'TAKE PROFIT',
      };
    }
    if (uv.includes('APPROVE')) {
      return {
        bg: 'bg-emerald-500/15 border-emerald-500/30 text-emerald-400',
        badge: 'up' as const,
        label: 'APPROVED',
      };
    }
    return {
      bg: 'bg-primary/15 border-primary/30 text-primary',
      badge: 'neutral' as const,
      label: 'HOLD & MONITOR',
    };
  };

  const vStyle = getVerdictStyle(verdict);

  return (
    <div className="fixed inset-0 z-[70] flex items-center justify-center p-4">
      <div className="absolute inset-0 bg-black/75 backdrop-blur-[3px]" onClick={onClose} />
      <div className="relative w-full max-w-2xl max-h-[90vh] flex flex-col animate-fade-in rounded-xl border border-line bg-panel shadow-pop">
        {/* Modal Header */}
        <header className="flex items-start justify-between gap-4 border-b border-line px-5 py-4 shrink-0">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-lg border border-amber-500/30 bg-amber-500/10 text-amber-400 shadow-sm">
              <Sparkles className="h-5 w-5 animate-pulse" />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <h2 className="text-base font-semibold text-fg">DGX Spark AI Institutional Supervisor</h2>
                <Badge tone="accent" className="font-mono text-[10px]">
                  QWEN 32B · GB10
                </Badge>
              </div>
              <p className="mt-0.5 text-xs text-fg-3">
                <span className="font-semibold text-fg-2">{localPos.display_name}</span> ·{' '}
                <span className={cn('font-medium', isLong ? 'text-up' : 'text-down')}>{localPos.side}</span> ·{' '}
                {localPos.contracts} contracts ({localPos.leverage}x CDE)
              </p>
            </div>
          </div>
          <CloseButton onClick={onClose} />
        </header>

        {/* Scrollable Content Body */}
        <div className="space-y-4 px-5 py-4 overflow-y-auto">
          {/* Verdict Banner */}
          <div className={cn('flex flex-wrap items-center justify-between gap-3 rounded-lg border p-3.5', vStyle.bg)}>
            <div className="flex items-center gap-2.5">
              <ShieldCheck className="h-5 w-5 shrink-0" />
              <div>
                <div className="text-2xs uppercase tracking-wider text-fg-4 font-mono">Supervisor Verdict</div>
                <div className="text-sm font-bold tracking-tight text-fg">{vStyle.label}</div>
              </div>
            </div>
            <div className="flex items-center gap-3">
              <div className="text-right">
                <div className="text-2xs uppercase tracking-wider text-fg-4 font-mono">Pattern / Setup</div>
                <div className="text-xs font-mono font-medium text-fg-2">{pattern.replace(/_/g, ' ')}</div>
              </div>
              <div className="h-7 w-px bg-line/60" />
              <div className="text-right">
                <div className="text-2xs uppercase tracking-wider text-fg-4 font-mono">Conviction</div>
                <div className="text-sm font-bold font-mono text-fg">{confidence.toFixed(0)}%</div>
              </div>
            </div>
          </div>

          {/* Quick Copy Row */}
          <div className="flex items-center justify-between">
            <span className="text-2xs font-semibold uppercase tracking-wider text-fg-4 font-mono">
              Quantitative Multi-Factor Inspection
            </span>
            <button
              type="button"
              onClick={copyNotes}
              className="inline-flex items-center gap-1 text-2xs text-fg-3 hover:text-fg transition-colors"
              title="Copy complete institutional analysis to clipboard"
            >
              {copied ? <Check className="h-3 w-3 text-emerald-400" /> : <Copy className="h-3 w-3" />}
              <span>{copied ? 'Copied' : 'Copy Full Analysis'}</span>
            </button>
          </div>

          {report ? (
            /* Multi-Section Institutional Deep Dive */
            <div className="space-y-3">
              {/* Executive Summary */}
              {report.summary && (
                <div className="rounded-lg border border-primary/25 bg-primary/5 p-3">
                  <div className="flex items-center gap-1.5 text-2xs font-semibold uppercase tracking-wider text-primary font-mono mb-1">
                    <Compass className="h-3.5 w-3.5 text-primary" />
                    Executive Desk Summary
                  </div>
                  <p className="text-xs text-fg leading-relaxed font-sans">{report.summary}</p>
                </div>
              )}

              {/* Delta Progression Since Previous Review */}
              {report.delta_change && (
                <div className="rounded-lg border border-purple-500/25 bg-purple-500/5 p-3">
                  <div className="flex items-center gap-1.5 text-2xs font-semibold uppercase tracking-wider text-purple-400 font-mono mb-1">
                    <History className="h-3.5 w-3.5 text-purple-400" />
                    What Changed (Since Previous Review)
                  </div>
                  <p className="text-xs text-fg-2 leading-relaxed font-mono">{report.delta_change}</p>
                </div>
              )}

              {/* Order Flow & Microstructure */}
              {report.orderflow && (
                <div className="rounded-lg border border-line bg-bg-2 p-3">
                  <div className="flex items-center gap-1.5 text-2xs font-semibold uppercase tracking-wider text-cyan-400 font-mono mb-1">
                    <Waves className="h-3.5 w-3.5 text-cyan-400" />
                    Order Flow & Tape Aggression
                  </div>
                  <p className="text-xs text-fg-2 leading-relaxed font-mono">{report.orderflow}</p>
                </div>
              )}

              {/* Market Structure & Trend Momentum */}
              {report.structure && (
                <div className="rounded-lg border border-line bg-bg-2 p-3">
                  <div className="flex items-center gap-1.5 text-2xs font-semibold uppercase tracking-wider text-amber-400 font-mono mb-1">
                    <TrendingUp className="h-3.5 w-3.5 text-amber-400" />
                    Price Action & Trend Structure
                  </div>
                  <p className="text-xs text-fg-2 leading-relaxed font-mono">{report.structure}</p>
                </div>
              )}

              {/* Risk & Invalidation Plan */}
              {report.risk && (
                <div className="rounded-lg border border-line bg-bg-2 p-3">
                  <div className="flex items-center gap-1.5 text-2xs font-semibold uppercase tracking-wider text-rose-400 font-mono mb-1">
                    <ShieldAlert className="h-3.5 w-3.5 text-rose-400" />
                    Risk Plan & Invalidation Level
                  </div>
                  <p className="text-xs text-fg-2 leading-relaxed font-mono">{report.risk}</p>
                </div>
              )}

              {/* Comprehensive Institutional Thesis */}
              {report.thesis && (
                <div className="rounded-lg border border-line/80 bg-bg-1/80 p-3.5">
                  <div className="flex items-center gap-1.5 text-2xs font-semibold uppercase tracking-wider text-fg-3 font-mono mb-1.5">
                    <Layers className="h-3.5 w-3.5 text-amber-400" />
                    Full Strategy Rationale
                  </div>
                  <p className="text-xs text-fg-1 leading-relaxed font-sans select-text">{report.thesis}</p>
                </div>
              )}
            </div>
          ) : (
            /* Fallback Plain Text Box */
            <div className="space-y-1.5">
              <div className="rounded-lg border border-line bg-bg-2 p-3.5 text-xs text-fg-2 font-mono leading-relaxed select-text shadow-inner">
                {detailedNotes || 'No notes available yet.'}
              </div>
            </div>
          )}

          {/* Execution & Risk Telemetry Grid */}
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 pt-1">
            <div className="rounded-md border border-line bg-bg-1/60 p-2.5">
              <div className="text-2xs text-fg-4">Entry / Mark</div>
              <div className="mt-0.5 text-xs font-medium text-fg-2 font-mono">
                {formatPrice(localPos.entry_price)}
              </div>
              <div className="text-2xs text-fg font-mono font-semibold">
                {formatPrice(localPos.mark_price)}
              </div>
            </div>
            <div className="rounded-md border border-line bg-bg-1/60 p-2.5">
              <div className="text-2xs text-fg-4">Unrealized PnL</div>
              <div
                className={cn(
                  'mt-0.5 text-xs font-bold font-mono',
                  localPos.unrealized_pnl >= 0 ? 'text-up' : 'text-down'
                )}
              >
                {formatUsd(localPos.unrealized_pnl, { sign: true })}
              </div>
              <div className="text-2xs text-fg-3 font-mono">
                {formatPct(localPos.unrealized_pnl_pct)} net
              </div>
            </div>
            <div className="rounded-md border border-line bg-bg-1/60 p-2.5">
              <div className="text-2xs text-fg-4">Stop-Loss (Hard)</div>
              <div className="mt-0.5 text-xs font-medium text-rose-400 font-mono">
                {formatPrice(localPos.stop_loss)}
              </div>
              <div className="text-2xs text-fg-4 font-mono">
                {slDistPct > 0 ? `-${slDistPct.toFixed(2)}% buffer` : 'Unset'}
              </div>
            </div>
            <div className="rounded-md border border-line bg-bg-1/60 p-2.5">
              <div className="text-2xs text-fg-4">Margin & Size</div>
              <div className="mt-0.5 text-xs font-medium text-fg font-mono">
                {formatUsd(localPos.margin_used_usd, { decimals: 0 })}
              </div>
              <div className="text-2xs text-fg-4 font-mono">
                Notional {formatUsd(localPos.notional_usd, { decimals: 0 })}
              </div>
            </div>
          </div>

          {error && (
            <div className="rounded-md bg-rose-500/10 border border-rose-500/30 p-2.5 text-xs text-rose-300">
              {error}
            </div>
          )}
        </div>

        {/* Modal Footer */}
        <footer className="flex items-center justify-between border-t border-line px-5 py-3.5 bg-bg-1/40 rounded-b-xl shrink-0">
          <div className="text-2xs text-fg-3 font-mono flex items-center gap-1.5">
            <Clock className="h-3.5 w-3.5 text-amber-400 shrink-0" />
            <span>
              Last AI Review:{' '}
              <span className="font-semibold text-fg">
                {(report?.evaluated_at || localPos.spark_evaluated_at)
                  ? formatTimeWithClock(report?.evaluated_at || localPos.spark_evaluated_at || 0, Date.now())
                  : 'Pending initial review'}
              </span>
            </span>
          </div>
          <div className="flex items-center gap-2">
            <Button
              variant="outline"
              size="sm"
              onClick={reEvaluate}
              disabled={reEvaluating}
              className="inline-flex items-center gap-1.5"
            >
              <RefreshCw className={cn('h-3.5 w-3.5 text-amber-400', reEvaluating && 'animate-spin')} />
              <span>{reEvaluating ? 'Analyzing Orderbook & Tape...' : 'Re-Evaluate with Spark'}</span>
            </Button>
            <Button variant="ghost" size="sm" onClick={onClose}>
              Close
            </Button>
          </div>
        </footer>
      </div>
    </div>
  );
};
