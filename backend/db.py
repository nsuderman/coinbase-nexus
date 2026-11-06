"""SQLite WAL persistence layer for portfolio, positions, trades, and DGX Spark decisions."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from backend.config import DATA_DIR, settings

DB_PATH = DATA_DIR / "nexus_quant.db"
_lock = threading.RLock()


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    return conn


_conn = get_conn()


DEFAULT_CONFIG: dict[str, Any] = {
    "auto_pilot_enabled": True,
    "trading_mode": settings.trading_mode or "PAPER",
    "prefer_derivatives": True,
    "allow_spot": False,
    "max_open_positions": 3,
    "max_runner_bonus_slots": 1,
    "default_notional_usd": 2200.0,
    "default_leverage": 4.0,
    "max_leverage": 10.0,
    "stop_loss_pct": 1.65,
    "take_profit_pct": 2.48,
    "trailing_stop_pct": 1.45,
    "min_alpha_score": 55.0,
    "min_hold_sec": 1800,
    "symbol_cooldown_sec": 5400,
    "spark_gate_enabled": True,
    "spark_eval_interval_sec": 90,
    "spark_supervisor_interval_sec": 150,
    "spark_supervisor_grace_sec": 60,
    "strategies": {
        "VCP_MINERVINI": {
            "id": "VCP_MINERVINI",
            "name": "VCP Minervini (High-RVOL)",
            "description": "Enters progressive T1->T2->T3 Volatility Contraction Pattern breakouts with surging relative volume and multi-timeframe alignment.",
            "enabled": True,
            "weight": 0.40,
            "target_type": "PERP_FUTURE",
        },
        "SPARK_NEURAL_ALPHA": {
            "id": "SPARK_NEURAL_ALPHA",
            "name": "DGX Spark Neural Quant Co-Pilot",
            "description": "Autonomous regime classification & multi-factor synthesis powered by Qwen3.8-Flash-Next on NVIDIA GB10.",
            "enabled": True,
            "weight": 0.25,
            "target_type": "PERP_FUTURE",
        },
        "VOL_BREAKOUT_PERP": {
            "id": "VOL_BREAKOUT_PERP",
            "name": "Volatility Expansion & Momentum Perp",
            "description": "Enters LONG or SHORT on CDE Perpetual Futures when ATR volatility expands with aligned L2 Orderbook Imbalance & Tape Delta.",
            "enabled": True,
            "weight": 0.35,
            "target_type": "PERP_FUTURE",
        },
        "CHOP_RANGE_SCALP": {
            "id": "CHOP_RANGE_SCALP",
            "name": "Chop Range Scalp (Liq-Sweep)",
            "description": "Fallback range-scalp during CHOP (ER <= 0.26) when no VCP is active: trades 15m 12-bar liquidity-sweep wick reclaims & pure-chop RSI-3 snapbacks with a +0.30% fee-covering lock.",
            "enabled": False,
            "weight": 0.0,
            "target_type": "PERP_FUTURE",
        },
        "ZSCORE_STAT_ARB": {
            "id": "ZSCORE_STAT_ARB",
            "name": "Z-Score Statistical Mean Reversion",
            "description": "Shorts extreme +2.1σ Bollinger/VWAP extensions with RSI exhaustion; Longs -2.1σ capitulation flushes.",
            "enabled": False,
            "weight": 0.0,
            "target_type": "PERP_FUTURE",
        },
        "BASIS_FUNDING_CARRY": {
            "id": "BASIS_FUNDING_CARRY",
            "name": "Perp-Spot Basis & Funding Dislocation",
            "description": "Captures basis convergence and funding rate skew between Coinbase CDE Perpetuals and Spot Index.",
            "enabled": False,
            "weight": 0.0,
            "target_type": "PERP_FUTURE",
        },
    },
}


def init_db() -> None:
    with _lock:
        _conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS kv_store (
                key TEXT PRIMARY KEY,
                value_json TEXT NOT NULL,
                updated_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS positions (
                id TEXT PRIMARY KEY,
                product_id TEXT NOT NULL,
                display_name TEXT NOT NULL,
                contract_type TEXT NOT NULL, -- 'PERP_FUTURE' or 'SPOT'
                side TEXT NOT NULL,          -- 'LONG' or 'SHORT'
                contracts REAL NOT NULL,
                contract_size REAL NOT NULL,
                base_quantity REAL NOT NULL,
                leverage REAL NOT NULL,
                entry_price REAL NOT NULL,
                mark_price REAL NOT NULL,
                notional_usd REAL NOT NULL,
                margin_used_usd REAL NOT NULL,
                stop_loss REAL NOT NULL,
                take_profit REAL NOT NULL,
                high_watermark_price REAL NOT NULL,
                unrealized_pnl REAL NOT NULL DEFAULT 0.0,
                unrealized_pnl_pct REAL NOT NULL DEFAULT 0.0,
                strategy_id TEXT NOT NULL,
                alpha_score REAL NOT NULL DEFAULT 0.0,
                spark_conviction REAL NOT NULL DEFAULT 0.0,
                spark_rationale TEXT NOT NULL DEFAULT '',
                spark_evaluated_at REAL NOT NULL DEFAULT 0.0,
                opened_at REAL NOT NULL,
                updated_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS trades (
                id TEXT PRIMARY KEY,
                product_id TEXT NOT NULL,
                display_name TEXT NOT NULL,
                contract_type TEXT NOT NULL,
                action TEXT NOT NULL,       -- 'OPEN_LONG', 'OPEN_SHORT', 'CLOSE_LONG', 'CLOSE_SHORT'
                side TEXT NOT NULL,         -- 'BUY' or 'SELL'
                position_side TEXT NOT NULL,-- 'LONG' or 'SHORT'
                price REAL NOT NULL,
                base_quantity REAL NOT NULL,
                contracts REAL NOT NULL,
                notional_usd REAL NOT NULL,
                leverage REAL NOT NULL,
                fee_usd REAL NOT NULL,
                realized_pnl REAL NOT NULL DEFAULT 0.0,
                realized_pnl_pct REAL NOT NULL DEFAULT 0.0,
                strategy_id TEXT NOT NULL,
                alpha_score REAL NOT NULL DEFAULT 0.0,
                spark_conviction REAL NOT NULL DEFAULT 0.0,
                rationale TEXT NOT NULL DEFAULT '',
                venue TEXT NOT NULL DEFAULT 'PAPER_SIM',
                created_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS spark_decisions (
                id TEXT PRIMARY KEY,
                trigger_source TEXT NOT NULL,
                model TEXT NOT NULL,
                regime TEXT NOT NULL,
                product_id TEXT NOT NULL,
                action TEXT NOT NULL,       -- 'LONG', 'SHORT', 'CLOSE', 'HOLD'
                conviction REAL NOT NULL,
                recommended_leverage REAL NOT NULL,
                stop_loss_pct REAL NOT NULL,
                take_profit_pct REAL NOT NULL,
                thesis TEXT NOT NULL,
                risk_notes TEXT NOT NULL,
                quant_snapshot_json TEXT NOT NULL,
                prompt_tokens INTEGER NOT NULL DEFAULT 0,
                completion_tokens INTEGER NOT NULL DEFAULT 0,
                latency_ms INTEGER NOT NULL DEFAULT 0,
                executed INTEGER NOT NULL DEFAULT 0,
                created_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS equity_history (
                ts REAL PRIMARY KEY,
                total_equity REAL NOT NULL,
                cash_balance REAL NOT NULL,
                margin_used REAL NOT NULL,
                unrealized_pnl REAL NOT NULL,
                realized_pnl REAL NOT NULL,
                btc_price REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS trade_autopsies (
                trade_id TEXT PRIMARY KEY,
                product_id TEXT NOT NULL,
                side TEXT NOT NULL,
                realized_pnl REAL NOT NULL,
                realized_pnl_pct REAL NOT NULL,
                holding_sec REAL NOT NULL,
                grade TEXT NOT NULL,
                verdict TEXT NOT NULL,
                lessons TEXT NOT NULL,
                full_analysis_json TEXT NOT NULL,
                created_at REAL NOT NULL
            );

            -- One row per autonomous agent run (decision funnel + outcome)
            CREATE TABLE IF NOT EXISTS agent_cycles (
                cycle INTEGER PRIMARY KEY,
                ts REAL NOT NULL,
                kind TEXT NOT NULL,          -- trade | exit | idle | capacity | paused | error
                outcome TEXT NOT NULL,
                duration_ms REAL NOT NULL DEFAULT 0,
                interval_s REAL NOT NULL DEFAULT 0,
                executed INTEGER NOT NULL DEFAULT 0,
                exits INTEGER NOT NULL DEFAULT 0,
                report_json TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_agent_cycles_ts ON agent_cycles(ts);
            """
        )
        _conn.commit()

        # Initialize default portfolio & config if absent
        if get_kv("portfolio") is None:
            set_kv(
                "portfolio",
                {
                    "initial_capital": 50000.0,
                    "cash_balance": 50000.0,
                    "realized_pnl": 0.0,
                    "total_fees": 0.0,
                    "win_count": 0,
                    "loss_count": 0,
                    "peak_equity": 50000.0,
                    "max_drawdown_pct": 0.0,
                    "created_at": time.time(),
                },
            )
        if get_kv("algo_config") is None:
            set_kv("algo_config", DEFAULT_CONFIG)

        # Migration: ensure positions table has spark_evaluated_at
        try:
            _conn.execute("ALTER TABLE positions ADD COLUMN spark_evaluated_at REAL DEFAULT 0.0")
            _conn.commit()
        except Exception:
            pass

        # One-time migration: ensure historical CLOSE_* rows include their OPEN_* entry fee in realized_pnl
        if not get_kv("fee_accounting_v2"):
            _reconcile_portfolio_accounting_locked()
            set_kv("fee_accounting_v2", True)


