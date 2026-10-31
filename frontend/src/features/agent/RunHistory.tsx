import React, { useMemo, useState } from 'react';
import { Info } from 'lucide-react';
import type { Nexus } from '../../hooks/useNexus';
import type { AgentCycleReport } from '../../types';
import { useNow } from '../../hooks/useNow';
import { agentHealth, RUN_KIND } from '../../lib/agentHealth';
import { cn } from '../../lib/cn';
import { clockTime, timeAgo } from '../../lib/format';
import { Badge, Dot, Empty, Panel, Segmented } from '../../ui/primitives';

type Filter = 'all' | 'action';

const kindOf = (c: AgentCycleReport) => c.kind ?? (c.executed ? 'trade' : c.exits ? 'exit' : 'idle');

/** Run-by-run log of the autonomous agent so you can verify it is alive and see every decision. */
export const RunHistory: React.FC<{ nexus: Nexus }> = ({ nexus }) => {
  const now = useNow(1000);
  const [filter, setFilter] = useState<Filter>('all');
  const { cycles, agentStats: stats, cycle, decisions } = nexus;
  const health = agentHealth(cycle, stats, now);
  const sparkInterval = cycle?.spark_interval_s ?? nexus.algoConfig?.spark_eval_interval_sec ?? 35;
  const lastSpark = decisions[0];

  const strip = useMemo(() => cycles.slice(0, 96).reverse(), [cycles]);
  const rows = useMemo(
    () => (filter === 'all' ? cycles : cycles.filter((c) => c.executed || c.exits)).slice(0, 150),
    [cycles, filter]
  );
  const gapThreshold = Math.max(15, health.intervalS * 3);

  return (
    <Panel
      title="Agent runs"
      description="Every autonomous cycle, newest first"
      actions={
        <>
          <Badge tone={health.tone}>
            <Dot tone={health.tone} pulse={health.state === 'running'} />
            {health.label}
          </Badge>
          <Segmented<Filter>
            value={filter}
            onChange={setFilter}
            options={[
              { value: 'all', label: 'All runs' },
              { value: 'action', label: 'Trades only' },
            ]}
          />
        </>
      }
      flush
    >
      {/* Status & cadence */}
      <div className="grid grid-cols-2 gap-px border-b border-line bg-line md:grid-cols-5 [&>*]:bg-panel [&>*]:px-4 [&>*]:py-3">
        <div>
          <div className="label">Last run</div>
          <div className="num mt-1 text-lg font-semibold text-fg">
            {cycle ? timeAgo(cycle.ts, now) : '—'}
          </div>
          <div className="num text-xs text-fg-3">
            {health.state === 'stalled'
              ? 'No run recently — check the service'
              : cycle
              ? `Run #${cycle.cycle} · next in ~${Math.ceil(health.nextInS)}s`
              : 'Waiting for first run'}
          </div>
        </div>
        <div>
          <div className="label">Run cadence</div>
          <div className="num mt-1 text-lg font-semibold text-fg">every {health.intervalS.toFixed(1)}s</div>
          <div className="num text-xs text-fg-3">
            {stats ? `${stats.runs_1h.toLocaleString()} runs in the last hour` : '—'}
          </div>
        </div>
        <div>
          <div className="label">Spark review</div>
          <div className="num mt-1 text-lg font-semibold text-fg">every {Math.round(sparkInterval)}s</div>
          <div className="num text-xs text-fg-3">
            {lastSpark ? `last ${timeAgo(lastSpark.created_at, now)} · ${lastSpark.action}` : 'none yet'}
          </div>
        </div>
        <div>
          <div className="label">Trades opened</div>
          <div className="num mt-1 text-lg font-semibold text-fg">
            {stats?.entries_1h ?? 0}
            <span className="text-sm font-normal text-fg-3"> / 1h · </span>
            {stats?.entries_24h ?? 0}
            <span className="text-sm font-normal text-fg-3"> / 24h</span>
          </div>
          <div className="num text-xs text-fg-3">
            {stats?.last_trade_ts
              ? `${stats.closes_24h} closed · last fill ${timeAgo(stats.last_trade_ts, now)}`
              : 'No fills yet'}
          </div>
        </div>
        <div>
          <div className="label">Work per run</div>
          <div className="num mt-1 text-lg font-semibold text-fg">
            {(stats?.avg_duration_ms ?? cycle?.duration_ms ?? 0).toFixed(1)}ms
          </div>
          <div className="num text-xs text-fg-3">
            {cycle ? `${cycle.universe} markets scored · gate ${cycle.min_conviction}` : '—'}
          </div>
        </div>
      </div>

      {/* Pulse strip: one bar per run */}
      <div className="border-b border-line px-4 py-3">
        <div className="mb-2 flex items-center justify-between text-2xs text-fg-3">
          <span>Last {strip.length} runs</span>
          <span className="flex flex-wrap items-center gap-3">
            {(['trade', 'exit', 'capacity', 'idle', 'paused', 'error'] as const).map((k) => (
              <span key={k} className="flex items-center gap-1.5">
                <span className={cn('h-2 w-2 rounded-sm', RUN_KIND[k].bar)} />
                {RUN_KIND[k].label}
              </span>
            ))}
            <span className="flex items-center gap-1.5">
              <span className="h-2 w-px bg-down" /> Gap &gt; {Math.round(gapThreshold)}s
            </span>
          </span>
        </div>
        {strip.length ? (
          <div className="flex h-8 items-end gap-[2px]">
            {strip.map((c) => {
              const k = kindOf(c);
              const gap = (c.interval_s ?? 0) > gapThreshold;
              return (
                <React.Fragment key={c.cycle}>
                  {gap && <span className="h-full w-px shrink-0 bg-down" title={`Gap of ${c.interval_s?.toFixed(0)}s before run #${c.cycle}`} />}
                  <span
                    className={cn(
                      'min-w-[3px] flex-1 rounded-sm transition-all',
                      RUN_KIND[k].bar,
                      k === 'trade' || k === 'exit' || k === 'error' ? 'h-full' : c.spark_evaluated ? 'h-3/4' : 'h-1/2'
                    )}
                    title={`#${c.cycle} · ${clockTime(c.ts)} · ${c.outcome}`}
                  />
                </React.Fragment>
              );
            })}
          </div>
        ) : (
          <div className="h-8 rounded bg-white/[0.03]" />
        )}
      </div>

      {/* How often it trades */}
      <div className="flex items-start gap-2 border-b border-line bg-white/[0.015] px-4 py-2.5 text-xs text-fg-3">
        <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" />
        <span>
          The agent scores all {cycle?.universe ?? 18} markets every ~{health.intervalS.toFixed(0)}s and opens{' '}
          <span className="text-fg-2">at most one new position per run</span> when a setup clears the{' '}
          {cycle?.min_conviction ?? 52} conviction gate (max {cycle?.max_positions ?? 6} open, one per coin). DGX
          Spark re-reviews the market every {Math.round(sparkInterval)}s (taller bars). Stops and targets are checked on{' '}
          <span className="text-fg-2">every price tick</span>, and positions are also closed when the signal flips hard.
        </span>
      </div>

      {/* Run log */}
      {!rows.length ? (
        <div className="p-4">
          <Empty
            title={filter === 'action' ? 'No trades in recent runs' : 'No runs recorded yet'}
            hint={filter === 'action' ? 'Switch to “All runs” to see every cycle.' : undefined}
          />
        </div>
      ) : (
        <div className="max-h-[360px] overflow-auto">
          <table className="w-full min-w-[820px] text-left text-xs">
            <thead className="sticky top-0 z-10 bg-panel text-2xs text-fg-3">
              <tr className="border-b border-line">
                <th className="px-4 py-2 font-medium">Time</th>
                <th className="px-3 py-2 font-medium">Run</th>
                <th className="px-3 py-2 text-right font-medium">Took</th>
                <th className="px-3 py-2 font-medium">Scanned › gate › eligible</th>
                <th className="px-3 py-2 font-medium">Spark</th>
                <th className="px-3 py-2 font-medium">Result</th>
                <th className="px-4 py-2 font-medium">Detail</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {rows.map((c) => {
                const k = kindOf(c);
                const meta = RUN_KIND[k];
                return (
                  <tr key={c.cycle} className={cn('hover:bg-white/[0.02]', (k === 'trade' || k === 'exit') && 'bg-white/[0.015]')}>
                    <td className="num whitespace-nowrap px-4 py-2 text-fg-2">{clockTime(c.ts)}</td>
                    <td className="num px-3 py-2 text-fg-3">#{c.cycle}</td>
                    <td className="num px-3 py-2 text-right text-fg-3">
                      {c.duration_ms !== undefined ? `${c.duration_ms.toFixed(0)}ms` : '—'}
                    </td>
                    <td className="num px-3 py-2 text-fg-2">
                      {c.universe} <span className="text-fg-4">›</span> {c.passed_conviction}{' '}
                      <span className="text-fg-4">›</span> {c.eligible}
                    </td>
                    <td className="px-3 py-2">
                      {c.spark_evaluated && c.spark ? (
                        <span
                          className={cn(
                            'text-xs',
                            c.spark.action === 'LONG' ? 'text-up' : c.spark.action === 'SHORT' ? 'text-down' : 'text-fg-2'
                          )}
                        >
                          {c.spark.action} {c.spark.product_id.split('-')[0]}{' '}
                          <span className="num text-fg-4">{c.spark.conviction.toFixed(0)}%</span>
                        </span>
                      ) : (
                        <span className="text-fg-4">—</span>
                      )}
                    </td>
                    <td className="px-3 py-2">
                      <Badge tone={meta.tone}>{meta.label}</Badge>
                    </td>
                    <td className="max-w-[380px] truncate px-4 py-2 text-fg-3" title={c.outcome}>
                      {c.outcome}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
};
