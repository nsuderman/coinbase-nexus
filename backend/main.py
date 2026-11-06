"""FastAPI Main Server, WebSocket Multiplexer, and Background Daemon Orchestrator."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

from backend.algo_trader import algo_trader
from backend.auth import (
    SESSION_COOKIE,
    AuthenticatedUser,
    get_current_user,
    router as auth_router,
    verify_session_jwt,
)
from backend.coinbase_client import INSTRUMENT_MAP, market_hub
from backend.config import settings
from backend.db import (
    DEFAULT_CONFIG,
    agent_cycle_stats,
    get_desk_recent_form,
    get_equity_history,
    get_kv,
    init_db,
    list_agent_cycles,
    list_positions,
    list_spark_decisions,
    list_trades,
    set_kv,
    snap_champions_cup_baseline,
    upsert_position,
)
from backend.quant_engine import quant_engine
from backend.spark_service import spark_service
from backend.telegram_alerts import notify_gatekeeper_veto, notify_supervisor_action

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("nexus_quant")


class WebSocketManager:
    """Manages authenticated real-time WebSocket connections and per-client chart subscriptions."""

    def __init__(self) -> None:
        self.clients: dict[WebSocket, str] = {}  # ws -> selected_product_id
        self._last_tick_broadcast: dict[str, float] = {}

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self.clients[ws] = "BIP-20DEC30-CDE"

    def disconnect(self, ws: WebSocket) -> None:
        self.clients.pop(ws, None)

    def set_selected_product(self, ws: WebSocket, product_id: str) -> None:
        if product_id in INSTRUMENT_MAP:
            self.clients[ws] = product_id

    async def broadcast(self, message: dict[str, Any]) -> None:
        if not self.clients:
            return
        raw = json.dumps(message)
        stale: list[WebSocket] = []
        for ws in list(self.clients.keys()):
            try:
                await ws.send_text(raw)
            except Exception:
                stale.append(ws)
        for ws in stale:
            self.disconnect(ws)

    async def send_to(self, ws: WebSocket, message: dict[str, Any]) -> None:
        try:
            await ws.send_text(json.dumps(message))
        except Exception:
            self.disconnect(ws)


ws_manager = WebSocketManager()


def get_backend_processes_status() -> list[dict[str, Any]]:
    now = time.time()
    ws_age = round(max(0.0, now - market_hub.ws_last_msg_ts), 2) if market_hub.ws_last_msg_ts else 99.0
    quant_age = round(max(0.0, now - quant_engine.last_compute_ts), 2) if quant_engine.last_compute_ts else 0.0
    algo_age = round(max(0.0, now - algo_trader.last_algo_cycle_ts), 2)
    risk_age = round(max(0.0, now - algo_trader.last_risk_check_ts), 2)

    return [
        {
            "id": "coinbase_ws_ingest",
            "name": "Coinbase WS Feed Ingest",
            "status": "ONLINE" if market_hub.ws_connected and ws_age < 15 else "RECONNECTING",
            "metric_primary": f"{market_hub.ws_msgs_per_sec:.1f} msg/s",
            "metric_secondary": f"{len(INSTRUMENT_MAP)} streams • {market_hub.ws_msg_count:,} msgs",
            "latency_ms": round(market_hub.ws_latency_ms, 1),
            "heartbeat_age_s": ws_age,
            "detail": "wss://advanced-trade-ws.coinbase.com (Spot + CDE Perps)",
        },
        {
            "id": "quant_feature_engine",
            "name": "Quant Volatility & Alpha Matrix",
            "status": "ONLINE",
            "metric_primary": f"{quant_engine.compute_duration_ms:.2f} ms/cycle",
            "metric_secondary": f"Cycle #{quant_engine.compute_count:,} • 6-Factor Z/OBI/RV",
            "latency_ms": quant_engine.compute_duration_ms,
            "heartbeat_age_s": quant_age,
            "detail": quant_engine.market_regime_summary.get("global_regime", "ACTIVE"),
        },
        {
            "id": "dgx_spark_neural_core",
            "name": "DGX Spark Neural Co-Pilot",
            "status": spark_service.telemetry.get("status", "ONLINE"),
            "metric_primary": f"{spark_service.telemetry.get('tokens_per_sec', 44.5):.1f} tok/s",
            "metric_secondary": f"{spark_service.telemetry.get('gpu_name', 'NVIDIA GB10')} • {spark_service.telemetry.get('gpu_temp_c', 42):.0f}°C",
            "latency_ms": spark_service.telemetry.get("last_latency_ms", 920),
            "heartbeat_age_s": round(max(0.0, now - spark_service.telemetry.get("updated_at", now)), 1),
            "detail": f"Model: {settings.spark_model} ({settings.spark_ssh_host}:8443)",
        },
        {
            "id": "algo_execution_engine",
            "name": "Autonomous Algo Order Router",
            "status": "ACTIVE" if algo_trader.config.get("auto_pilot_enabled", True) else "PAUSED",
            "metric_primary": f"Mode: {algo_trader.config.get('trading_mode', 'PAPER')}",
            "metric_secondary": f"Cycle #{algo_trader.algo_cycle_count:,} • {len(list_positions())}/{(algo_trader.last_cycle_report or {}).get('max_positions') or algo_trader.config.get('max_open_positions', 5)} Pos",
            "latency_ms": float((algo_trader.last_cycle_report or {}).get("duration_ms") or 2.8),
            "heartbeat_age_s": algo_age,
            "detail": "Long/Short CDE Perpetuals + Spot Execution",
        },
        {
            "id": "risk_guardian_daemon",
            "name": "Sub-Second Risk & Bracket Guardian",
            "status": "ARMED",
            "metric_primary": f"{algo_trader.risk_checks_count:,} ticks",
            "metric_secondary": f"SL {algo_trader.config.get('stop_loss_pct', 1.35)}% / TP {algo_trader.config.get('take_profit_pct', 2.85)}%",
            "latency_ms": 0.4,
            "heartbeat_age_s": risk_age,
            "detail": "Real-time Stop-Loss, Take-Profit & Trailing Ratchet",
        },
    ]


def build_full_state_payload(selected_product: str = "BIP-20DEC30-CDE") -> dict[str, Any]:
    scanner = quant_engine.compute_all()
    return {
        "type": "initial_state",
        "scanner": scanner,
        "regime_summary": quant_engine.market_regime_summary,
        "portfolio": algo_trader.get_portfolio_summary(),
        "trades": list_trades(60),
        "equity_history": get_equity_history(500),
        "algo_config": algo_trader.config,
        "activity_log": list(algo_trader.activity_log)[:50],
        "spark_telemetry": spark_service.telemetry,
        "spark_decisions": list_spark_decisions(20),
        "spark_chat_history": spark_service.chat_history[-25:],
        "backend_processes": get_backend_processes_status(),
        "chart_data": quant_engine.get_chart_series(selected_product),
        "recent_market_trades": list(market_hub.recent_trades)[:35],
        "agent_cycle": algo_trader.last_cycle_report,
        "agent_cycles": list_agent_cycles(120),
        "agent_stats": agent_cycle_stats(),
        "server_ts": time.time(),
    }


async def _on_coinbase_tick(product_id: str, ticker: dict[str, Any]) -> None:
    await algo_trader.on_price_tick(product_id, ticker)
    now = time.time()
    # Throttle per-instrument WS broadcast to max ~8/sec per symbol to keep browser smooth
    if now - ws_manager._last_tick_broadcast.get(product_id, 0.0) >= 0.12:
        ws_manager._last_tick_broadcast[product_id] = now
        await ws_manager.broadcast(
            {
                "type": "market_tick",
                "product_id": product_id,
                "price": ticker["price"],
                "best_bid": ticker["best_bid"],
                "best_ask": ticker["best_ask"],
                "spread_bps": ticker["spread_bps"],
                "change_24h_pct": ticker["change_24h_pct"],
                "volume_24h": ticker["volume_24h"],
                "ts": now,
            }
        )


async def _on_coinbase_trade(trade_item: dict[str, Any]) -> None:
    await ws_manager.broadcast(
        {
            "type": "trade_tape",
            "trade": trade_item,
        }
    )


async def _quant_and_broadcast_loop() -> None:
    """Every 1.5s, recompute quantitative matrix & push live updates to all connected browsers."""
    while True:
        try:
            scanner = quant_engine.compute_all()
            if ws_manager.clients:
                await ws_manager.broadcast(
                    {
                        "type": "scanner_update",
                        "scanner": scanner,
                        "regime_summary": quant_engine.market_regime_summary,
                        "portfolio": algo_trader.get_portfolio_summary(),
                        "backend_processes": get_backend_processes_status(),
                        "spark_telemetry": spark_service.telemetry,
                        "server_ts": time.time(),
                    }
                )
                # Also push updated chart & orderbook for each client's active product
                unique_pids = set(ws_manager.clients.values())
                chart_cache = {pid: quant_engine.get_chart_series(pid) for pid in unique_pids}
                for ws, pid in list(ws_manager.clients.items()):
                    await ws_manager.send_to(
                        ws,
                        {
                            "type": "chart_book_update",
                            "chart_data": chart_cache[pid],
                        },
                    )
        except Exception as exc:
            logger.warning("Quant broadcast loop error: %s", exc)
        await asyncio.sleep(1.5)


async def _l2_orderbook_loop() -> None:
    """Refresh L2 orderbooks every 4 seconds for accurate Orderbook Imbalance (OBI)."""
    while True:
        try:
            await market_hub.refresh_l2_books()
        except Exception as exc:
            logger.debug("L2 refresh error: %s", exc)
        await asyncio.sleep(4.0)


async def _algo_execution_loop() -> None:
    """Autonomous algo execution cycle running every 4.0s with zero SSH/LLM blocking."""
    while True:
        try:
            await algo_trader.run_autonomous_cycle()
        except Exception as exc:
            logger.warning("Algo execution loop error: %s", exc)
        await asyncio.sleep(4.0)


async def _spark_copilot_loop() -> None:
    """Independent background loop for DGX Spark GPU telemetry & LLM evaluation so order routing never stalls."""
    last_spark_eval = 0.0
    while True:
        try:
            await spark_service.refresh_telemetry()
            interval = float(algo_trader.config.get("spark_eval_interval_sec") or 35.0)
            now = time.time()
            if (
                algo_trader.config.get("spark_gate_enabled", True)
                and now - last_spark_eval >= interval
            ):
                last_spark_eval = now
                await spark_service.evaluate_market_decision("AUTONOMOUS_CYCLE")
                algo_trader.spark_evaluated_this_cycle = True
        except Exception as exc:
            logger.warning("Spark copilot loop error: %s", exc)
        await asyncio.sleep(8.0)


async def _startup_bootstrap_and_ws() -> None:
    await market_hub.run_ws_loop()


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    spark_service.set_broadcaster(ws_manager.broadcast)
    algo_trader.set_broadcaster(ws_manager.broadcast)
    market_hub.on_tick(_on_coinbase_tick)
    market_hub.on_trade(_on_coinbase_trade)

    logger.info("Bootstrapping Coinbase Spot & Derivatives market data...")
    await market_hub.bootstrap_market_data()
    quant_engine.compute_all()

    tasks = [
        asyncio.create_task(_startup_bootstrap_and_ws()),
        asyncio.create_task(_quant_and_broadcast_loop()),
        asyncio.create_task(_l2_orderbook_loop()),
        asyncio.create_task(_algo_execution_loop()),
        asyncio.create_task(_spark_copilot_loop()),
    ]
    yield
    for t in tasks:
        t.cancel()


app = FastAPI(
    title="SUDCO // NEXUS QUANT — Coinbase Spot & Derivatives AI Trading Terminal",
    version="1.0.0",
    lifespan=lifespan,
)

app.include_router(auth_router)


@app.get("/api/health")
async def api_health():
    """Public liveness probe — intentionally reveals nothing about the system."""
    return {"ok": True}


@app.get("/api/dashboard")
async def get_dashboard(
    product_id: str = "BIP-20DEC30-CDE",
    user: AuthenticatedUser = Depends(get_current_user),
):
    return build_full_state_payload(product_id)


@app.post("/api/competition/snap-baseline")
async def api_snap_competition_baseline(
    user: AuthenticatedUser = Depends(get_current_user),
):
    summary = algo_trader.get_portfolio_summary()
    snap_champions_cup_baseline(float(summary.get("total_equity") or 3707.41))
    updated = algo_trader.get_portfolio_summary()
    return {"ok": True, "portfolio": updated, "champions_cup": updated.get("champions_cup")}


@app.get("/api/portfolio/equity")
async def get_portfolio_equity(
    window: str = "all",
    limit: int = 360,
    user: AuthenticatedUser = Depends(get_current_user),
):
    window_map: dict[str, float | None] = {
        "15m": 900.0,
        "1h": 3600.0,
        "4h": 14400.0,
        "24h": 86400.0,
        "7d": 604800.0,
        "all": None,
    }
    w_sec = window_map.get(window.lower())
    return {
        "window": window.lower(),
        "points": get_equity_history(limit=max(20, min(limit, 1200)), window_sec=w_sec),
    }


@app.get("/api/agent/cycles")
async def get_agent_cycles(
    limit: int = 200,
    user: AuthenticatedUser = Depends(get_current_user),
):
    """Run log of the autonomous agent (newest first) plus cadence stats."""
    return {
        "cycles": list_agent_cycles(max(1, min(limit, 2000))),
        "stats": agent_cycle_stats(),
    }


@app.get("/api/chart/{product_id}")
async def get_chart(
    product_id: str,
    timeframe: str = "1m",
    user: AuthenticatedUser = Depends(get_current_user),
):
    candles = await market_hub.fetch_timeframe_candles(product_id, timeframe)
    return quant_engine.get_chart_series(product_id, candles, timeframe)


class OpenOrderRequest(BaseModel):
    product_id: str
    side: str  # 'LONG' or 'SHORT'
    notional_usd: float | None = None
    leverage: float | None = None
    stop_loss_pct: float | None = None
    take_profit_pct: float | None = None
    rationale: str = ""
    force: bool = False


@app.post("/api/orders/open")
async def api_open_order(
    body: OpenOrderRequest,
    user: AuthenticatedUser = Depends(get_current_user),
):
    try:
        sl_pct = body.stop_loss_pct
        strat_id = "MANUAL_DESK"
        spark_conv = 80.0
        rationale_txt = body.rationale or f"Manual {body.side} execution by {user.email}"

        # Pre-Flight AI Gatekeeper Review (DGX Spark)
        if algo_trader.config.get("spark_gate_enabled", True):
            cand = quant_engine.snapshots.get(body.product_id)
            if not cand:
                tk = algo_trader.market_hub.tickers.get(body.product_id, {})
                cand = {
                    "product_id": body.product_id,
                    "display_name": tk.get("display_name", body.product_id),
                    "price": float(tk.get("price") or 0.0),
                    "recommended_side": body.side,
                    "signal": "MANUAL",
                    "alpha_score": 50.0,
                    "conviction_abs": 75.0,
                    "rsi_14": float(tk.get("rsi_14") or 50.0),
                    "vwap_dev_pct": float(tk.get("vwap_dev_pct") or 0.0),
                    "ema9_dist_pct": float(tk.get("ema9_dist_pct") or 0.0),
                    "obi_pct": float(tk.get("obi_pct") or 0.0),
                    "rvol": float(tk.get("rvol") or 1.0),
                    "efficiency_ratio": 0.50,
                    "quant_summary": f"Manual desk order for {body.product_id}",
                }
            gate_eval = await spark_service.gatekeeper_review(
                cand,
                open_positions=list_positions(),
                desk_recent_form=get_desk_recent_form(),
            )
            dec = gate_eval.get("decision", "APPROVE")
            conf = float(gate_eval.get("confidence") or 0.0)
            pat = gate_eval.get("pattern_detected", "")
            reason_txt = gate_eval.get("reason", "")

            if dec == "VETO" and not body.force:
                notify_gatekeeper_veto(body.product_id, body.side, gate_eval)
                raise HTTPException(
                    status_code=400,
                    detail=f"DGX Spark Gatekeeper VETO ({pat} · {conf:.0f}% conf): {reason_txt}. To override, pass force=true."
                )
            elif dec == "ADJUST_STOP" and not sl_pct and gate_eval.get("suggested_stop_pct"):
                sl_pct = min(2.20, max(0.85, float(gate_eval["suggested_stop_pct"])))

            spark_conv = conf
            prefix = "OVERRIDE " if (dec == "VETO" and body.force) else ""
            rationale_txt = f"[{prefix}{dec} {conf:.0f}% · {pat}]: {reason_txt}"

        pos = await algo_trader.open_position(
            product_id=body.product_id,
            side=body.side,
            notional_usd=body.notional_usd,
            leverage=body.leverage,
            stop_loss_pct=sl_pct,
            take_profit_pct=body.take_profit_pct,
            strategy_id=strat_id,
            rationale=rationale_txt,
            spark_conviction=spark_conv,
        )
        return {
            "ok": True,
            "position": pos,
            "portfolio": algo_trader.get_portfolio_summary(),
            "trades": list_trades(60),
        }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/orders/close/{pos_id}")
async def api_close_order(
    pos_id: str,
    body: dict[str, Any] | None = None,
    user: AuthenticatedUser = Depends(get_current_user),
):
    cool = bool((body or {}).get("cooldown", False))
    suffix = " (Cool 2h)" if cool else ""
    trade = await algo_trader.close_position(pos_id, reason=f"Manual close{suffix} by {user.email}")
    if not trade:
        raise HTTPException(status_code=404, detail="Position not found or already closed.")
    return {
        "ok": True,
        "trade": trade,
        "portfolio": algo_trader.get_portfolio_summary(),
        "trades": list_trades(60),
    }


@app.post("/api/orders/re-evaluate/{pos_id}")
async def api_re_evaluate_position(
    pos_id: str,
    user: AuthenticatedUser = Depends(get_current_user),
):
    """Trigger an on-demand DGX Spark AI Supervisor review for an open position."""
    positions = list_positions()
    pos = next((p for p in positions if p["id"] == pos_id), None)
    if not pos:
        raise HTTPException(status_code=404, detail="Position not found or already closed.")
    try:
        sup = await spark_service.supervisor_review(pos)
        verdict = str(sup.get("verdict") or "HOLD").upper()
        conf = float(sup.get("confidence") or 0.0)
        pat = sup.get("pattern_detected", "")
        reason_txt = sup.get("reason", "")
        now_ts = time.time()

        full_report_obj = {
            "verdict": verdict,
            "confidence": conf,
            "pattern": pat,
            "summary": reason_txt,
            "delta_change": sup.get("delta_change_analysis", ""),
            "orderflow": sup.get("orderflow_analysis", ""),
            "structure": sup.get("structure_analysis", ""),
            "risk": sup.get("risk_assessment", ""),
            "thesis": sup.get("detailed_thesis", reason_txt),
            "suggested_stop_pct": sup.get("suggested_stop_pct"),
            "evaluated_at": sup.get("evaluated_at", now_ts),
        }

        # Execute stop-loss tightening if verdict is TIGHTEN_STOP with >= 70% conviction
        if verdict == "TIGHTEN_STOP" and conf >= 70.0:
            tight_pct = float(sup.get("suggested_stop_pct") or 0.8) / 100.0
            cur_p = float(
                market_hub.tickers.get(pos["product_id"], {}).get("price")
                or pos.get("mark_price")
                or pos.get("entry_price")
                or 0.0
            )
            if cur_p > 0 and 0.003 <= tight_pct <= 0.030:
                cur_sl = float(pos.get("stop_loss") or 0.0)
                if pos["side"] == "LONG":
                    cand_sl = round(cur_p * (1.0 - tight_pct), 6)
                    if cand_sl > cur_sl:
                        pos["stop_loss"] = cand_sl
                        notify_supervisor_action(pos["product_id"], pos["side"], sup)
                        logger.info(
                            "[Spark On-Demand TIGHTEN_STOP] %s %s stop tightened to %s (%s%% conf): %s",
                            pos["side"], pos["product_id"], cand_sl, conf, reason_txt,
                        )
                else:
                    cand_sl = round(cur_p * (1.0 + tight_pct), 6)
                    if cur_sl == 0.0 or cand_sl < cur_sl:
                        pos["stop_loss"] = cand_sl
                        notify_supervisor_action(pos["product_id"], pos["side"], sup)
                        logger.info(
                            "[Spark On-Demand TIGHTEN_STOP] %s %s stop tightened to %s (%s%% conf): %s",
                            pos["side"], pos["product_id"], cand_sl, conf, reason_txt,
                        )

        pos["spark_rationale"] = json.dumps(full_report_obj)
        pos["spark_conviction"] = conf
        pos["spark_evaluated_at"] = now_ts
        pos["updated_at"] = now_ts
        upsert_position(pos)

        # Broadcast update to UI via websocket
        await ws_manager.broadcast({
            "type": "position_updated",
            "position": pos,
            "portfolio": algo_trader.get_portfolio_summary(),
        })

        return {
            "ok": True,
            "supervisor": sup,
            "position": pos,
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Spark evaluation failed: {exc}") from exc


class ScaleInOrderRequest(BaseModel):
    contracts: float = 1.0


@app.post("/api/orders/scale-in/{pos_id}")
async def api_scale_in_order(
    pos_id: str,
    body: ScaleInOrderRequest | None = None,
    user: AuthenticatedUser = Depends(get_current_user),
):
    try:
        contracts = float(body.contracts if body else 1.0)
        pos = await algo_trader.add_contracts_to_position(
            pos_id=pos_id,
            contracts_to_add=contracts,
            user_email=user.email,
        )
        if algo_trader.config.get("trading_mode") == "LIVE":
            await algo_trader.sync_live_cfm_positions()
        return {
            "ok": True,
            "position": pos,
            "portfolio": algo_trader.get_portfolio_summary(),
            "trades": list_trades(60),
        }
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


class UpdateBracketsRequest(BaseModel):
    stop_loss: float | None = None
    take_profit: float | None = None
    tp1_price: float | None = None


@app.post("/api/orders/brackets/{pos_id}")
async def api_update_brackets(
    pos_id: str,
    body: UpdateBracketsRequest,
    user: AuthenticatedUser = Depends(get_current_user),
):
    try:
        pos = await algo_trader.update_position_brackets(
            pos_id=pos_id,
            stop_loss=body.stop_loss,
            take_profit=body.take_profit,
            tp1_price=body.tp1_price,
            user_email=user.email,
        )
        return {
            "ok": True,
            "position": pos,
            "portfolio": algo_trader.get_portfolio_summary(),
        }
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/orders/reverse/{pos_id}")
async def api_reverse_order(
    pos_id: str,
    user: AuthenticatedUser = Depends(get_current_user),
):
    positions = list_positions()
    pos = next((p for p in positions if p["id"] == pos_id), None)
    if not pos:
        raise HTTPException(status_code=404, detail="Position not found.")
    new_side = "SHORT" if pos["side"] == "LONG" else "LONG"
    await algo_trader.close_position(pos_id, reason=f"Reversed to {new_side}")
    new_pos = await algo_trader.open_position(
        product_id=pos["product_id"],
        side=new_side,
        notional_usd=pos["notional_usd"],
        leverage=pos["leverage"],
        strategy_id="MANUAL_REVERSE",
        rationale=f"Reversed position to {new_side} by {user.email}",
    )
    return {
        "ok": True,
        "position": new_pos,
        "portfolio": algo_trader.get_portfolio_summary(),
        "trades": list_trades(60),
    }


@app.post("/api/orders/flatten")
async def api_flatten_all(user: AuthenticatedUser = Depends(get_current_user)):
    closed = await algo_trader.flatten_all(reason=f"Emergency Flatten All by {user.email}")
    return {
        "ok": True,
        "closed_count": len(closed),
        "portfolio": algo_trader.get_portfolio_summary(),
        "trades": list_trades(60),
    }


@app.post("/api/orders/cancel/{order_id}")
async def api_cancel_open_order(
    order_id: str,
    body: dict[str, Any] | None = None,
    user: AuthenticatedUser = Depends(get_current_user),
):
    try:
        cool = bool((body or {}).get("cooldown", True))
        summary = await algo_trader.cancel_open_order(order_id, cooldown=cool)
        return {
            "ok": True,
            "portfolio": summary,
            "trades": list_trades(60),
        }
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/config")
async def api_update_config(
    patch: dict[str, Any],
    user: AuthenticatedUser = Depends(get_current_user),
):
    if "trading_mode" in patch:
        req_mode = str(patch["trading_mode"]).strip().upper()
        await algo_trader.switch_trading_mode(req_mode)
        rest = {k: v for k, v in patch.items() if k != "trading_mode"}
        updated = algo_trader.update_config(rest) if rest else algo_trader.config
    else:
        updated = algo_trader.update_config(patch)
    summary = algo_trader.get_portfolio_summary()
    eq_hist = get_equity_history(500)
    trades_list = list_trades(60)
    await ws_manager.broadcast(
        {
            "type": "config_updated",
            "algo_config": updated,
            "portfolio": summary,
            "equity_history": eq_hist,
            "trades": trades_list,
        }
    )
    return {
        "ok": True,
        "algo_config": updated,
        "portfolio": summary,
        "equity_history": eq_hist,
        "trades": trades_list,
    }


@app.post("/api/portfolio/reset")
async def api_reset_paper_portfolio(
    body: dict[str, Any] | None = None,
    user: AuthenticatedUser = Depends(get_current_user),
):
    req_cap = float((body or {}).get("initial_capital") or 0.0)
    if req_cap > 0:
        summary = await algo_trader.reset_account_state(initial_capital=req_cap)
    elif algo_trader.config.get("trading_mode") == "LIVE":
        summary = await algo_trader.sync_live_account_balance()
    else:
        summary = await algo_trader.reset_account_state(initial_capital=10000.0)
    return {"ok": True, "portfolio": summary, "trades": []}


class CoinbaseCredentialsBody(BaseModel):
    api_key_name: str
    private_key: str
    trading_mode: str = "PAPER"


@app.get("/api/coinbase/status")
async def api_coinbase_status(user: AuthenticatedUser = Depends(get_current_user)):
    verification = await market_hub.verify_live_credentials()
    masked_key = ""
    if settings.coinbase_api_key_name:
        k = settings.coinbase_api_key_name
        masked_key = k[:18] + "..." + k[-8:] if len(k) > 28 else k
    return {
        "configured": settings.coinbase_configured,
        "masked_key_name": masked_key,
        "trading_mode": algo_trader.config.get("trading_mode", "PAPER"),
        "verification": verification,
    }


@app.post("/api/coinbase/credentials")
async def api_save_coinbase_credentials(
    body: CoinbaseCredentialsBody,
    user: AuthenticatedUser = Depends(get_current_user),
):
    updates: dict[str, str] = {}
    if body.api_key_name.strip():
        updates["COINBASE_API_KEY_NAME"] = body.api_key_name.strip()
    if body.private_key.strip():
        updates["COINBASE_PRIVATE_KEY"] = body.private_key.strip()
    mode = body.trading_mode.strip().upper()
    if mode in ("PAPER", "LIVE"):
        updates["TRADING_MODE"] = mode

    if updates:
        settings.update_env(updates)

    if mode in ("PAPER", "LIVE"):
        await algo_trader.switch_trading_mode(mode)

    verification = await market_hub.verify_live_credentials()
    summary = algo_trader.get_portfolio_summary()
    await ws_manager.broadcast(
        {
            "type": "config_updated",
            "algo_config": algo_trader.config,
            "portfolio": summary,
        }
    )
    return {
        "ok": True,
        "configured": settings.coinbase_configured,
        "trading_mode": algo_trader.config.get("trading_mode", "PAPER"),
        "verification": verification,
        "portfolio": summary,
    }


@app.post("/api/spark/evaluate")
async def api_trigger_spark_eval(user: AuthenticatedUser = Depends(get_current_user)):
    dec = await spark_service.evaluate_market_decision(trigger_source="MANUAL_DESK_REQUEST")
    if dec and algo_trader.config.get("auto_pilot_enabled"):
        await algo_trader.run_autonomous_cycle()
    return {
        "ok": True,
        "decision": dec,
        "decisions": list_spark_decisions(20),
        "portfolio": algo_trader.get_portfolio_summary(),
    }


class SparkChatBody(BaseModel):
    prompt: str


@app.post("/api/spark/chat")
async def api_spark_chat(
    body: SparkChatBody,
    user: AuthenticatedUser = Depends(get_current_user),
):
    if not body.prompt.strip():
        raise HTTPException(status_code=400, detail="Prompt cannot be empty")
    reply = await spark_service.stream_interactive_chat(body.prompt.strip())
    return {
        "ok": True,
        "message": reply,
        "chat_history": spark_service.chat_history[-25:],
    }


@app.websocket("/api/ws")
async def websocket_endpoint(ws: WebSocket):
    token = ws.cookies.get(SESSION_COOKIE) or ws.query_params.get("token") or ""
    user = verify_session_jwt(token)
    if not user:
        await ws.close(code=4401)
        return

    await ws_manager.connect(ws)
    try:
        await ws_manager.send_to(ws, build_full_state_payload("BIP-20DEC30-CDE"))
        while True:
            raw = await ws.receive_text()
            data = json.loads(raw)
            msg_type = data.get("type")

            if msg_type == "select_product":
                pid = str(data.get("product_id") or "BIP-20DEC30-CDE")
                ws_manager.set_selected_product(ws, pid)
                await ws_manager.send_to(
                    ws,
                    {
                        "type": "chart_book_update",
                        "chart_data": quant_engine.get_chart_series(pid),
                    },
                )
            elif msg_type == "spark_chat":
                prompt = str(data.get("prompt") or "").strip()
                if prompt:
                    asyncio.create_task(spark_service.stream_interactive_chat(prompt))
            elif msg_type == "trigger_spark_eval":
                asyncio.create_task(
                    spark_service.evaluate_market_decision("MANUAL_WS_TRIGGER")
                )
            elif msg_type == "ping":
                await ws_manager.send_to(ws, {"type": "pong", "ts": time.time()})
    except WebSocketDisconnect:
        ws_manager.disconnect(ws)
    except Exception:
        ws_manager.disconnect(ws)