def _reconcile_portfolio_accounting_locked() -> None:
    """Ensure every CLOSE_* trade's realized_pnl is net of both entry & exit fees and portfolio KV matches."""
    trades = [
        dict(r)
        for r in _conn.execute("SELECT * FROM trades ORDER BY created_at ASC").fetchall()
    ]
    positions = [dict(r) for r in _conn.execute("SELECT * FROM positions").fetchall()]

    # Match each CLOSE_* to the preceding OPEN_* for the same product_id to deduct its entry fee
    open_fee_queue: dict[str, list[float]] = {}
    for t in trades:
        pid = t["product_id"]
        if t["action"].startswith("OPEN_"):
            open_fee_queue.setdefault(pid, []).append(float(t["fee_usd"]))
        elif t["action"].startswith("CLOSE_"):
            q = open_fee_queue.get(pid) or []
            entry_fee = q.pop(0) if q else float(t["fee_usd"])
            new_pnl = round(float(t["realized_pnl"]) - entry_fee, 2)
            _conn.execute(
                "UPDATE trades SET realized_pnl = ? WHERE id = ?",
                (new_pnl, t["id"]),
            )
    _conn.commit()

    # Recompute portfolio summary KV from the canonical ledger + open positions
    trades = [
        dict(r)
        for r in _conn.execute("SELECT * FROM trades ORDER BY created_at ASC").fetchall()
    ]
    port = get_kv("portfolio") or {"initial_capital": 50000.0}
    initial_cap = float(port.get("initial_capital") or 50000.0)
    closed = [t for t in trades if t["action"].startswith("CLOSE_")]
    realized_pnl = round(sum(float(t["realized_pnl"]) for t in closed), 2)
    total_fees = round(sum(float(t["fee_usd"]) for t in trades), 2)
    wins = sum(1 for t in closed if float(t["realized_pnl"]) >= 0)
    losses = sum(1 for t in closed if float(t["realized_pnl"]) < 0)

    margin_used = round(sum(float(p["margin_used_usd"]) for p in positions), 2)
    open_entry_fees = round(
        sum(
            float(p["entry_price"])
            * float(p["base_quantity"])
            * (0.0004 if p["contract_type"] == "PERP_FUTURE" else 0.0006)
            for p in positions
        ),
        2,
    )
    cash_balance = round(initial_cap + realized_pnl - margin_used - open_entry_fees, 2)
    port.update(
        {
            "initial_capital": initial_cap,
            "cash_balance": cash_balance,
            "realized_pnl": realized_pnl,
            "total_fees": total_fees,
            "win_count": wins,
            "loss_count": losses,
        }
    )
    _conn.execute(
        """
        INSERT INTO kv_store (key, value_json, updated_at)
        VALUES ('portfolio', ?, ?)
        ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at
        """,
        (json.dumps(port), time.time()),
    )
    _conn.commit()


