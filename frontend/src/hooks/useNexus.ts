import { useCallback, useEffect, useRef, useState } from 'react';
import type {
  ActivityEvent,
  AgentCycleReport,
  AgentStats,
  BackendProcessStatus,
  ChartSeriesData,
  InstrumentSnapshot,
  MarketTradeTape,
  PortfolioSummary,
  SparkChatMessage,
  SparkDecision,
  SparkTelemetry,
  Toast,
  TradeRecord,
} from '../types';

export type Timeframe = '1m' | '5m' | '15m' | '1h' | '1d' | '1w';

/**
 * Pipeline edges animated in the Agent view:
 *   ingest  : Market data  -> Signal engine   (live ticks)
 *   signal  : Signal engine -> DGX Spark      (evaluation started)
 *   reason  : DGX Spark    -> Risk gate       (decision produced)
 *   gate    : Signal engine -> Risk gate      (autonomous cycle)
 *   execute : Risk gate    -> Execution       (fill)
 */
export type PipelineEdge = 'ingest' | 'signal' | 'reason' | 'gate' | 'execute';
export type PulseCounters = Record<PipelineEdge, number>;

export interface StreamState {
  active: boolean;
  text: string;
  source?: string;
  startedAt?: number;
}

const HISTORY = 60;
const push = (arr: number[], v: number) => [...arr.slice(-(HISTORY - 1)), v];
const getBucketSec = (tf: Timeframe): number =>
  tf === '1m'
    ? 60
    : tf === '5m'
    ? 300
    : tf === '15m'
    ? 900
    : tf === '1h'
    ? 3600
    : tf === '1d'
    ? 86400
    : 604800;

interface PendingTick {
  price: number;
  best_bid: number;
  best_ask: number;
  spread_bps: number;
  change_24h_pct: number;
  volume_24h: number;
  dir: 'up' | 'down';
}

