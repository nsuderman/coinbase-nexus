"""Autonomous Quantitative Execution Engine, Position Manager, and Risk Guardian."""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
from collections import deque
from typing import Any, Callable

from backend.coinbase_client import INSTRUMENT_MAP, market_hub
from backend.config import settings
from backend.db import (
    DEFAULT_CONFIG,
    agent_cycle_stats,
    delete_position,
    get_champions_cup_telemetry,
    get_desk_recent_form,
    get_equity_history,
    get_kv,
    get_performance_analytics,
    insert_agent_cycle,
    insert_trade,
    list_positions,
    list_trades,
    max_agent_cycle,
    record_equity_snapshot,
    reset_paper_account,
    set_kv,
    shift_live_equity_history_for_deposit,
    upsert_position,
)
from backend.quant_engine import quant_engine
from backend.spark_service import spark_service
from backend.telegram_alerts import (
    notify_gatekeeper_veto,
    notify_supervisor_action,
    notify_trade_closed,
    notify_trade_opened,
)

logger = logging.getLogger(__name__)


class AlgoTraderEngine:
    """Manages autonomous strategy execution, live LONG/SHORT positions, and risk brackets."""

    def __init__(self) -> None:
        self.config: dict[str, Any] = get_kv("algo_config") or dict(DEFAULT_CONFIG)
        self.activity_log: deque[dict[str, Any]] = deque(maxlen=100)
        self.last_algo_cycle_ts: float = time.time()
        # Continue run numbering across restarts so the run log stays monotonic
        self.algo_cycle_count: int = max_agent_cycle()
        self.spark_evaluated_this_cycle: bool = False
        self.risk_checks_count: int = 0
        self.last_risk_check_ts: float = time.time()
        self.last_trade_ts: float = 0.0
        self.last_closed_by_pid: dict[str, float] = {
            k: float(v) for k, v in (get_kv("last_closed_by_pid") or {}).items()
        }
        self.last_closed_by_root: dict[str, float] = {
            k: float(v) for k, v in (get_kv("last_closed_by_root") or {}).items()
        }
        self._tp1_banked_ids: set[str] = set(get_kv("tp1_banked_ids") or [])
        self._trimmed_loser_ids: set[str] = set(get_kv("trimmed_loser_ids") or [])
        self._scaled_in_ids: set[str] = set(get_kv("scaled_in_ids") or [])
        self.last_squeeze_ts_by_side: dict[str, float] = dict(get_kv("last_squeeze_ts_by_side") or {})
        self.open_orders: list[dict[str, Any]] = list(get_kv("live_open_orders") or [])
        self.live_entry_fees_by_pid: dict[str, float] = dict(get_kv("live_entry_fees_by_pid") or {})
        self.custom_tp1_by_pid: dict[str, float] = dict(get_kv("custom_tp1_by_pid") or {})
        self.custom_tp2_by_pid: dict[str, float] = dict(get_kv("custom_tp2_by_pid") or {})
        saved_measures = get_kv("live_cfm_margin_measures") or {}
        self.live_intraday_measure: dict[str, Any] = dict(saved_measures.get("intraday") or {})
        self.live_overnight_measure: dict[str, Any] = dict(saved_measures.get("overnight") or {})
        self._last_supervisor_ts_by_pid: dict[str, float] = {}
        self.last_cycle_report: dict[str, Any] | None = None
        self._broadcaster: Callable[[dict[str, Any]], Any] | None = None
        self._lock = asyncio.Lock()

        self._log_event(
            "SYSTEM",
            "INFO",
            "Nexus Quant Autonomous Execution Engine & Risk Guardian initialized.",
        )

    def set_broadcaster(self, fn: Callable[[dict[str, Any]], Any]) -> None:
        self._broadcaster = fn

    async def _broadcast(self, payload: dict[str, Any]) -> None:
        if self._broadcaster:
            try:
                res = self._broadcaster(payload)
                if asyncio.iscoroutine(res):
                    await res
            except Exception:
                pass

    def _log_event(
        self, subsystem: str, level: str, message: str, meta: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        ev = {
            "id": f"ev-{int(time.time() * 1000)}-{secrets.token_hex(2)}",
            "subsystem": subsystem,
            "level": level,
            "message": message,
            "meta": meta or {},
            "ts": time.time(),
        }
        self.activity_log.appendleft(ev)
        return ev

    def update_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        cur = get_kv("algo_config") or dict(DEFAULT_CONFIG)
        for k, v in patch.items():
            if k == "strategies" and isinstance(v, dict):
                cur_strats = cur.get("strategies", {})
                for sk, sv in v.items():
                    if sk in cur_strats and isinstance(sv, dict):
                        cur_strats[sk].update(sv)
                    else:
                        cur_strats[sk] = sv
                cur["strategies"] = cur_strats
            else:
                cur[k] = v
        if "trading_mode" in patch:
            mode = str(patch["trading_mode"]).upper()
            cur["trading_mode"] = mode
            settings.update_env({"TRADING_MODE": mode})
        self.config = cur
        set_kv("algo_config", cur)
        self._log_event(
            "ALGO_ENGINE",
            "INFO",
            f"Updated algorithm configuration (AutoPilot={'ON' if cur.get('auto_pilot_enabled') else 'PAUSED'}, Mode={cur.get('trading_mode')}).",
        )
        return cur

    def _maker_fee_rate(self, contract_type: str) -> float:
        """Maker fee rate: 9.5 bps client commission in LIVE CFM (+ $0.11/lot venue+clearing), 1.0 bps in Paper."""
        if contract_type == "PERP_FUTURE":
            return 0.00095 if self.config.get("trading_mode") == "LIVE" else 0.0001
        return 0.00025

    def _taker_fee_rate(self, contract_type: str) -> float:
        """Market IOC Taker fee rate: 10.0 bps client commission in LIVE CFM (+ $0.11/lot venue+clearing), 4.0 bps in Paper."""
        if contract_type == "PERP_FUTURE":
            return 0.00100 if self.config.get("trading_mode") == "LIVE" else 0.0004
        return 0.0006

    def _position_entry_fee(self, pos: dict[str, Any]) -> float:
        """Return exact live Coinbase CFM fill commission when in LIVE mode, or modeled fee in PAPER mode."""
        pid = str(pos.get("product_id") or "")
        notional = float(pos.get("entry_price") or 0.0) * float(pos.get("base_quantity") or 0.0)
        contracts = max(1.0, float(pos.get("contracts") or 1.0))
        if self.config.get("trading_mode") == "LIVE":
            if pid in self.live_entry_fees_by_pid and self.live_entry_fees_by_pid[pid] > 0:
                return round(float(self.live_entry_fees_by_pid[pid]), 2)
            if pos.get("contract_type") == "PERP_FUTURE":
                # Coinbase CFM commission: 9.5 bps client commission + $0.10 venue + $0.01 clearing per contract
                return round(notional * 0.00095 + 0.11 * contracts, 2)
        return round(notional * self._maker_fee_rate(str(pos.get("contract_type") or "PERP_FUTURE")), 2)

    @staticmethod
    def _cde_margin_schedule() -> tuple[bool, float, float]:
        """Return (is_intraday, default_perp_leverage, max_portfolio_margin_util) for Coinbase Derivatives Exchange (CDE).

        - Intraday Window (Sun 17:00 CT – Fri 14:45 CT, excluding the daily 14:45–17:00 CT settlement window):
          Full intraday leverage (up to 10x Crypto / 20x Index; 4.0x paper default), 65% max portfolio margin cap.
        - Daily Settlement / Overnight Margin Window (Mon–Thu 14:45–17:00 CT) & Weekend Window (Fri 14:45 – Sun 17:00 CT):
          Overnight margin rates apply (3.0x paper default), 60% max portfolio margin cap, with 14:45 CT Auto-Guardian.
        """
        from datetime import datetime
        from zoneinfo import ZoneInfo

        ct_now = datetime.now(ZoneInfo("America/Chicago"))
        mins = ct_now.hour * 60 + ct_now.minute
        wday = ct_now.weekday()  # 0=Mon .. 4=Fri, 5=Sat, 6=Sun
        if wday == 5:  # Saturday: weekend overnight margin all day
            is_intraday = False
        elif wday == 6:  # Sunday: intraday margin opens at 17:00 CT (5:00 PM CT)
            is_intraday = mins >= (17 * 60)
        elif wday == 4:  # Friday: intraday until 14:45 CT, then weekend overnight margin
            is_intraday = mins < (14 * 60 + 45)
        else:  # Mon–Thu: intraday 00:00–14:45 CT and 17:00–24:00 CT (daily overnight window is 15:00–17:00 CT)
            is_intraday = mins < (14 * 60 + 45) or mins >= (17 * 60)
        if is_intraday:
            return True, 4.0, 0.65
        return False, 3.0, 0.60

    def get_portfolio_summary(self) -> dict[str, Any]:
        port = get_kv("portfolio") or {
            "initial_capital": 10000.0,
            "cash_balance": 10000.0,
            "realized_pnl": 0.0,
            "total_fees": 0.0,
            "win_count": 0,
            "loss_count": 0,
            "peak_equity": 10000.0,
            "max_drawdown_pct": 0.0,
        }
        positions = list_positions()
        margin_used = round(sum(float(p["margin_used_usd"]) for p in positions), 2)
        gross_notional = round(sum(float(p["notional_usd"]) for p in positions), 2)
        long_notional = round(
            sum(float(p["notional_usd"]) for p in positions if p["side"] == "LONG"), 2
        )
        short_notional = round(
            sum(float(p["notional_usd"]) for p in positions if p["side"] == "SHORT"), 2
        )

        open_gross_upnl = 0.0
        open_entry_fees = 0.0
        open_round_trip_fees = 0.0
        for p in positions:
            entry_px = float(p["entry_price"])
            mark_px = float(p["mark_price"] or entry_px)
            qty = float(p["base_quantity"])
            e_fee = self._position_entry_fee(p)
            exit_fee = round(mark_px * qty * 0.0011, 2)
            rt_fee = round(e_fee + exit_fee, 2)
            g_upnl = round(
                (mark_px - entry_px) * qty if p["side"] == "LONG" else (entry_px - mark_px) * qty,
                2,
            )
            n_upnl = round(g_upnl - rt_fee, 2)
            p["gross_unrealized_pnl"] = g_upnl
            p["unrealized_pnl"] = n_upnl
            p["net_unrealized_pnl"] = n_upnl
            p["entry_fee_usd"] = e_fee
            p["round_trip_fee_usd"] = rt_fee
            custom_tp1 = float(self.custom_tp1_by_pid.get(p["product_id"]) or 0.0)
            if custom_tp1 != 0.0:
                p["tp1_price"] = round(custom_tp1, 6)
            p["unrealized_pnl_pct"] = round(
                (n_upnl / float(p["margin_used_usd"])) * 100.0
                if float(p["margin_used_usd"]) > 0
                else 0.0,
                2,
            )
            open_gross_upnl += g_upnl
            open_entry_fees += e_fee
            open_round_trip_fees += rt_fee

        open_gross_upnl = round(open_gross_upnl, 2)
        open_entry_fees = round(open_entry_fees, 2)
        open_round_trip_fees = round(open_round_trip_fees, 2)
        unrealized_pnl = round(open_gross_upnl - open_round_trip_fees, 2)

        initial_cap = round(float(port.get("initial_capital") or 50000.0), 2)
        realized_pnl = round(float(port.get("realized_pnl") or 0.0), 2)
        total_fees = round(float(port.get("total_fees") or 0.0), 2)
        closed_fees = round(max(0.0, total_fees - open_entry_fees), 2)
        gross_realized_pnl = round(realized_pnl + closed_fees, 2)
        gross_pnl = round(gross_realized_pnl + open_gross_upnl, 2)

        total_return_usd = round(realized_pnl + unrealized_pnl, 2)
        total_equity = round(initial_cap + total_return_usd, 2)
        cash_balance = round(initial_cap + realized_pnl - margin_used - open_entry_fees, 2)
        total_return_pct = (total_return_usd / initial_cap) * 100.0 if initial_cap > 0 else 0.0

        peak = max(float(port.get("peak_equity") or initial_cap), total_equity)
        dd_pct = ((peak - total_equity) / peak) * 100.0 if peak > 0 else 0.0
        max_dd = max(float(port.get("max_drawdown_pct") or 0.0), dd_pct)
        if peak > float(port.get("peak_equity") or 0.0) or max_dd > float(
            port.get("max_drawdown_pct") or 0.0
        ):
            port["peak_equity"] = peak
            port["max_drawdown_pct"] = max_dd
            set_kv("portfolio", port)

        wins = int(port.get("win_count") or 0)
        losses = int(port.get("loss_count") or 0)
        total_closed = wins + losses
        win_rate_pct = (wins / total_closed) * 100.0 if total_closed > 0 else 0.0

        is_intraday, cde_lev, cde_max_util = self._cde_margin_schedule()
        active_open_orders = (
            self.open_orders if self.config.get("trading_mode") == "LIVE" else []
        )
        orders_hold_usd = round(
            sum(float(o.get("hold_usd") or 0.0) for o in active_open_orders), 2
        )
        eff_margin_used = round(margin_used + orders_hold_usd, 2)
        eff_avail_cash = round(max(0.0, cash_balance - orders_hold_usd), 2)
        lt_now = time.localtime()
        mins_now = lt_now.tm_hour * 60 + lt_now.tm_min
        is_ov_window = (
            lt_now.tm_wday == 5
            or (lt_now.tm_wday == 6 and mins_now < 17 * 60)
            or (lt_now.tm_wday == 4 and mins_now >= 15 * 60)
            or (lt_now.tm_wday < 4 and 15 * 60 <= mins_now < 17 * 60)
        )
        if is_ov_window:
            mins_to_ov = 0
        elif mins_now < 15 * 60:
            mins_to_ov = (15 * 60) - mins_now
        else:
            mins_to_ov = (24 * 60 - mins_now) + (15 * 60)
        im_m = getattr(self, "live_intraday_measure", {}) or {}
        ov_m = getattr(self, "live_overnight_measure", {}) or {}
        cfm_margin_health = {
            "active_window": "OVERNIGHT" if is_ov_window else "INTRADAY",
            "minutes_to_overnight": mins_to_ov,
            "intraday_level": str(im_m.get("margin_level") or "MARGIN_LEVEL_TYPE_BASE"),
            "intraday_initial_margin": round(float(im_m.get("initial_margin") or eff_margin_used), 2),
            "intraday_maintenance_margin": round(float(im_m.get("maintenance_margin") or (eff_margin_used * 0.72)), 2),
            "intraday_liq_buffer_pct": round(float(im_m.get("liquidation_buffer") or 100.0), 1),
            "intraday_buying_power": round(float(im_m.get("futures_buying_power") or eff_avail_cash), 2),
            "overnight_level": str(ov_m.get("margin_level") or "MARGIN_LEVEL_TYPE_BASE"),
            "overnight_initial_margin": round(float(ov_m.get("initial_margin") or (eff_margin_used * 2.2)), 2),
            "overnight_maintenance_margin": round(float(ov_m.get("maintenance_margin") or (eff_margin_used * 1.9)), 2),
            "overnight_liq_buffer_pct": round(float(ov_m.get("liquidation_buffer") or 100.0), 1),
            "overnight_buying_power": round(float(ov_m.get("futures_buying_power") or eff_avail_cash), 2),
            "spark_derisk_pick": spark_service.overnight_derisk_decision,
        }
        return {
            "initial_capital": initial_cap,
            "total_equity": total_equity,
            "available_cash": eff_avail_cash,
            "margin_used": eff_margin_used,
            "margin_utilization_pct": round(
                (eff_margin_used / total_equity) * 100.0 if total_equity > 0 else 0.0, 1
            ),
            "cde_margin_regime": "INTRADAY_4X" if is_intraday else "OVERNIGHT_3X",
            "cde_effective_leverage": cde_lev,
            "cde_max_margin_util_pct": round(cde_max_util * 100.0, 1),
            "cfm_margin_health": cfm_margin_health,
            "gross_notional": gross_notional,
            "net_exposure_usd": round(long_notional - short_notional, 2),
            "long_notional": long_notional,
            "short_notional": short_notional,
            "unrealized_pnl": unrealized_pnl,
            "realized_pnl": realized_pnl,
            "gross_realized_pnl": gross_realized_pnl,
            "gross_unrealized_pnl": open_gross_upnl,
            "gross_pnl": gross_pnl,
            "closed_fees": closed_fees,
            "open_entry_fees": open_entry_fees,
            "total_return_usd": total_return_usd,
            "total_return_pct": round(total_return_pct, 2),
            "total_fees": total_fees,
            "win_count": wins,
            "loss_count": losses,
            "win_rate_pct": round(win_rate_pct, 1),
            "max_drawdown_pct": round(max_dd, 2),
            "open_positions_count": len(positions),
            "positions": positions,
            "open_orders_count": len(active_open_orders),
            "open_orders_hold_usd": orders_hold_usd,
            "open_orders": active_open_orders,
            "trading_mode": self.config.get("trading_mode", "PAPER"),
            "coinbase_configured": settings.coinbase_configured,
            "analytics": get_performance_analytics(),
            "champions_cup": get_champions_cup_telemetry(
                total_equity=total_equity,
                initial_cap=initial_cap,
                open_cde_notional=gross_notional,
                realized_pnl=round(realized_pnl + open_gross_upnl - open_entry_fees, 2),
            ),
        }

    async def on_price_tick(self, product_id: str, ticker: dict[str, Any]) -> None:
        """Real-time sub-second mark-to-market & Stop-Loss/Take-Profit check."""
        self.risk_checks_count += 1
        now = time.time()
        self.last_risk_check_ts = now
        raw_price = float(ticker.get("price") or 0.0)
        if raw_price <= 0:
            return
        bb = float(ticker.get("best_bid") or 0.0)
        ba = float(ticker.get("best_ask") or 0.0)
        if bb > 0 and ba >= bb:
            mid = (bb + ba) * 0.5
            # Guard against anomalous outlier prints outside live BBO
            if (ba - bb) / mid <= 0.006 and (raw_price < bb * 0.9985 or raw_price > ba * 1.0015):
                price = round(mid, 6)
            else:
                price = raw_price
        else:
            price = raw_price

        if not hasattr(self, "_in_flight_pos_ids"):
            self._in_flight_pos_ids: set[str] = set()
        if not hasattr(self, "_recently_closed_ts"):
            self._recently_closed_ts: dict[str, float] = {}
        if now - self._recently_closed_ts.get(product_id, 0.0) < 15.0:
            return

        positions = [p for p in list_positions() if p["product_id"] == product_id]
        if not positions:
            return

        for pos in positions:
            if pos["id"] in self._in_flight_pos_ids:
                continue
            entry = float(pos["entry_price"])
            side = pos["side"]
            qty = float(pos["base_quantity"])
            margin = float(pos["margin_used_usd"])
            entry_fee = self._position_entry_fee(pos)
            exit_fee = round(price * qty * 0.0011, 2)

            if side == "LONG":
                gross_upnl = (price - entry) * qty
                hwm = max(float(pos["high_watermark_price"]), price)
            else:
                gross_upnl = (entry - price) * qty
                hwm = min(float(pos["high_watermark_price"]), price)

            upnl = round(gross_upnl - entry_fee - exit_fee, 2)
            upnl_pct = (upnl / margin) * 100.0 if margin > 0 else 0.0
            pos["mark_price"] = price
            pos["notional_usd"] = round(price * qty, 2)
            pos["unrealized_pnl"] = upnl
            pos["unrealized_pnl_pct"] = round(upnl_pct, 2)
            pos["high_watermark_price"] = hwm
            pos["updated_at"] = time.time()

            # 1. Reverse-Taper 3-Stage Profit Scale-Out (25% -> 40% -> 60% + Uncapped Runner):
            #    - TP1 (@ +1.35% move): sell 25% (keep 75% compounding), lock SL at +0.75% profit, uncap TP (+18%)
            #    - TP2 (@ +2.20% move): sell 40% of remaining, lock SL at +1.45% profit
            #    - TP3 (@ +3.20% move): sell 60% of remaining into climax, lock SL at +2.40% profit, trail final runner at 0.85%
            cur_sl = float(pos["stop_loss"])
            raw_move_pct = (
                ((price - entry) / entry) * 100.0
                if side == "LONG"
                else ((entry - price) / entry) * 100.0
            ) if entry > 0 else 0.0
            locked_sl_pct = (
                ((cur_sl - entry) / entry) * 100.0
                if side == "LONG"
                else ((entry - cur_sl) / entry) * 100.0
            ) if (entry > 0 and cur_sl > 0) else -10.0

            p_meta = INSTRUMENT_MAP.get(product_id, {})
            is_macro_p = (
                float(p_meta.get("max_leverage") or 5.0) >= 12.0
                or str(p_meta.get("root_symbol") or "") in {"CHN", "TEK", "US5", "AIP", "DEF", "MC", "GOL", "PAU", "SLR", "COP", "CL", "NGS", "PLT", "PLD"}
            )
            is_gold_p = product_id in ("PAU-20DEC30-CDE", "GOL-25NOV26-CDE")
            custom_tp1_px = float(self.custom_tp1_by_pid.get(product_id) or 0.0)
            # Option A Default: Pure 1:1.5 R:R (100% exit at Target 1.5R; TP1 50% scale-out is off unless explicitly enabled)
            tp1_disabled = custom_tp1_px <= 0
            if tp1_disabled:
                tp1_trig = 999999.0
            else:
                tp1_trig = (abs(custom_tp1_px - entry) / entry) * 100.0 if entry > 0 else 999999.0
            tp2_trig = 999999.0
            tp3_trig = 999999.0

            tp_stage = 0
            tp_frac = 0.0
            tp_sl_lock = 0.0
            runner_tp_mult = 0.045
            if raw_move_pct >= tp3_trig and locked_sl_pct < (1.30 if is_macro_p else 1.60):
                tp_stage = 3
                tp_frac = 0.50
                tp_sl_lock = 0.0135 if is_macro_p else 0.0165
                runner_tp_mult = 0.060 if is_macro_p else 0.085
            elif raw_move_pct >= tp2_trig and locked_sl_pct < (0.55 if is_macro_p else 0.70):
                tp_stage = 2
                tp_frac = 0.50
                tp_sl_lock = 0.0060 if is_macro_p else 0.0075
                runner_tp_mult = 0.045 if is_macro_p else 0.065
            elif raw_move_pct >= tp1_trig and locked_sl_pct < 0.25 and pos["id"] not in self._tp1_banked_ids:
                tp_stage = 1
                tp_frac = 0.50
                tp_sl_lock = 0.0030
                runner_tp_mult = 0.030 if is_macro_p else 0.045

            # If full Take-Profit target is already reached on this tick, let full close_position handle 100% exit
            cur_tp_val = float(pos.get("take_profit") or 0.0)
            if cur_tp_val > 0 and ((side == "LONG" and price >= cur_tp_val) or (side == "SHORT" and price <= cur_tp_val)):
                tp_stage = 0

            if tp_stage > 0:
                if not hasattr(self, "_in_flight_pos_ids"):
                    self._in_flight_pos_ids = set()
                self._in_flight_pos_ids.add(pos["id"])
                self._tp1_banked_ids.add(pos["id"])
                set_kv("tp1_banked_ids", list(self._tp1_banked_ids))
                if side == "LONG":
                    runner_sl = round(max(cur_sl, entry * (1.0 + tp_sl_lock)), 6)
                    runner_tp = round(max(float(pos["take_profit"]), entry * (1.0 + runner_tp_mult)), 6)
                else:
                    runner_sl = round(min(cur_sl, entry * (1.0 - tp_sl_lock)), 6)
                    runner_tp = round(min(float(pos["take_profit"]), entry * (1.0 - runner_tp_mult)), 6)
                try:
                    await self.scale_out_position(
                        pos["id"],
                        fraction=tp_frac,
                        reason=(
                            f"TP{tp_stage} Winner Scale-Out (+{raw_move_pct:.2f}% @ ${price:.4g}) — "
                            f"Banked {int(tp_frac * 100)}% & Set Runner SL +{tp_sl_lock * 100:.2f}% / TP +{runner_tp_mult * 100:.1f}%"
                        ),
                        new_sl=runner_sl,
                        new_tp=runner_tp,
                    )
                finally:
                    self._in_flight_pos_ids.discard(pos["id"])
                continue

            # 2. Aziz Hybrid Stop-Loss Ratchet (gives the 50% Runner wide breathing room):
            #    - Post-TP1 Runner (50% already banked, floor at +0.30%): wide 1.00% trail at +1.50% -> 0.85% at +2.20% -> 0.70% at +3.00%
            hwm_move_pct = (
                ((hwm - entry) / entry) * 100.0
                if side == "LONG"
                else ((entry - hwm) / entry) * 100.0
            ) if entry > 0 else 0.0

            has_banked_tp1 = (pos["id"] in self._tp1_banked_ids) or (locked_sl_pct >= 0.25)
            if pos.get("strategy_id") == "CHOP_RANGE_SCALP":
                # Standalone Chop Range Scalp Fee-Covering Lock (+0.30% lock once bounce moves +0.65%)
                if hwm_move_pct >= 0.65 and locked_sl_pct < 0.25:
                    be_sl = round(entry * (1.0 + 0.0030 if side == "LONG" else 1.0 - 0.0030), 6)
                    if (side == "LONG" and be_sl > pos["stop_loss"]) or (side == "SHORT" and be_sl < pos["stop_loss"]):
                        pos["stop_loss"] = be_sl
            else:
                if (has_banked_tp1 or hwm_move_pct >= tp1_trig) and locked_sl_pct < 0.25:
                    be_sl = round(entry * (1.0 + 0.0030 if side == "LONG" else 1.0 - 0.0030), 6)
                    if (side == "LONG" and be_sl > pos["stop_loss"]) or (side == "SHORT" and be_sl < pos["stop_loss"]):
                        pos["stop_loss"] = be_sl
                    runner_tp_target = round(
                        entry * (1.0 + (0.030 if is_macro_p else 0.045) if side == "LONG" else 1.0 - (0.030 if is_macro_p else 0.045)),
                        6,
                    )
                    if (side == "LONG" and runner_tp_target > pos["take_profit"]) or (
                        side == "SHORT" and runner_tp_target < pos["take_profit"]
                    ):
                        pos["take_profit"] = runner_tp_target
                else:
                    # Model 5: 1.0R Activation (+1.20% Macro / +1.55% Crypto) + Continuous 0.85% (0.65% Macro) HWM Trail (No 1.5R Cap)
                    be_trigger_pct = 1.20 if is_macro_p else 1.55
                    if hwm_move_pct >= be_trigger_pct:
                        if not has_banked_tp1 and locked_sl_pct < 0.28:
                            be_sl = round(entry * (1.0 + 0.0032 if side == "LONG" else 1.0 - 0.0032), 6)
                            if (side == "LONG" and be_sl > pos["stop_loss"]) or (side == "SHORT" and be_sl < pos["stop_loss"]):
                                pos["stop_loss"] = be_sl
                                locked_sl_pct = 0.32
                                has_banked_tp1 = True
                            trail_lbl = "0.65%" if is_macro_p else "0.85%"
                            self._log_event(
                                "RISK_GUARD",
                                "SUCCESS",
                                f"1.0R Trail Activated on {pos['display_name']} (+{hwm_move_pct:.2f}%) — Locked Fee BE & Trailing {trail_lbl} behind HWM (Uncapped)",
                            )
                        cur_tp_now = float(pos.get("take_profit") or 0.0)
                        cur_tp_dist_pct = (abs(cur_tp_now - entry) / entry * 100.0) if (entry > 0 and cur_tp_now > 0) else 0.0
                        # Remove legacy 1.5R default cap so 100% of contracts ride the 0.85% / 0.65% HWM trail uncapped
                        if cur_tp_now > 0 and cur_tp_dist_pct <= (2.15 if is_macro_p else 2.75):
                            pos["take_profit"] = 0.0
                            self.custom_tp2_by_pid[product_id] = -1.0
                            set_kv("custom_tp2_by_pid", self.custom_tp2_by_pid)

            trail_pct = 0.0
            if pos.get("strategy_id") != "CHOP_RANGE_SCALP":
                be_trigger_pct = 1.20 if is_macro_p else 1.55
                if hwm_move_pct >= be_trigger_pct or has_banked_tp1:
                    trail_pct = (0.65 if is_macro_p else 0.85) / 100.0

            if trail_pct > 0.0:
                if side == "LONG":
                    candidate_sl = round(hwm * (1.0 - trail_pct), 6)
                    if candidate_sl > pos["stop_loss"]:
                        pos["stop_loss"] = candidate_sl
                else:
                    candidate_sl = round(hwm * (1.0 + trail_pct), 6)
                    if candidate_sl < pos["stop_loss"]:
                        pos["stop_loss"] = candidate_sl

            upsert_position(pos)

            # Check Stop-Loss / Take-Profit triggers (with 3.5s flash-wick debounce on Stop-Loss)
            if not hasattr(self, "_sl_breach_since"):
                self._sl_breach_since: dict[str, float] = {}
            sl = float(pos["stop_loss"])
            tp = float(pos["take_profit"])
            pid_key = pos["id"]
            if side == "LONG":
                if sl > 0 and price <= sl:
                    first_breach = self._sl_breach_since.get(pid_key)
                    if first_breach is None:
                        self._sl_breach_since[pid_key] = now
                    elif now - first_breach >= 3.5:
                        self._sl_breach_since.pop(pid_key, None)
                        self._in_flight_pos_ids.add(pid_key)
                        try:
                            await self.close_position(
                                pid_key,
                                reason=f"Risk Guardian Stop-Loss triggered at ${price:.4g} (SL ${sl:.4g})",
                            )
                        finally:
                            self._in_flight_pos_ids.discard(pid_key)
                else:
                    self._sl_breach_since.pop(pid_key, None)
                    if tp > 0 and price >= tp:
                        self._in_flight_pos_ids.add(pid_key)
                        try:
                            await self.close_position(
                                pid_key,
                                reason=f"Risk Guardian Take-Profit target hit at ${price:.4g} (TP ${tp:.4g})",
                            )
                        finally:
                            self._in_flight_pos_ids.discard(pid_key)
            else:  # SHORT
                if sl > 0 and price >= sl:
                    first_breach = self._sl_breach_since.get(pid_key)
                    if first_breach is None:
                        self._sl_breach_since[pid_key] = now
                    elif now - first_breach >= 3.5:
                        self._sl_breach_since.pop(pid_key, None)
                        self._in_flight_pos_ids.add(pid_key)
                        try:
                            await self.close_position(
                                pid_key,
                                reason=f"Risk Guardian Short Stop-Loss triggered at ${price:.4g} (SL ${sl:.4g})",
                            )
                        finally:
                            self._in_flight_pos_ids.discard(pid_key)
                else:
                    self._sl_breach_since.pop(pid_key, None)
                    if tp > 0 and price <= tp:
                        self._in_flight_pos_ids.add(pid_key)
                        try:
                            await self.close_position(
                                pid_key,
                                reason=f"Risk Guardian Short Take-Profit target hit at ${price:.4g} (TP ${tp:.4g})",
                            )
                        finally:
                            self._in_flight_pos_ids.discard(pid_key)

    async def open_position(
        self,
        *,
        product_id: str,
        side: str,  # 'LONG' or 'SHORT'
        notional_usd: float | None = None,
        leverage: float | None = None,
        stop_loss_pct: float | None = None,
        take_profit_pct: float | None = None,
        strategy_id: str = "MANUAL_EXECUTION",
        rationale: str = "",
        spark_conviction: float = 0.0,
    ) -> dict[str, Any]:
        """Open a new LONG or SHORT position on a Coinbase Derivative or Spot pair."""
        async with self._lock:
            if product_id not in INSTRUMENT_MAP:
                raise ValueError(f"Unknown instrument: {product_id}")

            meta = INSTRUMENT_MAP[product_id]
            tk = market_hub.tickers[product_id]
            snap = quant_engine.snapshots.get(product_id, {})

            side = side.upper()
            if side not in ("LONG", "SHORT"):
                raise ValueError("side must be LONG or SHORT")

            # Route SPOT or Dated Monthly Futures to their canonical CDE Perpetual Future when available
            # (Perpetuals have 2x-5x tighter spreads and deeper top-of-book Maker fill liquidity than monthly dated contracts)
            prefer_derivs = bool(self.config.get("prefer_derivatives", True))
            is_dated_fut = (
                meta["contract_type"] == "PERP_FUTURE"
                and "PERP" not in str(meta.get("display_name") or "").upper()
            )
            if (
                (meta["contract_type"] == "SPOT" and (side == "SHORT" or (prefer_derivs and strategy_id != "MANUAL_DESK")))
                or (is_dated_fut and strategy_id != "MANUAL_DESK")
            ):
                perp_match = next(
                    (
                        p["product_id"]
                        for p in INSTRUMENT_MAP.values()
                        if p["contract_type"] == "PERP_FUTURE"
                        and "PERP" in str(p.get("display_name") or "").upper()
                        and p["root_symbol"] == meta["root_symbol"]
                    ),
                    None,
                )
                if not perp_match and meta["contract_type"] == "SPOT":
                    perp_match = next(
                        (
                            p["product_id"]
                            for p in INSTRUMENT_MAP.values()
                            if p["contract_type"] == "PERP_FUTURE"
                            and p["root_symbol"] == meta["root_symbol"]
                        ),
                        None,
                    )
                if perp_match:
                    cur_qvol = float(tk.get("quote_volume_24h") or 0.0)
                    perp_qvol = float(market_hub.tickers.get(perp_match, {}).get("quote_volume_24h") or 0.0)
                    if meta["contract_type"] == "SPOT" or perp_qvol >= cur_qvol * 0.8:
                        product_id = perp_match
                        meta = INSTRUMENT_MAP[product_id]
                    tk = market_hub.tickers[product_id]
                    snap = quant_engine.snapshots.get(product_id, {})
                elif side == "SHORT":
                    raise ValueError(
                        f"Spot instrument {product_id} cannot be shorted directly; use a CDE Perpetual Future."
                    )
                elif meta["contract_type"] == "SPOT" and not bool(self.config.get("allow_spot", False)):
                    raise ValueError(
                        f"Spot trading is disabled (allow_spot=False) and {product_id} has no matching CDE Perpetual Future."
                    )

            price = float(
                tk.get("price")
                or (tk.get("best_ask") if side == "LONG" else tk.get("best_bid"))
                or 0.0
            )
            if price <= 0:
                raise RuntimeError(f"Market price for {product_id} is not available yet.")

            is_intraday, sched_perp_lev, max_margin_util = self._cde_margin_schedule()
            max_lev = float(tk.get("max_leverage") or meta["max_leverage"] or 1.0)

            port = get_kv("portfolio") or {"initial_capital": 10000.0, "cash_balance": 10000.0, "realized_pnl": 0.0}
            cur_open_positions = list_positions()
            if any(p["product_id"] == product_id for p in cur_open_positions):
                raise RuntimeError(f"Position already open on {product_id}.")
            active_open_orders = self.open_orders if self.config.get("trading_mode") == "LIVE" else []
            if any(o.get("product_id") == product_id for o in active_open_orders):
                raise RuntimeError(f"Resting limit order already open on {product_id}.")
            cur_margin_used = sum(float(p["margin_used_usd"]) for p in cur_open_positions) + sum(
                float(o.get("hold_usd") or 0.0) for o in active_open_orders
            )
            if self.config.get("trading_mode") == "LIVE" and not is_intraday:
                ov_init_now = float((getattr(self, "live_overnight_measure", {}) or {}).get("initial_margin") or 0.0)
                cur_margin_used = max(cur_margin_used, ov_init_now)
            total_eq = max(50.0, float(port.get("initial_capital") or 10000.0) + float(port.get("realized_pnl") or 0.0))
            is_small_account = total_eq < 1500.0
            is_mid_account = 1500.0 <= total_eq < 6000.0
            is_live_mode = self.config.get("trading_mode") == "LIVE"

            if meta["contract_type"] == "PERP_FUTURE":
                ov_lev = float(tk.get("overnight_max_leverage") or meta.get("overnight_max_leverage") or min(max_lev, 4.0))
                sched_cap = (max_lev if is_intraday else ov_lev) if (is_live_mode or is_small_account or is_mid_account) else sched_perp_lev
                if leverage is not None:
                    req_lev = min(float(leverage), sched_cap)
                elif is_live_mode or is_small_account or is_mid_account:
                    # In LIVE Coinbase CFM (and sub-$6,000 accounts), use the contract's actual Coinbase CFM leverage
                    # (up to 20x intraday on Equity Index Perps / 10x on Crypto Perps, and exact overnight margin rate).
                    req_lev = sched_cap
                else:
                    req_lev = min(float(self.config.get("default_leverage", 4.0)), sched_perp_lev)
                eff_lev = max(1.0, min(max_lev, req_lev))
            else:
                eff_lev = 1.0

            base_notional = float(
                notional_usd or self.config.get("default_notional_usd") or round(total_eq * 0.14, 2)
            )
            is_vcp_setup = bool(snap.get("is_vcp")) or str(snap.get("regime") or "").startswith("VCP_MINERVINI")
            rvol_val = float(snap.get("relative_volume") or 1.0)
            if notional_usd is None and strategy_id != "MANUAL_EXECUTION":
                conv_score = max(float(spark_conviction or 0.0), float(snap.get("conviction_abs") or 0.0))
                hmm_conf_val = float(snap.get("hmm_confidence") or 50.0)
                if meta["contract_type"] == "PERP_FUTURE":
                    if is_small_account:
                        # Small-account ($250-$1,500) Cash-Margin tiers: 14% / 19% / 25% of equity per position
                        if (conv_score >= 75.0 and hmm_conf_val >= 80.0) or (is_vcp_setup and conv_score >= 66.0 and rvol_val >= 1.15):
                            target_cash_margin = round(total_eq * 0.25, 2)
                        elif conv_score >= 65.0 or is_vcp_setup:
                            target_cash_margin = round(total_eq * 0.19, 2)
                        else:
                            target_cash_margin = round(total_eq * 0.14, 2)
                    elif is_mid_account:
                        # Mid-account ($1,500-$6,000, e.g. $3,396 competition bankroll) Sniper Sizing Tiers:
                        # 16.5% / 20.0% / 24.0% (~$2.0k-$2.9k notional at 4x); A+ VCP_MINERVINI gets 24.0%
                        if is_vcp_setup:
                            if conv_score >= 66.0 and rvol_val >= 1.15:
                                target_cash_margin = round(total_eq * 0.24, 2)
                            else:
                                target_cash_margin = round(total_eq * 0.185, 2)
                        elif conv_score >= 75.0 and hmm_conf_val >= 80.0:
                            target_cash_margin = round(total_eq * 0.22, 2)
                        elif conv_score >= 62.0:
                            target_cash_margin = round(total_eq * 0.20, 2)
                        else:
                            target_cash_margin = round(total_eq * 0.165, 2)
                    else:
                        # Size CDE Perpetuals proportionally by % of Equity Cash Margin (6.0% / 8.0% / 10.5% cash deployed per position)
                        if (conv_score >= 75.0 and hmm_conf_val >= 80.0) or (is_vcp_setup and conv_score >= 66.0 and rvol_val >= 1.15):
                            target_cash_margin = round(total_eq * 0.105, 2)
                        elif conv_score >= 65.0 or is_vcp_setup:
                            target_cash_margin = round(total_eq * 0.080, 2)
                        else:
                            target_cash_margin = round(total_eq * 0.060, 2)
                    # Standardize target notional across all contracts using default_leverage (4.0x intraday / 3.0x overnight, or 4.5x on A+ VCP)
                    base_sizing_lev = 4.5 if (is_intraday and is_vcp_setup and rvol_val >= 1.15) else float(self.config.get("default_leverage") or 4.0)
                    sizing_lev = min(eff_lev, base_sizing_lev, 4.5 if (is_intraday and is_vcp_setup) else sched_perp_lev)
                    target_notional = round(target_cash_margin * sizing_lev, 2)
                else:
                    if is_small_account:
                        target_notional = max(15.0, round(total_eq * (0.16 if conv_score >= 65.0 else 0.13), 2))
                    elif is_mid_account:
                        target_notional = max(50.0, round(total_eq * (0.14 if conv_score >= 65.0 else 0.11), 2))
                    elif conv_score >= 65.0:
                        target_notional = round(total_eq * 0.090, 2)
                    else:
                        target_notional = round(total_eq * 0.070, 2)
            else:
                target_notional = base_notional
            contract_size = float(tk.get("contract_size") or meta["contract_size"] or 1.0)

            if meta["contract_type"] == "PERP_FUTURE":
                unit_notional = price * contract_size
                min_lot_margin = unit_notional / eff_lev
                if min_lot_margin > (total_eq * 0.38):
                    raise RuntimeError(
                        f"1-contract margin (${min_lot_margin:.2f}) on {product_id} exceeds 38% single-position cap (${total_eq * 0.38:.2f}) for ${total_eq:.2f} account."
                    )
                contracts = max(1.0, round(target_notional / unit_notional))
                if is_vcp_setup and contracts < 2.0 and (unit_notional * 2.0) <= (total_eq * 0.90):
                    contracts = 2.0
                if (is_small_account or is_mid_account) and (
                    ((contracts * unit_notional) / eff_lev) > (total_eq * 0.38)
                    or (contracts * unit_notional) > (total_eq * 1.05)
                ):
                    max_by_notional = max(1, int((total_eq * 1.05) // unit_notional))
                    max_by_margin = max(1, int((total_eq * 0.38) // min_lot_margin))
                    contracts = float(min(contracts, max_by_notional, max_by_margin))
                base_qty = contracts * contract_size
                actual_notional = base_qty * price
            else:
                contracts = round(target_notional / price, 6)
                base_qty = contracts
                actual_notional = base_qty * price

            margin_required = actual_notional / eff_lev
            fee_rate = self._maker_fee_rate(meta["contract_type"])
            fee_usd = actual_notional * fee_rate

            max_allowed_margin = total_eq * max_margin_util
            if (cur_margin_used + margin_required) > max_allowed_margin:
                regime_lbl = "Intraday 65%" if is_intraday else "Overnight 60%"
                raise RuntimeError(
                    f"CDE {regime_lbl} margin buffer guard: ${cur_margin_used + margin_required:.0f} would exceed ${max_allowed_margin:.0f} cap."
                )
            if float(port["cash_balance"]) < (margin_required + fee_usd):
                raise RuntimeError(
                    f"Insufficient available cash (${port['cash_balance']:.2f}) for margin ${margin_required:.2f}."
                )

            # Check if we are in LIVE mode with configured Coinbase credentials
            venue = "PAPER_SIM"
            use_post_only = strategy_id != "MANUAL_DESK"
            if strategy_id == "MANUAL_DESK":
                self.last_closed_by_pid.pop(product_id, None)
                root_sym_clear = meta.get("root_symbol")
                if root_sym_clear:
                    self.last_closed_by_root.pop(root_sym_clear, None)
            if self.config.get("trading_mode") == "LIVE" and settings.coinbase_configured:
                order_side = "BUY" if side == "LONG" else "SELL"
                live_resp = await market_hub.place_live_coinbase_order(
                    product_id=product_id,
                    side=order_side,
                    base_size=contracts if meta["contract_type"] == "PERP_FUTURE" else base_qty,
                    post_only=use_post_only,
                    limit_price=price,
                )
                placed_oid = str((live_resp.get("success_response") or {}).get("order_id") or "")
                if not live_resp.get("success") or not placed_oid:
                    return None
                venue = "COINBASE_LIVE"
                if placed_oid and use_post_only:
                    self.open_orders.append(
                        {
                            "order_id": placed_oid,
                            "product_id": product_id,
                            "display_name": meta["display_name"],
                            "side": order_side,
                            "position_side": side,
                            "contracts": round(contracts, 4),
                            "base_quantity": round(base_qty, 6),
                            "limit_price": price,
                            "mark_price": price,
                            "notional_usd": round(actual_notional, 2),
                            "hold_usd": round(margin_required, 2),
                            "post_only": True,
                            "completion_pct": 0.0,
                            "created_time": "",
                        }
                    )
                    set_kv("live_open_orders", self.open_orders)

            is_macro_perp = (
                float(meta.get("max_leverage") or 5.0) >= 12.0
                or str(meta.get("root_symbol") or "") in {"CHN", "TEK", "US5", "AIP", "DEF", "MC", "GOL", "PAU", "SLR", "COP", "CL", "NGS", "PLT", "PLD"}
            )
            vcp_t3 = float(snap.get("vcp_t3_pct") or 0.0)
            vcp_t1 = float(snap.get("vcp_t1_pct") or 0.0)
            if strategy_id == "CHOP_RANGE_SCALP":
                default_sl_cap = 0.55
                default_tp_cap = 1.25
            elif snap.get("is_vcp") and vcp_t3 > 0:
                default_sl_cap = max(0.50 if is_macro_perp else 0.65, min(0.85 if is_macro_perp else 1.15, round(vcp_t3 * 0.95, 2)))
                default_tp_cap = max(1.50 if is_macro_perp else 1.95, min(2.20 if is_macro_perp else 2.85, round(vcp_t1 * 1.35, 2)))
            else:
                default_sl_cap = 1.25 if is_macro_perp else 1.65
                default_tp_cap = 1.88 if is_macro_perp else 2.48
            sl_pct = min(default_sl_cap, float(stop_loss_pct or default_sl_cap)) / 100.0
            tp_pct = min(default_tp_cap, float(take_profit_pct or default_tp_cap)) / 100.0

            if side == "LONG":
                sl_price = round(price * (1.0 - sl_pct), 6)
                tp_price = round(price * (1.0 + tp_pct), 6) if strategy_id == "CHOP_RANGE_SCALP" else 0.0
            else:
                sl_price = round(price * (1.0 + sl_pct), 6)
                tp_price = round(price * (1.0 - tp_pct), 6) if strategy_id == "CHOP_RANGE_SCALP" else 0.0

            now = time.time()
            pos_id = f"pos-{int(now * 1000)}-{secrets.token_hex(3)}"
            alpha_val = float(snap.get("alpha_score") or 0.0)
            if not rationale:
                rationale = snap.get("quant_summary") or f"{strategy_id} signal on {product_id}"

            pos = {
                "id": pos_id,
                "product_id": product_id,
                "display_name": meta["display_name"],
                "contract_type": meta["contract_type"],
                "side": side,
                "contracts": round(contracts, 4),
                "contract_size": contract_size,
                "base_quantity": round(base_qty, 6),
                "leverage": round(eff_lev, 2),
                "entry_price": price,
                "mark_price": price,
                "notional_usd": round(actual_notional, 2),
                "margin_used_usd": round(margin_required, 2),
                "stop_loss": sl_price,
                "take_profit": tp_price,
                "high_watermark_price": price,
                "unrealized_pnl": round(-fee_usd, 2),
                "unrealized_pnl_pct": round((-fee_usd / margin_required) * 100.0 if margin_required > 0 else 0.0, 2),
                "strategy_id": strategy_id,
                "alpha_score": alpha_val,
                "spark_conviction": round(spark_conviction or abs(alpha_val), 1),
                "spark_rationale": rationale,
                "opened_at": now,
                "updated_at": now,
            }
            if not (venue == "COINBASE_LIVE" and use_post_only):
                upsert_position(pos)
                port["cash_balance"] = round(
                    float(port["cash_balance"]) - margin_required - fee_usd, 2
                )
                port["total_fees"] = round(float(port.get("total_fees") or 0.0) + fee_usd, 2)
                set_kv("portfolio", port)

            trade_rec = {
                "id": f"trd-{int(now * 1000)}-{secrets.token_hex(3)}",
                "product_id": product_id,
                "display_name": meta["display_name"],
                "contract_type": meta["contract_type"],
                "action": f"OPEN_{side}",
                "side": "BUY" if side == "LONG" else "SELL",
                "position_side": side,
                "price": price,
                "base_quantity": round(base_qty, 6),
                "contracts": round(contracts, 4),
                "notional_usd": round(actual_notional, 2),
                "leverage": round(eff_lev, 2),
                "fee_usd": round(fee_usd, 2),
                "realized_pnl": 0.0,
                "realized_pnl_pct": 0.0,
                "strategy_id": strategy_id,
                "alpha_score": alpha_val,
                "spark_conviction": round(spark_conviction or abs(alpha_val), 1),
                "rationale": rationale,
                "venue": venue,
                "created_at": now,
            }
            insert_trade(trade_rec)
            self.last_trade_ts = now
            if venue == "COINBASE_LIVE":
                notify_trade_opened(trade_rec)

            ev = self._log_event(
                "EXECUTION",
                "SUCCESS",
                f"Opened {side} {meta['display_name']} ({contracts:g} contracts @ ${price:.4g}, {eff_lev}x, Notional ${actual_notional:.0f}) via {strategy_id}",
                {"trade": trade_rec, "position": pos},
            )
            await self._broadcast(
                {
                    "type": "algo_event",
                    "event": ev,
                    "portfolio": self.get_portfolio_summary(),
                    "trade": trade_rec,
                }
            )
            return pos

    async def add_contracts_to_position(
        self,
        pos_id: str,
        contracts_to_add: float = 1.0,
        user_email: str = "manual",
    ) -> dict[str, Any]:
        """Manually add +N contracts to an existing open position and update Entry, Stop-Loss, Take-Profit, and PnL."""
        async with self._lock:
            positions = list_positions()
            pos = next((p for p in positions if p["id"] == pos_id), None)
            if not pos:
                raise RuntimeError("Position not found or already closed.")

            pid = pos["product_id"]
            meta = INSTRUMENT_MAP[pid]
            tk = market_hub.tickers.get(pid, {})
            side = pos["side"]
            price = float(tk.get("price") or pos["mark_price"] or 0.0)
            if price <= 0:
                raise RuntimeError(f"No live mark price available for {pid}.")

            old_entry = float(pos["entry_price"])
            old_qty = float(pos["base_quantity"])
            old_contracts = float(pos["contracts"] or 1.0)
            old_margin = float(pos["margin_used_usd"])
            old_sl = float(pos.get("stop_loss") or 0.0)
            old_tp = float(pos.get("take_profit") or 0.0)
            eff_lev = float(pos["leverage"] or 1.0)
            csize = float(pos["contract_size"] or meta.get("contract_size") or 1.0)

            if pos["contract_type"] == "PERP_FUTURE":
                add_contracts = max(1.0, float(round(contracts_to_add)))
                add_qty = add_contracts * csize
            else:
                add_contracts = max(0.0001, float(contracts_to_add))
                add_qty = round(old_qty * add_contracts, 6)

            add_notional = add_qty * price
            add_margin = add_notional / eff_lev
            fee_rate = self._taker_fee_rate(pos["contract_type"])
            add_fee = round(add_notional * fee_rate, 2)

            port = get_kv("portfolio") or {}
            total_eq = max(50.0, float(port.get("initial_capital") or 10000.0) + float(port.get("realized_pnl") or 0.0))
            if (old_margin + add_margin) > (total_eq * 0.38) or (old_qty + add_qty) * price > (total_eq * 1.05):
                raise RuntimeError(
                    f"Scale-in rejected: Total position margin (${old_margin + add_margin:.2f}) or notional (${(old_qty + add_qty) * price:.2f}) would exceed single-position cap (38% margin / 105% notional) for ${total_eq:.2f} account."
                )
            if float(port.get("cash_balance") or 0.0) < (add_margin + add_fee):
                raise RuntimeError(
                    f"Insufficient available margin (${float(port.get('cash_balance') or 0.0):.2f}) to add +{int(add_contracts)}x {meta['display_name']} (${add_margin + add_fee:.2f} required)."
                )

            venue = "PAPER_SIM"
            if self.config.get("trading_mode") == "LIVE" and settings.coinbase_configured:
                order_side = "BUY" if side == "LONG" else "SELL"
                live_res = await market_hub.place_live_coinbase_order(
                    product_id=pid,
                    side=order_side,
                    base_size=add_contracts if pos["contract_type"] == "PERP_FUTURE" else add_qty,
                    post_only=False,
                    limit_price=price,
                )
                if not live_res.get("success"):
                    err_msg = (
                        (live_res.get("error_response") or {}).get("message")
                        or (live_res.get("error_response") or {}).get("error")
                        or live_res.get("error")
                        or "Coinbase order rejected"
                    )
                    raise RuntimeError(f"Coinbase CFM rejected scale-in: {err_msg}")
                venue = "COINBASE_LIVE"

            new_qty = round(old_qty + add_qty, 6)
            new_contracts = round(old_contracts + add_contracts, 4)
            new_entry = round(((old_entry * old_qty) + (price * add_qty)) / new_qty, 6)
            new_margin = round(old_margin + add_margin, 2)
            prev_entry_fee = float(pos.get("entry_fee_usd") or round(old_entry * old_qty * fee_rate, 2))
            total_entry_fee = round(prev_entry_fee + add_fee, 2)
            exit_fee_est = round(price * new_qty * fee_rate, 2)
            gross_upnl = ((price - new_entry) if side == "LONG" else (new_entry - price)) * new_qty

            is_macro_perp = (
                float(meta.get("max_leverage") or 5.0) >= 12.0
                or str(meta.get("root_symbol") or "") in {"CHN", "TEK", "US5", "AIP", "DEF", "MC", "GOL", "PAU", "SLR", "COP", "CL", "NGS", "PLT", "PLD"}
            )
            default_sl_pct = 0.0125 if is_macro_perp else 0.0165
            default_tp_pct = 0.0188 if is_macro_perp else 0.0248
            sl_dist_pct = (
                abs(old_entry - old_sl) / old_entry
                if (old_sl > 0 and old_entry > 0 and ((side == "LONG" and old_sl < old_entry) or (side == "SHORT" and old_sl > old_entry)))
                else default_sl_pct
            )
            tp_dist_pct = (
                abs(old_tp - old_entry) / old_entry
                if (old_tp > 0 and old_entry > 0)
                else default_tp_pct
            )
            if side == "LONG":
                new_sl = round(new_entry * (1.0 - sl_dist_pct), 6)
                if old_sl > 0 and old_entry > 0 and old_sl >= old_entry:
                    new_sl = max(old_sl, new_sl)
                new_tp = round(new_entry * (1.0 + tp_dist_pct), 6)
            else:
                new_sl = round(new_entry * (1.0 + sl_dist_pct), 6)
                if old_sl > 0 and old_entry > 0 and old_sl <= old_entry:
                    new_sl = min(old_sl, new_sl)
                new_tp = round(new_entry * (1.0 - tp_dist_pct), 6)

            old_tp1 = float(pos.get("tp1_price") or self.custom_tp1_by_pid.get(pid) or 0.0)
            if old_tp1 > 0 and old_entry > 0:
                tp1_dist_pct = abs(old_tp1 - old_entry) / old_entry
                new_tp1 = round(
                    new_entry * (1.0 + tp1_dist_pct) if side == "LONG" else new_entry * (1.0 - tp1_dist_pct),
                    6,
                )
                pos["tp1_price"] = new_tp1
                self.custom_tp1_by_pid[pid] = new_tp1

            pos["entry_price"] = new_entry
            pos["contracts"] = new_contracts
            pos["base_quantity"] = new_qty
            pos["margin_used_usd"] = new_margin
            pos["mark_price"] = price
            pos["notional_usd"] = round(price * new_qty, 2)
            pos["entry_fee_usd"] = total_entry_fee
            pos["round_trip_fee_usd"] = round(total_entry_fee + exit_fee_est, 2)
            pos["gross_unrealized_pnl"] = round(gross_upnl, 2)
            pos["unrealized_pnl"] = round(gross_upnl - total_entry_fee - exit_fee_est, 2)
            pos["unrealized_pnl_pct"] = round((pos["unrealized_pnl"] / new_margin) * 100.0, 2) if new_margin > 0 else 0.0
            pos["stop_loss"] = new_sl
            pos["take_profit"] = new_tp
            pos["updated_at"] = time.time()
            upsert_position(pos)

            port["cash_balance"] = round(float(port.get("cash_balance") or 0.0) - add_margin - add_fee, 2)
            port["total_fees"] = round(float(port.get("total_fees") or 0.0) + add_fee, 2)
            set_kv("portfolio", port)

            now = time.time()
            snap = quant_engine.snapshots.get(pid, {})
            reason = f"Manual Pyramid Add-On (+{int(add_contracts)}x @ ${price:.4g} -> {int(new_contracts)}x Avg ${new_entry:.4g}) by {user_email}"
            trade_rec = {
                "id": f"trd-{int(now * 1000)}-{secrets.token_hex(3)}",
                "product_id": pid,
                "display_name": meta["display_name"],
                "contract_type": meta["contract_type"],
                "action": f"OPEN_{side}",
                "side": "BUY" if side == "LONG" else "SELL",
                "position_side": side,
                "price": price,
                "base_quantity": round(add_qty, 6),
                "contracts": round(add_contracts, 4),
                "notional_usd": round(add_notional, 2),
                "leverage": round(eff_lev, 2),
                "fee_usd": add_fee,
                "realized_pnl": 0.0,
                "realized_pnl_pct": 0.0,
                "strategy_id": pos["strategy_id"],
                "alpha_score": float(snap.get("alpha_score") or pos["alpha_score"]),
                "spark_conviction": float(snap.get("conviction_abs") or pos["spark_conviction"]),
                "rationale": reason,
                "venue": venue,
                "created_at": now,
            }
            insert_trade(trade_rec)
            self.last_trade_ts = now
            if venue == "COINBASE_LIVE":
                notify_trade_opened(trade_rec)

            ev = self._log_event(
                "EXECUTION",
                "SUCCESS",
                f"Added +{int(add_contracts)}x to {side} {meta['display_name']} @ ${price:.4g} (Now {int(new_contracts)}x · Avg ${new_entry:.4g})",
                {"trade": trade_rec, "position": pos},
            )
            await self._broadcast(
                {
                    "type": "algo_event",
                    "event": ev,
                    "portfolio": self.get_portfolio_summary(),
                    "trade": trade_rec,
                }
            )
            return pos

    async def update_position_brackets(
        self,
        pos_id: str,
        stop_loss: float | None = None,
        take_profit: float | None = None,
        tp1_price: float | None = None,
        user_email: str = "manual",
    ) -> dict[str, Any]:
        """Update Stop-Loss, TP1 (50% scale-out), and/or TP2 (full Take-Profit) on an open position."""
        async with self._lock:
            positions = list_positions()
            pos = next((p for p in positions if p["id"] == pos_id), None)
            if not pos:
                raise RuntimeError("Position not found or already closed.")

            pid = pos["product_id"]
            changes: list[str] = []
            if stop_loss is not None:
                old_sl = float(pos.get("stop_loss") or 0.0)
                if stop_loss <= 0:
                    pos["stop_loss"] = 0.0
                    changes.append(f"SL removed (was ${old_sl:.4g})")
                else:
                    pos["stop_loss"] = round(float(stop_loss), 6)
                    changes.append(f"SL ${old_sl:.4g} → ${pos['stop_loss']:.4g}")
            if take_profit is not None:
                old_tp = float(pos.get("take_profit") or 0.0)
                if take_profit <= 0:
                    pos["take_profit"] = 0.0
                    changes.append(f"TP2 removed (was ${old_tp:.4g})")
                else:
                    pos["take_profit"] = round(float(take_profit), 6)
                    changes.append(f"TP2 ${old_tp:.4g} → ${pos['take_profit']:.4g}")
            if tp1_price is not None:
                if tp1_price < 0:
                    self.custom_tp1_by_pid[pid] = -1.0
                    set_kv("custom_tp1_by_pid", self.custom_tp1_by_pid)
                    pos["tp1_price"] = -1.0
                    changes.append("TP1 removed (100% rides to TP2)")
                elif tp1_price == 0:
                    self.custom_tp1_by_pid.pop(pid, None)
                    set_kv("custom_tp1_by_pid", self.custom_tp1_by_pid)
                    pos.pop("tp1_price", None)
                    changes.append("TP1 restored to default")
                else:
                    self.custom_tp1_by_pid[pid] = round(float(tp1_price), 6)
                    set_kv("custom_tp1_by_pid", self.custom_tp1_by_pid)
                    pos["tp1_price"] = self.custom_tp1_by_pid[pid]
                    changes.append(f"TP1 → ${pos['tp1_price']:.4g}")

            pos["updated_at"] = time.time()
            upsert_position(pos)
            set_kv("live_positions_saved", list_positions())

            ev = self._log_event(
                "RISK_GUARDIAN",
                "INFO",
                f"Updated {pos['display_name']} brackets ({', '.join(changes) or 'no change'}) by {user_email}",
                {"position": pos},
            )
            await self._broadcast(
                {
                    "type": "algo_event",
                    "event": ev,
                    "portfolio": self.get_portfolio_summary(),
                }
            )
            return pos

    async def close_position(
        self, pos_id: str, reason: str = "Manual Close"
    ) -> dict[str, Any] | None:
        """Close an open LONG or SHORT position and realize PnL."""
        async with self._lock:
            positions = list_positions()
            pos = next((p for p in positions if p["id"] == pos_id), None)
            if not pos:
                return None

            pid = pos["product_id"]
            now_chk = time.time()
            if not hasattr(self, "_recently_closed_ts"):
                self._recently_closed_ts = {}
            if now_chk - self._recently_closed_ts.get(pid, 0.0) < 15.0:
                delete_position(pos_id)
                if pid in self.custom_tp1_by_pid:
                    self.custom_tp1_by_pid.pop(pid, None)
                    set_kv("custom_tp1_by_pid", self.custom_tp1_by_pid)
                return None
            tk = market_hub.tickers.get(pid, {})
            side = pos["side"]
            exit_price = float(
                tk.get("price")
                or pos["mark_price"]
                or (tk.get("best_bid") if side == "LONG" else tk.get("best_ask"))
                or pos["entry_price"]
            )
            entry_price = float(pos["entry_price"])
            qty = float(pos["base_quantity"])
            margin = float(pos["margin_used_usd"])
            notional_exit = exit_price * qty
            is_tp_limit = "Take-Profit" in reason or "Rotation" in reason or "Stub" in reason
            entry_fee = self._position_entry_fee(pos)
            if self.config.get("trading_mode") == "LIVE" and pos["contract_type"] == "PERP_FUTURE":
                fee_usd = round(notional_exit * 0.00100 + 0.11 * max(1.0, float(pos.get("contracts") or 1.0)), 2)
            else:
                exit_fee_rate = (
                    self._maker_fee_rate(pos["contract_type"])
                    if is_tp_limit
                    else self._taker_fee_rate(pos["contract_type"])
                )
                fee_usd = round(notional_exit * exit_fee_rate, 2)

            if side == "LONG":
                gross_pnl = (exit_price - entry_price) * qty
            else:
                gross_pnl = (entry_price - exit_price) * qty

            # Round-trip net realized PnL deducts both the entry fee (paid on open) and exit fee (paid on close)
            net_pnl = round(gross_pnl - entry_fee - fee_usd, 2)
            pnl_pct = (net_pnl / margin) * 100.0 if margin > 0 else 0.0

            venue = "PAPER_SIM"
            if self.config.get("trading_mode") == "LIVE" and settings.coinbase_configured:
                resting_oids = [
                    str(o["order_id"])
                    for o in self.open_orders
                    if o.get("product_id") == pid and o.get("order_id")
                ]
                if resting_oids:
                    try:
                        await market_hub.cancel_live_coinbase_orders(resting_oids)
                    except Exception:
                        pass
                close_side = "SELL" if side == "LONG" else "BUY"
                live_close_res = await market_hub.place_live_coinbase_order(
                    product_id=pid,
                    side=close_side,
                    base_size=(
                        pos["contracts"]
                        if pos["contract_type"] == "PERP_FUTURE"
                        else qty
                    ),
                    post_only=False,
                    limit_price=None,
                )
                if not live_close_res.get("success"):
                    err_msg = (
                        (live_close_res.get("error_response") or {}).get("message")
                        or (live_close_res.get("error_response") or {}).get("error")
                        or live_close_res.get("error")
                        or "Coinbase close order rejected"
                    )
                    self._log_event(
                        "RISK_GUARD",
                        "WARN",
                        f"Live close order for {pid} was not confirmed ({err_msg}) — retaining position for retry.",
                    )
                    return None
                venue = "COINBASE_LIVE"

            self._recently_closed_ts[pid] = time.time()
            delete_position(pos_id)
            if pid in self.custom_tp1_by_pid:
                self.custom_tp1_by_pid.pop(pid, None)
                set_kv("custom_tp1_by_pid", self.custom_tp1_by_pid)

            port = get_kv("portfolio")
            # entry_fee was already deducted from cash_balance when opened; return margin + gross_pnl - exit fee
            port["cash_balance"] = round(
                float(port["cash_balance"]) + margin + gross_pnl - fee_usd, 2
            )
            port["realized_pnl"] = round(
                float(port.get("realized_pnl") or 0.0) + net_pnl, 2
            )
            port["total_fees"] = round(float(port.get("total_fees") or 0.0) + fee_usd, 2)
            if net_pnl >= 0:
                port["win_count"] = int(port.get("win_count") or 0) + 1
            else:
                port["loss_count"] = int(port.get("loss_count") or 0) + 1
            set_kv("portfolio", port)

            now = time.time()
            trade_rec = {
                "id": f"trd-{int(now * 1000)}-{secrets.token_hex(3)}",
                "product_id": pid,
                "display_name": pos["display_name"],
                "contract_type": pos["contract_type"],
                "action": f"CLOSE_{side}",
                "side": "SELL" if side == "LONG" else "BUY",
                "position_side": side,
                "price": exit_price,
                "base_quantity": round(qty, 6),
                "contracts": pos["contracts"],
                "notional_usd": round(notional_exit, 2),
                "leverage": pos["leverage"],
                "fee_usd": round(fee_usd, 2),
                "realized_pnl": round(net_pnl, 2),
                "realized_pnl_pct": round(pnl_pct, 2),
                "strategy_id": pos["strategy_id"],
                "alpha_score": pos["alpha_score"],
                "spark_conviction": pos["spark_conviction"],
                "rationale": reason,
                "venue": venue,
                "created_at": now,
            }
            insert_trade(trade_rec)
            self.last_trade_ts = now
            if venue == "COINBASE_LIVE":
                asyncio.create_task(self._run_trade_autopsy_and_alert(trade_rec, pos))
            if "Front-Loaded Loser Cut" in reason:
                self.last_squeeze_ts_by_side[side] = now
                set_kv("last_squeeze_ts_by_side", self.last_squeeze_ts_by_side)
            if "Recovered Loser-Stub Exit" not in reason:
                # Cool 2h locks out re-entry for 2 hours (now + 3600s); profitable exits pause 10m vs 60m for losses
                if "Cool 2h" in reason or "Manual" in reason:
                    cd_stamp = (now + 3600.0) if "Cool 2h" in reason else (now - 2100.0)
                else:
                    cd_stamp = (now - 2100.0) if net_pnl > 0 else now
                self.last_closed_by_pid[pid] = cd_stamp
                root_sym = INSTRUMENT_MAP.get(pid, {}).get("root_symbol")
                if root_sym:
                    self.last_closed_by_root[root_sym] = cd_stamp
                set_kv("last_closed_by_pid", self.last_closed_by_pid)
                set_kv("last_closed_by_root", self.last_closed_by_root)
            if "Stop-Loss" in reason and net_pnl < 0:
                self.last_squeeze_ts_by_side[side] = now
                set_kv("last_squeeze_ts_by_side", self.last_squeeze_ts_by_side)

            self._tp1_banked_ids.discard(pos_id)
            self._trimmed_loser_ids.discard(pos_id)
            self._scaled_in_ids.discard(pos_id)
            set_kv("tp1_banked_ids", list(self._tp1_banked_ids))
            set_kv("trimmed_loser_ids", list(self._trimmed_loser_ids))
            set_kv("scaled_in_ids", list(self._scaled_in_ids))

            ev = self._log_event(
                "EXECUTION",
                "SUCCESS" if net_pnl >= 0 else "WARN",
                f"Closed {side} {pos['display_name']} @ ${exit_price:.4g} | Net PnL: ${net_pnl:+.2f} ({pnl_pct:+.2f}%) — {reason}",
                {"trade": trade_rec},
            )
            await self._broadcast(
                {
                    "type": "algo_event",
                    "event": ev,
                    "portfolio": self.get_portfolio_summary(),
                    "trade": trade_rec,
                }
            )
            return trade_rec

    async def _run_trade_autopsy_and_alert(
        self, trade_rec: dict[str, Any], pos: dict[str, Any]
    ) -> None:
        """Run post-mortem autopsy with DGX Spark and dispatch Telegram alert."""
        autopsy = None
        try:
            autopsy = await spark_service.generate_trade_autopsy(trade_rec, pos)
        except Exception as exc:
            logger.debug("Autopsy task failed: %s", exc)
        try:
            notify_trade_closed(trade_rec, autopsy)
        except Exception as exc:
            logger.debug("Trade closed notification failed: %s", exc)

    async def scale_out_position(
        self,
        pos_id: str,
        fraction: float = 0.5,
        reason: str = "Partial Scale-Out",
        new_sl: float | None = None,
        new_tp: float | None = None,
    ) -> dict[str, Any] | None:
        """Close a fraction (e.g. 50%) of an open position to bank profit or trim loser risk."""
        async with self._lock:
            positions = list_positions()
            pos = next((p for p in positions if p["id"] == pos_id), None)
            if not pos:
                return None

            pid = pos["product_id"]
            tk = market_hub.tickers.get(pid, {})
            side = pos["side"]
            exit_price = float(
                tk.get("price")
                or pos["mark_price"]
                or (tk.get("best_bid") if side == "LONG" else tk.get("best_ask"))
                or pos["entry_price"]
            )
            entry_price = float(pos["entry_price"])
            qty = float(pos["base_quantity"])
            contracts = float(pos["contracts"])
            margin = float(pos["margin_used_usd"])
            csize = float(pos["contract_size"] or 1.0)

            # If a Perp position only has 1 integer contract, we cannot split 0.5 contracts on CDE:
            # if TP1 hit (new_sl provided), convert the 1 contract into a risk-free runner; otherwise skip split.
            if pos["contract_type"] == "PERP_FUTURE" and contracts < 2.0:
                if new_sl is not None:
                    pos["stop_loss"] = new_sl
                if new_tp is not None:
                    pos["take_profit"] = new_tp
                upsert_position(pos)
                return None

            if pos["contract_type"] == "PERP_FUTURE":
                close_contracts = max(1.0, min(contracts - 1.0, float(round(contracts * fraction))))
                close_qty = close_contracts * csize
            else:
                close_qty = round(qty * fraction, 6)
                close_contracts = close_qty
            if close_qty <= 0 or close_qty >= qty * 0.98:
                return None

            actual_frac = close_qty / qty
            close_margin = round(margin * actual_frac, 2)
            notional_exit = exit_price * close_qty
            is_tp1_maker = "TP" in reason
            entry_fee_rate = self._maker_fee_rate(pos["contract_type"])
            exit_fee_rate = (
                self._maker_fee_rate(pos["contract_type"])
                if is_tp1_maker
                else self._taker_fee_rate(pos["contract_type"])
            )
            entry_fee_slice = round(entry_price * close_qty * entry_fee_rate, 2)
            fee_usd = round(notional_exit * exit_fee_rate, 2)

            if side == "LONG":
                gross_pnl = (exit_price - entry_price) * close_qty
            else:
                gross_pnl = (entry_price - exit_price) * close_qty

            net_pnl = round(gross_pnl - entry_fee_slice - fee_usd, 2)
            pnl_pct = (net_pnl / close_margin) * 100.0 if close_margin > 0 else 0.0

            venue = "PAPER_SIM"
            if self.config.get("trading_mode") == "LIVE" and settings.coinbase_configured:
                close_side = "SELL" if side == "LONG" else "BUY"
                await market_hub.place_live_coinbase_order(
                    product_id=pid,
                    side=close_side,
                    base_size=close_contracts if pos["contract_type"] == "PERP_FUTURE" else close_qty,
                    post_only=False,
                    limit_price=None,
                )
                venue = "COINBASE_LIVE"

            # Update remaining position in place
            rem_qty = round(qty - close_qty, 6)
            rem_contracts = round(contracts - close_contracts, 4)
            rem_margin = round(max(1.0, margin - close_margin), 2)
            rem_entry_fee = round(entry_price * rem_qty * entry_fee_rate, 2)
            rem_gross_upnl = ((exit_price - entry_price) if side == "LONG" else (entry_price - exit_price)) * rem_qty
            pos["contracts"] = rem_contracts
            pos["base_quantity"] = rem_qty
            pos["margin_used_usd"] = rem_margin
            pos["mark_price"] = exit_price
            pos["notional_usd"] = round(exit_price * rem_qty, 2)
            pos["unrealized_pnl"] = round(rem_gross_upnl - rem_entry_fee, 2)
            pos["unrealized_pnl_pct"] = round((pos["unrealized_pnl"] / rem_margin) * 100.0, 2)
            if new_sl is not None:
                pos["stop_loss"] = new_sl
            if new_tp is not None:
                pos["take_profit"] = new_tp
            pos["updated_at"] = time.time()
            upsert_position(pos)

            port = get_kv("portfolio")
            port["cash_balance"] = round(
                float(port["cash_balance"]) + close_margin + gross_pnl - fee_usd, 2
            )
            port["realized_pnl"] = round(float(port.get("realized_pnl") or 0.0) + net_pnl, 2)
            port["total_fees"] = round(float(port.get("total_fees") or 0.0) + fee_usd, 2)
            if net_pnl >= 0:
                port["win_count"] = int(port.get("win_count") or 0) + 1
            else:
                port["loss_count"] = int(port.get("loss_count") or 0) + 1
            set_kv("portfolio", port)

            now = time.time()
            trade_rec = {
                "id": f"trd-{int(now * 1000)}-{secrets.token_hex(3)}",
                "product_id": pid,
                "display_name": pos["display_name"],
                "contract_type": pos["contract_type"],
                "action": f"CLOSE_{side}",
                "side": "SELL" if side == "LONG" else "BUY",
                "position_side": side,
                "price": exit_price,
                "base_quantity": round(close_qty, 6),
                "contracts": round(close_contracts, 4),
                "notional_usd": round(notional_exit, 2),
                "leverage": pos["leverage"],
                "fee_usd": round(fee_usd, 2),
                "realized_pnl": round(net_pnl, 2),
                "realized_pnl_pct": round(pnl_pct, 2),
                "strategy_id": pos["strategy_id"],
                "alpha_score": pos["alpha_score"],
                "spark_conviction": pos["spark_conviction"],
                "rationale": reason,
                "venue": venue,
                "created_at": now,
            }
            insert_trade(trade_rec)
            self.last_trade_ts = now
            if venue == "COINBASE_LIVE":
                asyncio.create_task(self._run_trade_autopsy_and_alert(trade_rec, pos))
            if "Front-Loaded Loser Cut" in reason:
                self.last_squeeze_ts_by_side[side] = now
                set_kv("last_squeeze_ts_by_side", self.last_squeeze_ts_by_side)

            ev = self._log_event(
                "EXECUTION",
                "SUCCESS" if net_pnl >= 0 else "WARN",
                f"Scaled out {int(actual_frac * 100)}% of {side} {pos['display_name']} @ ${exit_price:.4g} | Realized: ${net_pnl:+.2f} — {reason}",
                {"trade": trade_rec, "position": pos},
            )
            await self._broadcast(
                {
                    "type": "algo_event",
                    "event": ev,
                    "portfolio": self.get_portfolio_summary(),
                    "trade": trade_rec,
                }
            )
            return trade_rec

    async def scale_in_position(
        self,
        pos_id: str,
        fraction: float = 0.5,
        reason: str = "Pyramiding Scale-In Add-On",
        sl_lock_pct: float = 0.0015,
        min_target_notional: float = 0.0,
    ) -> dict[str, Any] | None:
        """Add size to a winning position and ratchet combined Stop-Loss into locked profit."""
        async with self._lock:
            positions = list_positions()
            pos = next((p for p in positions if p["id"] == pos_id), None)
            if not pos:
                return None

            pid = pos["product_id"]
            meta = INSTRUMENT_MAP[pid]
            tk = market_hub.tickers.get(pid, {})
            side = pos["side"]
            price = float(tk.get("price") or pos["mark_price"] or 0.0)
            if price <= 0:
                return None

            old_entry = float(pos["entry_price"])
            old_qty = float(pos["base_quantity"])
            old_contracts = float(pos["contracts"])
            old_margin = float(pos["margin_used_usd"])
            eff_lev = float(pos["leverage"] or 1.0)
            csize = float(pos["contract_size"] or 1.0)
            cur_notional = old_qty * price
            desired_add_notional = max(
                cur_notional * fraction,
                max(0.0, min_target_notional - cur_notional),
            )

            if pos["contract_type"] == "PERP_FUTURE":
                unit_notional = price * csize
                add_contracts = max(1.0, float(round(desired_add_notional / unit_notional)))
                add_qty = add_contracts * csize
            else:
                add_qty = round(desired_add_notional / price, 6)
                add_contracts = add_qty

            add_notional = add_qty * price
            add_margin = add_notional / eff_lev
            fee_rate = self._maker_fee_rate(pos["contract_type"])
            add_fee = round(add_notional * fee_rate, 2)

            port = get_kv("portfolio")
            _, _, max_margin_util = self._cde_margin_schedule()
            cur_margin_used = sum(float(p["margin_used_usd"]) for p in positions)
            total_eq = float(port.get("initial_capital") or 50000.0) + float(port.get("realized_pnl") or 0.0)
            if (cur_margin_used + add_margin) > (total_eq * max_margin_util):
                return None
            if float(port["cash_balance"]) < (add_margin + add_fee):
                return None

            venue = "PAPER_SIM"
            if self.config.get("trading_mode") == "LIVE" and settings.coinbase_configured:
                order_side = "BUY" if side == "LONG" else "SELL"
                live_res = await market_hub.place_live_coinbase_order(
                    product_id=pid,
                    side=order_side,
                    base_size=add_contracts if pos["contract_type"] == "PERP_FUTURE" else add_qty,
                    post_only=False,
                    limit_price=price,
                )
                if not live_res.get("success"):
                    return None
                venue = "COINBASE_LIVE"

            new_qty = round(old_qty + add_qty, 6)
            new_contracts = round(old_contracts + add_contracts, 4)
            new_entry = round(((old_entry * old_qty) + (price * add_qty)) / new_qty, 6)
            new_margin = round(old_margin + add_margin, 2)
            total_entry_fee = round(new_entry * new_qty * fee_rate, 2)
            gross_upnl = ((price - new_entry) if side == "LONG" else (new_entry - price)) * new_qty

            pos["entry_price"] = new_entry
            pos["contracts"] = new_contracts
            pos["base_quantity"] = new_qty
            pos["margin_used_usd"] = new_margin
            pos["mark_price"] = price
            pos["notional_usd"] = round(price * new_qty, 2)
            pos["unrealized_pnl"] = round(gross_upnl - total_entry_fee, 2)
            pos["unrealized_pnl_pct"] = round((pos["unrealized_pnl"] / new_margin) * 100.0, 2)
            # Move combined Stop-Loss into locked profit (Stage 2) or below 15m EMA21 structure (~1.05% cushion on Stage 1)
            min_cushion_pct = 0.0065 if sl_lock_pct > 0 else 0.0105
            if side == "LONG":
                target_sl = min(new_entry * (1.0 + sl_lock_pct), price * (1.0 - min_cushion_pct))
                pos["stop_loss"] = round(max(float(pos["stop_loss"]), target_sl), 6)
            else:
                target_sl = max(new_entry * (1.0 - sl_lock_pct), price * (1.0 + min_cushion_pct))
                pos["stop_loss"] = round(min(float(pos["stop_loss"]), target_sl), 6)
            pos["updated_at"] = time.time()
            upsert_position(pos)

            port["cash_balance"] = round(float(port["cash_balance"]) - add_margin - add_fee, 2)
            port["total_fees"] = round(float(port.get("total_fees") or 0.0) + add_fee, 2)
            set_kv("portfolio", port)

            now = time.time()
            snap = quant_engine.snapshots.get(pid, {})
            trade_rec = {
                "id": f"trd-{int(now * 1000)}-{secrets.token_hex(3)}",
                "product_id": pid,
                "display_name": meta["display_name"],
                "contract_type": meta["contract_type"],
                "action": f"OPEN_{side}",
                "side": "BUY" if side == "LONG" else "SELL",
                "position_side": side,
                "price": price,
                "base_quantity": round(add_qty, 6),
                "contracts": round(add_contracts, 4),
                "notional_usd": round(add_notional, 2),
                "leverage": round(eff_lev, 2),
                "fee_usd": add_fee,
                "realized_pnl": 0.0,
                "realized_pnl_pct": 0.0,
                "strategy_id": pos["strategy_id"],
                "alpha_score": float(snap.get("alpha_score") or pos["alpha_score"]),
                "spark_conviction": float(snap.get("conviction_abs") or pos["spark_conviction"]),
                "rationale": reason,
                "venue": venue,
                "created_at": now,
            }
            insert_trade(trade_rec)
            self.last_trade_ts = now
            if venue == "COINBASE_LIVE":
                asyncio.create_task(self._run_trade_autopsy_and_alert(trade_rec, pos))
            if "Front-Loaded Loser Cut" in reason:
                self.last_squeeze_ts_by_side[side] = now
                set_kv("last_squeeze_ts_by_side", self.last_squeeze_ts_by_side)

            ev = self._log_event(
                "EXECUTION",
                "SUCCESS",
                f"Scaled IN +50% on {side} {meta['display_name']} @ ${price:.4g} (+${add_notional:.0f}) & locked SL to breakeven — {reason}",
                {"trade": trade_rec, "position": pos},
            )
            await self._broadcast(
                {
                    "type": "algo_event",
                    "event": ev,
                    "portfolio": self.get_portfolio_summary(),
                    "trade": trade_rec,
                }
            )
            return pos

    async def flatten_all(self, reason: str = "Emergency Flatten All triggered") -> list[dict[str, Any]]:
        positions = list_positions()
        closed = []
        for p in positions:
            try:
                res = await self.close_position(p["id"], reason=reason)
                if res:
                    closed.append(res)
            except Exception as exc:
                self._log_event(
                    "RISK_GUARD",
                    "WARN",
                    f"flatten_all failed on {p.get('product_id', p.get('id'))}: {exc}",
                )
        return closed

    async def reset_account_state(self, initial_capital: float = 10000.0) -> dict[str, Any]:
        """Full paper account reset: clear positions, trades, equity history, cycles, and cooldowns."""
        async with self._lock:
            reset_paper_account(initial_capital=initial_capital)
            self.algo_cycle_count = 0
            self.last_trade_ts = 0.0
            self.last_reset_ts = time.time()
            self.last_closed_by_pid.clear()
            self.last_closed_by_root.clear()
            self._tp1_banked_ids.clear()
            self._trimmed_loser_ids.clear()
            self._scaled_in_ids.clear()
            self.last_squeeze_ts_by_side.clear()
            self.last_cycle_report = None
            if spark_service.last_decision:
                spark_service.last_decision["executed"] = 1
            self.activity_log.clear()
            ev = self._log_event(
                "SYSTEM",
                "INFO",
                f"Account state initialized to ${initial_capital:,.2f} — positions, trades, fees, and equity history cleared.",
            )
            summary = self.get_portfolio_summary()
            await self._broadcast(
                {
                    "type": "algo_event",
                    "event": ev,
                    "portfolio": summary,
                }
            )
            return summary

    async def sync_live_account_balance(self, fallback_capital: float = 300.0) -> dict[str, Any]:
        """Query live Coinbase CFM / Spot balances and sync portfolio capital for LIVE execution."""
        ver = await market_hub.verify_live_credentials()
        fut_bp = float(ver.get("futures_buying_power_usd") or 0.0)
        spot_usd = sum(
            float(b.get("available") or 0.0)
            for b in (ver.get("balances") or [])
            if b.get("currency") in ("USD", "USDC")
        )
        live_cap = round(fut_bp if fut_bp > 10.0 else (spot_usd if spot_usd > 10.0 else fallback_capital), 2)
        return await self.reset_account_state(initial_capital=live_cap)

    async def sync_live_cfm_positions(self) -> dict[str, Any]:
        """Pull real open Coinbase CFM futures contracts and balance into the active LIVE ledger."""
        cfm = await market_hub.fetch_live_cfm_state()
        if not cfm.get("ok") or not cfm.get("positions_ok") or not cfm.get("balance_ok"):
            return self.get_portfolio_summary()

        bal = cfm.get("balance_summary") or {}
        self.live_intraday_measure = dict(bal.get("intraday_margin_window_measure") or {})
        self.live_overnight_measure = dict(bal.get("overnight_margin_window_measure") or {})
        set_kv(
            "live_cfm_margin_measures",
            {"intraday": self.live_intraday_measure, "overnight": self.live_overnight_measure},
        )
        raw_positions = cfm.get("positions") or []
        raw_fills = cfm.get("fills") or []

        tot_usd = float((bal.get("total_usd_balance") or {}).get("value") or 0.0)
        fut_bp = float((bal.get("futures_buying_power") or {}).get("value") or 0.0)
        daily_rpnl = float((bal.get("daily_realized_pnl") or {}).get("value") or 0.0)
        total_init_margin = float((bal.get("initial_margin") or {}).get("value") or 0.0)
        if tot_usd <= 10.0 and fut_bp <= 10.0:
            # Transient CFM balance_summary timeout/empty response — do not overwrite portfolio equity with a fallback stub
            return self.get_portfolio_summary()
        live_cap = round(tot_usd if tot_usd > 10.0 else fut_bp, 2)

        async with self._lock:
            existing_list = list_positions()
            existing_by_pid = {p["product_id"]: p for p in existing_list}
            seen_pids: set[str] = set()
            now = time.time()

            # Extract exact live commissions from Coinbase's /api/v3/brokerage/orders/historical/fills
            today_prefix = time.strftime("%Y-%m-%d", time.gmtime())
            today_fut_fills = [
                f
                for f in raw_fills
                if f.get("product_type") == "FUTURE"
                and str(f.get("trade_time") or "").startswith(today_prefix)
            ]
            new_live_fees_by_pid: dict[str, float] = {}
            for rp in raw_positions:
                pid_f = str(rp.get("product_id") or "")
                contracts_f = float(rp.get("number_of_contracts") or 0.0)
                if not pid_f or contracts_f <= 0:
                    continue
                side_raw_f = str(rp.get("side") or "LONG").upper()
                side_f = "SHORT" if "SHORT" in side_raw_f or "SELL" in side_raw_f else "LONG"
                entry_fill_side = "SELL" if side_f == "SHORT" else "BUY"
                rem_lots = contracts_f
                acc_fee = 0.0
                for fl in raw_fills:
                    if str(fl.get("product_id") or "") != pid_f:
                        continue
                    if str(fl.get("side") or "").upper() != entry_fill_side:
                        continue
                    f_sz = float(fl.get("size") or 0.0)
                    f_comm = float(
                        (fl.get("commission_detail_total") or {}).get("total_commission")
                        or fl.get("commission")
                        or 0.0
                    )
                    if f_sz <= 0 or f_comm <= 0:
                        continue
                    take_sz = min(rem_lots, f_sz)
                    acc_fee += f_comm * (take_sz / f_sz)
                    rem_lots -= take_sz
                    if rem_lots <= 1e-6:
                        break
                if rem_lots > 1e-6:
                    meta_f = INSTRUMENT_MAP.get(pid_f, {})
                    tk_f = market_hub.tickers.get(pid_f, {})
                    csize_f = float(tk_f.get("contract_size") or meta_f.get("contract_size") or 1.0)
                    ep_f = float(rp.get("avg_entry_price") or rp.get("current_price") or tk_f.get("price") or 0.0)
                    acc_fee += (ep_f * rem_lots * csize_f * 0.00095) + (0.11 * rem_lots)
                if acc_fee > 0:
                    new_live_fees_by_pid[pid_f] = round(acc_fee, 2)
            self.live_entry_fees_by_pid = new_live_fees_by_pid
            set_kv("live_entry_fees_by_pid", self.live_entry_fees_by_pid)

            for rp in raw_positions:
                pid = str(rp.get("product_id") or "")
                contracts = float(rp.get("number_of_contracts") or 0.0)
                if not pid or contracts <= 0:
                    continue
                if now - getattr(self, "_recently_closed_ts", {}).get(pid, 0.0) < 12.0:
                    continue
                seen_pids.add(pid)
                side_raw = str(rp.get("side") or "LONG").upper()
                side = "SHORT" if "SHORT" in side_raw or "SELL" in side_raw else "LONG"
                entry_px = float(rp.get("avg_entry_price") or rp.get("current_price") or 0.0)
                mark_px = float(
                    (market_hub.tickers.get(pid) or {}).get("price")
                    or rp.get("current_price")
                    or entry_px
                )
                meta = INSTRUMENT_MAP.get(pid, {})
                tk = market_hub.tickers.get(pid, {})
                csize = float(tk.get("contract_size") or meta.get("contract_size") or 0.01)
                max_lev = float(tk.get("max_leverage") or meta.get("max_leverage") or 10.0)
                qty = round(contracts * csize, 6)
                notional = round(mark_px * qty, 2)
                margin_used = round(
                    total_init_margin / max(1, len(raw_positions))
                    if total_init_margin > 0
                    else (entry_px * qty) / max(1.0, max_lev),
                    2,
                )
                eff_lev = round((entry_px * qty) / margin_used, 1) if margin_used > 0 else max_lev
                gross_upnl = ((mark_px - entry_px) if side == "LONG" else (entry_px - mark_px)) * qty
                e_fee_est = float(self.live_entry_fees_by_pid.get(pid) or round(entry_px * qty * 0.0011, 2))
                exit_fee_est = round(mark_px * qty * 0.0011, 2)
                upnl = round(gross_upnl - e_fee_est - exit_fee_est, 2)
                upnl_pct = round((upnl / margin_used) * 100.0, 2) if margin_used > 0 else 0.0

                prev = existing_by_pid.get(pid)
                snap = quant_engine.snapshots.get(pid, {})
                orig_open_trd = None
                if not prev:
                    try:
                        from backend.db import get_conn
                        with get_conn() as c_op:
                            r_op = c_op.execute(
                                "SELECT strategy_id, alpha_score, spark_conviction, rationale, created_at FROM trades WHERE product_id = ? AND action LIKE 'OPEN_%' ORDER BY created_at DESC LIMIT 1",
                                (pid,),
                            ).fetchone()
                            if r_op:
                                orig_open_trd = dict(r_op)
                    except Exception:
                        orig_open_trd = None
                fallback_strat = (
                    "VCP_MINERVINI"
                    if (snap.get("is_vcp") or str(snap.get("regime") or "").startswith("VCP_MINERVINI"))
                    else (snap.get("dominant_strategy") or "COINBASE_CFM_LIVE")
                )
                resolved_strat = (
                    prev.get("strategy_id")
                    if prev
                    else ((orig_open_trd or {}).get("strategy_id") or fallback_strat)
                )
                is_macro_perp = (
                    max_lev >= 12.0
                    or str(meta.get("root_symbol") or "") in {"CHN", "TEK", "US5", "AIP", "DEF", "MC", "GOL", "PAU", "SLR", "COP", "CL", "NGS", "PLT", "PLD"}
                )
                if resolved_strat == "CHOP_RANGE_SCALP":
                    default_sl_cap = 0.55
                    default_tp_cap = 1.25
                    sl_pct = 0.0055
                    tp_pct = 0.0125
                else:
                    default_sl_cap = 1.25 if is_macro_perp else 1.65
                    default_tp_cap = 1.88 if is_macro_perp else 2.48
                    sl_pct = default_sl_cap / 100.0
                    tp_pct = default_tp_cap / 100.0
                default_sl = round(entry_px * (1.0 - sl_pct if side == "LONG" else 1.0 + sl_pct), 6)
                default_tp = (
                    round(entry_px * (1.0 + tp_pct if side == "LONG" else 1.0 - tp_pct), 6)
                    if resolved_strat == "CHOP_RANGE_SCALP"
                    else 0.0
                )
                has_prev_same_side = bool(prev and prev.get("side") == side)
                custom_tp2_val = float(self.custom_tp2_by_pid.get(pid) or 0.0)
                resolved_tp = custom_tp2_val if custom_tp2_val > 0 else default_tp
                resolved_sl = float(prev["stop_loss"]) if has_prev_same_side else default_sl
                pos_obj = {
                    "id": prev["id"] if prev else f"pos-live-{pid.lower()}",
                    "product_id": pid,
                    "display_name": meta.get("display_name") or tk.get("display_name") or pid,
                    "contract_type": "PERP_FUTURE",
                    "side": side,
                    "contracts": contracts,
                    "base_quantity": qty,
                    "contract_size": csize,
                    "entry_price": entry_px,
                    "mark_price": mark_px,
                    "notional_usd": notional,
                    "leverage": eff_lev,
                    "margin_used_usd": margin_used,
                    "unrealized_pnl": round(upnl, 2),
                    "unrealized_pnl_pct": upnl_pct,
                    "stop_loss": resolved_sl,
                    "take_profit": resolved_tp,
                    "high_watermark_price": (
                        max(float(prev["high_watermark_price"]), mark_px)
                        if (prev and side == "LONG")
                        else (min(float(prev["high_watermark_price"]), mark_px) if prev else mark_px)
                    ),
                    "strategy_id": prev.get("strategy_id") if prev else ((orig_open_trd or {}).get("strategy_id") or fallback_strat),
                    "alpha_score": float((orig_open_trd or {}).get("alpha_score") or snap.get("alpha_score") or (prev.get("alpha_score") if prev else 0.0)),
                    "spark_conviction": float((orig_open_trd or {}).get("spark_conviction") or snap.get("conviction_abs") or (prev.get("spark_conviction") if prev else 70.0)),
                    "spark_rationale": (
                        prev.get("spark_rationale")
                        if prev
                        else ((orig_open_trd or {}).get("rationale") or snap.get("quant_summary") or f"Synced live Coinbase CFM {side} contract ({contracts:g}x @ ${entry_px:,.2f})")
                    ),
                    "spark_evaluated_at": float(prev.get("spark_evaluated_at") or 0.0) if prev else 0.0,
                    "opened_at": float(prev["opened_at"]) if prev else float((orig_open_trd or {}).get("created_at") or now),
                    "updated_at": now,
                }
                upsert_position(pos_obj)

            raw_orders = cfm.get("open_orders") or []
            raw_order_pids = {str(ro.get("product_id") or "") for ro in raw_orders if ro.get("product_id")}
            for ep in existing_list:
                if ep["product_id"] not in seen_pids:
                    if now - float(ep.get("opened_at") or 0.0) < 15.0:
                        continue
                    delete_position(ep["id"])
                    if ep["product_id"] not in raw_order_pids:
                        self.last_closed_by_pid[ep["product_id"]] = now
                        ep_root = INSTRUMENT_MAP.get(ep["product_id"], {}).get("root_symbol")
                        if ep_root:
                            self.last_closed_by_root[ep_root] = now

            # Parse resting open orders on Coinbase (/api/v3/brokerage/orders/historical/batch?order_status=OPEN)
            parsed_orders: list[dict[str, Any]] = []
            seen_order_pids: set[str] = set()
            dup_cancel_ids: list[str] = []
            acct_total_hold = abs(
                float((bal.get("intraday_margin_window_measure") or {}).get("total_hold") or 0.0)
                or float((bal.get("total_open_orders_hold_amount") or {}).get("value") or 0.0)
            )
            for ro in raw_orders:
                oid = str(ro.get("order_id") or "")
                opid = str(ro.get("product_id") or "")
                if not oid or not opid:
                    continue
                if opid in seen_order_pids or opid in seen_pids:
                    dup_cancel_ids.append(oid)
                    continue
                seen_order_pids.add(opid)
                ocfg = (ro.get("order_configuration") or {}).get("limit_limit_gtc") or {}
                b_size = float(ocfg.get("base_size") or 1.0)
                l_px = float(ocfg.get("limit_price") or 0.0)
                post_only_flag = bool(ocfg.get("post_only", True))
                o_side_raw = str(ro.get("side") or "BUY").upper()
                pos_side = "LONG" if o_side_raw == "BUY" else "SHORT"
                o_meta = INSTRUMENT_MAP.get(opid, {})
                o_tk = market_hub.tickers.get(opid, {})
                o_csize = float(o_tk.get("contract_size") or o_meta.get("contract_size") or 1.0)
                o_mark = float(o_tk.get("price") or l_px or 0.0)
                created_str = str(ro.get("created_time") or "")
                order_age_s = 0.0
                if created_str:
                    try:
                        from datetime import datetime
                        dt_obj = datetime.fromisoformat(created_str.replace("Z", "+00:00"))
                        order_age_s = max(0.0, now - dt_obj.timestamp())
                    except Exception:
                        order_age_s = 0.0
                # Auto-cancel resting entry limit orders that drifted > 0.35% away from mark or sat unfilled > 150s
                if (o_mark > 0 and l_px > 0 and (abs(l_px - o_mark) / o_mark) > 0.0035) or order_age_s > 150.0:
                    dup_cancel_ids.append(oid)
                    self.last_closed_by_pid[opid] = now - 1500.0  # 20m cooldown before re-posting an unfilled limit order
                    o_root = o_meta.get("root_symbol")
                    if o_root:
                        self.last_closed_by_root[o_root] = now - 1500.0
                    if opid not in seen_pids and float(ro.get("completion_percentage") or 0.0) <= 0.0:
                        try:
                            from backend.db import get_conn
                            with get_conn() as c_del:
                                c_del.execute(
                                    "DELETE FROM trades WHERE id = (SELECT id FROM trades WHERE product_id = ? AND action LIKE 'OPEN_%' AND created_at >= ? ORDER BY created_at DESC LIMIT 1)",
                                    (opid, now - 600.0),
                                )
                        except Exception:
                            pass
                    continue
                o_qty = round(b_size * o_csize, 6) if o_meta.get("contract_type") == "PERP_FUTURE" else b_size
                o_notional = round(l_px * o_qty, 2)
                o_lev = float(o_tk.get("max_leverage") or o_meta.get("max_leverage") or 4.0)
                est_hold = round(o_notional / max(1.0, o_lev), 2)
                o_hold = float(ro.get("outstanding_hold_amount") or 0.0)
                if acct_total_hold > 0 and o_hold > acct_total_hold:
                    o_hold = acct_total_hold
                elif o_hold <= 0:
                    o_hold = est_hold
                parsed_orders.append(
                    {
                        "order_id": oid,
                        "product_id": opid,
                        "display_name": o_meta.get("display_name") or o_tk.get("display_name") or opid,
                        "side": o_side_raw,
                        "position_side": pos_side,
                        "contracts": b_size,
                        "base_quantity": o_qty,
                        "limit_price": l_px,
                        "mark_price": o_mark,
                        "notional_usd": o_notional,
                        "hold_usd": round(o_hold, 2),
                        "post_only": post_only_flag,
                        "completion_pct": float(ro.get("completion_percentage") or 0.0),
                        "created_time": str(ro.get("created_time") or ""),
                    }
                )
            if dup_cancel_ids:
                try:
                    await market_hub.cancel_live_coinbase_orders(dup_cancel_ids)
                except Exception:
                    pass
            self.open_orders = parsed_orders
            set_kv("live_open_orders", parsed_orders)

            live_open_fees = round(sum(self.live_entry_fees_by_pid.get(p, 0.0) for p in seen_pids), 2)
            live_today_fees = round(
                sum(
                    float(
                        (fl.get("commission_detail_total") or {}).get("total_commission")
                        or fl.get("commission")
                        or 0.0
                    )
                    for fl in today_fut_fills
                ),
                2,
            )
            live_closed_fees = round(max(0.0, live_today_fees - live_open_fees), 2)
            comp_fut_fills = [
                f for f in raw_fills
                if f.get("product_type") == "FUTURE"
                and str(f.get("trade_time") or "") >= "2026-11-04T00:00:00Z"
            ]
            comp_today_fees = round(
                sum(
                    float(
                        (fl.get("commission_detail_total") or {}).get("total_commission")
                        or fl.get("commission")
                        or 0.0
                    )
                    for fl in comp_fut_fills
                ),
                2,
            )
            comp_closed_fees = round(max(0.0, comp_today_fees - live_open_fees), 2)
            funding_pnl = float((bal.get("funding_pnl") or {}).get("value") or 0.0)
            # On Coinbase CFM, total_usd_balance (live_cap) is start-of-session cash and daily_realized_pnl (daily_rpnl)
            # is GROSS realized PnL before commissions. Subtracting comp_closed_fees + funding_pnl gives exact closed-trade
            # realized equity, and adding (open_gross_upnl - open_entry_fees) matches Coinbase's leaderboard to the cent.
            cur_realized_eq = round(live_cap + daily_rpnl + funding_pnl - comp_closed_fees, 2)

            port = get_kv("portfolio") or {
                "initial_capital": live_cap,
                "cash_balance": live_cap,
                "realized_pnl": daily_rpnl,
                "total_fees": 0.0,
                "win_count": 0,
                "loss_count": 0,
                "peak_equity": live_cap,
                "max_drawdown_pct": 0.0,
            }
            # Automatic Coinbase Champions Cup Kickoff Reset at Nov 4, 2026 00:00 UTC (Nov 3, 2026 6:00 PM CT)
            champions_cup_start_ts = 1793750400.0
            if now >= champions_cup_start_ts and not get_kv("champions_cup_2026_reset_done"):
                set_kv("champions_cup_2026_reset_done", True)
                set_kv("champions_cup_start_equity", cur_realized_eq)
                port["initial_capital"] = cur_realized_eq
                port["realized_pnl"] = 0.0
                port["total_fees"] = 0.0
                port["win_count"] = 0
                port["loss_count"] = 0
                port["peak_equity"] = cur_realized_eq
                port["max_drawdown_pct"] = 0.0
                port["created_at"] = now
                try:
                    from backend.db import get_conn
                    with get_conn() as c_rst:
                        c_rst.execute(
                            "DELETE FROM trades WHERE created_at < ? AND action LIKE 'CLOSE_%'",
                            (champions_cup_start_ts,),
                        )
                        if seen_pids:
                            placeholders = ",".join("?" for _ in seen_pids)
                            c_rst.execute(
                                f"DELETE FROM trades WHERE created_at < ? AND product_id NOT IN ({placeholders})",
                                (champions_cup_start_ts, *seen_pids),
                            )
                        else:
                            c_rst.execute("DELETE FROM trades WHERE created_at < ?", (champions_cup_start_ts,))
                        c_rst.execute("DELETE FROM equity_history WHERE ts < ?", (champions_cup_start_ts,))
                except Exception:
                    pass
                self._log_event(
                    "SYSTEM",
                    "SUCCESS",
                    f"🏆 Coinbase Champions Cup Kickoff (00:00 UTC) — Baseline equity locked at ${cur_realized_eq:,.2f} (0.00% Return, 0W/0L, 0.0% Max DD).",
                )

            comp_start_eq = float(get_kv("champions_cup_start_equity") or 0.0)
            prev_init = float(port.get("initial_capital") or 0.0)
            if comp_start_eq > 10.0 and now >= champions_cup_start_ts:
                port["initial_capital"] = comp_start_eq
            else:
                if abs(live_cap - prev_init) >= 50.0 and prev_init > 0:
                    shift_live_equity_history_for_deposit(prev_init, live_cap)
                    port["peak_equity"] = live_cap + float(port.get("realized_pnl") or 0.0)
                    port["max_drawdown_pct"] = 0.0
                port["initial_capital"] = live_cap
            if self.config.get("trading_mode") == "LIVE" and live_cap >= 1500.0 and (
                int(self.config.get("max_open_positions") or 3) < 5
                or float(self.config.get("default_notional_usd") or 0.0) < 1200.0
            ):
                self.update_config(
                    {
                        "max_open_positions": max(5, int(self.config.get("max_open_positions") or 5)),
                        "default_notional_usd": round(live_cap * 0.40, 2),
                    }
                )
            if comp_start_eq > 10.0 and now >= champions_cup_start_ts:
                port["total_fees"] = comp_today_fees
                port["realized_pnl"] = round(cur_realized_eq - comp_start_eq, 2)
            elif live_today_fees > 0:
                port["total_fees"] = live_today_fees
                port["realized_pnl"] = round(daily_rpnl - live_closed_fees, 2)
            elif daily_rpnl != 0.0 and float(port.get("realized_pnl") or 0.0) == 0.0:
                port["realized_pnl"] = round(daily_rpnl, 2)
            active_pos = list_positions()
            used_m = sum(float(p["margin_used_usd"]) for p in active_pos)
            base_cap_for_cash = float(port["initial_capital"])
            port["cash_balance"] = round(
                base_cap_for_cash + float(port.get("realized_pnl") or 0.0) - used_m - live_open_fees, 2
            )
            port["peak_equity"] = max(float(port.get("peak_equity") or base_cap_for_cash), base_cap_for_cash + float(port.get("realized_pnl") or 0.0))
            set_kv("portfolio", port)
            set_kv("live_portfolio_saved", port)
            set_kv("live_positions_saved", active_pos)

        return self.get_portfolio_summary()

    async def cancel_open_order(self, order_id: str, cooldown: bool = True) -> dict[str, Any]:
        """Cancel a resting open limit order on Coinbase, optionally apply a 2-hour veto cooldown, and refresh the LIVE ledger."""
        target_order = next((o for o in self.open_orders if o.get("order_id") == order_id), None)
        opid = str((target_order or {}).get("product_id") or "")
        await market_hub.cancel_live_coinbase_orders([order_id])
        self.open_orders = [o for o in self.open_orders if o.get("order_id") != order_id]
        set_kv("live_open_orders", self.open_orders)
        now = time.time()
        if opid:
            if cooldown:
                # Apply a 2-hour manual veto cooldown (now + 3600s against 3600s eff_cd = 7200s total) so algo won't re-order
                self.last_closed_by_pid[opid] = now + 3600.0
                o_root = INSTRUMENT_MAP.get(opid, {}).get("root_symbol")
                if o_root:
                    self.last_closed_by_root[o_root] = now + 3600.0
                set_kv("last_closed_by_pid", self.last_closed_by_pid)
                set_kv("last_closed_by_root", self.last_closed_by_root)
            try:
                from backend.db import get_conn
                with get_conn() as c_del:
                    c_del.execute(
                        "DELETE FROM trades WHERE id = (SELECT id FROM trades WHERE product_id = ? AND action LIKE 'OPEN_%' AND created_at >= ? ORDER BY created_at DESC LIMIT 1)",
                        (opid, now - 600.0),
                    )
            except Exception:
                pass
        summary = await self.sync_live_cfm_positions()
        disp = (target_order or {}).get("display_name") or opid or order_id[:8]
        cd_msg = " — 2h algo cooldown applied." if cooldown else "."
        ev = self._log_event(
            "EXECUTION",
            "INFO",
            f"Canceled resting limit order on {disp} ({order_id[:8]}…){cd_msg}",
        )
        await self._broadcast(
            {
                "type": "algo_event",
                "event": ev,
                "portfolio": summary,
            }
        )
        return summary

    async def switch_trading_mode(self, next_mode: str) -> dict[str, Any]:
        """Switch cleanly between PAPER ($10,000 sim) and LIVE (Coinbase CFM balance & positions), preserving each ledger."""
        mode = str(next_mode or "PAPER").strip().upper()
        if mode not in ("PAPER", "LIVE"):
            mode = "PAPER"
        prev_mode = str(self.config.get("trading_mode") or "PAPER").upper()

        cur_port = get_kv("portfolio") or {
            "initial_capital": 10000.0,
            "cash_balance": 10000.0,
            "realized_pnl": 0.0,
            "total_fees": 0.0,
            "win_count": 0,
            "loss_count": 0,
            "peak_equity": 10000.0,
            "max_drawdown_pct": 0.0,
        }
        cur_positions = list_positions()

        if prev_mode != mode:
            if prev_mode == "PAPER":
                set_kv("paper_portfolio_saved", cur_port)
                set_kv("paper_positions_saved", cur_positions)
            else:
                set_kv("live_portfolio_saved", cur_port)
                set_kv("live_positions_saved", cur_positions)

        if mode == "LIVE":
            saved_live = get_kv("live_portfolio_saved")
            saved_live_pos = get_kv("live_positions_saved") or []
            async with self._lock:
                for p in cur_positions:
                    delete_position(p["id"])
                if saved_live:
                    set_kv("portfolio", saved_live)
                for lp in saved_live_pos:
                    upsert_position(lp)
            summary = await self.sync_live_cfm_positions()
            live_cap = float(summary.get("initial_capital") or 283.52)
            self.update_config(
                {
                    "trading_mode": "LIVE",
                    "default_notional_usd": 150.0 if live_cap < 1500.0 else round(live_cap * 0.25, 2),
                }
            )
            summary = self.get_portfolio_summary()
        else:
            saved_paper = get_kv("paper_portfolio_saved")
            saved_paper_pos = get_kv("paper_positions_saved") or []
            async with self._lock:
                for p in cur_positions:
                    delete_position(p["id"])
                if saved_paper and float(saved_paper.get("initial_capital") or 0.0) >= 1500.0:
                    set_kv("portfolio", saved_paper)
                    for pp in saved_paper_pos:
                        upsert_position(pp)
                else:
                    paper_default = {
                        "initial_capital": 10000.0,
                        "cash_balance": 10000.0,
                        "realized_pnl": 0.0,
                        "total_fees": 0.0,
                        "win_count": 0,
                        "loss_count": 0,
                        "peak_equity": 10000.0,
                        "max_drawdown_pct": 0.0,
                        "created_at": time.time(),
                    }
                    set_kv("portfolio", paper_default)
                    set_kv("paper_portfolio_saved", paper_default)
            self.update_config(
                {
                    "trading_mode": "PAPER",
                    "default_notional_usd": 1500.0,
                }
            )
            summary = self.get_portfolio_summary()

        ev = self._log_event(
            "SYSTEM",
            "INFO",
            f"Switched execution mode to {mode} (Equity: ${summary['total_equity']:,.2f}, Open Positions: {summary['open_positions_count']}).",
        )
        await self._broadcast(
            {
                "type": "algo_event",
                "event": ev,
                "portfolio": summary,
            }
        )
        return summary

    async def run_autonomous_cycle(self) -> None:
        """Evaluate quantitative scanner & DGX Spark decisions to open/manage positions automatically.

        Every cycle publishes an ``agent_cycle`` report describing the decision funnel
        (universe -> conviction gate -> eligibility -> execution) so the UI can visualise
        exactly what the agent considered and why it did or did not trade.
        """
        self.algo_cycle_count += 1
        prev_cycle_ts = self.last_cycle_report["ts"] if self.last_cycle_report else 0.0
        self.last_algo_cycle_ts = time.time()
        t0 = time.perf_counter()

        if self.config.get("trading_mode") == "LIVE":
            await self.sync_live_cfm_positions()
            is_intraday_now, _, _ = self._cde_margin_schedule()
            im_measure = getattr(self, "live_intraday_measure", {}) or {}
            ov_measure = getattr(self, "live_overnight_measure", {}) or {}
            im_crit = (
                im_measure.get("margin_level") == "MARGIN_LEVEL_TYPE_LIQUIDATION"
                or float(im_measure.get("liquidation_buffer") or 100.0) <= 10.0
            )
            ov_crit = (
                ov_measure.get("margin_level") == "MARGIN_LEVEL_TYPE_LIQUIDATION"
                or float(ov_measure.get("liquidation_buffer") or 100.0) <= 10.0
            )
            open_now = list_positions()
            cur_summary = self.get_portfolio_summary()
            mh_now = cur_summary.get("cfm_margin_health") or {}
            near_overnight = (not is_intraday_now) or int(mh_now.get("minutes_to_overnight") or 999) <= 60
            derisk_candidates = [p for p in open_now if p.get("product_id") != "OND-20DEC30-CDE"] or open_now
            if ((ov_crit and near_overnight) or im_crit) and len(open_now) > 1:
                spark_pick = await spark_service.evaluate_overnight_derisk_decision(
                    derisk_candidates,
                    mh_now,
                    float(cur_summary.get("total_equity") or 0.0),
                )
                if (not is_intraday_now and ov_crit) or im_crit:
                    # 24/7 Intraday + Overnight Margin Guardian:
                    # Close the contract selected by DGX Spark so Coinbase never forces a liquidation.
                    target_pos = None
                    if spark_pick and spark_pick.get("close_product_id") and spark_pick.get("close_product_id") != "OND-20DEC30-CDE":
                        target_pos = next(
                            (p for p in derisk_candidates if p.get("product_id") == spark_pick["close_product_id"]),
                            None,
                        )
                    if not target_pos:
                        cur_open = sorted(
                            derisk_candidates,
                            key=lambda p: (float(p.get("notional_usd") or 0.0), float(p.get("unrealized_pnl") or 0.0)),
                        )
                        target_pos = cur_open[0]
                    spark_note = (
                        f" — DGX Spark Pick: {spark_pick.get('thesis')}"
                        if spark_pick and spark_pick.get("thesis")
                        else ""
                    )
                    window_lbl = "Intraday" if im_crit else "Pre-15:00 CT Overnight"
                    await self.close_position(
                        target_pos["id"],
                        reason=f"{window_lbl} Margin Guardian (DGX Spark selected {target_pos['product_id']} to de-risk){spark_note}",
                    )
                    await self.sync_live_cfm_positions()
            elif len(open_now) <= 1:
                spark_service.overnight_derisk_decision = None

        # Record equity curve snapshot
        summary = self.get_portfolio_summary()
        btc_price = float(
            (market_hub.tickers.get("BTC-USD") or {}).get("price")
            or (market_hub.tickers.get("BIP-20DEC30-CDE") or {}).get("price")
            or 77450.0
        )
        record_equity_snapshot(
            total_equity=summary["total_equity"],
            cash_balance=summary["available_cash"],
            margin_used=summary["margin_used"],
            unrealized_pnl=summary["unrealized_pnl"],
            realized_pnl=summary["realized_pnl"],
            btc_price=btc_price,
        )

        report: dict[str, Any] = {
            "cycle": self.algo_cycle_count,
            "ts": time.time(),
            "auto_pilot": bool(self.config.get("auto_pilot_enabled", True)),
            "min_conviction": float(self.config.get("min_alpha_score") or 54.0),
            "max_positions": int(self.config.get("max_open_positions") or 8),
            "universe": len(quant_engine.snapshots),
            "passed_conviction": 0,
            "eligible": 0,
            "executed": 0,
            "exits": 0,
            "open_positions": 0,
            "outcome": "",
            "spark": None,
            "candidates": [],
            "spark_evaluated": self.spark_evaluated_this_cycle,
            "spark_interval_s": float(self.config.get("spark_eval_interval_sec") or 35.0),
            "interval_s": round(time.time() - prev_cycle_ts, 2) if prev_cycle_ts else 0.0,
        }
        self.spark_evaluated_this_cycle = False
        try:
            await self._run_cycle_logic(report)
        except Exception as exc:  # never let reporting break the trading loop
            logger.debug("Autonomous cycle error: %s", exc)
            report["outcome"] = f"Cycle error: {exc}"
            report["kind"] = "error"
        finally:
            report["open_positions"] = len(list_positions())
            report["duration_ms"] = round((time.perf_counter() - t0) * 1000.0, 1)
            if "kind" not in report:
                if report["executed"]:
                    report["kind"] = "trade"
                elif report["exits"]:
                    report["kind"] = "exit"
                elif not report["auto_pilot"]:
                    report["kind"] = "paused"
                elif report.get("at_capacity"):
                    report["kind"] = "capacity"
                else:
                    report["kind"] = "idle"
            self.last_cycle_report = report
            try:
                insert_agent_cycle(report)
                stats = agent_cycle_stats()
            except Exception as exc:
                logger.debug("Agent cycle persist failed: %s", exc)
                stats = None
            await self._broadcast({"type": "agent_cycle", "report": report, "stats": stats})

    async def _run_cycle_logic(self, report: dict[str, Any]) -> None:
        """Core autonomous decision logic; annotates ``report`` with every gate it applies."""
        auto_on = report["auto_pilot"]
        min_alpha = report["min_conviction"]
        max_pos = report["max_positions"]
        strats = self.config.get("strategies", {})
        prefer_derivs = bool(self.config.get("prefer_derivatives", True))
        allow_spot = bool(self.config.get("allow_spot", True))

        positions = list_positions()
        now_ts = time.time()
        min_hold_sec = float(self.config.get("min_hold_sec") or 1800.0)
        cooldown_sec = float(self.config.get("symbol_cooldown_sec") or 900.0)

        # CFM Overnight Margin Guardian Check (runs between 15:25 and 15:45 CT ahead of 16:00 CT margin hike)
        from zoneinfo import ZoneInfo
        from datetime import datetime
        ct_dt = datetime.now(ZoneInfo("America/Chicago"))
        if (
            self.config.get("trading_mode") == "LIVE"
            and 15 <= ct_dt.hour < 16
            and 25 <= ct_dt.minute <= 45
            and positions
            and (now_ts - getattr(self, "_last_ov_guardian_ts", 0.0) >= 300.0)
        ):
            self._last_ov_guardian_ts = now_ts
            port_ov = get_kv("portfolio") or {}
            total_cash = float(port_ov.get("cash_balance") or 0.0)
            proj_ov_margin = sum(float(p.get("margin_used_usd") or 0.0) * 2.2 for p in positions)
            ov_risk = await spark_service.evaluate_overnight_margin(positions, total_cash, proj_ov_margin)
            if ov_risk.get("action") in ("TRIM_50", "CLOSE"):
                tgt_pid = ov_risk.get("target_product_id")
                tgt_pos = next((p for p in positions if p["product_id"] == tgt_pid), None)
                if tgt_pos:
                    logger.info(
                        "[CFM Overnight Margin Guardian] %s %s: %s",
                        ov_risk["action"], tgt_pid, ov_risk.get("reason", "")
                    )
                    if ov_risk["action"] == "CLOSE":
                        await self.close_position(
                            tgt_pos["id"],
                            reason=f"CFM Overnight Margin Guardian ({ov_risk.get('reason')})",
                        )
                        report["exits"] += 1
                    else:
                        await self.scale_out_position(
                            tgt_pos["id"],
                            fraction=0.50,
                            reason=f"CFM Overnight Margin Guardian ({ov_risk.get('reason')})",
                        )

        # 1. Check open positions for quantitative signal reversal, HMM regime flip, or sideways zombie chop
        #    Require minimum hold duration (default 5m) and strong opposing conviction
        #    so AI and mean-reversion trades aren't whipsawed out for taker fees seconds after entry.
        macro_hmm = quant_engine.market_regime_summary.get("hmm_regime", "CHOP")
        if auto_on:
            for pos in positions:
                snap = quant_engine.snapshots.get(pos["product_id"])
                if not snap:
                    continue
                alpha = float(snap["alpha_score"])
                pos_hmm = snap.get("hmm_state", "CHOP")
                pos_hmm_conf = float(snap.get("hmm_confidence") or 50.0)
                pos_er = float(snap.get("efficiency_ratio") or 0.25)
                pos_z = float(snap.get("z_score") or 0.0)
                entry_px = float(pos["entry_price"])
                mark_px = float(pos["mark_price"] or snap["price"] or entry_px)
                raw_move_pct = (
                    ((mark_px - entry_px) / entry_px) * 100.0
                    if pos["side"] == "LONG"
                    else ((entry_px - mark_px) / entry_px) * 100.0
                ) if entry_px > 0 else 0.0

                sl_px = float(pos.get("stop_loss") or 0.0)
                locked_profit_pct = (
                    ((sl_px - entry_px) / entry_px) * 100.0
                    if pos["side"] == "LONG"
                    else ((entry_px - sl_px) / entry_px) * 100.0
                ) if (entry_px > 0 and sl_px > 0) else -10.0
                hold_age_s = now_ts - float(pos.get("opened_at") or 0.0)

                # A) Residual Loser-Stub Management (only for positions already trimmed earlier):
                already_trimmed = pos["id"] in self._trimmed_loser_ids
                if already_trimmed and hold_age_s >= 3600.0:
                    port_ref = get_kv("portfolio") or {"initial_capital": 10000.0, "realized_pnl": 0.0}
                    eq_scale_stub = max(0.005, (float(port_ref.get("initial_capital") or 10000.0) + float(port_ref.get("realized_pnl") or 0.0)) / 50000.0)
                    stub_notional = float(pos.get("notional_usd") or 0.0)
                    stub_counter_flow = (
                        (pos["side"] == "LONG" and alpha <= 0.0)
                        or (pos["side"] == "SHORT" and alpha >= 0.0)
                        or pos_hmm == "CHOP"
                    )
                    if raw_move_pct >= 0.32 and stub_notional < (2200.0 * eq_scale_stub):
                        await self.close_position(
                            pos["id"],
                            reason=f"Recovered Loser-Stub Exit ({raw_move_pct:+.2f}% bounce after 60% cut — banking recovery & freeing symbol)",
                        )
                        report["exits"] += 1
                        continue
                    elif raw_move_pct <= -0.35 and stub_counter_flow:
                        await self.close_position(
                            pos["id"],
                            reason=f"Residual Loser-Stub Time-Stop ({raw_move_pct:+.2f}% after {int(hold_age_s // 60)}m hold, Alpha {alpha:+.1f})",
                        )
                        report["exits"] += 1
                        continue

                # B) Aziz House-Money Runner Pyramid (ONLY after 50% TP1 profit is already banked in cash):
                #    Never pyramid at +0.50% before TP1 is banked (prevents raising cost basis at local 15m tops).
                pos_rvol = float(snap.get("relative_volume") or snap.get("rvol") or 1.0)
                strict_trend_aligned = (
                    (pos["side"] == "LONG" and pos_hmm == "BULL" and alpha >= 48.0)
                    or (pos["side"] == "SHORT" and pos_hmm == "BEAR" and alpha <= -48.0)
                )
                if strict_trend_aligned and abs(pos_z) <= 1.75:
                    pyr_stage = 0
                    pyr_frac = 0.0
                    pyr_lock = 0.0
                    pyr_min_notional = 0.0
                    already_scaled_out = (pos["id"] in self._tp1_banked_ids) or (locked_profit_pct >= 0.22)

                    if (
                        already_scaled_out
                        and locked_profit_pct < 0.42
                        and raw_move_pct >= 1.25
                        and pos_hmm_conf >= 75.0
                        and pos_rvol >= 1.15
                        and abs(alpha) >= 48.0
                    ):
                        pyr_stage = 2
                        pyr_frac = 0.45
                        pyr_lock = 0.0045

                    if pyr_stage > 0:
                        scaled = await self.scale_in_position(
                            pos["id"],
                            fraction=pyr_frac,
                            sl_lock_pct=pyr_lock,
                            min_target_notional=pyr_min_notional,
                            reason=(
                                f"Aziz Stage-{pyr_stage} Pyramid Add-On (+{int(pyr_frac * 100)}% on +{raw_move_pct:.2f}% winner, "
                                f"RVOL {pos_rvol:.2f}x, Alpha {alpha:+.1f}, {pos_hmm} {pos_hmm_conf:.0f}%)"
                            ),
                        )
                        if scaled:
                            self._scaled_in_ids.add(pos["id"])
                            report["executed"] += 1

                hold_age_s = now_ts - float(pos.get("opened_at") or 0.0)
                supervisor_interval_s = float(self.config.get("spark_supervisor_interval_sec") or 150.0)
                supervisor_grace_s = float(self.config.get("spark_supervisor_grace_sec") or 60.0)

                # DGX Spark AI Position Supervisor (evaluates open positions after grace period, default every 150s)
                if (
                    self.config.get("spark_gate_enabled", True)
                    and hold_age_s >= supervisor_grace_s
                    and (now_ts - self._last_supervisor_ts_by_pid.get(pos["product_id"], 0.0) >= supervisor_interval_s)
                ):
                    self._last_supervisor_ts_by_pid[pos["product_id"]] = now_ts
                    try:
                        sup = await spark_service.supervisor_review(pos)
                        verdict = str(sup.get("verdict") or "HOLD").upper()
                        conf = float(sup.get("confidence") or 0.0)
                        pat = sup.get("pattern_detected", "")
                        reason_txt = sup.get("reason", "")

                        # Persist full institutional Spark Supervisor report on position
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
                        pos["spark_rationale"] = json.dumps(full_report_obj)
                        pos["spark_conviction"] = conf
                        pos["spark_evaluated_at"] = now_ts
                        upsert_position(pos)
                        logger.info(
                            "[DGX Spark Supervisor %s] %s (%.0f%% conf): %s",
                            verdict, pos["product_id"], conf, reason_txt
                        )

                        if verdict == "CLOSE_EARLY" and conf >= 75.0:
                            logger.info(
                                "[DGX Spark Supervisor CLOSE_EARLY] %s %s (%s%% conf): %s",
                                pos["side"], pos["product_id"], conf, reason_txt
                            )
                            notify_supervisor_action(pos["product_id"], pos["side"], sup)
                            await self.close_position(
                                pos["id"],
                                reason=f"DGX Spark Supervisor Early Exit ({pat}: {reason_txt})",
                            )
                            report["exits"] += 1
                            continue
                        elif verdict in ("TAKE_PROFIT", "SCALE_OUT_HALF") and conf >= 70.0:
                            cur_pnl = float(pos.get("unrealized_pnl_pct") or 0.0)
                            if cur_pnl >= 0.40 and pos["id"] not in self._tp1_banked_ids:
                                scaled = await self.scale_out_position(
                                    pos["id"],
                                    fraction=0.50,
                                    reason=f"DGX Spark Supervisor Profit Scale-Out ({pat}: {reason_txt})",
                                )
                                if scaled:
                                    notify_supervisor_action(pos["product_id"], pos["side"], sup)
                                    report["executed"] += 1
                                    continue
                        elif verdict == "TIGHTEN_STOP" and conf >= 70.0:
                            tight_pct = float(sup.get("suggested_stop_pct") or 0.8) / 100.0
                            cur_p = float(market_hub.tickers.get(pos["product_id"], {}).get("price") or pos.get("mark_price") or pos.get("entry_price") or 0.0)
                            if cur_p > 0 and 0.003 <= tight_pct <= 0.030:
                                if pos["side"] == "LONG":
                                    cand_sl = round(cur_p * (1.0 - tight_pct), 6)
                                    if cand_sl > float(pos["stop_loss"]):
                                        pos["stop_loss"] = cand_sl
                                        upsert_position(pos)
                                        notify_supervisor_action(pos["product_id"], pos["side"], sup)
                                        logger.info(
                                            "[DGX Spark Supervisor TIGHTEN_STOP] %s %s stop tightened to %s (%s%% conf): %s",
                                            pos["side"], pos["product_id"], cand_sl, conf, reason_txt
                                        )
                                else:
                                    cand_sl = round(cur_p * (1.0 + tight_pct), 6)
                                    if cand_sl < float(pos["stop_loss"]):
                                        pos["stop_loss"] = cand_sl
                                        upsert_position(pos)
                                        notify_supervisor_action(pos["product_id"], pos["side"], sup)
                                        logger.info(
                                            "[DGX Spark Supervisor TIGHTEN_STOP] %s %s stop tightened to %s (%s%% conf): %s",
                                            pos["side"], pos["product_id"], cand_sl, conf, reason_txt
                                        )
                        else:
                            logger.info(
                                "[DGX Spark Supervisor HOLD] %s %s (%s%% conf, %s): %s",
                                pos["side"], pos["product_id"], conf, pat, reason_txt
                            )
                    except Exception as s_exc:
                        logger.debug("Supervisor check on %s failed: %s", pos["product_id"], s_exc)

                if hold_age_s < min_hold_sec:
                    continue
                # Never auto-close user-opened or manual positions on HMM/Alpha flips
                if pos.get("strategy_id") == "MANUAL_DESK":
                    continue
                rev_thresh = (
                    66.0
                    if pos.get("strategy_id") in ("SPARK_NEURAL_ALPHA", "ZSCORE_STAT_ARB")
                    else 58.0
                )
                if pos["side"] == "LONG" and alpha <= -rev_thresh:
                    await self.close_position(
                        pos["id"],
                        reason=f"Quant Alpha Reversal ({alpha:+.1f} Strong Short flip after {int(hold_age_s)}s)",
                    )
                    report["exits"] += 1
                elif pos["side"] == "SHORT" and alpha >= rev_thresh:
                    await self.close_position(
                        pos["id"],
                        reason=f"Quant Alpha Reversal ({alpha:+.1f} Strong Long flip after {int(hold_age_s)}s)",
                    )
                    report["exits"] += 1
                elif pos["side"] == "LONG" and pos_hmm == "BEAR" and pos_hmm_conf >= 70.0 and pos_er >= 0.30:
                    await self.close_position(
                        pos["id"],
                        reason=f"HMM Regime Flip to BEAR ({pos_hmm_conf:.0f}% conf, ER={pos_er:.2f} after {int(hold_age_s)}s)",
                    )
                    report["exits"] += 1
                elif pos["side"] == "SHORT" and pos_hmm == "BULL" and pos_hmm_conf >= 70.0 and pos_er >= 0.30:
                    await self.close_position(
                        pos["id"],
                        reason=f"HMM Regime Flip to BULL ({pos_hmm_conf:.0f}% conf, ER={pos_er:.2f} after {int(hold_age_s)}s)",
                    )
                    report["exits"] += 1
            positions = list_positions()

        open_by_pid = {p["product_id"]: p for p in positions}
        if self.config.get("trading_mode") == "LIVE":
            for oo in self.open_orders:
                open_by_pid.setdefault(oo["product_id"], oo)
        open_roots = {INSTRUMENT_MAP.get(pid, {}).get("root_symbol") for pid in open_by_pid}

        def _is_tp1_locked(p: dict[str, Any]) -> bool:
            sl_p = float(p.get("stop_loss") or 0.0)
            ep_p = float(p.get("entry_price") or 0.0)
            return (
                p["id"] in self._tp1_banked_ids
                or (p.get("side") == "LONG" and ep_p > 0 and sl_p > ep_p)
                or (p.get("side") == "SHORT" and ep_p > 0 and 0 < sl_p < ep_p)
            )

        tp1_banked_count = sum(1 for p in positions if _is_tp1_locked(p))
        max_bonus_slots = max(0, int(self.config.get("max_runner_bonus_slots", 2)))
        bonus_slots_active = min(max_bonus_slots, tp1_banked_count)
        max_pos = int(self.config.get("max_open_positions") or 5) + bonus_slots_active
        report["max_positions"] = max_pos
        report["tp1_bonus_slots"] = bonus_slots_active

        at_capacity = len(open_by_pid) >= max_pos
        report["at_capacity"] = at_capacity
        NON_CRYPTO_CATS = ("Macro / Index Perp", "Commodities", "FX / Macro")
        crypto_by_side: dict[str, int] = {"LONG": 0, "SHORT": 0}
        for p in positions:
            p_cat = INSTRUMENT_MAP.get(p["product_id"], {}).get("category", "")
            if p_cat not in NON_CRYPTO_CATS and not _is_tp1_locked(p):
                crypto_by_side[p["side"]] = crypto_by_side.get(p["side"], 0) + 1

        recent_closes = [
            t for t in list_trades(120)
            if str(t.get("action", "")).startswith("CLOSE_")
            and "TP" not in str(t.get("rationale", ""))
            and "Loser Cut" not in str(t.get("rationale", ""))
            and "Loser-Stub" not in str(t.get("rationale", ""))
            and "Margin Guardian" not in str(t.get("rationale", ""))
        ]

        def _in_cooldown(pid: str, root_sym: str | None) -> bool:
            eff_cd = max(cooldown_sec, 3600.0)  # 60m cooldown after any close to prevent re-entering exhausted moves
            if now_ts - self.last_closed_by_pid.get(pid, 0.0) < eff_cd:
                return True
            if root_sym and now_ts - self.last_closed_by_root.get(root_sym, 0.0) < eff_cd:
                return True
            closes_3h = 0
            for t in recent_closes:
                t_pid = t.get("product_id", "")
                t_root = INSTRUMENT_MAP.get(t_pid, {}).get("root_symbol")
                if t_pid == pid or (root_sym and t_root == root_sym):
                    age = now_ts - float(t.get("created_at") or 0.0)
                    t_pnl = float(t.get("realized_pnl") or 0.0)
                    req_cd = 3600.0 if t_pnl > 0 else eff_cd
                    if age < req_cd:
                        return True
                    if t_pnl <= 0 and age < 10800.0:  # 3-hour window for losing stop-outs
                        closes_3h += 1
                        if closes_3h >= 2:
                            return True  # Lock out repeat re-entries after 2 losing exits in 3 hours
            return False

        # 2. Annotate every instrument with the gate that would stop it (decision funnel)
        candidates = list(quant_engine.snapshots.values())
        if prefer_derivs:
            # Sort Perpetual Futures first when conviction is high so we can both LONG and SHORT
            candidates.sort(
                key=lambda s: (
                    1 if s["contract_type"] == "PERP_FUTURE" else 0,
                    s["conviction_abs"],
                ),
                reverse=True,
            )
        else:
            candidates.sort(key=lambda s: s["conviction_abs"], reverse=True)

        port_cyc = get_kv("portfolio") or {"initial_capital": 10000.0, "realized_pnl": 0.0}
        total_eq_cycle = max(
            50.0,
            float(port_cyc.get("initial_capital") or 10000.0)
            + float(port_cyc.get("realized_pnl") or 0.0),
        )
        is_small_cyc = total_eq_cycle < 1500.0
        is_intraday_cyc, sched_lev_cyc, _ = self._cde_margin_schedule()

        chop_scalp_open_count = sum(1 for p in positions if p.get("strategy_id") == "CHOP_RANGE_SCALP")
        btc_alpha_now = float((quant_engine.snapshots.get("BIP-20DEC30-CDE") or {}).get("alpha_score") or 0.0)
        annotated: list[tuple[dict[str, Any], str]] = []
        for cand in candidates:
            side = cand["recommended_side"]
            strat_id = cand["dominant_strategy"]
            is_deriv = cand["contract_type"] == "PERP_FUTURE"
            c_cat = cand.get("category", "")
            is_crypto_cand = c_cat not in NON_CRYPTO_CATS
            qvol = float(cand.get("quote_volume_24h") or 0.0)
            rvol = float(cand.get("relative_volume") or 1.0)
            spread = float(cand.get("spread_bps") or 25.0)
            has_live_bbo = bool(cand.get("has_live_bbo"))
            has_real_candles = bool(cand.get("has_real_candles"))
            max_spread_bps = 35.0 if not is_crypto_cand else (12.0 if is_deriv else 10.0)
            from datetime import datetime
            from zoneinfo import ZoneInfo
            ct_dt = datetime.now(ZoneInfo("America/Chicago"))
            ct_hour_float = ct_dt.hour + (ct_dt.minute / 60.0)

            utc_hour = (now_ts % 86400.0) / 3600.0
            is_dead_overnight_utc = 4.0 <= utc_hour < 12.5  # 10:00 PM - 6:30 AM CT
            is_dead_trough_utc = 7.0 <= utc_hour < 11.5     # 1:00 AM - 5:30 AM CT (lowest liquidity trough)
            is_us_open_window = 8.00 <= ct_hour_float < 9.50 # 8:00 AM - 9:30 AM CT (US Equity Cash Open Whipsaw)
            is_us_equity_index = cand["product_id"] in ("TEK-19DEC30-CDE", "AIP-19DEC30-CDE", "DEF-19DEC30-CDE", "US5-19DEC30-CDE", "MC-17DEC26-CDE")
            us_equity_off_hours = (is_us_equity_index and (utc_hour >= 21.0 or utc_hour < 14.6)) or (is_us_equity_index and is_us_open_window)
            is_vcp_cand = bool(cand.get("is_vcp")) or str(cand.get("regime") or "").startswith("VCP_MINERVINI")
            chop_crypto_dir_ok = not is_crypto_cand or (
                (crypto_by_side.get("SHORT", 0) == 0 and btc_alpha_now > -15.0)
                if side == "LONG"
                else (crypto_by_side.get("LONG", 0) == 0 and btc_alpha_now < 15.0)
            )
            is_chop_scalp_cand = (
                bool(cand.get("is_chop_scalp"))
                and strat_id == "CHOP_RANGE_SCALP"
                and not is_vcp_cand
                and chop_crypto_dir_ok
                and chop_scalp_open_count < 2
                and len(open_by_pid) < max(1, max_pos - 1)
            )
            min_rvol_req = (
                (1.30 if is_us_open_window else (1.20 if is_dead_trough_utc else 1.10))
                if is_vcp_cand
                else (
                    (1.15 if "SWEEP" in str(cand.get("regime") or "") else 1.0)
                    if is_chop_scalp_cand
                    else (1.25 if is_dead_trough_utc else (1.60 if is_us_open_window else (1.20 if is_dead_overnight_utc else 1.15)))
                )
            )
            illiquid = (
                not has_live_bbo
                or not has_real_candles
                or spread > max_spread_bps
                or us_equity_off_hours
                or (
                    qvol < 1_000_000
                    if is_deriv
                    else (qvol < 500_000 if c_cat == "FX / Macro" else qvol < 2_500_000)
                )
            )
            lot_too_large = False
            if is_deriv and cand["price"] > 0:
                c_meta = INSTRUMENT_MAP.get(cand["product_id"], {})
                c_tk = market_hub.tickers.get(cand["product_id"], {})
                c_size = float(c_tk.get("contract_size") or c_meta.get("contract_size") or 1.0)
                c_max_lev = float(c_tk.get("max_leverage") or c_meta.get("max_leverage") or 1.0)
                c_ov_lev = float(c_tk.get("overnight_max_leverage") or min(c_max_lev, 5.0))
                c_eff_lev = max(1.0, min(c_max_lev, 10.0 if is_intraday_cyc else c_ov_lev))
                min_lot_margin = (cand["price"] * c_size) / c_eff_lev
                if min_lot_margin > (total_eq_cycle * 0.38):
                    lot_too_large = True
            cand_hmm = cand.get("hmm_state", "CHOP")
            cand_hmm_conf = float(cand.get("hmm_confidence") or 50.0)
            cand_er = float(cand.get("efficiency_ratio") or 0.20)
            cand_rsi = float(cand.get("rsi_14") or 50.0)
            cand_z = float(cand.get("z_score") or 0.0)
            cand_vel_1h = float(cand.get("velocity_15m_pct") or 0.0)
            cand_vel_2h = float(cand.get("velocity_2h_pct") or 0.0)
            # Multi-Timeframe Alignment + VCP vs Non-VCP Anti-Chase Gate (calibrated for 15m structural candles: 2.25h EMA9, 7.5h VWAP):
            # Confirmed VCP setups can break out up to 1.45% from 15m EMA9 (Z <= 2.05, RSI 28-72).
            # Non-VCP momentum setups must be within 1.30% of 15m EMA9 and 2.35% of 7.5h VWAP (Z <= 1.85, RSI 30-70, Conviction >= 55, RVOL >= 1.15x-1.25x).
            cand_vwap_dev = abs(float(cand.get("vwap_dev_pct") or 0.0))
            cand_ema9_dist = abs(float(cand.get("ema9_dist_pct") or 0.0))
            cand_obi = float(cand.get("obi_pct") or 0.0)
            cand_tape = float(cand.get("tape_delta_pct") or 0.0)
            req_conv_thresh = max(min_alpha, 72.0 if is_us_open_window else min_alpha)
            max_ema9_dist = 1.45 if is_vcp_cand else 1.30
            max_vwap_dev = 2.60 if is_vcp_cand else 2.35
            max_entry_z = 2.05 if is_vcp_cand else 1.85
            max_entry_rsi = 72.0 if is_vcp_cand else 70.0
            min_entry_rsi = 28.0 if is_vcp_cand else 30.0
            orderflow_opposed = False if (is_vcp_cand or is_chop_scalp_cand) else (
                (side == "LONG" and (cand_obi < -15.0 or cand_tape < -15.0 or (cand_obi + cand_tape) < -5.0))
                or (side == "SHORT" and (cand_obi > 15.0 or cand_tape > 15.0 or (cand_obi + cand_tape) > 5.0))
            )
            exhausted = (
                orderflow_opposed
                or rvol > 2.80
                or cand_vwap_dev > max_vwap_dev
                or cand_ema9_dist > max_ema9_dist
                or abs(cand_vel_2h) > 4.50
                or (
                    side == "LONG"
                    and (
                        cand_rsi > max_entry_rsi
                        or cand_rsi < 42.0
                        or cand_z > max_entry_z
                        or cand_z < -0.65
                        or (cand_vel_1h <= -0.45 and cand_vel_2h <= -0.15)
                    )
                )
                or (
                    side == "SHORT"
                    and (
                        cand_rsi < min_entry_rsi
                        or cand_rsi > 58.0
                        or cand_z < -max_entry_z
                        or cand_z > 0.65
                        or (cand_vel_1h >= 0.45 and cand_vel_2h >= 0.15)
                    )
                )
            )
            in_squeeze_pause = is_crypto_cand and (
                now_ts - self.last_squeeze_ts_by_side.get(side, 0.0) < 600.0
            )
            same_side_crypto_cap = is_crypto_cand and (crypto_by_side.get(side, 0) >= 3)
            is_strong_breakout = (
                strat_id == "VOL_BREAKOUT_PERP"
                and cand["conviction_abs"] >= 58.0
                and cand_er >= 0.22
            )
            in_chop = False if (is_chop_scalp_cand or is_strong_breakout) else (
                cand_hmm == "CHOP"
                or cand_er < (0.22 if not is_crypto_cand else 0.24)
                or cand_hmm_conf < 55.0
                or (is_crypto_cand and macro_hmm == "CHOP" and (cand_hmm_conf < 70.0 or cand_er < 0.25))
            )
            idiosyncratic_trend = (not is_crypto_cand) or is_strong_breakout or (cand_hmm_conf >= 80.0 and cand_er >= 0.28)
            regime_mismatch = False if is_chop_scalp_cand else (
                (side == "LONG" and ((cand_hmm != "BULL" and not is_strong_breakout) or (macro_hmm == "BEAR" and not idiosyncratic_trend)))
                or (side == "SHORT" and ((cand_hmm != "BEAR" and not is_strong_breakout) or (macro_hmm == "BULL" and not idiosyncratic_trend)))
                or exhausted
            )
            if cand["price"] <= 0:
                status = "NO_PRICE"
            elif illiquid:
                status = "LOW_LIQUIDITY"
            elif lot_too_large:
                status = "LOT_TOO_LARGE"
            elif side == "SHORT" and cand["contract_type"] == "SPOT":
                status = "SPOT_NO_SHORT"
            elif cand["contract_type"] == "SPOT" and not allow_spot:
                status = "SPOT_DISABLED"
            elif cand["conviction_abs"] < req_conv_thresh or rvol < min_rvol_req:
                status = "BELOW_THRESHOLD"
            elif in_chop:
                status = "REGIME_CHOP"
            elif regime_mismatch:
                status = "REGIME_MISMATCH"
            elif cand["product_id"] in open_by_pid or cand["root_symbol"] in open_roots:
                status = "IN_POSITION"
            elif in_squeeze_pause:
                status = "SQUEEZE_COOLDOWN"
            elif same_side_crypto_cap:
                status = "DIRECTION_CAP"
            elif _in_cooldown(cand["product_id"], cand["root_symbol"]):
                status = "COOLDOWN"
            elif not strats.get(strat_id, {}).get("enabled", True):
                status = "STRATEGY_OFF"
            elif not auto_on:
                status = "PAUSED"
            elif at_capacity:
                status = "CAPACITY"
            else:
                status = "ELIGIBLE"
            annotated.append((cand, status))

        report["passed_conviction"] = sum(
            1 for c, _ in annotated if c["conviction_abs"] >= min_alpha and c["price"] > 0
        )
        report["eligible"] = sum(
            1 for _, s in annotated if s in ("ELIGIBLE", "PAUSED", "CAPACITY")
        )
        status_by_pid = {c["product_id"]: s for c, s in annotated}

        def _vcp_volume_priority(c: dict[str, Any]) -> float:
            base_conv = float(c.get("conviction_abs") or 0.0)
            vcp_bonus = 12.0 if c.get("is_vcp") or str(c.get("regime", "")).startswith("VCP_MINERVINI") else 0.0
            rvol_val = float(c.get("relative_volume") or c.get("rvol") or 1.0)
            rvol_bonus = -15.0 if rvol_val > 2.80 else min(6.0, max(0.0, (rvol_val - 1.0) * 4.5))
            qvol_val = float(c.get("quote_volume_24h") or 0.0)
            vol_tier_bonus = 4.5 if qvol_val >= 25_000_000 else (2.5 if qvol_val >= 10_000_000 else 0.0)
            return base_conv + vcp_bonus + rvol_bonus + vol_tier_bonus

        annotated.sort(key=lambda cs: _vcp_volume_priority(cs[0]), reverse=True)

        def _finalize_candidates() -> None:
            pool = [cs for cs in annotated if allow_spot or cs[0]["contract_type"] != "SPOT"]
            ranked = sorted(
                pool,
                key=lambda cs: (
                    0 if cs[1] in ("LOW_LIQUIDITY", "SPOT_NO_SHORT", "SPOT_DISABLED", "NO_PRICE") else 1,
                    _vcp_volume_priority(cs[0]),
                ),
                reverse=True,
            )[:10]
            report["candidates"] = [
                {
                    "product_id": c["product_id"],
                    "display_name": c["display_name"],
                    "contract_type": c["contract_type"],
                    "side": c["recommended_side"],
                    "conviction": round(float(c["conviction_abs"]), 1),
                    "alpha": round(float(c["alpha_score"]), 1),
                    "strategy": c["dominant_strategy"],
                    "status": status_by_pid.get(c["product_id"], "ELIGIBLE"),
                }
                for c, _ in ranked
            ]

        # 3. DGX Spark decision gate (report its status even when paused)
        last_dec = spark_service.last_decision
        if last_dec:
            spark_info: dict[str, Any] = {
                "id": last_dec.get("id"),
                "product_id": last_dec.get("product_id"),
                "action": last_dec.get("action"),
                "conviction": float(last_dec.get("conviction") or 0),
                "age_s": round(time.time() - float(last_dec.get("created_at") or 0), 1),
                "status": "EXECUTED" if last_dec.get("executed") else "PENDING",
            }
            report["spark"] = spark_info

        if not auto_on:
            report["outcome"] = "Auto-pilot paused — monitoring signals only."
            _finalize_candidates()
            return

        def _find_rotatable_laggard(incoming_conviction: float) -> dict[str, Any] | None:
            """When at max capacity, find the weakest stagnant open position to rotate out for a >=68 conviction setup."""
            if incoming_conviction < 68.0:
                return None
            if now_ts - getattr(self, "last_rotation_ts", 0.0) < 3600.0:
                return None  # Max 1 rotation every 60 minutes across the portfolio to prevent fee stacking
            weakest: tuple[float, dict[str, Any], float, float] | None = None
            for pos in positions:
                hold_age_s = now_ts - float(pos.get("opened_at") or 0.0)
                if hold_age_s < 5400.0:  # Minimum 90 minutes hold before rotation
                    continue
                entry_px = float(pos["entry_price"])
                mark_px = float(pos["mark_price"] or entry_px)
                raw_move_pct = (
                    ((mark_px - entry_px) / entry_px) * 100.0
                    if pos["side"] == "LONG"
                    else ((entry_px - mark_px) / entry_px) * 100.0
                ) if entry_px > 0 else 0.0
                # Never rotate out of an underwater position at a loss (avoids locking in drawdown + double round-trip fees)
                if raw_move_pct < 0.15:
                    continue
                sl_px = float(pos.get("stop_loss") or 0.0)
                already_locked_be = (
                    pos["id"] in self._scaled_in_ids
                    or pos["id"] in self._tp1_banked_ids
                    or (pos["side"] == "LONG" and sl_px >= entry_px)
                    or (pos["side"] == "SHORT" and 0 < sl_px <= entry_px)
                )
                if already_locked_be or raw_move_pct >= 0.40:
                    continue
                entry_conv = max(
                    abs(float(pos.get("alpha_score") or 0.0)),
                    float(pos.get("spark_conviction") or 0.0),
                )
                if incoming_conviction < entry_conv + 10.0:
                    continue  # Must beat the open trade's original entry conviction by at least +10 points
                psnap = quant_engine.snapshots.get(pos["product_id"], {})
                p_alpha = float(psnap.get("alpha_score") or 0.0)
                p_hmm = psnap.get("hmm_state", "CHOP")
                dir_alpha = p_alpha if pos["side"] == "LONG" else -p_alpha
                if (dir_alpha <= 20.0 or p_hmm == "CHOP") and (incoming_conviction - dir_alpha >= 35.0):
                    if weakest is None or dir_alpha < weakest[0]:
                        weakest = (dir_alpha, pos, p_alpha, raw_move_pct)
            if not weakest:
                return None
            _, laggard_pos, lag_alpha, lag_move = weakest
            laggard_pos["_rot_alpha"] = lag_alpha
            laggard_pos["_rot_move"] = lag_move
            return laggard_pos

        if (
            last_dec
            and not last_dec.get("executed")
            and strats.get("SPARK_NEURAL_ALPHA", {}).get("enabled", True)
        ):
            spark_info = report["spark"]
            pid = last_dec["product_id"]
            act = last_dec.get("action")
            conv = float(last_dec.get("conviction") or 0)
            if (
                time.time() - float(last_dec.get("created_at") or 0) >= 45.0
                or float(last_dec.get("created_at") or 0) < getattr(self, "last_reset_ts", 0.0)
            ):
                spark_info["status"] = "STALE"
            elif act == "HOLD":
                spark_info["status"] = "HOLD"
            elif act == "CLOSE":
                if pid in open_by_pid and "id" in open_by_pid[pid] and conv >= 65.0:
                    pos_to_close = open_by_pid[pid]
                    hold_age_s = now_ts - float(pos_to_close.get("opened_at") or 0.0)
                    upnl = float(pos_to_close.get("unrealized_pnl") or 0.0)
                    if upnl >= 2.50 or (hold_age_s >= min_hold_sec and conv >= 75.0):
                        last_dec["executed"] = 1
                        await self.close_position(
                            pos_to_close["id"],
                            reason=f"[DGX Spark CLOSE {conv:.0f}%] {last_dec.get('thesis', '')[:120]}",
                        )
                        spark_info["status"] = "EXECUTED"
                        report["exits"] += 1
                        report["outcome"] = f"Closed {pid} on DGX Spark CLOSE signal ({conv:.0f}%)."
                        _finalize_candidates()
                        return
                    spark_info["status"] = "MIN_HOLD"
                else:
                    spark_info["status"] = "NO_POSITION" if pid not in open_by_pid else "BELOW_THRESHOLD"
            elif act in ("LONG", "SHORT"):
                root = INSTRUMENT_MAP.get(pid, {}).get("root_symbol")
                snap_cur = quant_engine.snapshots.get(pid, {})
                cur_alpha = float(snap_cur.get("alpha_score") or 0.0)
                cur_z = float(snap_cur.get("z_score") or 0.0)
                cur_hmm = snap_cur.get("hmm_state", "CHOP")
                cur_er = float(snap_cur.get("efficiency_ratio") or 0.20)
                cur_hmm_conf = float(snap_cur.get("hmm_confidence") or 50.0)
                cur_rsi = float(snap_cur.get("rsi_14") or 50.0)
                cur_vel_1h = float(snap_cur.get("velocity_15m_pct") or 0.0)
                cur_vel_2h = float(snap_cur.get("velocity_2h_pct") or 0.0)
                cur_is_vcp = bool(snap_cur.get("is_vcp")) or str(snap_cur.get("regime") or "").startswith("VCP_MINERVINI")
                cur_ema9_dist = abs(float(snap_cur.get("ema9_dist_pct") or 0.0))
                cur_vwap_dev = abs(float(snap_cur.get("vwap_dev_pct") or 0.0))
                spark_req_alpha = min_alpha if cur_is_vcp else max(min_alpha, 56.0)
                spark_max_ema9 = 1.05 if cur_is_vcp else 0.85
                spark_max_vwap = 2.15 if cur_is_vcp else 1.85
                spark_max_z = 2.05 if cur_is_vcp else 1.85
                spark_max_rsi = 72.0 if cur_is_vcp else 70.0
                spark_min_rsi = 28.0 if cur_is_vcp else 30.0
                spark_rvol = float(snap_cur.get("relative_volume") or snap_cur.get("rvol") or 1.0)
                spark_exhausted = (
                    spark_rvol > 2.80
                    or cur_ema9_dist > spark_max_ema9
                    or cur_vwap_dev > spark_max_vwap
                    or abs(cur_vel_2h) > 4.50
                    or (
                        act == "LONG"
                        and (
                            cur_rsi > spark_max_rsi
                            or cur_rsi < 42.0
                            or cur_z > spark_max_z
                            or cur_z < -0.65
                            or (cur_vel_1h <= -0.45 and cur_vel_2h <= -0.15)
                        )
                    )
                    or (
                        act == "SHORT"
                        and (
                            cur_rsi < spark_min_rsi
                            or cur_rsi > 58.0
                            or cur_z < -spark_max_z
                            or cur_z > 0.65
                            or (cur_vel_1h >= 0.45 and cur_vel_2h >= 0.15)
                        )
                    )
                )
                is_crypto_spk = INSTRUMENT_MAP.get(pid, {}).get("category") not in NON_CRYPTO_CATS
                spark_squeeze_pause = is_crypto_spk and (
                    now_ts - self.last_squeeze_ts_by_side.get(act, 0.0) < 600.0
                )
                spark_dir_cap = is_crypto_spk and (crypto_by_side.get(act, 0) >= 3)
                spark_is_strong_move = conv >= 60.0 and abs(cur_alpha) >= 56.0 and cur_er >= 0.22
                spark_in_chop = False if spark_is_strong_move else (
                    cur_hmm == "CHOP"
                    or cur_er < (0.22 if not is_crypto_spk else 0.24)
                    or cur_hmm_conf < 55.0
                    or (is_crypto_spk and macro_hmm == "CHOP" and (cur_hmm_conf < 70.0 or cur_er < 0.25))
                )
                spark_idiosyncratic = (not is_crypto_spk) or spark_is_strong_move or (cur_hmm_conf >= 80.0 and cur_er >= 0.28)
                spark_regime_mismatch = (
                    (act == "LONG" and ((cur_hmm != "BULL" and not spark_is_strong_move) or (macro_hmm == "BEAR" and not spark_idiosyncratic)))
                    or (act == "SHORT" and ((cur_hmm != "BEAR" and not spark_is_strong_move) or (macro_hmm == "BULL" and not spark_idiosyncratic)))
                    or spark_exhausted
                )
                alpha_conflict = (
                    (act == "LONG" and cur_alpha < spark_req_alpha)
                    or (act == "SHORT" and cur_alpha > -spark_req_alpha)
                )
                if conv < max(min_alpha, 55.0) or abs(cur_alpha) < spark_req_alpha:
                    spark_info["status"] = "BELOW_THRESHOLD"
                elif status_by_pid.get(pid) == "LOW_LIQUIDITY":
                    spark_info["status"] = "LOW_LIQUIDITY"
                elif spark_in_chop:
                    spark_info["status"] = "REGIME_CHOP"
                elif spark_regime_mismatch:
                    spark_info["status"] = "REGIME_MISMATCH"
                elif pid in open_by_pid or root in open_roots:
                    spark_info["status"] = "IN_POSITION"
                elif spark_squeeze_pause:
                    spark_info["status"] = "SQUEEZE_COOLDOWN"
                elif spark_dir_cap:
                    spark_info["status"] = "DIRECTION_CAP"
                elif _in_cooldown(pid, root):
                    spark_info["status"] = "COOLDOWN"
                elif alpha_conflict:
                    spark_info["status"] = "ALPHA_CONFLICT"
                elif len(open_by_pid) >= max_pos and not _find_rotatable_laggard(abs(cur_alpha)):
                    spark_info["status"] = "CAPACITY"
                else:
                    try:
                        if len(open_by_pid) >= max_pos:
                            lag = _find_rotatable_laggard(abs(cur_alpha))
                            if lag:
                                self.last_rotation_ts = now_ts
                                await self.close_position(
                                    lag["id"],
                                    reason=(
                                        f"Portfolio Opportunity Rotation: replacing stagnant {lag['display_name']} "
                                        f"(Alpha {lag['_rot_alpha']:+.1f}, {lag['_rot_move']:+.2f}%) with DGX Spark {pid} ({conv:.0f}%)"
                                    ),
                                )
                                open_by_pid.pop(lag["product_id"], None)
                                lag_root = INSTRUMENT_MAP.get(lag["product_id"], {}).get("root_symbol")
                                if lag_root:
                                    open_roots.discard(lag_root)
                                report["exits"] += 1
                        last_dec["executed"] = 1
                        spark_strat_label = "VCP_MINERVINI" if cur_is_vcp else "SPARK_NEURAL_ALPHA"
                        new_pos = await self.open_position(
                            product_id=pid,
                            side=act,
                            leverage=float(last_dec.get("recommended_leverage") or 4.0),
                            stop_loss_pct=None if cur_is_vcp else min(1.65, max(0.85, float(last_dec.get("stop_loss_pct") or 1.50))),
                            take_profit_pct=None if cur_is_vcp else min(2.48, max(1.88, float(last_dec.get("take_profit_pct") or 2.48))),
                            strategy_id=spark_strat_label,
                            rationale=f"[DGX Spark {conv:.0f}%] {last_dec['thesis']}",
                            spark_conviction=conv,
                        )
                        spark_info["status"] = "EXECUTED"
                        status_by_pid[pid] = "EXECUTED"
                        open_by_pid[pid] = new_pos
                        if root:
                            open_roots.add(root)
                        report["executed"] += 1
                        report["outcome"] = f"Opened {act} {pid} on DGX Spark signal ({conv:.0f}%)."
                    except Exception as exc:
                        spark_info["status"] = "REJECTED"
                        logger.warning("Spark auto-exec skipped: %s", exc)

        # 4. Execute all eligible quantitative setups concurrently up to max_positions
        #    (and rotate out stagnant laggards when at capacity if a >=64 conviction setup arrives)
        opened_labels: list[str] = []
        if report["outcome"]:
            opened_labels.append(report["outcome"].rstrip("."))

        for cand, status in annotated:
            if status not in ("ELIGIBLE", "CAPACITY"):
                continue
            pid = cand["product_id"]
            root = cand.get("root_symbol")
            c_side = cand["recommended_side"]
            is_crypto_exec = cand.get("category") not in NON_CRYPTO_CATS
            if pid in open_by_pid or (root and root in open_roots):
                continue
            if is_crypto_exec and crypto_by_side.get(c_side, 0) >= 4:
                status_by_pid[pid] = "DIRECTION_CAP"
                continue
            rotated_from: str | None = None
            if len(open_by_pid) >= max_pos:
                lag = _find_rotatable_laggard(float(cand["conviction_abs"]))
                if not lag:
                    break
                self.last_rotation_ts = now_ts
                await self.close_position(
                    lag["id"],
                    reason=(
                        f"Portfolio Opportunity Rotation: replacing stagnant {lag['display_name']} "
                        f"(Alpha {lag['_rot_alpha']:+.1f}, {lag['_rot_move']:+.2f}%) with "
                        f"{cand['display_name']} (Conviction {cand['conviction_abs']:.1f})"
                    ),
                )
                open_by_pid.pop(lag["product_id"], None)
                lag_root = INSTRUMENT_MAP.get(lag["product_id"], {}).get("root_symbol")
                if lag_root:
                    open_roots.discard(lag_root)
                report["exits"] += 1
                rotated_from = lag["display_name"]
            try:
                exec_strat_id = (
                    "VCP_MINERVINI"
                    if (cand.get("is_vcp") or str(cand.get("regime") or "").startswith("VCP_MINERVINI"))
                    else cand["dominant_strategy"]
                )
                if exec_strat_id == "CHOP_RANGE_SCALP" and (chop_scalp_open_count >= 2 or len(open_by_pid) >= max(1, max_pos - 1)):
                    continue

                # Pre-Flight AI Gatekeeper Review (DGX Spark)
                custom_sl_pct: float | None = None
                if self.config.get("spark_gate_enabled", True):
                    gate_eval = await spark_service.gatekeeper_review(
                        cand,
                        open_positions=positions,
                        desk_recent_form=get_desk_recent_form(),
                    )
                    dec = gate_eval.get("decision", "APPROVE")
                    conf = float(gate_eval.get("confidence") or 0.0)
                    if dec == "VETO":
                        logger.info(
                            "[DGX Spark Gatekeeper VETO] %s %s blocked (%s%% conf): %s",
                            c_side, pid, conf, gate_eval.get("reason", "")
                        )
                        status_by_pid[pid] = "SPARK_VETO"
                        self.last_closed_by_pid[pid] = now_ts + 900.0  # 15m cooldown on vetoed setups
                        notify_gatekeeper_veto(pid, c_side, gate_eval)
                        continue
                    elif dec == "ADJUST_STOP" and gate_eval.get("suggested_stop_pct"):
                        custom_sl_pct = min(2.20, max(0.85, float(gate_eval["suggested_stop_pct"])))
                        logger.info(
                            "[DGX Spark Gatekeeper ADJUST_STOP] %s %s calibrated stop to %.2f%% (%s%% conf): %s",
                            c_side, pid, custom_sl_pct, conf, gate_eval.get("reason", "")
                        )
                    else:
                        logger.info(
                            "[DGX Spark Gatekeeper APPROVE] %s %s approved (%s%% conf, %s): %s",
                            c_side, pid, conf, gate_eval.get("pattern_detected", ""), gate_eval.get("reason", "")
                        )

                new_pos = await self.open_position(
                    product_id=pid,
                    side=c_side,
                    stop_loss_pct=custom_sl_pct,
                    strategy_id=exec_strat_id,
                    rationale=cand["quant_summary"],
                    spark_conviction=cand["conviction_abs"],
                )
                status_by_pid[pid] = "EXECUTED"
                open_by_pid[pid] = new_pos
                if exec_strat_id == "CHOP_RANGE_SCALP":
                    chop_scalp_open_count += 1
                if root:
                    open_roots.add(root)
                if is_crypto_exec:
                    crypto_by_side[c_side] = crypto_by_side.get(c_side, 0) + 1
                report["executed"] += 1
                if rotated_from:
                    opened_labels.append(
                        f"Rotated out stagnant {rotated_from} -> Opened {cand['recommended_side']} "
                        f"{cand['display_name']} ({cand['conviction_abs']:.0f} conviction)"
                    )
                else:
                    opened_labels.append(
                        f"Opened {cand['recommended_side']} {cand['display_name']} "
                        f"({cand['conviction_abs']:.0f} conviction, {cand['dominant_strategy']})"
                    )
            except Exception as exc:
                status_by_pid[pid] = "REJECTED"
                logger.warning("Auto trade candidate %s skipped: %s", pid, exc)

        report["at_capacity"] = len(open_by_pid) >= max_pos
        if opened_labels:
            report["outcome"] = " | ".join(opened_labels) + "."

        if not report["outcome"]:
            if report["at_capacity"]:
                report["outcome"] = (
                    f"At capacity ({len(open_by_pid)}/{max_pos} positions) — monitoring for >=64 conviction rotation upgrades."
                )
            elif macro_hmm == "CHOP":
                report["outcome"] = (
                    "3-State HMM in SIDEWAYS CHOP — standing aside until BULL (Longs) or BEAR (Shorts) regime."
                )
            elif report["passed_conviction"] == 0:
                report["outcome"] = (
                    f"No setups above {min_alpha:.0f} conviction — standing aside."
                )
            elif report["eligible"] == 0:
                report["outcome"] = (
                    f"HMM {macro_hmm} regime active — setups above threshold are held or counter-regime."
                )
            else:
                report["outcome"] = "Eligible setups were rejected by risk checks."
        _finalize_candidates()


algo_trader = AlgoTraderEngine()