def get_kv(key: str, default: Any = None) -> Any:
    with _lock:
        row = _conn.execute(
            "SELECT value_json FROM kv_store WHERE key = ?", (key,)
        ).fetchone()
        if not row:
            return default
        try:
            return json.loads(row["value_json"])
        except Exception:
            return default


def set_kv(key: str, value: Any) -> None:
    with _lock:
        _conn.execute(
            """
            INSERT INTO kv_store (key, value_json, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value_json = excluded.value_json,
                updated_at = excluded.updated_at
            """,
            (key, json.dumps(value), time.time()),
        )
        _conn.commit()


def list_positions() -> list[dict[str, Any]]:
    with _lock:
        rows = _conn.execute(
            "SELECT * FROM positions ORDER BY opened_at DESC"
        ).fetchall()
        return [dict(r) for r in rows]


def upsert_position(pos: dict[str, Any]) -> None:
    pos.setdefault("spark_evaluated_at", 0.0)
    with _lock:
        _conn.execute(
            """
            INSERT INTO positions (
                id, product_id, display_name, contract_type, side,
                contracts, contract_size, base_quantity, leverage,
                entry_price, mark_price, notional_usd, margin_used_usd,
                stop_loss, take_profit, high_watermark_price,
                unrealized_pnl, unrealized_pnl_pct, strategy_id,
                alpha_score, spark_conviction, spark_rationale,
                spark_evaluated_at, opened_at, updated_at
            ) VALUES (
                :id, :product_id, :display_name, :contract_type, :side,
                :contracts, :contract_size, :base_quantity, :leverage,
                :entry_price, :mark_price, :notional_usd, :margin_used_usd,
                :stop_loss, :take_profit, :high_watermark_price,
                :unrealized_pnl, :unrealized_pnl_pct, :strategy_id,
                :alpha_score, :spark_conviction, :spark_rationale,
                :spark_evaluated_at, :opened_at, :updated_at
            )
            ON CONFLICT(id) DO UPDATE SET
                contracts = excluded.contracts,
                base_quantity = excluded.base_quantity,
                entry_price = excluded.entry_price,
                mark_price = excluded.mark_price,
                notional_usd = excluded.notional_usd,
                margin_used_usd = excluded.margin_used_usd,
                stop_loss = excluded.stop_loss,
                take_profit = excluded.take_profit,
                high_watermark_price = excluded.high_watermark_price,
                unrealized_pnl = excluded.unrealized_pnl,
                unrealized_pnl_pct = excluded.unrealized_pnl_pct,
                spark_conviction = excluded.spark_conviction,
                spark_rationale = excluded.spark_rationale,
                spark_evaluated_at = CASE WHEN excluded.spark_evaluated_at > 0 THEN excluded.spark_evaluated_at ELSE positions.spark_evaluated_at END,
                updated_at = excluded.updated_at
            """,
            pos,
        )
        _conn.commit()


def delete_position(pos_id: str) -> None:
    with _lock:
        _conn.execute("DELETE FROM positions WHERE id = ?", (pos_id,))
        _conn.commit()


