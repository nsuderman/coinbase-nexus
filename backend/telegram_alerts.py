"""Real-time Telegram Alerts for NEXUS QUANT powered by DGX Spark."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx

from backend.config import settings

logger = logging.getLogger(__name__)

_http_client = httpx.AsyncClient(timeout=8.0)


async def send_telegram_alert(text: str) -> bool:
    """Send an HTML-formatted message to Nate's Telegram."""
    token = settings.telegram_bot_token
    chat_id = settings.telegram_chat_id
    if not token or not chat_id:
        return False

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    try:
        resp = await _http_client.post(url, json=payload)
        return resp.status_code == 200
    except Exception as exc:
        logger.debug("Telegram alert delivery error: %s", exc)
        return False


def dispatch_telegram_alert(text: str) -> None:
    """Fire-and-forget helper to dispatch an alert in background task."""
    try:
        asyncio.create_task(send_telegram_alert(text))
    except Exception:
        pass


def notify_trade_opened(trade: dict[str, Any]) -> None:
    """Alert when a new live position is opened."""
    side = trade.get("side") or trade.get("action", "")
    pid = trade.get("product_id", "")
    price = trade.get("price", 0.0)
    contracts = trade.get("contracts", 0.0)
    notional = trade.get("notional_usd", 0.0)
    lev = trade.get("leverage", 4.0)
    strat = trade.get("strategy_id", "")
    conv = trade.get("spark_conviction") or trade.get("alpha_score", 0.0)
    rationale = trade.get("rationale", "")

    emoji = "🟢" if "BUY" in side or "LONG" in side else "🔴"
    text = (
        f"{emoji} <b>NEXUS // ORDER OPENED</b>\n"
        f"<b>Instrument:</b> <code>{pid}</code> ({side})\n"
        f"<b>Fill Price:</b> <code>${price:,.4f}</code> | <b>Contracts:</b> <code>{contracts}</code>\n"
        f"<b>Notional:</b> <code>${notional:,.2f}</code> ({lev:.1f}x Leverage)\n"
        f"<b>Strategy:</b> <code>{strat}</code> (Conv: <b>{conv:.1f}%</b>)\n"
        f"<b>Thesis:</b> <i>{rationale[:160]}</i>"
    )
    dispatch_telegram_alert(text)


def notify_trade_closed(trade: dict[str, Any], autopsy: dict[str, Any] | None = None) -> None:
    """Alert when a position is closed with PnL and Spark Grade."""
    side = trade.get("side") or trade.get("action", "")
    pid = trade.get("product_id", "")
    price = trade.get("price", 0.0)
    pnl = float(trade.get("realized_pnl") or 0.0)
    fee = float(trade.get("fee_usd") or 0.0)
    strat = trade.get("strategy_id", "")

    emoji = "💰" if pnl > 0 else "🛑"
    pnl_sign = "+" if pnl > 0 else ""
    autopsy_text = ""
    if autopsy:
        grade = autopsy.get("grade", "B")
        lessons = autopsy.get("lessons", "")
        autopsy_text = f"\n<b>Spark Grade:</b> <code>{grade}</code>\n<b>Takeaway:</b> <i>{lessons[:150]}</i>"

    text = (
        f"{emoji} <b>NEXUS // ORDER CLOSED</b>\n"
        f"<b>Instrument:</b> <code>{pid}</code> ({side})\n"
        f"<b>Exit Price:</b> <code>${price:,.4f}</code>\n"
        f"<b>Realized PnL:</b> <b>{pnl_sign}${pnl:,.2f}</b> (Fee: ${fee:,.2f})\n"
        f"<b>Strategy:</b> <code>{strat}</code>"
        f"{autopsy_text}"
    )
    dispatch_telegram_alert(text)


def notify_gatekeeper_veto(pid: str, side: str, gate_result: dict[str, Any]) -> None:
    """Alert when Spark intercepts and vetoes a toxic entry."""
    pattern = gate_result.get("pattern_detected", "TOXIC_ENTRY")
    reason = gate_result.get("reason", "")
    conf = gate_result.get("confidence", 80.0)

    text = (
        f"🛡️ <b>SPARK GATEKEEPER // VETO INTERCEPT</b>\n"
        f"<b>Target:</b> <code>{pid}</code> ({side})\n"
        f"<b>Threat Pattern:</b> <code>{pattern}</code> (Conf: <b>{conf:.0f}%</b>)\n"
        f"<b>Reason:</b> <i>{reason}</i>\n"
        f"<b>Action:</b> Entry aborted; capital preserved."
    )
    dispatch_telegram_alert(text)


def notify_supervisor_action(pid: str, side: str, sup_result: dict[str, Any]) -> None:
    """Alert when Spark Supervisor takes action on an active position."""
    verdict = sup_result.get("verdict", "")
    pattern = sup_result.get("pattern_detected", "")
    reason = sup_result.get("reason", "")
    conf = sup_result.get("confidence", 75.0)

    if verdict == "CLOSE_EARLY":
        emoji = "⚡"
        headline = "SPARK SUPERVISOR // EARLY EXIT"
    elif verdict in ("TAKE_PROFIT", "SCALE_OUT_HALF"):
        emoji = "🎯"
        headline = "SPARK SUPERVISOR // PROFIT SCALE-OUT"
    else:
        emoji = "🔒"
        headline = "SPARK SUPERVISOR // STOP TIGHTENED"

    text = (
        f"{emoji} <b>{headline}</b>\n"
        f"<b>Instrument:</b> <code>{pid}</code> ({side})\n"
        f"<b>Pattern Detected:</b> <code>{pattern}</code> (Conf: <b>{conf:.0f}%</b>)\n"
        f"<b>Rationale:</b> <i>{reason}</i>"
    )
    dispatch_telegram_alert(text)