export function useNexus(enabled: boolean) {
  // ------------------------------------------------------------------ state
  const [connected, setConnected] = useState(false);
  const [scanner, setScanner] = useState<InstrumentSnapshot[]>([]);
  const [regime, setRegime] = useState<any>(null);
  const [portfolio, setPortfolio] = useState<PortfolioSummary | null>(null);
  const [trades, setTrades] = useState<TradeRecord[]>([]);
  const [equityHistory, setEquityHistory] = useState<any[]>([]);
  const [algoConfig, setAlgoConfig] = useState<any>(null);
  const [activity, setActivity] = useState<ActivityEvent[]>([]);
  const [spark, setSpark] = useState<SparkTelemetry | null>(null);
  const [decisions, setDecisions] = useState<SparkDecision[]>([]);
  const [chat, setChat] = useState<SparkChatMessage[]>([]);
  const [processes, setProcesses] = useState<BackendProcessStatus[]>([]);
  const [chartData, setChartData] = useState<ChartSeriesData | null>(null);
  const [tape, setTape] = useState<MarketTradeTape[]>([]);
  const [cycle, setCycle] = useState<AgentCycleReport | null>(null);
  const [cycles, setCycles] = useState<AgentCycleReport[]>([]);
  const [agentStats, setAgentStats] = useState<AgentStats | null>(null);
  const [evalStream, setEvalStream] = useState<StreamState>({ active: false, text: '' });
  const [lastEvalText, setLastEvalText] = useState('');
  const [chatStream, setChatStream] = useState<StreamState>({ active: false, text: '' });
  const [tickDir, setTickDir] = useState<Record<string, 'up' | 'down'>>({});
  const [msgRate, setMsgRate] = useState(0);
  const [msgRateHistory, setMsgRateHistory] = useState<number[]>([]);
  const [convictionHistory, setConvictionHistory] = useState<number[]>([]);
  const [pulses, setPulses] = useState<PulseCounters>({
    ingest: 0,
    signal: 0,
    reason: 0,
    gate: 0,
    execute: 0,
  });
  const [toasts, setToasts] = useState<Toast[]>([]);

  const [selectedProduct, setSelectedProduct] = useState('BIP-20DEC30-CDE');
  const [timeframe, setTimeframeState] = useState<Timeframe>('15m');

  // ------------------------------------------------------------------- refs
  const wsRef = useRef<WebSocket | null>(null);
  const selectedRef = useRef(selectedProduct);
  const timeframeRef = useRef<Timeframe>(timeframe);
  const pendingTicks = useRef(new Map<string, PendingTick>());
  const pendingTape = useRef<MarketTradeTape[]>([]);
  const lastPrice = useRef<Record<string, number>>({});
  const msgCount = useRef(0);
  const toastId = useRef(0);
  const evalTextRef = useRef('');

  selectedRef.current = selectedProduct;
  timeframeRef.current = timeframe;

  const pulse = useCallback((edge: PipelineEdge) => {
    setPulses((p) => ({ ...p, [edge]: p[edge] + 1 }));
  }, []);

  const toast = useCallback((message: string, tone: Toast['tone'] = 'neutral') => {
    const id = ++toastId.current;
    setToasts((t) => [...t.slice(-3), { id, message, tone }]);
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), 4500);
  }, []);
  const dismissToast = useCallback(
    (id: number) => setToasts((t) => t.filter((x) => x.id !== id)),
    []
  );

  const fetchChart = useCallback((productId: string, tf: Timeframe) => {
    fetch(`/api/chart/${productId}?timeframe=${tf}`)
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        if (
          d &&
          d.product_id === selectedRef.current &&
          (!d.timeframe || d.timeframe === timeframeRef.current)
        ) {
          setChartData(d);
        }
      })
      .catch(() => {});
  }, []);

  // ------------------------------------------- batched tick flush (4 Hz)
  useEffect(() => {
    if (!enabled) return;
    const flush = setInterval(() => {
      const ticks = pendingTicks.current;
      if (ticks.size) {
        const batch = new Map(ticks);
        ticks.clear();
        setScanner((prev) =>
          prev.map((item) => {
            const t = batch.get(item.product_id);
            return t
              ? {
                  ...item,
                  price: t.price,
                  best_bid: t.best_bid,
                  best_ask: t.best_ask,
                  spread_bps: t.spread_bps,
                  change_24h_pct: t.change_24h_pct,
                  volume_24h: t.volume_24h,
                }
              : item;
          })
        );
        setTickDir((prev) => {
          const next = { ...prev };
          batch.forEach((t, pid) => (next[pid] = t.dir));
          return next;
        });
        const sel = batch.get(selectedRef.current);
        if (sel) {
          setChartData((prev) => {
            if (!prev || prev.product_id !== selectedRef.current) return prev;
            const bSec = getBucketSec(timeframeRef.current);
            const curBucket = Math.floor(Date.now() / 1000 / bSec) * bSec;
            let candles = prev.candles.slice();
            if (candles.length) {
              const last = candles[candles.length - 1];
              if (last.time < curBucket) {
                candles.push({
                  ...last,
                  time: curBucket,
                  open: last.close,
                  high: Math.max(last.close, sel.price),
                  low: Math.min(last.close, sel.price),
                  close: sel.price,
                  volume: 0,
                });
                if (candles.length > 300) candles = candles.slice(-300);
              } else {
                const updated = { ...last };
                updated.close = sel.price;
                updated.high = Math.max(updated.high, sel.price);
                updated.low = Math.min(updated.low, sel.price);
                candles[candles.length - 1] = updated;
              }
            }
            return {
              ...prev,
              candles,
              snapshot: {
                ...prev.snapshot,
                price: sel.price,
                best_bid: sel.best_bid,
                best_ask: sel.best_ask,
                change_24h_pct: sel.change_24h_pct,
              },
            };
          });
        }
        pulse('ingest');
      }
      if (pendingTape.current.length) {
        const fresh = pendingTape.current.reverse();
        pendingTape.current = [];
        setTape((prev) => [...fresh, ...prev].slice(0, 40));
      }
    }, 250);

    let tickSec = 0;
    const rate = setInterval(() => {
      const n = msgCount.current;
      msgCount.current = 0;
      setMsgRate(n);
      setMsgRateHistory((h) => push(h, n));

      // Roll over to a new live candle bar immediately when the timeframe boundary hits 00:00
      const bSec = getBucketSec(timeframeRef.current);
      const nowSec = Math.floor(Date.now() / 1000);
      const curBucket = Math.floor(nowSec / bSec) * bSec;
      let rolledOver = false;
      setChartData((prev) => {
        if (!prev || prev.product_id !== selectedRef.current || !prev.candles.length) return prev;
        const last = prev.candles[prev.candles.length - 1];
        if (last.time >= curBucket) return prev;
        rolledOver = true;
        const px = prev.snapshot?.price || last.close;
        const nextCandles = [
          ...prev.candles,
          {
            ...last,
            time: curBucket,
            open: last.close,
            high: Math.max(last.close, px),
            low: Math.min(last.close, px),
            close: px,
            volume: 0,
          },
        ].slice(-300);
        return { ...prev, candles: nextCandles };
      });

      tickSec += 1;
      if (rolledOver || (timeframeRef.current !== '1m' && tickSec % 15 === 0)) {
        fetchChart(selectedRef.current, timeframeRef.current);
      }
    }, 1000);

    return () => {
      clearInterval(flush);
      clearInterval(rate);
    };
  }, [enabled, pulse, fetchChart]);

  // ------------------------------------------------------------- websocket
  useEffect(() => {
    if (!enabled) return;
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
    let disposed = false;

    const connect = () => {
      if (disposed) return;
      const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
      const ws = new WebSocket(`${proto}//${window.location.host}/api/ws`);
      wsRef.current = ws;

      ws.onopen = () => {
        setConnected(true);
        ws.send(JSON.stringify({ type: 'select_product', product_id: selectedRef.current }));
        fetchChart(selectedRef.current, timeframeRef.current);
        fetch(`/?_v=${Date.now()}`, { cache: 'no-store' })
          .then((r) => (r.ok ? r.text() : ''))
          .then((html) => {
            const match = html.match(/\/assets\/index-[A-Za-z0-9_-]+\.js/);
            const currentScript = document.querySelector('script[src*="/assets/index-"]')?.getAttribute('src');
            if (match && currentScript && !currentScript.endsWith(match[0])) {
              window.location.reload();
            }
          })
          .catch(() => {});
      };

      ws.onmessage = (event) => {
        let msg: any;
        try {
          msg = JSON.parse(event.data);
        } catch {
          return;
        }
        msgCount.current += 1;

        switch (msg.type) {
          case 'initial_state': {
            setScanner(msg.scanner || []);
            setRegime(msg.regime_summary || null);
            setPortfolio(msg.portfolio || null);
            setTrades(msg.trades || []);
            setEquityHistory(msg.equity_history || []);
            setAlgoConfig(msg.algo_config || null);
            setActivity(msg.activity_log || []);
            setSpark(msg.spark_telemetry || null);
            setDecisions(msg.spark_decisions || []);
            setChat(msg.spark_chat_history || []);
            setProcesses(msg.backend_processes || []);
            setTape(msg.recent_market_trades || []);
            if (msg.agent_cycle) setCycle(msg.agent_cycle);
            if (Array.isArray(msg.agent_cycles)) setCycles(msg.agent_cycles);
            if (msg.agent_stats) setAgentStats(msg.agent_stats);
            const tel = msg.spark_telemetry as SparkTelemetry | undefined;
            if (tel?.is_inferring && tel.current_stream_text) {
              if (tel.active_stream_type === 'chat')
                setChatStream({ active: true, text: tel.current_stream_text });
              else setEvalStream({ active: true, text: tel.current_stream_text, source: 'AUTONOMOUS_CYCLE' });
            } else if (tel?.current_stream_text) {
              setLastEvalText(tel.current_stream_text);
            } else if (Array.isArray(msg.spark_decisions) && msg.spark_decisions[0]) {
              const d0 = msg.spark_decisions[0];
              setLastEvalText(
                JSON.stringify(
                  {
                    regime: d0.regime,
                    product_id: d0.product_id,
                    action: d0.action,
                    conviction: d0.conviction,
                    recommended_leverage: d0.recommended_leverage,
                    stop_loss_pct: d0.stop_loss_pct,
                    take_profit_pct: d0.take_profit_pct,
                    thesis: d0.thesis,
                    risk_notes: d0.risk_notes,
                  },
                  null,
                  2
                )
              );
            }
            (msg.scanner || []).forEach(
              (s: InstrumentSnapshot) => (lastPrice.current[s.product_id] = s.price)
            );
            break;
          }

          case 'market_tick': {
            const pid = msg.product_id as string;
            const prev = lastPrice.current[pid] ?? msg.price;
            lastPrice.current[pid] = msg.price;
            const existing = pendingTicks.current.get(pid);
            pendingTicks.current.set(pid, {
              price: msg.price,
              best_bid: msg.best_bid,
              best_ask: msg.best_ask,
              spread_bps: msg.spread_bps,
              change_24h_pct: msg.change_24h_pct,
              volume_24h: msg.volume_24h,
              dir: msg.price > prev ? 'up' : msg.price < prev ? 'down' : existing?.dir ?? 'up',
            });
            break;
          }

          case 'trade_tape':
            if (msg.trade) pendingTape.current.push(msg.trade);
            break;

          case 'scanner_update': {
            const sc: InstrumentSnapshot[] = msg.scanner || [];
            setScanner(sc);
            setRegime(msg.regime_summary || null);
            if (msg.portfolio) {
              setPortfolio(msg.portfolio);
              const nowTs = Number(msg.server_ts || Date.now() / 1000);
              const initCap = Number(msg.portfolio.initial_capital || 10000);
              setEquityHistory((prev) => {
                const validPrev = prev.filter(
                  (e) => Math.abs(Number(e.total_equity) - initCap) <= initCap * 0.20
                );
                const lastTs = validPrev.length ? Number(validPrev[validPrev.length - 1].ts) : 0;
                if (nowTs - lastTs < 4) return validPrev;
                const pt = {
                  ts: nowTs,
                  total_equity: Number(msg.portfolio.total_equity),
                  cash_balance: Number(msg.portfolio.available_cash),
                  margin_used: Number(msg.portfolio.margin_used),
                  unrealized_pnl: Number(msg.portfolio.unrealized_pnl),
                  realized_pnl: Number(msg.portfolio.realized_pnl),
                  btc_price: validPrev.length ? Number(validPrev[validPrev.length - 1].btc_price) : 0,
                };
                return [...validPrev.slice(-600), pt];
              });
            }
            if (msg.backend_processes) setProcesses(msg.backend_processes);
            if (msg.spark_telemetry) {
              setSpark(msg.spark_telemetry);
              if (!msg.spark_telemetry.is_inferring) {
                setEvalStream((prev) => (prev.active ? { active: false, text: '', source: '' } : prev));
              }
            }
            if (sc.length) {
              const top = Math.max(...sc.map((s) => s.conviction_abs || 0));
              setConvictionHistory((h) => push(h, top));
            }
            break;
          }

          case 'chart_book_update': {
            const cd: ChartSeriesData | undefined = msg.chart_data;
            if (!cd || cd.product_id !== selectedRef.current) break;
            if (timeframeRef.current === '1m') setChartData(cd);
            else
              setChartData((prev) =>
                prev && prev.product_id === cd.product_id
                  ? { ...prev, snapshot: cd.snapshot, orderbook: cd.orderbook }
                  : prev
              );
            break;
          }

          case 'algo_event':
            if (msg.portfolio) {
              setPortfolio(msg.portfolio);
              const nowTs = Number(msg.server_ts || Date.now() / 1000);
              const initCap = Number(msg.portfolio.initial_capital || 10000);
              setEquityHistory((prev) => {
                const validPrev = prev.filter(
                  (e) => Math.abs(Number(e.total_equity) - initCap) <= initCap * 0.20
                );
                const lastTs = validPrev.length ? Number(validPrev[validPrev.length - 1].ts) : 0;
                if (nowTs - lastTs < 4) return validPrev;
                const pt = {
                  ts: nowTs,
                  total_equity: Number(msg.portfolio.total_equity),
                  cash_balance: Number(msg.portfolio.available_cash),
                  margin_used: Number(msg.portfolio.margin_used),
                  unrealized_pnl: Number(msg.portfolio.unrealized_pnl),
                  realized_pnl: Number(msg.portfolio.realized_pnl),
                  btc_price: validPrev.length ? Number(validPrev[validPrev.length - 1].btc_price) : 0,
                };
                return [...validPrev.slice(-600), pt];
              });
            }
            if (msg.trade) {
              setTrades((prev) => [msg.trade, ...prev].slice(0, 120));
              pulse('execute');
            }
            if (msg.event) {
              setActivity((prev) => [msg.event, ...prev].slice(0, 60));
              const lvl = String(msg.event.level || '');
              toast(
                msg.event.message,
                lvl === 'SUCCESS' ? 'up' : lvl === 'WARN' ? 'warn' : 'neutral'
              );
            }
            break;

          case 'agent_cycle':
            if (msg.report) {
              const r: AgentCycleReport = msg.report;
              setCycle(r);
              setCycles((prev) =>
                prev[0]?.cycle === r.cycle ? prev : [r, ...prev].slice(0, 300)
              );
              pulse('gate');
            }
            if (msg.stats) setAgentStats(msg.stats);
            break;

          case 'config_updated':
            setAlgoConfig(msg.algo_config);
            if (msg.portfolio) {
              setPortfolio(msg.portfolio);
              if (Array.isArray(msg.equity_history)) {
                setEquityHistory(msg.equity_history);
              } else {
                const initCap = Number(msg.portfolio.initial_capital || 10000);
                setEquityHistory((prev) =>
                  prev.filter((e) => Math.abs(Number(e.total_equity) - initCap) <= initCap * 0.20)
                );
              }
            }
            if (Array.isArray(msg.trades)) {
              setTrades(msg.trades);
            }
            break;

          case 'spark_eval_stream':
            if (msg.status === 'STARTED') {
              setEvalStream({
                active: true,
                text: '',
                source: msg.trigger_source,
                startedAt: Date.now(),
              });
              pulse('signal');
            } else if (msg.status === 'STREAMING') {
              evalTextRef.current = msg.text || '';
              setEvalStream((s) => ({ ...s, active: true, text: msg.text || '' }));
            } else if (msg.status === 'COMPLETED') {
              setLastEvalText(msg.text || evalTextRef.current);
              evalTextRef.current = '';
              setEvalStream({ active: false, text: '' });
              if (msg.decision) setDecisions((prev) => [msg.decision, ...prev].slice(0, 30));
              pulse('reason');
            }
            break;

          case 'spark_chat_stream':
            if (msg.status === 'STARTED') {
              setChatStream({ active: true, text: '', startedAt: Date.now() });
              if (msg.user_message) setChat((prev) => [...prev, msg.user_message]);
            } else if (msg.status === 'STREAMING') {
              setChatStream((s) => ({ ...s, active: true, text: msg.content || '' }));
            } else if (msg.status === 'COMPLETED') {
              setChatStream({ active: false, text: '' });
              if (msg.message) setChat((prev) => [...prev, msg.message].slice(-30));
            }
            break;
        }
      };

      ws.onclose = () => {
        setConnected(false);
        if (!disposed) reconnectTimer = setTimeout(connect, 2000);
      };
    };

    connect();
    return () => {
      disposed = true;
      if (reconnectTimer) clearTimeout(reconnectTimer);
      wsRef.current?.close();
    };
  }, [enabled, fetchChart, pulse, toast]);

  // --------------------------------------------------------------- actions
  const send = (payload: Record<string, unknown>) => {
    const ws = wsRef.current;
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify(payload));
      return true;
    }
    return false;
  };

  const selectProduct = useCallback(
    (productId: string) => {
      setSelectedProduct(productId);
      selectedRef.current = productId;
      setChartData((prev) => (prev && prev.product_id === productId ? prev : null));
      send({ type: 'select_product', product_id: productId });
      fetchChart(productId, timeframeRef.current);
    },
    [fetchChart]
  );

  const setTimeframe = useCallback(
    (tf: Timeframe) => {
      setTimeframeState(tf);
      timeframeRef.current = tf;
      fetchChart(selectedRef.current, tf);
    },
    [fetchChart]
  );

  const postJson = async (url: string, body?: unknown) => {
    const res = await fetch(url, {
      method: 'POST',
      headers: body ? { 'Content-Type': 'application/json' } : undefined,
      body: body ? JSON.stringify(body) : undefined,
    });
    const data = await res.json().catch(() => ({}));
    return { ok: res.ok, data };
  };

  const openOrder = useCallback(
    async (
      productId: string,
      side: 'LONG' | 'SHORT',
      opts: {
        notional_usd?: number;
        leverage?: number;
        stop_loss_pct?: number;
        take_profit_pct?: number;
        rationale?: string;
      } = {}
    ) => {
      try {
        const { ok, data } = await postJson('/api/orders/open', {
          product_id: productId,
          side,
          ...opts,
          rationale: opts.rationale || '',
        });
        if (!ok) {
          toast(`Order rejected — ${data.detail || 'unknown error'}`, 'down');
          return;
        }
        setPortfolio(data.portfolio);
        setTrades(data.trades);
      } catch (e: any) {
        toast(`Order failed — ${e.message}`, 'down');
      }
    },
    [toast]
  );

  const closePosition = useCallback(
    async (posId: string, cooldown = false) => {
      const { ok, data } = await postJson(`/api/orders/close/${posId}`, { cooldown });
      if (ok) {
        setPortfolio(data.portfolio);
        setTrades(data.trades);
        if (cooldown) toast('Position closed · 2h algo cooldown applied', 'neutral');
      }
    },
    [toast]
  );

  const scaleInPosition = useCallback(
    async (posId: string, contracts = 1) => {
      try {
        const { ok, data } = await postJson(`/api/orders/scale-in/${posId}`, { contracts });
        if (!ok) {
          toast(`Scale-in rejected — ${data.detail || 'unknown error'}`, 'down');
          return;
        }
        if (data.portfolio) setPortfolio(data.portfolio);
        if (Array.isArray(data.trades)) setTrades(data.trades);
        const p = data.position;
        if (p) {
          toast(
            `Added +${contracts}x on ${p.display_name} (Now ${p.contracts}x · Avg $${Number(p.entry_price).toFixed(4)})`,
            'up'
          );
        }
      } catch (e: any) {
        toast(`Scale-in failed — ${e.message}`, 'down');
      }
    },
    [toast]
  );

  const updatePositionBrackets = useCallback(
    async (
      posId: string,
      brackets: { stop_loss?: number; take_profit?: number; tp1_price?: number }
    ) => {
      try {
        const { ok, data } = await postJson(`/api/orders/brackets/${posId}`, brackets);
        if (!ok) {
          toast(`Bracket update failed — ${data.detail || 'unknown error'}`, 'down');
          return;
        }
        if (data.portfolio) setPortfolio(data.portfolio);
        const p = data.position;
        if (p) {
          toast(`Updated ${p.display_name} target/stop brackets`, 'up');
        }
      } catch (e: any) {
        toast(`Bracket update failed — ${e.message}`, 'down');
      }
    },
    [toast]
  );

  const cancelOrder = useCallback(
    async (orderId: string, cooldown = true) => {
      const { ok, data } = await postJson(`/api/orders/cancel/${orderId}`, { cooldown });
      if (ok && data.portfolio) {
        setPortfolio(data.portfolio);
        if (Array.isArray(data.trades)) setTrades(data.trades);
        toast(
          cooldown
            ? 'Pending order canceled · 2h algo cooldown applied'
            : 'Pending limit order canceled',
          'neutral'
        );
      }
    },
    [toast]
  );

  const reversePosition = useCallback(async (posId: string) => {
    const { ok, data } = await postJson(`/api/orders/reverse/${posId}`);
    if (ok) {
      setPortfolio(data.portfolio);
      setTrades(data.trades);
    }
  }, []);

  const flattenAll = useCallback(async () => {
    const { ok, data } = await postJson('/api/orders/flatten');
    if (ok) {
      setPortfolio(data.portfolio);
      setTrades(data.trades);
      toast(`Closed ${data.closed_count} positions`, 'neutral');
    }
  }, [toast]);

  const resetPortfolio = useCallback(async () => {
    const { ok, data } = await postJson('/api/portfolio/reset');
    if (ok) {
      setPortfolio(data.portfolio);
      setTrades([]);
      setEquityHistory([]);
      const cap = Number(data.portfolio?.initial_capital || 10000);
      toast(`Paper account reset to $${cap.toLocaleString()}`, 'neutral');
    }
  }, [toast]);

  const updateConfig = useCallback(async (patch: Record<string, unknown>) => {
    const { ok, data } = await postJson('/api/config', patch);
    if (ok) {
      setAlgoConfig(data.algo_config);
      if (data.portfolio) {
        setPortfolio(data.portfolio);
      }
      if (Array.isArray(data.equity_history)) {
        setEquityHistory(data.equity_history);
      }
      if (Array.isArray(data.trades)) {
        setTrades(data.trades);
      }
    }
  }, []);

  const triggerEval = useCallback(() => {
    if (!send({ type: 'trigger_spark_eval' })) postJson('/api/spark/evaluate');
  }, []);

  const sendChat = useCallback((prompt: string) => {
    if (!send({ type: 'spark_chat', prompt })) postJson('/api/spark/chat', { prompt });
  }, []);

  return {
    // state
    connected,
    scanner,
    regime,
    portfolio,
    trades,
    equityHistory,
    algoConfig,
    activity,
    spark,
    decisions,
    chat,
    processes,
    chartData,
    tape,
    cycle,
    cycles,
    agentStats,
    evalStream,
    lastEvalText,
    chatStream,
    tickDir,
    msgRate,
    msgRateHistory,
    convictionHistory,
    pulses,
    toasts,
    selectedProduct,
    timeframe,
    // actions
    selectProduct,
    setTimeframe,
    openOrder,
    closePosition,
    scaleInPosition,
    updatePositionBrackets,
    cancelOrder,
    reversePosition,
    flattenAll,
    resetPortfolio,
    updateConfig,
    triggerEval,
    sendChat,
    toast,
    dismissToast,
  };
}

export type Nexus = ReturnType<typeof useNexus>;
