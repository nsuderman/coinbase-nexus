import React, { useMemo } from 'react';
import { Brain, Cog, Server, Zap } from 'lucide-react';
import type { Nexus } from '../../hooks/useNexus';
import { useNow } from '../../hooks/useNow';
import { cn } from '../../lib/cn';
import { timeAgo } from '../../lib/format';
import { Empty, Panel } from '../../ui/primitives';

interface Item {
  id: string;
  ts: number;
  kind: 'exec-up' | 'exec-down' | 'engine' | 'reason' | 'system';
  title: string;
  detail?: string;
}

const KIND_STYLE: Record<Item['kind'], { icon: React.ReactNode; cls: string; label: string }> = {
  'exec-up': { icon: <Zap />, cls: 'bg-up/15 text-up', label: 'Execution' },
  'exec-down': { icon: <Zap />, cls: 'bg-down/15 text-down', label: 'Execution' },
  engine: { icon: <Cog />, cls: 'bg-white/[0.06] text-fg-2', label: 'Engine' },
  reason: { icon: <Brain />, cls: 'bg-accent/15 text-accent', label: 'Spark' },
  system: { icon: <Server />, cls: 'bg-white/[0.06] text-fg-3', label: 'System' },
};

export const ActivityTimeline: React.FC<{ nexus: Nexus; limit?: number }> = ({
  nexus,
  limit = 9,
}) => {
  const now = useNow(5000);

  const items = useMemo<Item[]>(() => {
    const fromEvents: Item[] = nexus.activity.map((e) => {
      const sub = (e.subsystem || '').toUpperCase();
      const kind: Item['kind'] =
        sub === 'EXECUTION'
          ? e.level === 'WARN' || /Net PnL: \$-/.test(e.message)
            ? 'exec-down'
            : 'exec-up'
          : sub === 'ALGO_ENGINE'
          ? 'engine'
          : 'system';
      const [title, ...rest] = e.message.split(' — ');
      return { id: e.id, ts: e.ts, kind, title, detail: rest.join(' — ') || undefined };
    });
    const fromDecisions: Item[] = nexus.decisions.slice(0, 12).map((d) => ({
      id: d.id,
      ts: d.created_at,
      kind: 'reason',
      title: `${d.action} ${d.product_id} · ${d.conviction.toFixed(0)}% conviction`,
      detail: d.thesis,
    }));
    return [...fromEvents, ...fromDecisions].sort((a, b) => b.ts - a.ts).slice(0, limit);
  }, [nexus.activity, nexus.decisions, limit]);

  return (
    <Panel title="Activity" description="Engine, Spark & execution events">
      {!items.length ? (
        <Empty title="No activity yet" />
      ) : (
        <ol className="relative">
          <span className="absolute bottom-3 left-[11px] top-3 w-px bg-line" />
          {items.map((it) => {
            const s = KIND_STYLE[it.kind];
            return (
              <li key={it.id} className="relative flex gap-3 py-1.5">
                <span
                  className={cn(
                    'relative z-10 flex h-6 w-6 shrink-0 items-center justify-center rounded-full ring-4 ring-panel [&>svg]:h-3 [&>svg]:w-3',
                    s.cls
                  )}
                >
                  {s.icon}
                </span>
                <div className="min-w-0 flex-1 pt-0.5">
                  <div className="flex items-baseline justify-between gap-3">
                    <span className="truncate text-sm text-fg">{it.title}</span>
                    <span className="num shrink-0 text-2xs text-fg-4">{timeAgo(it.ts, now)}</span>
                  </div>
                  {it.detail && (
                    <div className="line-clamp-1 text-xs text-fg-3" title={it.detail}>
                      {it.detail}
                    </div>
                  )}
                </div>
              </li>
            );
          })}
        </ol>
      )}
    </Panel>
  );
};