def insert_trade(trade: dict[str, Any]) -> None:
    with _lock:
        _conn.execute(
            """
            INSERT INTO trades (
                id, product_id, display_name, contract_type, action,
                side, position_side, price, base_quantity, contracts,
                notional_usd, leverage, fee_usd, realized_pnl,
                realized_pnl_pct, strategy_id, alpha_score,
                spark_conviction, rationale, venue, created_at
            ) VALUES (
                :id, :product_id, :display_name, :contract_type, :action,
                :side, :position_side, :price, :base_quantity, :contracts,
                :notional_usd, :leverage, :fee_usd, :realized_pnl,
                :realized_pnl_pct, :strategy_id, :alpha_score,
                :spark_conviction, :rationale, :venue, :created_at
            )
            """,
            trade,
        )
        _conn.commit()


def _active_venue() -> str:
    cfg = get_kv("algo_config") or DEFAULT_CONFIG
    return "COINBASE_LIVE" if str(cfg.get("trading_mode") or "PAPER").upper() == "LIVE" else "PAPER_SIM"


def list_trades(limit: int = 80) -> list[dict[str, Any]]:
    venue = _active_venue()
    with _lock:
        rows = _conn.execute(
            "SELECT * FROM trades WHERE venue = ? ORDER BY created_at DESC LIMIT ?",
            (venue, limit),
        ).fetchall()
        return [dict(r) for r in rows]


def insert_spark_decision(dec: dict[str, Any]) -> None:
    with _lock:
        _conn.execute(
            """
            INSERT INTO spark_decisions (
                id, trigger_source, model, regime, product_id, action,
                conviction, recommended_leverage, stop_loss_pct, take_profit_pct,
                thesis, risk_notes, quant_snapshot_json, prompt_tokens,
                completion_tokens, latency_ms, executed, created_at
            ) VALUES (
                :id, :trigger_source, :model, :regime, :product_id, :action,
                :conviction, :recommended_leverage, :stop_loss_pct, :take_profit_pct,
                :thesis, :risk_notes, :quant_snapshot_json, :prompt_tokens,
                :completion_tokens, :latency_ms, :executed, :created_at
            )
            """,
            dec,
        )
        _conn.commit()


