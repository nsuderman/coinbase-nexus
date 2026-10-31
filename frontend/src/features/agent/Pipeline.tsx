import React, { useEffect, useRef, useState } from 'react';
import {
  Activity,
  Brain,
  Database,
  ShieldCheck,
  Zap,
} from 'lucide-react';
import type { Nexus } from '../../hooks/useNexus';
import { useNow } from '../../hooks/useNow';
import { cn } from '../../lib/cn';
import { formatSigned, timeAgo } from '../../lib/format';
import { Badge, Dot, Panel, type Tone } from '../../ui/primitives';
import { Sparkline, toneHex, type ChartTone } from '../../ui/charts';

/* -------------------------------------------------------------------------- */
/* Packets: each counter increment spawns a dot that travels along an edge.    */
/* -------------------------------------------------------------------------- */

function usePackets(sources: { count: number; tone: ChartTone }[]) {
  const [packets, setPackets] = useState<{ id: number; tone: ChartTone }[]>([]);
  const prev = useRef(sources.map((s) => s.count));
  const seq = useRef(0);
  const key = sources.map((s) => s.count).join(':');

  useEffect(() => {
    const spawned: { id: number; tone: ChartTone }[] = [];
    sources.forEach((s, i) => {
      if (s.count > prev.current[i]) spawned.push({ id: ++seq.current, tone: s.tone });
      prev.current[i] = s.count;
    });
    if (!spawned.length) return;
    setPackets((p) => [...p.slice(-6), ...spawned]);
    const ids = new Set(spawned.map((s) => s.id));
    const t = setTimeout(() => setPackets((p) => p.filter((x) => !ids.has(x.id))), 1200);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);

  return packets;
}

const Edge: React.FC<{ sources: { count: number; tone: ChartTone }[]; active?: boolean }> = ({
  sources,
  active,
}) => {
  const packets = usePackets(sources);
  return (
    <>
      {/* horizontal (desktop) */}
      <div className="relative hidden h-full items-center lg:flex">
        <div className={cn('relative h-px w-full', active ? 'bg-line-strong' : 'bg-line')}>
          {packets.map((p) => (
            <span
              key={p.id}
              className="absolute top-1/2 h-[5px] w-[5px] -translate-y-1/2 animate-packet-x rounded-full"
              style={{ background: toneHex(p.tone), boxShadow: `0 0 8px ${toneHex(p.tone)}` }}
            />
          ))}
          <span className="absolute -right-px top-1/2 h-0 w-0 -translate-y-1/2 border-y-[3px] border-l-[4px] border-y-transparent border-l-white/25" />
        </div>
      </div>
      {/* vertical (mobile) */}
      <div className="flex h-4 justify-center lg:hidden">
        <div className="h-full w-px bg-line" />
      </div>
    </>
  );
};

/* -------------------------------------------------------------------------- */
/* Stage node                                                                  */
/* -------------------------------------------------------------------------- */

const Stage: React.FC<{
  icon: React.ReactNode;
  title: string;
  subtitle: string;
  status: string;
  statusTone: Tone;
  live?: boolean;
  metric: React.ReactNode;
  unit: string;
  flashKey?: number;
  flashTone?: ChartTone;
  foot: React.ReactNode;
  children?: React.ReactNode;
}> = ({
  icon,
  title,
  subtitle,
  status,
  statusTone,
  live,
  metric,
  unit,
  flashKey,
  flashTone = 'accent',
  foot,
  children,
}) => (
  <div className="relative min-w-0 overflow-hidden rounded-lg border border-line bg-canvas/60 p-3.5">
    {flashKey ? (
      <span
        key={flashKey}
        className="pointer-events-none absolute inset-0 animate-node-flash rounded-lg"
        style={{ boxShadow: `inset 0 0 0 1px ${toneHex(flashTone)}55`, background: `${toneHex(flashTone)}0d` }}
      />
    ) : null}
    <div className="flex items-start justify-between gap-2">
      <div className="flex min-w-0 items-center gap-2">
        <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-white/[0.05] text-fg-2 [&>svg]:h-3.5 [&>svg]:w-3.5">
          {icon}
        </span>
        <div className="min-w-0">
          <div className="truncate text-sm font-medium text-fg">{title}</div>
          <div className="truncate text-2xs text-fg-3">{subtitle}</div>
        </div>
      </div>
      <Badge tone={statusTone}>
        {live && <Dot tone={statusTone} pulse />}
        {status}
      </Badge>
    </div>
    <div className="mt-3 flex items-baseline gap-1.5">
      <span className="num text-xl font-semibold tracking-tight text-fg">{metric}</span>
      <span className="truncate text-xs text-fg-3">{unit}</span>
    </div>
    <div className="mt-2 h-7">{children}</div>
    <div className="mt-2 truncate border-t border-line pt-2 text-2xs text-fg-3">{foot}</div>
  </div>
);

/* -------------------------------------------------------------------------- */
/* Pipeline                                                                    */
/* -------------------------------------------------------------------------- */

const parseNum = (s?: string) => {
  const m = s?.match(/[\d.,]+/);
  return m ? Number(m[0].replace(/,/g, '')) : 0;
};

export const Pipeline: React.FC<{ nexus: Nexus }> = ({ nexus }) => {
  const now = useNow(1000);
  const { scanner, spark, cycle, decisions, trades, processes, pulses, evalStream } = nexus;

  const top = scanner.reduce<typeof scanner[number] | null>(
    (best, s) => (!best || s.conviction_abs > best.conviction_abs ? s : best),
    null
  );
  const quantProc = processes.find((p) => p.id === 'quant_feature_engine');
  const wsProc = processes.find((p) => p.id === 'coinbase_ws_ingest');
  const riskProc = processes.find((p) => p.id === 'risk_guardian_daemon');
  const reasoning = evalStream.active || Boolean(spark?.is_inferring);
  const latencies = decisions
    .slice(0, 24)
    .map((d) => d.latency_ms / 1000)
    .reverse();
  const lastFill = trades[0];
  const fillsToday = trades.filter((t) => t.created_at * 1000 > now - 86_400_000).length;
  const universe = cycle?.universe || scanner.length || 0;

  return (
    <Panel
      title="Agent pipeline"
      description="Live flow from market data to execution"
      actions={
        cycle ? (
          <span className="num text-2xs text-fg-3">
            Cycle {cycle.cycle} · {timeAgo(cycle.ts, now)}
          </span>
        ) : null
      }
    >
      <div className="grid grid-cols-1 lg:grid-cols-[minmax(0,1fr)_28px_minmax(0,1fr)_28px_minmax(0,1fr)_28px_minmax(0,1fr)_28px_minmax(0,1fr)]">
        <Stage
          icon={<Database />}
          title="Market data"
          subtitle="Coinbase WebSocket"
          status={nexus.connected ? 'Live' : 'Offline'}
          statusTone={nexus.connected ? 'up' : 'warn'}
          live={nexus.connected}
          metric={nexus.msgRate}
          unit="msg / s"
          foot={
            <>
              {scanner.length} streams · {wsProc ? `${wsProc.latency_ms.toFixed(0)}ms latency` : '—'}
            </>
          }
        >
          <Sparkline values={nexus.msgRateHistory.length ? nexus.msgRateHistory : [0]} tone="neutral" />
        </Stage>

        <Edge sources={[{ count: pulses.ingest, tone: 'neutral' }]} active={nexus.connected} />

        <Stage
          icon={<Activity />}
          title="Signal engine"
          subtitle="6-factor quant model"
          status="Scoring"
          statusTone="neutral"
          metric={top ? top.conviction_abs.toFixed(0) : '—'}
          unit="top conviction"
          foot={
            top ? (
              <>
                <span className="text-fg-2">{top.display_name}</span>{' '}
                <span className={top.alpha_score >= 0 ? 'text-up' : 'text-down'}>
                  {formatSigned(top.alpha_score, 0)} α
                </span>{' '}
                · {quantProc ? `${parseNum(quantProc.metric_primary).toFixed(1)}ms/cycle` : ''}
              </>
            ) : (
              'Warming up'
            )
          }
        >
          <Sparkline
            values={nexus.convictionHistory.length ? nexus.convictionHistory : [0]}
            tone="accent"
            baseline={cycle?.min_conviction}
          />
        </Stage>

        <Edge sources={[{ count: pulses.signal, tone: 'accent' }]} active={reasoning} />

        <Stage
          icon={<Brain />}
          title="DGX Spark"
          subtitle={spark?.model || 'qwen3.8-flash-next'}
          status={reasoning ? 'Reasoning' : spark?.online === false ? 'Offline' : 'Idle'}
          statusTone={reasoning ? 'accent' : spark?.online === false ? 'down' : 'neutral'}
          live={reasoning}
          metric={reasoning ? evalStream.text.length : (spark?.tokens_per_sec ?? 0).toFixed(0)}
          unit={reasoning ? 'chars streamed' : 'tok / s'}
          flashKey={pulses.signal}
          flashTone="accent"
          foot={
            <>
              {decisions.length} decisions
              {decisions[0] ? ` · last ${timeAgo(decisions[0].created_at, now)}` : ''}
              {spark ? ` · ${spark.gpu_temp_c.toFixed(0)}°C` : ''}
            </>
          }
        >
          <Sparkline values={latencies.length ? latencies : [0]} tone="accent" />
        </Stage>

        <Edge
          sources={[
            { count: pulses.reason, tone: 'accent' },
            { count: pulses.gate, tone: 'neutral' },
          ]}
        />

        <Stage
          icon={<ShieldCheck />}
          title="Risk gate"
          subtitle="Conviction & exposure checks"
          status={cycle?.auto_pilot === false ? 'Paused' : 'Armed'}
          statusTone={cycle?.auto_pilot === false ? 'warn' : 'up'}
          metric={
            <>
              {cycle?.passed_conviction ?? 0}
              <span className="text-fg-3">/{universe}</span>
            </>
          }
          unit="clear the gate"
          flashKey={pulses.reason + pulses.gate}
          flashTone="neutral"
          foot={
            <>
              {cycle?.open_positions ?? 0}/{cycle?.max_positions ?? '—'} positions · gate{' '}
              {cycle?.min_conviction ?? '—'} · {riskProc?.metric_primary || ''}
            </>
          }
        >
          <MiniFunnel
            steps={[
              universe,
              cycle?.passed_conviction ?? 0,
              cycle?.eligible ?? 0,
              cycle?.executed ?? 0,
            ]}
          />
        </Stage>

        <Edge sources={[{ count: pulses.execute, tone: 'up' }]} />

        <Stage
          icon={<Zap />}
          title="Execution"
          subtitle={nexus.portfolio?.trading_mode === 'LIVE' ? 'Coinbase live' : 'Paper simulator'}
          status={nexus.algoConfig?.auto_pilot_enabled ? 'Auto' : 'Manual'}
          statusTone={nexus.algoConfig?.auto_pilot_enabled ? 'up' : 'neutral'}
          metric={fillsToday}
          unit="fills · 24h"
          flashKey={pulses.execute}
          flashTone="up"
          foot={
            lastFill ? (
              <>
                <span className={lastFill.action.includes('LONG') ? 'text-up' : 'text-down'}>
                  {lastFill.action.replace('_', ' ').toLowerCase()}
                </span>{' '}
                {lastFill.display_name} · {timeAgo(lastFill.created_at, now)}
              </>
            ) : (
              'No fills yet'
            )
          }
        >
          <div className="flex h-full items-end gap-[3px]">
            {Array.from({ length: 24 }).map((_, i) => {
              const hourStart = now - (24 - i) * 3_600_000;
              const n = trades.filter(
                (t) => t.created_at * 1000 >= hourStart && t.created_at * 1000 < hourStart + 3_600_000
              ).length;
              return (
                <div
                  key={i}
                  className={cn('flex-1 rounded-sm', n ? 'bg-up/70' : 'bg-white/[0.05]')}
                  style={{ height: `${n ? Math.min(100, 25 + n * 18) : 18}%` }}
                  title={`${n} fills`}
                />
              );
            })}
          </div>
        </Stage>
      </div>

      {/* What the agent is doing right now */}
      <div className="mt-3 flex items-center gap-2.5 rounded-md bg-white/[0.025] px-3 py-2 text-xs">
        <Dot tone={reasoning ? 'accent' : cycle?.executed ? 'up' : 'neutral'} pulse={reasoning} />
        <span className="shrink-0 font-medium text-fg-2">Now</span>
        <span className="truncate text-fg-3">
          {reasoning
            ? `DGX Spark is evaluating the top ${Math.min(8, scanner.length)} setups (${
                evalStream.source === 'AUTONOMOUS_CYCLE' ? 'scheduled' : 'manual'
              } run)…`
            : cycle?.outcome || 'Waiting for the first autonomous cycle…'}
        </span>
      </div>
    </Panel>
  );
};

const MiniFunnel: React.FC<{ steps: number[] }> = ({ steps }) => {
  const max = Math.max(1, steps[0]);
  const tones = ['bg-white/[0.12]', 'bg-accent/60', 'bg-accent', 'bg-up'];
  return (
    <div className="flex h-full items-end gap-1">
      {steps.map((v, i) => (
        <div key={i} className="flex flex-1 flex-col justify-end" title={`${v}`}>
          <div
            className={cn('w-full rounded-sm transition-all duration-500', tones[i])}
            style={{ height: `${Math.max(8, (v / max) * 100)}%` }}
          />
        </div>
      ))}
    </div>
  );
};