def list_spark_decisions(limit: int = 30) -> list[dict[str, Any]]:
    with _lock:
        rows = _conn.execute(
            "SELECT * FROM spark_decisions ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["quant_snapshot"] = json.loads(d.pop("quant_snapshot_json", "{}"))
            except Exception:
                d["quant_snapshot"] = {}
            out.append(d)
        return out


_eq_insert_counter = 0


def record_equity_snapshot(
    total_equity: float,
    cash_balance: float,
    margin_used: float,
    unrealized_pnl: float,
    realized_pnl: float,
    btc_price: float,
) -> None:
    global _eq_insert_counter
    now = time.time()
    _eq_insert_counter += 1
    with _lock:
        _conn.execute(
            """
            INSERT OR REPLACE INTO equity_history (
                ts, total_equity, cash_balance, margin_used,
                unrealized_pnl, realized_pnl, btc_price
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                now,
                round(total_equity, 2),
                round(cash_balance, 2),
                round(margin_used, 2),
                round(unrealized_pnl, 2),
                round(realized_pnl, 2),
                round(btc_price, 2),
            ),
        )
        # Keep up to 150,000 points (~7+ days at 4s intervals), pruning every 250 inserts
        if _eq_insert_counter % 250 == 0:
            _conn.execute(
                """
                DELETE FROM equity_history
                WHERE ts NOT IN (
                    SELECT ts FROM equity_history ORDER BY ts DESC LIMIT 150000
                )
                """
            )
        _conn.commit()


def shift_live_equity_history_for_deposit(prev_init: float, new_init: float) -> None:
    """Normalize prior live equity snapshots when a cash deposit/withdrawal changes initial_capital."""
    delta = round(new_init - prev_init, 2)
    if abs(delta) < 50.0 or prev_init <= 0:
        return
    low_b = prev_init * 0.75
    high_b = prev_init * 1.25
    with _lock:
        _conn.execute(
            """
            UPDATE equity_history
            SET total_equity = ROUND(total_equity + ?, 2),
                cash_balance = ROUND(cash_balance + ?, 2)
            WHERE total_equity BETWEEN ? AND ?
            """,
            (delta, delta, low_b, high_b),
        )
        _conn.commit()


def get_equity_history(
    limit: int = 360, window_sec: float | None = None
) -> list[dict[str, Any]]:
    now = time.time()
    with _lock:
        if window_sec is not None and window_sec > 0:
            cutoff = now - window_sec
            rows = _conn.execute(
                "SELECT * FROM equity_history WHERE ts >= ? ORDER BY ts ASC",
                (cutoff,),
            ).fetchall()
        else:
            cutoff = 0.0
            rows = _conn.execute(
                "SELECT * FROM equity_history ORDER BY ts ASC"
            ).fetchall()

        port_row = _conn.execute(
            "SELECT value_json FROM kv_store WHERE key = 'portfolio'"
        ).fetchone()
        init_cap = 10000.0
        if port_row:
            try:
                init_cap = float(
                    json.loads(port_row["value_json"]).get("initial_capital")
                    or 10000.0
                )
            except Exception:
                pass

        pts: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            rpnl = float(d.get("realized_pnl") or 0.0)
            upnl = float(d.get("unrealized_pnl") or 0.0)
            if abs(rpnl + upnl) <= (init_cap * 0.35):
                d["total_equity"] = round(init_cap + rpnl + upnl, 2)
                pts.append(d)

        # If the old 1500-point cap trimmed the beginning of the current session,
        # anchor the start of the session at initial_capital just before the first trade.
        venue = _active_venue()
        first_trade_row = _conn.execute(
            "SELECT MIN(created_at) AS min_t FROM trades WHERE venue = ?",
            (venue,),
        ).fetchone()
        min_trade_ts = float(first_trade_row["min_t"] or 0.0) if first_trade_row else 0.0
        if min_trade_ts > 0:
            anchor_ts = min_trade_ts - 60.0
            if (window_sec is None or anchor_ts >= cutoff) and (
                not pts or float(pts[0]["ts"]) > min_trade_ts
            ):
                pts.insert(
                    0,
                    {
                        "ts": anchor_ts,
                        "total_equity": round(init_cap, 2),
                        "cash_balance": round(init_cap, 2),
                        "margin_used": 0.0,
                        "unrealized_pnl": 0.0,
                        "realized_pnl": 0.0,
                        "btc_price": float(pts[0]["btc_price"]) if pts else 77800.0,
                    },
                )

        if len(pts) <= limit or limit <= 4:
            return pts

        # Downsample evenly while always keeping the first point, last point, and local extrema
        step = len(pts) / float(limit)
        sampled: list[dict[str, Any]] = [pts[0]]
        for i in range(1, limit - 1):
            idx = min(len(pts) - 2, int(i * step))
            if pts[idx]["ts"] != sampled[-1]["ts"]:
                sampled.append(pts[idx])
        if pts[-1]["ts"] != sampled[-1]["ts"]:
            sampled.append(pts[-1])
        return sampled


def insert_agent_cycle(report: dict[str, Any]) -> None:
    """Persist one autonomous run; keeps the most recent 20k runs (~36h at 6.5s)."""
    with _lock:
        _conn.execute(
            """
            INSERT OR REPLACE INTO agent_cycles (
                cycle, ts, kind, outcome, duration_ms, interval_s, executed, exits, report_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(report["cycle"]),
                float(report["ts"]),
                str(report.get("kind", "idle")),
                str(report.get("outcome", "")),
                float(report.get("duration_ms", 0.0)),
                float(report.get("interval_s", 0.0)),
                int(report.get("executed", 0)),
                int(report.get("exits", 0)),
                json.dumps(report),
            ),
        )
        if int(report["cycle"]) % 500 == 0:
            _conn.execute(
                "DELETE FROM agent_cycles WHERE cycle <= ?", (int(report["cycle"]) - 20000,)
            )
        _conn.commit()


def list_agent_cycles(limit: int = 120) -> list[dict[str, Any]]:
    """Most recent agent runs, newest first."""
    with _lock:
        rows = _conn.execute(
            "SELECT report_json FROM agent_cycles ORDER BY cycle DESC LIMIT ?", (limit,)
        ).fetchall()
        out = []
        for r in rows:
            try:
                out.append(json.loads(r["report_json"]))
            except Exception:
                continue
        return out


def max_agent_cycle() -> int:
    with _lock:
        row = _conn.execute("SELECT MAX(cycle) AS m FROM agent_cycles").fetchone()
        return int(row["m"] or 0)


def agent_cycle_stats() -> dict[str, Any]:
    """Cadence & activity totals over the last hour / day."""
    now = time.time()
    with _lock:
        hour = _conn.execute(
            """
            SELECT COUNT(*) AS runs, AVG(interval_s) AS avg_interval,
                   AVG(duration_ms) AS avg_duration, SUM(executed) AS entries,
                   SUM(exits) AS exits
            FROM agent_cycles WHERE ts > ? AND interval_s > 0
            """,
            (now - 3600,),
        ).fetchone()
        day = _conn.execute(
            "SELECT COUNT(*) AS runs FROM agent_cycles WHERE ts > ?", (now - 86400,)
        ).fetchone()
        trades_1h = _conn.execute(
            "SELECT COUNT(*) AS n FROM trades WHERE action LIKE 'OPEN%' AND created_at > ?",
            (now - 3600,),
        ).fetchone()
        trades_24h = _conn.execute(
            "SELECT COUNT(*) AS n FROM trades WHERE action LIKE 'OPEN%' AND created_at > ?",
            (now - 86400,),
        ).fetchone()
        closes_24h = _conn.execute(
            "SELECT COUNT(*) AS n FROM trades WHERE action LIKE 'CLOSE%' AND created_at > ?",
            (now - 86400,),
        ).fetchone()
        last_trade = _conn.execute("SELECT MAX(created_at) AS t FROM trades").fetchone()
        return {
            "runs_1h": int(hour["runs"] or 0),
            "runs_24h": int(day["runs"] or 0),
            "avg_interval_s": round(float(hour["avg_interval"] or 0.0), 2),
            "avg_duration_ms": round(float(hour["avg_duration"] or 0.0), 1),
            "entries_1h": int(trades_1h["n"] or 0),
            "entries_24h": int(trades_24h["n"] or 0),
            "closes_24h": int(closes_24h["n"] or 0),
            "last_trade_ts": float(last_trade["t"] or 0.0),
        }


def get_performance_analytics() -> dict[str, Any]:
    """Compute comprehensive SQLite trade performance analytics across strategies and instruments."""
    venue = _active_venue()
    with _lock:
        all_trades = [
            dict(r)
            for r in _conn.execute(
                "SELECT * FROM trades WHERE venue = ? ORDER BY created_at DESC",
                (venue,),
            ).fetchall()
        ]
        open_trades = [t for t in all_trades if t["action"].startswith("OPEN_")]
        closed_trades = [t for t in all_trades if t["action"].startswith("CLOSE_")]

        entry_fees_usd = round(sum(float(t["fee_usd"]) for t in open_trades), 2)
        exit_fees_usd = round(sum(float(t["fee_usd"]) for t in closed_trades), 2)
        total_fees_usd = round(entry_fees_usd + exit_fees_usd, 2)

        gross_profit = sum(
            float(t["realized_pnl"]) for t in closed_trades if float(t["realized_pnl"]) > 0
        )
        gross_loss = abs(
            sum(
                float(t["realized_pnl"])
                for t in closed_trades
                if float(t["realized_pnl"]) < 0
            )
        )
        wins = [t for t in closed_trades if float(t["realized_pnl"]) >= 0]
        losses = [t for t in closed_trades if float(t["realized_pnl"]) < 0]

        avg_win = (gross_profit / len(wins)) if wins else 0.0
        avg_loss = -(gross_loss / len(losses)) if losses else 0.0
        profit_factor = (
            round(gross_profit / gross_loss, 2)
            if gross_loss > 0
            else (99.9 if gross_profit > 0 else 0.0)
        )
        expectancy = (
            round((gross_profit - gross_loss) / len(closed_trades), 2)
            if closed_trades
            else 0.0
        )
        avg_fee_per_fill = (
            round(total_fees_usd / len(all_trades), 2) if all_trades else 0.0
        )

        open_pos_rows = [
            dict(r) for r in _conn.execute("SELECT * FROM positions").fetchall()
        ]

        # Breakdown by strategy (with gross_pnl, fees_usd, net_pnl, unrealized_pnl, total_pnl)
        by_strategy: dict[str, dict[str, Any]] = {}
        for t in all_trades:
            sid = t["strategy_id"]
            st = by_strategy.setdefault(
                sid,
                {
                    "strategy_id": sid,
                    "entries": 0,
                    "closed": 0,
                    "wins": 0,
                    "losses": 0,
                    "gross_pnl": 0.0,
                    "net_pnl": 0.0,
                    "unrealized_pnl": 0.0,
                    "fees_usd": 0.0,
                },
            )
            fee = float(t["fee_usd"])
            st["fees_usd"] = round(st["fees_usd"] + fee, 2)
            if t["action"].startswith("OPEN_"):
                st["entries"] += 1
            elif t["action"].startswith("CLOSE_"):
                st["closed"] += 1
                pnl = float(t["realized_pnl"])
                st["net_pnl"] = round(st["net_pnl"] + pnl, 2)
                if pnl >= 0:
                    st["wins"] += 1
                else:
                    st["losses"] += 1
        for p in open_pos_rows:
            sid = p.get("strategy_id") or "VOL_BREAKOUT_PERP"
            st = by_strategy.setdefault(
                sid,
                {
                    "strategy_id": sid,
                    "entries": 1,
                    "closed": 0,
                    "wins": 0,
                    "losses": 0,
                    "gross_pnl": 0.0,
                    "net_pnl": 0.0,
                    "unrealized_pnl": 0.0,
                    "fees_usd": 0.0,
                },
            )
            st["unrealized_pnl"] = round(
                st["unrealized_pnl"] + float(p.get("unrealized_pnl") or 0.0), 2
            )
        for st in by_strategy.values():
            st["realized_pnl"] = st["net_pnl"]
            st["net_pnl"] = round(st["realized_pnl"] + st["unrealized_pnl"], 2)
            st["gross_pnl"] = round(st["net_pnl"] + st["fees_usd"], 2)

        # Breakdown by coin / instrument (with gross_pnl, fees_usd, realized_pnl, unrealized_pnl, net_pnl)
        by_product: dict[str, dict[str, Any]] = {}
        for t in all_trades:
            pid = t["product_id"]
            pr = by_product.setdefault(
                pid,
                {
                    "product_id": pid,
                    "display_name": t["display_name"],
                    "trades": 0,
                    "closed": 0,
                    "wins": 0,
                    "gross_pnl": 0.0,
                    "net_pnl": 0.0,
                    "unrealized_pnl": 0.0,
                    "fees_usd": 0.0,
                },
            )
            pr["trades"] += 1
            pr["fees_usd"] = round(pr["fees_usd"] + float(t["fee_usd"]), 2)
            if t["action"].startswith("CLOSE_"):
                pr["closed"] += 1
                pnl = float(t["realized_pnl"])
                pr["net_pnl"] = round(pr["net_pnl"] + pnl, 2)
                if pnl >= 0:
                    pr["wins"] += 1
        for p in open_pos_rows:
            pid = p["product_id"]
            pr = by_product.setdefault(
                pid,
                {
                    "product_id": pid,
                    "display_name": p["display_name"],
                    "trades": 1,
                    "closed": 0,
                    "wins": 0,
                    "gross_pnl": 0.0,
                    "net_pnl": 0.0,
                    "unrealized_pnl": 0.0,
                    "fees_usd": 0.0,
                },
            )
            pr["unrealized_pnl"] = round(
                pr["unrealized_pnl"] + float(p.get("unrealized_pnl") or 0.0), 2
            )
        for pr in by_product.values():
            pr["realized_pnl"] = pr["net_pnl"]
            pr["net_pnl"] = round(pr["realized_pnl"] + pr["unrealized_pnl"], 2)
            pr["gross_pnl"] = round(pr["net_pnl"] + pr["fees_usd"], 2)

        return {
            "db_path": str(DB_PATH),
            "total_executions": len(all_trades),
            "open_trades_count": len(open_trades),
            "closed_trades_count": len(closed_trades),
            "entry_fees_usd": entry_fees_usd,
            "exit_fees_usd": exit_fees_usd,
            "total_fees_usd": total_fees_usd,
            "avg_fee_per_fill_usd": avg_fee_per_fill,
            "gross_profit_usd": round(gross_profit, 2),
            "gross_loss_usd": round(gross_loss, 2),
            "avg_win_usd": round(avg_win, 2),
            "avg_loss_usd": round(avg_loss, 2),
            "profit_factor": profit_factor,
            "expectancy_usd": expectancy,
            "by_strategy": list(by_strategy.values()),
            "by_product": sorted(
                by_product.values(), key=lambda x: x["net_pnl"], reverse=True
            ),
        }


CHAMPIONS_CUP_START_TS = 1793750400.0  # Nov 4, 2026 00:00:00 UTC (Nov 3, 2026 6:00 PM CT)
CHAMPIONS_CUP_END_TS = 1795593599.0    # Nov 25, 2026 07:59:59 UTC


def snap_champions_cup_baseline(equity: float) -> dict[str, Any]:
    """Manually or automatically lock the Champions Cup starting equity baseline."""
    now = time.time()
    state = get_kv("champions_cup_state") or {}
    state["manual_baseline_equity"] = round(float(equity), 2)
    state["manual_locked_at"] = now
    if now >= CHAMPIONS_CUP_START_TS:
        state["official_starting_equity"] = round(float(equity), 2)
        state["official_locked_at"] = now
        state["official_baseline_locked"] = True
    set_kv("champions_cup_state", state)
    return state


def get_champions_cup_telemetry(
    total_equity: float,
    initial_cap: float,
    open_cde_notional: float = 0.0,
    realized_pnl: float | None = None,
) -> dict[str, Any]:
    """Compute real-time Coinbase Champions Cup telemetry for SupersonicTiger (strictly Realized PnL)."""
    now = time.time()
    state = get_kv("champions_cup_state") or {}

    if (
        now >= CHAMPIONS_CUP_START_TS
        and not state.get("official_baseline_locked")
        and initial_cap > 100.0
    ):
        state["official_starting_equity"] = round(float(initial_cap), 2)
        state["official_locked_at"] = now
        state["official_baseline_locked"] = True
        set_kv("champions_cup_state", state)

    if now < CHAMPIONS_CUP_START_TS:
        status = "PRE_START"
    elif now <= CHAMPIONS_CUP_END_TS:
        status = "ACTIVE"
    else:
        status = "COMPLETED"

    baseline_eq = round(
        float(
            state.get("manual_baseline_equity")
            or state.get("official_starting_equity")
            or initial_cap
            or 3396.61
        ),
        2,
    )
    if realized_pnl is not None:
        net_pnl_usd = round(float(realized_pnl), 2)
    else:
        net_pnl_usd = round(float(total_equity) - baseline_eq, 2)
    realized_equity = round(baseline_eq + net_pnl_usd, 2)
    return_pct = round((net_pnl_usd / baseline_eq) * 100.0, 2) if baseline_eq > 0 else 0.0
    rank_notional = int(state.get("rank_notional") or 1784)
    rank_pct = int(state.get("rank_pct") or 1588)

    venue = _active_venue()
    with _lock:
        rows = _conn.execute(
            """
            SELECT product_id, contract_type, notional_usd, fee_usd, realized_pnl, action, created_at
            FROM trades
            WHERE venue = ?
            """,
            (venue,),
        ).fetchall()

    cde_rows_all = [
        r for r in rows
        if r["contract_type"] == "PERP_FUTURE" or str(r["product_id"]).endswith("-CDE")
    ]
    cde_rows_official = [
        r for r in cde_rows_all
        if float(r["created_at"] or 0.0) >= CHAMPIONS_CUP_START_TS
    ]

    warmup_vol = round(sum(float(r["notional_usd"] or 0.0) for r in cde_rows_all), 2)
    official_vol = round(sum(float(r["notional_usd"] or 0.0) for r in cde_rows_official), 2)

    active_vol = official_vol if status != "PRE_START" else warmup_vol
    active_trades = len(cde_rows_official) if status != "PRE_START" else len(cde_rows_all)

    # Volume milestone tiers ($50k, $100k, $250k, $500k, $1M)
    milestones = [50000.0, 100000.0, 250000.0, 500000.0, 1000000.0, 2500000.0]
    next_milestone = next((m for m in milestones if active_vol < m), milestones[-1])
    milestone_progress_pct = round(min(100.0, (active_vol / next_milestone) * 100.0), 1)

    return {
        "handle": "SupersonicTiger",
        "competition_name": "Coinbase Champions Cup",
        "status": status,
        "start_ts": CHAMPIONS_CUP_START_TS,
        "end_ts": CHAMPIONS_CUP_END_TS,
        "seconds_to_start": max(0, int(CHAMPIONS_CUP_START_TS - now)),
        "seconds_remaining": max(0, int(CHAMPIONS_CUP_END_TS - max(now, CHAMPIONS_CUP_START_TS))),
        "starting_equity": round(baseline_eq, 2),
        "official_baseline_locked": bool(state.get("official_baseline_locked")),
        "current_equity": realized_equity,
        "net_pnl_usd": net_pnl_usd,
        "return_pct": return_pct,
        "rank_notional": rank_notional,
        "rank_pct": rank_pct,
        "qualifying_volume_usd": active_vol,
        "qualifying_trades_count": active_trades,
        "warmup_volume_usd": warmup_vol,
        "warmup_trades_count": len(cde_rows_all),
        "official_volume_usd": official_vol,
        "official_trades_count": len(cde_rows_official),
        "open_cde_notional_usd": round(float(open_cde_notional), 2),
        "qualifying_only_mode": True,
        "next_volume_milestone_usd": next_milestone,
        "milestone_progress_pct": milestone_progress_pct,
    }


def reset_paper_account(initial_capital: float = 10000.0) -> dict[str, Any]:
    """Wipe open positions, trade ledger, equity history, and agent cycles for a clean paper start."""
    now = time.time()
    fresh_portfolio = {
        "initial_capital": round(float(initial_capital), 2),
        "cash_balance": round(float(initial_capital), 2),
        "realized_pnl": 0.0,
        "total_fees": 0.0,
        "win_count": 0,
        "loss_count": 0,
        "peak_equity": round(float(initial_capital), 2),
        "max_drawdown_pct": 0.0,
        "created_at": now,
    }
    with _lock:
        _conn.execute("DELETE FROM positions")
        _conn.execute("DELETE FROM trades")
        _conn.execute("DELETE FROM equity_history")
        _conn.execute("DELETE FROM agent_cycles")
        _conn.execute("DELETE FROM kv_store WHERE key IN ('tp1_banked_ids', 'trimmed_loser_ids', 'scaled_in_ids', 'last_squeeze_ts_by_side')")
        _conn.execute("UPDATE spark_decisions SET executed = 1")
        _conn.execute(
            """
            INSERT INTO kv_store (key, value_json, updated_at)
            VALUES ('portfolio', ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value_json = excluded.value_json,
                updated_at = excluded.updated_at
            """,
            (json.dumps(fresh_portfolio), now),
        )
        _conn.commit()
    return fresh_portfolio


def insert_trade_autopsy(autopsy: dict[str, Any]) -> None:
    with _lock:
        _conn.execute(
            """
            INSERT OR REPLACE INTO trade_autopsies (
                trade_id, product_id, side, realized_pnl, realized_pnl_pct,
                holding_sec, grade, verdict, lessons, full_analysis_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                autopsy["trade_id"],
                autopsy["product_id"],
                autopsy["side"],
                float(autopsy.get("realized_pnl") or 0.0),
                float(autopsy.get("realized_pnl_pct") or 0.0),
                float(autopsy.get("holding_sec") or 0.0),
                str(autopsy.get("grade") or "B"),
                str(autopsy.get("verdict") or "NEUTRAL"),
                str(autopsy.get("lessons") or ""),
                json.dumps(autopsy),
                float(autopsy.get("created_at") or time.time()),
            ),
        )
        _conn.commit()


def get_recent_autopsies(limit: int = 10) -> list[dict[str, Any]]:
    with _lock:
        cursor = _conn.execute(
            "SELECT full_analysis_json FROM trade_autopsies ORDER BY created_at DESC LIMIT ?",
            (limit,),
        )
        rows = cursor.fetchall()
        return [json.loads(r[0]) for r in rows if r[0]]


def get_desk_recent_form(limit: int = 8) -> dict[str, Any]:
    """Calculate the desk recent form over the last N closed trades."""
    with _lock:
        cursor = _conn.execute(
            "SELECT realized_pnl, realized_pnl_pct, created_at FROM trades WHERE action LIKE 'CLOSE_%' ORDER BY created_at DESC LIMIT ?",
            (limit,),
        )
        rows = cursor.fetchall()

    if not rows:
        return {"mode": "NORMAL", "consecutive_losses": 0, "win_rate_pct": 50.0, "recent_pnl": 0.0, "sample_size": 0}

    pnls = [float(r[0] or 0.0) for r in rows]
    wins = sum(1 for p in pnls if p > 0)
    win_rate = (wins / len(pnls) * 100.0) if pnls else 50.0

    consecutive_losses = 0
    for p in pnls:
        if p <= 0:
            consecutive_losses += 1
        else:
            break

    if consecutive_losses >= 2 or win_rate < 35.0:
        mode = "CAUTIOUS"
    elif win_rate >= 65.0 and len(pnls) >= 4:
        mode = "GOOD_RUN"
    else:
        mode = "NORMAL"

    return {
        "mode": mode,
        "consecutive_losses": consecutive_losses,
        "win_rate_pct": round(win_rate, 1),
        "recent_pnl": round(sum(pnls), 2),
        "sample_size": len(pnls),
    }


init_db()
