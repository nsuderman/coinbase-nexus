"""Coinbase Advanced Trade & Derivatives (CDE) WebSocket + REST + CDP Auth Client."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import secrets
import time
from collections import deque
from typing import Any, Callable

import httpx
import websockets
from cryptography.hazmat.primitives import serialization
from jose import jwt

from backend.config import settings

logger = logging.getLogger(__name__)

WS_URL = "wss://advanced-trade-ws.coinbase.com"
REST_BASE = "https://api.coinbase.com"
EXCHANGE_REST_BASE = "https://api.exchange.coinbase.com"

INSTRUMENT_UNIVERSE: list[dict[str, Any]] = [
    # --- Coinbase Derivatives (CDE Perpetual-Style Futures: Long & Short up to 10x) ---
    {
        "product_id": "BIP-20DEC30-CDE",
        "display_name": "BTC PERP",
        "root_symbol": "BTC",
        "spot_pair": "BTC-USD",
        "contract_type": "PERP_FUTURE",
        "contract_size": 0.01,
        "max_leverage": 10.0,
        "category": "L1 Major Perp",
    },
    {
        "product_id": "ETP-20DEC30-CDE",
        "display_name": "ETH PERP",
        "root_symbol": "ETH",
        "spot_pair": "ETH-USD",
        "contract_type": "PERP_FUTURE",
        "contract_size": 0.1,
        "max_leverage": 10.0,
        "category": "L1 Major Perp",
    },
    {
        "product_id": "SLP-20DEC30-CDE",
        "display_name": "SOL PERP",
        "root_symbol": "SOL",
        "spot_pair": "SOL-USD",
        "contract_type": "PERP_FUTURE",
        "contract_size": 5.0,
        "max_leverage": 10.0,
        "category": "High-Beta L1 Perp",
    },
    {
        "product_id": "XPP-20DEC30-CDE",
        "display_name": "XRP PERP",
        "root_symbol": "XRP",
        "spot_pair": "XRP-USD",
        "contract_type": "PERP_FUTURE",
        "contract_size": 500.0,
        "max_leverage": 10.0,
        "category": "Payments Perp",
    },
    {
        "product_id": "ZEC-20DEC30-CDE",
        "display_name": "ZEC PERP",
        "root_symbol": "ZEC",
        "spot_pair": "ZEC-USD",
        "contract_type": "PERP_FUTURE",
        "contract_size": 1.0,
        "max_leverage": 8.0,
        "category": "Privacy Momentum Perp",
    },
    {
        "product_id": "HYP-20DEC30-CDE",
        "display_name": "HYPE PERP",
        "root_symbol": "HYPE",
        "spot_pair": "HYP-20DEC30-CDE",
        "contract_type": "PERP_FUTURE",
        "contract_size": 5.0,
        "max_leverage": 8.0,
        "category": "DeFi High-Vol Perp",
    },
    {
        "product_id": "NER-20DEC30-CDE",
        "display_name": "NEAR PERP",
        "root_symbol": "NEAR",
        "spot_pair": "NEAR-USD",
        "contract_type": "PERP_FUTURE",
        "contract_size": 100.0,
        "max_leverage": 8.0,
        "category": "AI / L1 Perp",
    },
    {
        "product_id": "SUP-20DEC30-CDE",
        "display_name": "SUI PERP",
        "root_symbol": "SUI",
        "spot_pair": "SUI-USD",
        "contract_type": "PERP_FUTURE",
        "contract_size": 500.0,
        "max_leverage": 8.0,
        "category": "High-Beta L1 Perp",
    },
    {
        "product_id": "AVP-20DEC30-CDE",
        "display_name": "AVAX PERP",
        "root_symbol": "AVAX",
        "spot_pair": "AVAX-USD",
        "contract_type": "PERP_FUTURE",
        "contract_size": 10.0,
        "max_leverage": 8.0,
        "category": "High-Beta L1 Perp",
    },
    {
        "product_id": "OND-20DEC30-CDE",
        "display_name": "ONDO PERP",
        "root_symbol": "ONDO",
        "spot_pair": "ONDO-USD",
        "contract_type": "PERP_FUTURE",
        "contract_size": 1000.0,
        "max_leverage": 8.0,
        "category": "RWA Momentum Perp",
    },
    # --- Coinbase Spot Markets ---
    {
        "product_id": "BTC-USD",
        "display_name": "BTC / USD Spot",
        "root_symbol": "BTC",
        "spot_pair": "BTC-USD",
        "contract_type": "SPOT",
        "contract_size": 1.0,
        "max_leverage": 1.0,
        "category": "Spot Major",
    },
    {
        "product_id": "ETH-USD",
        "display_name": "ETH / USD Spot",
        "root_symbol": "ETH",
        "spot_pair": "ETH-USD",
        "contract_type": "SPOT",
        "contract_size": 1.0,
        "max_leverage": 1.0,
        "category": "Spot Major",
    },
    {
        "product_id": "SOL-USD",
        "display_name": "SOL / USD Spot",
        "root_symbol": "SOL",
        "spot_pair": "SOL-USD",
        "contract_type": "SPOT",
        "contract_size": 1.0,
        "max_leverage": 1.0,
        "category": "Spot High-Beta",
    },
    {
        "product_id": "XRP-USD",
        "display_name": "XRP / USD Spot",
        "root_symbol": "XRP",
        "spot_pair": "XRP-USD",
        "contract_type": "SPOT",
        "contract_size": 1.0,
        "max_leverage": 1.0,
        "category": "Spot Liquid",
    },
    {
        "product_id": "ZEC-USD",
        "display_name": "ZEC / USD Spot",
        "root_symbol": "ZEC",
        "spot_pair": "ZEC-USD",
        "contract_type": "SPOT",
        "contract_size": 1.0,
        "max_leverage": 1.0,
        "category": "Spot Momentum",
    },
    {
        "product_id": "SUI-USD",
        "display_name": "SUI / USD Spot",
        "root_symbol": "SUI",
        "spot_pair": "SUI-USD",
        "contract_type": "SPOT",
        "contract_size": 1.0,
        "max_leverage": 1.0,
        "category": "Spot High-Beta",
    },
    {
        "product_id": "AVAX-USD",
        "display_name": "AVAX / USD Spot",
        "root_symbol": "AVAX",
        "spot_pair": "AVAX-USD",
        "contract_type": "SPOT",
        "contract_size": 1.0,
        "max_leverage": 1.0,
        "category": "Spot High-Beta",
    },
    {
        "product_id": "NEAR-USD",
        "display_name": "NEAR / USD Spot",
        "root_symbol": "NEAR",
        "spot_pair": "NEAR-USD",
        "contract_type": "SPOT",
        "contract_size": 1.0,
        "max_leverage": 1.0,
        "category": "Spot AI / L1",
    },
]

INSTRUMENT_MAP: dict[str, dict[str, Any]] = {
    item["product_id"]: item for item in INSTRUMENT_UNIVERSE
}
ALL_PRODUCT_IDS: list[str] = [item["product_id"] for item in INSTRUMENT_UNIVERSE]


def _b64url(data: bytes) -> str:
    import base64
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def build_cdp_jwt(method: str, request_path: str) -> str:
    """Build an EdDSA (Ed25519) or ES256 (ECDSA) JWT for Coinbase CDP API requests."""
    if not settings.coinbase_configured:
        raise RuntimeError("Coinbase CDP API key is not configured.")

    import base64
    from cryptography.hazmat.primitives.asymmetric import ed25519

    key_name = settings.coinbase_api_key_name.strip()
    raw_secret = settings.coinbase_private_key.strip()
    clean_path = request_path.split("?", 1)[0]

    now = int(time.time())
    uri = f"{method.upper()} api.coinbase.com{clean_path}"
    claims = {
        "sub": key_name,
        "iss": "cdp",
        "nbf": now,
        "exp": now + 120,
        "uri": uri,
    }

    if "PRIVATE KEY" in raw_secret:
        headers = {
            "kid": key_name,
            "nonce": secrets.token_hex(16),
            "typ": "JWT",
        }
        private_key = serialization.load_pem_private_key(
            raw_secret.encode("utf-8"), password=None
        )
        return jwt.encode(claims, private_key, algorithm="ES256", headers=headers)
    else:
        # Ed25519 64-byte base64 secret signed directly with cryptography Ed25519PrivateKey
        decoded = base64.b64decode(raw_secret)
        priv_obj = ed25519.Ed25519PrivateKey.from_private_bytes(decoded[:32])
        header = {
            "alg": "EdDSA",
            "typ": "JWT",
            "kid": key_name,
            "nonce": secrets.token_hex(16),
        }
        h_enc = _b64url(json.dumps(header, separators=(",", ":")).encode("utf-8"))
        p_enc = _b64url(json.dumps(claims, separators=(",", ":")).encode("utf-8"))
        signing_input = f"{h_enc}.{p_enc}"
        sig = priv_obj.sign(signing_input.encode("ascii"))
        return f"{signing_input}.{_b64url(sig)}"


class CoinbaseMarketHub:
    """Maintains real-time WebSocket stream, candles, L2 books, and CDE metadata."""

    def __init__(self) -> None:
        self.tickers: dict[str, dict[str, Any]] = {}
        self.candles_1m: dict[str, deque[dict[str, float]]] = {
            pid: deque(maxlen=300) for pid in ALL_PRODUCT_IDS
        }
        self.candles_15m: dict[str, deque[dict[str, float]]] = {
            pid: deque(maxlen=300) for pid in ALL_PRODUCT_IDS
        }
        self.candles_1h: dict[str, deque[dict[str, float]]] = {
            pid: deque(maxlen=300) for pid in ALL_PRODUCT_IDS
        }
        self.l2_books: dict[str, dict[str, Any]] = {}
        self.recent_trades: deque[dict[str, Any]] = deque(maxlen=120)
        self.product_trades: dict[str, deque[dict[str, Any]]] = {
            pid: deque(maxlen=150) for pid in ALL_PRODUCT_IDS
        }
        self.perp_details: dict[str, dict[str, Any]] = {}
        self._tf_cache: dict[tuple[str, str], tuple[float, list[dict[str, float]]]] = {}
        self._real_1m_loaded: set[str] = set()
        self._real_15m_loaded: set[str] = set()
        self._real_1h_loaded: set[str] = set()

        # Telemetry for backend process dashboard
        self.ws_connected: bool = False
        self.ws_last_msg_ts: float = 0.0
        self.ws_msg_count: int = 0
        self.ws_msgs_per_sec: float = 0.0
        self.ws_latency_ms: float = 14.0
        self.ws_reconnects: int = 0
        self._msg_window: deque[float] = deque(maxlen=400)
        self._l2_cursor: int = 0
        self._http_client: httpx.AsyncClient | None = None
        self._v3_candle_sem: asyncio.Semaphore = asyncio.Semaphore(2)

        self._tick_callbacks: list[Callable[[str, dict[str, Any]], Any]] = []
        self._trade_callbacks: list[Callable[[dict[str, Any]], Any]] = []

        for pid, meta in INSTRUMENT_MAP.items():
            self.tickers[pid] = {
                "product_id": pid,
                "display_name": meta["display_name"],
                "root_symbol": meta["root_symbol"],
                "spot_pair": meta["spot_pair"],
                "contract_type": meta["contract_type"],
                "contract_size": meta["contract_size"],
                "max_leverage": meta["max_leverage"],
                "overnight_max_leverage": meta.get("overnight_max_leverage", min(meta["max_leverage"], 4.0)),
                "category": meta["category"],
                "price": 0.0,
                "best_bid": 0.0,
                "best_ask": 0.0,
                "spread_bps": 0.0,
                "change_24h_pct": 0.0,
                "volume_24h": 0.0,
                "quote_volume_24h": 0.0,
                "high_24h": 0.0,
                "low_24h": 0.0,
                "funding_rate": 0.0,
                "open_interest": 0.0,
                "index_price": 0.0,
                "updated_at": time.time(),
            }

    def _get_http_client(self) -> httpx.AsyncClient:
        if self._http_client is None or self._http_client.is_closed:
            self._http_client = httpx.AsyncClient(
                timeout=10.0,
                limits=httpx.Limits(max_keepalive_connections=20, max_connections=32),
            )
        return self._http_client

    def on_tick(self, cb: Callable[[str, dict[str, Any]], Any]) -> None:
        self._tick_callbacks.append(cb)

    def on_trade(self, cb: Callable[[dict[str, Any]], Any]) -> None:
        self._trade_callbacks.append(cb)

    def _apply_product_dict(self, data: dict[str, Any]) -> None:
        pid = data.get("product_id")
        if pid not in self.tickers:
            return
        t = self.tickers[pid]
        price = float(data.get("price") or 0.0)
        if price > 0:
            raw_bid = float(data.get("best_bid_price") or 0.0)
            raw_ask = float(data.get("best_ask_price") or 0.0)
            has_bbo = raw_bid > 0 and raw_ask >= raw_bid
            best_bid = raw_bid if has_bbo else price * 0.9995
            best_ask = raw_ask if has_bbo else price * 1.0005
            if best_bid > 0 and best_ask >= best_bid:
                mid = (best_bid + best_ask) / 2.0
                spread_bps = round(((best_ask - best_bid) / mid) * 10000.0, 2) if has_bbo else 25.0
                if has_bbo and spread_bps <= 15.0 and (price < best_bid or price > best_ask):
                    price = round(mid, 6)
                t["spread_bps"] = spread_bps
            t["price"] = price
            t["best_bid"] = best_bid
            t["best_ask"] = best_ask
            if has_bbo:
                t["has_live_bbo"] = True
        t["change_24h_pct"] = float(data.get("price_percentage_change_24h") or 0.0)
        t["volume_24h"] = float(data.get("volume_24h") or 0.0)
        t["quote_volume_24h"] = float(
            data.get("approximate_quote_24h_volume") or (t["volume_24h"] * price)
        )
        t["high_24h"] = float(data.get("high_24h") or price * 1.015)
        t["low_24h"] = float(data.get("low_24h") or price * 0.985)
        px_inc = data.get("price_increment") or data.get("quote_increment")
        if px_inc:
            t["quote_increment"] = float(px_inc)
            if pid in INSTRUMENT_MAP:
                INSTRUMENT_MAP[pid]["quote_increment"] = t["quote_increment"]
        if data.get("base_increment"):
            t["base_increment"] = float(data["base_increment"])
            if pid in INSTRUMENT_MAP:
                INSTRUMENT_MAP[pid]["base_increment"] = t["base_increment"]

        fdetails = data.get("future_product_details") or {}
        if fdetails:
            self.perp_details[pid] = fdetails
            if fdetails.get("contract_size"):
                t["contract_size"] = float(fdetails["contract_size"])
                if pid in INSTRUMENT_MAP:
                    INSTRUMENT_MAP[pid]["contract_size"] = t["contract_size"]
            if price > 0 and t.get("volume_24h", 0.0) > 0:
                t["quote_volume_24h"] = round(
                    float(t["volume_24h"]) * price * float(t.get("contract_size") or 1.0),
                    2,
                )
            if fdetails.get("funding_rate"):
                t["funding_rate"] = float(fdetails["funding_rate"])
            if fdetails.get("open_interest"):
                t["open_interest"] = float(fdetails["open_interest"])
            if fdetails.get("index_price"):
                t["index_price"] = float(fdetails["index_price"])
            imr_d = fdetails.get("intraday_margin_rate") or {}
            imr = max(float(imr_d.get("long_margin_rate") or 0.0), float(imr_d.get("short_margin_rate") or 0.0))
            if imr > 0:
                t["max_leverage"] = round(min(15.0, 1.0 / imr), 1)
                if pid in INSTRUMENT_MAP:
                    INSTRUMENT_MAP[pid]["max_leverage"] = t["max_leverage"]
            omr_d = fdetails.get("overnight_margin_rate") or {}
            omr = max(float(omr_d.get("long_margin_rate") or 0.0), float(omr_d.get("short_margin_rate") or 0.0))
            if omr > 0:
                t["overnight_max_leverage"] = round(min(10.0, 1.0 / omr), 2)
                if pid in INSTRUMENT_MAP:
                    INSTRUMENT_MAP[pid]["overnight_max_leverage"] = t["overnight_max_leverage"]

    def _seed_candles_if_empty(self, pid: str) -> None:
        """If REST candle fetch was rate-limited, seed realistic 60m path anchored to live 24h range & price."""
        dq = self.candles_1m[pid]
        if len(dq) >= 15:
            return
        t = self.tickers[pid]
        price = float(t.get("price") or 0.0)
        if price <= 0:
            return
        chg_pct = float(t.get("change_24h_pct") or 0.0)
        drift_60m = (chg_pct / 24.0) / 100.0
        start_price = price / (1.0 + drift_60m) if abs(drift_60m) < 0.2 else price * 0.995
        now_bucket = (int(time.time()) // 60) * 60
        dq.clear()
        cur = start_price
        for i in range(60, 0, -1):
            ts = now_bucket - i * 60
            progress = (60 - i) / 60.0
            target = start_price + (price - start_price) * progress
            wave = math.sin(i * 0.42 + hash(pid) % 7) * (price * 0.0018)
            close_p = target + wave if i > 1 else price
            open_p = cur
            high_p = max(open_p, close_p) * 1.0009
            low_p = min(open_p, close_p) * 0.9991
            vol = max(1.0, (t.get("volume_24h") or 1000.0) / 1440.0 * (0.7 + (i % 5) * 0.15))
            dq.append(
                {
                    "time": ts,
                    "open": round(open_p, 6),
                    "high": round(high_p, 6),
                    "low": round(low_p, 6),
                    "close": round(close_p, 6),
                    "volume": round(vol, 2),
                }
            )
            cur = close_p

    def _register_instrument(self, meta: dict[str, Any]) -> None:
        pid = meta["product_id"]
        if pid not in INSTRUMENT_MAP:
            INSTRUMENT_UNIVERSE.append(meta)
            INSTRUMENT_MAP[pid] = meta
            ALL_PRODUCT_IDS.append(pid)
        else:
            INSTRUMENT_MAP[pid].update(meta)

        if pid not in self.candles_1m:
            self.candles_1m[pid] = deque(maxlen=300)
        if pid not in self.candles_15m:
            self.candles_15m[pid] = deque(maxlen=300)
        if pid not in self.candles_1h:
            self.candles_1h[pid] = deque(maxlen=300)
        if pid not in self.product_trades:
            self.product_trades[pid] = deque(maxlen=150)
        if pid not in self.tickers:
            self.tickers[pid] = {
                "product_id": pid,
                "display_name": meta["display_name"],
                "root_symbol": meta["root_symbol"],
                "spot_pair": meta["spot_pair"],
                "contract_type": meta["contract_type"],
                "contract_size": meta["contract_size"],
                "max_leverage": meta["max_leverage"],
                "overnight_max_leverage": meta.get("overnight_max_leverage", min(meta["max_leverage"], 4.0)),
                "category": meta["category"],
                "price": 0.0,
                "best_bid": 0.0,
                "best_ask": 0.0,
                "spread_bps": 0.0,
                "change_24h_pct": 0.0,
                "volume_24h": 0.0,
                "quote_volume_24h": 0.0,
                "high_24h": 0.0,
                "low_24h": 0.0,
                "funding_rate": 0.0,
                "open_interest": 0.0,
                "index_price": 0.0,
                "updated_at": time.time(),
            }
        else:
            for k in ("display_name", "root_symbol", "spot_pair", "contract_type", "contract_size", "max_leverage", "overnight_max_leverage", "category"):
                if k in meta:
                    self.tickers[pid][k] = meta[k]

    async def bootstrap_market_data(self) -> None:
        """Auto-discover all active Coinbase Perps, Dated Futures, and USD Spot markets in 2 batch calls."""
        STABLES = {"USDT", "USDC", "DAI", "PYUSD", "GUSD", "USDS", "PAX", "BUSD", "WBTC", "CBETH"}
        async with httpx.AsyncClient(timeout=15.0) as client:
            r_fut, r_spot = await asyncio.gather(
                client.get(
                    f"{REST_BASE}/api/v3/brokerage/market/products",
                    params={"product_type": "FUTURE", "limit": "250"},
                ),
                client.get(
                    f"{REST_BASE}/api/v3/brokerage/market/products",
                    params={"product_type": "SPOT", "limit": "600"},
                ),
                return_exceptions=True,
            )

            spot_products: list[dict[str, Any]] = []
            if not isinstance(r_spot, Exception) and r_spot.status_code == 200:
                spot_products = r_spot.json().get("products", [])
            else:
                logger.warning("Batch SPOT fetch error: %s", r_spot)

            fut_products: list[dict[str, Any]] = []
            if not isinstance(r_fut, Exception) and r_fut.status_code == 200:
                fut_products = r_fut.json().get("products", [])
            else:
                logger.warning("Batch FUTURE fetch error: %s", r_fut)

            # Build set of active USD spot product_ids (plus EURC-USDC FX Spot) first so futures can link to their underlying spot pair
            active_spot_ids: set[str] = set()
            for sp in spot_products:
                sp_pid = sp.get("product_id", "")
                if (
                    (sp.get("quote_currency_id") == "USD" or sp_pid in ("EURC-USDC", "EURC-USD"))
                    and not sp.get("is_disabled")
                    and not sp.get("trading_disabled")
                    and not sp.get("view_only")
                    and not sp.get("cancel_only")
                    and (sp.get("base_currency_id") or "").upper() not in STABLES
                    and float(sp.get("price") or 0.0) > 0
                ):
                    active_spot_ids.add(sp_pid)

            COMMODITY_ROOTS = {"GLD", "SIL", "SLVR", "OIL", "PT", "PLAT", "NGS", "CU", "COPR", "PAXG", "XAU", "XAG"}
            EQUITY_INDEX_ROOTS = {"US5", "TEK", "MC", "MAG7C", "AI", "DEF", "DFNSE", "CHN"}

            # 1. Register all active Coinbase Perpetuals & Dated Futures (Crypto, Equities/Indices, Commodities)
            for p in fut_products:
                pid = p.get("product_id")
                if not pid or p.get("is_disabled") or p.get("trading_disabled") or p.get("view_only") or p.get("cancel_only"):
                    continue
                price = float(p.get("price") or p.get("mid_market_price") or 0.0)
                if price <= 0:
                    continue
                fdetails = p.get("future_product_details") or {}
                dname = (p.get("display_name") or fdetails.get("contract_display_name") or pid).strip()
                is_perp = "PERP" in dname.upper() or bool(fdetails.get("funding_interval"))
                qvol = float(p.get("approximate_quote_24h_volume") or 0.0)
                oi = float(fdetails.get("open_interest") or 0.0)
                is_non_crypto = bool(fdetails.get("non_crypto"))
                # Include all Perps, all non-crypto Macro/Commodity futures with live price, and any Dated Future with volume/OI
                if not is_perp and not is_non_crypto and qvol < 5000 and oi <= 0 and pid not in INSTRUMENT_MAP:
                    continue

                raw_root = (fdetails.get("contract_root_unit") or dname.split()[0] or pid.split("-")[0]).upper()
                base_root = raw_root[3:] if raw_root.startswith("CDE") and len(raw_root) > 3 else raw_root
                csize = float(fdetails.get("contract_size") or 1.0)
                imr = float((fdetails.get("intraday_margin_rate") or {}).get("long_margin_rate") or 0.0)
                omr = float((fdetails.get("overnight_margin_rate") or {}).get("long_margin_rate") or 0.0)
                max_lev = round(min(20.0, 1.0 / imr), 1) if imr > 0 else (10.0 if is_perp else 5.0)
                ov_max_lev = round(min(max_lev, 1.0 / omr), 2) if omr > 0 else min(max_lev, 4.0)

                candidate_spot = f"{base_root}-USD"
                # 1000PEPE / 1000SHIB or non-crypto contracts have different scaling/underlying vs 1x spot
                if not is_non_crypto and "1000" not in dname and candidate_spot in active_spot_ids:
                    spot_pair = candidate_spot
                else:
                    spot_pair = pid

                # Unify Gold (PAXG / GLD) and Silver (SIL / SLVR) under canonical root_symbol so we never double-buy the same metal
                if base_root in ("PAXG", "GLD", "XAU"):
                    root_sym = "GOLD"
                elif base_root in ("SIL", "SLVR", "XAG"):
                    root_sym = "SILVER"
                else:
                    root_sym = base_root

                grp_desc = (fdetails.get("group_description") or "").upper()
                if (
                    root_sym in COMMODITY_ROOTS
                    or any(k in grp_desc for k in ("GOLD", "SILVER", "OIL", "PLATINUM", "NATURAL GAS", "COPPER", "PAXG"))
                ):
                    cat = "Commodities"
                elif (
                    is_non_crypto
                    or root_sym in EQUITY_INDEX_ROOTS
                    or any(k in grp_desc for k in ("INDEX", "TECH100", "US500", "MAG7", "DEFENSE", "CHINA"))
                ):
                    cat = "Macro / Index Perp"
                elif is_perp:
                    cat = "Crypto Perp"
                else:
                    cat = "Dated Future"

                self._register_instrument(
                    {
                        "product_id": pid,
                        "display_name": dname,
                        "root_symbol": root_sym,
                        "spot_pair": spot_pair,
                        "contract_type": "PERP_FUTURE",
                        "contract_size": csize,
                        "max_leverage": max_lev,
                        "overnight_max_leverage": ov_max_lev,
                        "category": cat,
                    }
                )
                self._apply_product_dict(p)

            # 2. Register all active USD Spot & FX pairs (sorted by 24h quote volume)
            valid_spots = [
                sp
                for sp in spot_products
                if sp.get("product_id") in active_spot_ids
                and (
                    float(sp.get("approximate_quote_24h_volume") or 0.0) > 0
                    or float(sp.get("volume_24h") or 0.0) > 0
                    or sp.get("product_id") in INSTRUMENT_MAP
                )
            ]
            valid_spots.sort(
                key=lambda s: float(s.get("approximate_quote_24h_volume") or 0.0),
                reverse=True,
            )
            for sp in valid_spots:
                pid = sp["product_id"]
                base_root = (sp.get("base_currency_id") or pid.split("-")[0]).upper()
                root_sym = "GOLD" if base_root in ("PAXG", "GLD", "XAU") else base_root
                if base_root in ("EURC", "EUR"):
                    spot_cat = "FX / Macro"
                    spot_dname = "EUR / USD FX Spot"
                elif base_root in COMMODITY_ROOTS:
                    spot_cat = "Commodities"
                    spot_dname = f"{base_root} / USD Gold Spot"
                else:
                    spot_cat = "USD Spot"
                    spot_dname = f"{base_root} / USD Spot"
                self._register_instrument(
                    {
                        "product_id": pid,
                        "display_name": spot_dname,
                        "root_symbol": root_sym,
                        "spot_pair": pid,
                        "contract_type": "SPOT",
                        "contract_size": 1.0,
                        "max_leverage": 1.0,
                        "category": spot_cat,
                    }
                )
                self._apply_product_dict(sp)

            # 3. Immediately seed synthetic 60m candle paths from 24h range so all ~340 markets are live in <10ms
            for pid in ALL_PRODUCT_IDS:
                self._seed_candles_if_empty(pid)

            logger.info(
                "Bootstrapped %d total Coinbase markets (%d Perps/Futures, %d USD Spot)",
                len(ALL_PRODUCT_IDS),
                sum(1 for m in INSTRUMENT_UNIVERSE if m["contract_type"] == "PERP_FUTURE"),
                sum(1 for m in INSTRUMENT_UNIVERSE if m["contract_type"] == "SPOT"),
            )

        # 4. Warm real 1m candles & L2 books for top-volume markets in the background without blocking startup
        asyncio.create_task(self._background_warm_candles())

    async def _background_warm_candles(self) -> None:
        """Warm and periodically refresh real 1h + 15m Coinbase candles concurrently using persistent HTTP keep-alive."""
        sem = asyncio.Semaphore(6)

        async def _warm_one(pid: str) -> None:
            async with sem:
                await asyncio.gather(
                    self.fetch_timeframe_candles(pid, "1h"),
                    self.fetch_timeframe_candles(pid, "15m"),
                    return_exceptions=True,
                )

        while True:
            try:
                t0 = time.perf_counter()
                perp_pids = [
                    pid
                    for pid in ALL_PRODUCT_IDS
                    if INSTRUMENT_MAP.get(pid, {}).get("contract_type") == "PERP_FUTURE"
                    or INSTRUMENT_MAP.get(pid, {}).get("category") in (
                        "Crypto Perp",
                        "Macro / Index Perp",
                        "Commodities",
                        "FX / Macro",
                        "Dated Future",
                    )
                ]
                liquid_spot_pids = sorted(
                    [
                        pid
                        for pid in ALL_PRODUCT_IDS
                        if pid not in perp_pids
                        and float(self.tickers.get(pid, {}).get("quote_volume_24h") or 0.0) >= 2_500_000.0
                    ],
                    key=lambda pid: float(self.tickers.get(pid, {}).get("quote_volume_24h") or 0.0),
                    reverse=True,
                )
                top_vol_pids = sorted(
                    [pid for pid in ALL_PRODUCT_IDS if pid not in perp_pids],
                    key=lambda pid: float(self.tickers.get(pid, {}).get("quote_volume_24h") or 0.0),
                    reverse=True,
                )[:35]
                target_pids = list(dict.fromkeys(perp_pids + liquid_spot_pids + top_vol_pids))
                await asyncio.gather(*(_warm_one(pid) for pid in target_pids))
                dt_s = time.perf_counter() - t0
                logger.info(
                    "Warmed 1h + 15m structural candles for %d markets in %.2fs (%d 1h, %d 15m)",
                    len(target_pids),
                    dt_s,
                    len(self._real_1h_loaded),
                    len(self._real_15m_loaded),
                )
            except Exception as exc:
                logger.debug("Background candle warm error: %s", exc)
            await asyncio.sleep(600.0)

    @staticmethod
    def _aggregate_candles(
        candles: list[dict[str, float]], bucket_sec: int
    ) -> list[dict[str, float]]:
        """Aggregate sorted OHLCV candles into larger time buckets (e.g. 1d -> 1w)."""
        if not candles:
            return []
        buckets: dict[int, dict[str, float]] = {}
        for c in candles:
            b = (int(c["time"]) // bucket_sec) * bucket_sec
            if b not in buckets:
                buckets[b] = {
                    "time": b,
                    "open": c["open"],
                    "high": c["high"],
                    "low": c["low"],
                    "close": c["close"],
                    "volume": c["volume"],
                }
            else:
                cur = buckets[b]
                cur["high"] = max(cur["high"], c["high"])
                cur["low"] = min(cur["low"], c["low"])
                cur["close"] = c["close"]
                cur["volume"] = round(cur["volume"] + c["volume"], 4)
        return [buckets[k] for k in sorted(buckets.keys())]

    def _ensure_live_bucket(
        self,
        pid: str,
        series: list[dict[str, float]],
        timeframe: str,
        now_ts: float | None = None,
    ) -> list[dict[str, float]]:
        """Ensure the current wall-clock candle bucket is present and anchored to live price."""
        if not series:
            return series
        out = [dict(c) for c in series]
        live_px = float(self.tickers.get(pid, {}).get("price") or 0.0)
        if live_px <= 0:
            live_px = float(out[-1]["close"])
        bucket_map = {
            "1m": 60,
            "5m": 300,
            "15m": 900,
            "1h": 3600,
            "1d": 86400,
            "1w": 604800,
        }
        b_sec = bucket_map.get(timeframe, 60)
        cur_bucket = (int(now_ts or time.time()) // b_sec) * b_sec
        last_time = int(out[-1]["time"])
        if last_time < cur_bucket:
            prev_close = float(out[-1]["close"])
            out.append(
                {
                    "time": cur_bucket,
                    "open": prev_close,
                    "high": max(prev_close, live_px),
                    "low": min(prev_close, live_px),
                    "close": live_px,
                    "volume": 0.0,
                }
            )
            if len(out) > 300:
                out = out[-300:]
        else:
            out[-1]["close"] = live_px
            out[-1]["high"] = max(float(out[-1]["high"]), live_px)
            out[-1]["low"] = min(float(out[-1]["low"]), live_px)
        return out

    async def fetch_timeframe_candles(
        self, product_id: str, timeframe: str = "1m"
    ) -> list[dict[str, float]]:
        """Fetch real Coinbase candles for 1m, 5m, 15m, 1h, 1d, or 1w timeframe."""
        pid = product_id if product_id in INSTRUMENT_MAP else "BIP-20DEC30-CDE"
        now = time.time()
        if timeframe == "1m" and pid in self._real_1m_loaded and len(self.candles_1m.get(pid, [])) >= 180:
            return self._ensure_live_bucket(pid, list(self.candles_1m[pid]), timeframe, now)

        ttl = 60.0 if timeframe in ("1d", "1w") else 15.0
        cached = self._tf_cache.get((pid, timeframe))
        if cached and now - cached[0] < ttl and cached[1]:
            return self._ensure_live_bucket(pid, cached[1], timeframe, now)

        meta = INSTRUMENT_MAP[pid]
        gran_map = {
            "1m": 60,
            "5m": 300,
            "15m": 900,
            "1h": 3600,
            "1d": 86400,
            "1w": 86400,  # fetched as daily bars and aggregated into 7-day weekly bars
        }
        gran_sec = gran_map.get(timeframe, 60)
        spot_pair = meta["spot_pair"]
        result: list[dict[str, float]] = []

        client = self._get_http_client()
        # For -CDE derivatives on 5m / 1m / 15m / 1h, fetch native -CDE contract candles first when not in background warm
        if pid.endswith("-CDE") and timeframe in ("1m", "5m"):
            v3_gran_map_first = {
                "1m": ("ONE_MINUTE", 60, 300),
                "5m": ("FIVE_MINUTE", 300, 300),
            }
            gran_name, step_s, bar_cnt = v3_gran_map_first[timeframe]
            try:
                now_s = int(now)
                async with self._v3_candle_sem:
                    r_v3_first = await client.get(
                        f"{REST_BASE}/api/v3/brokerage/market/products/{pid}/candles",
                        params={
                            "start": str(now_s - bar_cnt * step_s),
                            "end": str(now_s),
                            "granularity": gran_name,
                        },
                    )
                if r_v3_first.status_code == 200:
                    raw_v3 = r_v3_first.json().get("candles", [])
                    if raw_v3:
                        result = [
                            {
                                "time": int(c["start"]),
                                "open": float(c["open"]),
                                "high": float(c["high"]),
                                "low": float(c["low"]),
                                "close": float(c["close"]),
                                "volume": float(c["volume"]),
                            }
                            for c in sorted(raw_v3, key=lambda x: int(x["start"]))
                        ][-300:]
            except Exception as exc:
                logger.debug("fetch_timeframe_candles(%s, %s) v3 primary error: %s", pid, timeframe, exc)

        if not result and not spot_pair.endswith("-CDE"):
            try:
                if timeframe == "1w":
                    # Fetch up to ~600 days (2 pages of 300 daily candles) for ~85 weekly bars
                    now_s = int(now)
                    mid_s = now_s - 300 * 86400
                    start_s = now_s - 600 * 86400
                    r_recent, r_older = await asyncio.gather(
                        client.get(
                            f"{EXCHANGE_REST_BASE}/products/{spot_pair}/candles",
                            params={
                                "granularity": "86400",
                                "start": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(mid_s)),
                                "end": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now_s)),
                            },
                        ),
                        client.get(
                            f"{EXCHANGE_REST_BASE}/products/{spot_pair}/candles",
                            params={
                                "granularity": "86400",
                                "start": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(start_s)),
                                "end": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(mid_s)),
                            },
                        ),
                        return_exceptions=True,
                    )
                    raw_rows: list[list[Any]] = []
                    for resp in (r_older, r_recent):
                        if (
                            not isinstance(resp, Exception)
                            and resp.status_code == 200
                            and isinstance(resp.json(), list)
                        ):
                            raw_rows.extend(resp.json())
                    by_ts = {int(c[0]): c for c in raw_rows}
                    sorted_c = [by_ts[k] for k in sorted(by_ts.keys())]
                else:
                    r = await client.get(
                        f"{EXCHANGE_REST_BASE}/products/{spot_pair}/candles",
                        params={"granularity": str(gran_sec)},
                    )
                    raw = r.json()[:300] if (r.status_code == 200 and isinstance(r.json(), list)) else []
                    sorted_c = sorted(raw, key=lambda c: int(c[0]))

                if sorted_c:
                    daily_or_tf = [
                        {
                            "time": int(c[0]),
                            "low": round(float(c[1]), 6),
                            "high": round(float(c[2]), 6),
                            "open": round(float(c[3]), 6),
                            "close": round(float(c[4]), 6),
                            "volume": round(float(c[5]), 4),
                        }
                        for c in sorted_c
                    ]
                    result = (
                        self._aggregate_candles(daily_or_tf, 7 * 86400)
                        if timeframe == "1w"
                        else daily_or_tf[-300:]
                    )
            except Exception as exc:
                logger.debug("fetch_timeframe_candles(%s, %s) exchange error: %s", pid, timeframe, exc)

        # Fallback / CDE-only product (e.g. HYP-20DEC30-CDE) via v3 brokerage candles
        if not result:
            v3_gran_map = {
                "1m": ("ONE_MINUTE", 60, 300),
                "5m": ("FIVE_MINUTE", 300, 300),
                "15m": ("FIFTEEN_MINUTE", 900, 300),
                "1h": ("ONE_HOUR", 3600, 300),
                "1d": ("ONE_DAY", 86400, 300),
                "1w": ("ONE_DAY", 86400, 300),
            }
            gran_name, step_s, bar_cnt = v3_gran_map.get(timeframe, ("ONE_MINUTE", 60, 300))
            try:
                now_s = int(now)
                for attempt in range(2):
                    async with self._v3_candle_sem:
                        r_v3 = await client.get(
                            f"{REST_BASE}/api/v3/brokerage/market/products/{pid}/candles",
                            params={
                                "start": str(now_s - bar_cnt * step_s),
                                "end": str(now_s),
                                "granularity": gran_name,
                            },
                        )
                        await asyncio.sleep(0.08)
                    if r_v3.status_code == 429 and attempt == 0:
                        await asyncio.sleep(0.45)
                        continue
                    break
                if r_v3.status_code == 200:
                    raw_v3 = r_v3.json().get("candles", [])
                    bars = [
                        {
                            "time": int(c["start"]),
                            "open": float(c["open"]),
                            "high": float(c["high"]),
                            "low": float(c["low"]),
                            "close": float(c["close"]),
                            "volume": float(c["volume"]),
                        }
                        for c in sorted(raw_v3, key=lambda x: int(x["start"]))
                    ]
                    result = (
                        self._aggregate_candles(bars, 7 * 86400)
                        if timeframe == "1w"
                        else bars[-300:]
                    )
            except Exception as exc:
                logger.debug("fetch_timeframe_candles(%s, %s) v3 error: %s", pid, timeframe, exc)

        if result:
            result = self._ensure_live_bucket(pid, result, timeframe, now)
            self._tf_cache[(pid, timeframe)] = (now, result)
            if timeframe == "1m":
                dq = self.candles_1m[pid]
                dq.clear()
                for c in result[-300:]:
                    dq.append(dict(c))
                self._real_1m_loaded.add(pid)
            elif timeframe == "15m":
                dq = self.candles_15m[pid]
                dq.clear()
                for c in result[-300:]:
                    dq.append(dict(c))
                self._real_15m_loaded.add(pid)
                self._real_1m_loaded.add(pid)
            elif timeframe == "1h":
                dq = self.candles_1h[pid]
                dq.clear()
                for c in result[-300:]:
                    dq.append(dict(c))
                self._real_1h_loaded.add(pid)
                self._real_1m_loaded.add(pid)
            return result

        return self._ensure_live_bucket(pid, list(self.candles_1m.get(pid, [])), timeframe, now)

    async def refresh_l2_books(self, batch_size: int = 6) -> None:
        """Poll L2 orderbooks concurrently for priority instruments using persistent HTTP keep-alive."""
        priority_ids = [
            pid
            for pid in ALL_PRODUCT_IDS
            if INSTRUMENT_MAP.get(pid, {}).get("contract_type") == "PERP_FUTURE"
            or float(self.tickers.get(pid, {}).get("quote_volume_24h") or 0.0) >= 2_500_000
        ] or ALL_PRODUCT_IDS
        client = self._get_http_client()
        batch_pids: list[str] = []
        for _ in range(batch_size):
            batch_pids.append(priority_ids[self._l2_cursor % len(priority_ids)])
            self._l2_cursor += 1

        async def _fetch_book(pid: str) -> None:
            try:
                r = await client.get(
                    f"{REST_BASE}/api/v3/brokerage/market/product_book",
                    params={"product_id": pid, "limit": "12"},
                )
                if r.status_code == 200:
                    pb = r.json().get("pricebook", {})
                    bids = [
                        {"price": float(b["price"]), "size": float(b["size"])}
                        for b in pb.get("bids", [])[:10]
                    ]
                    asks = [
                        {"price": float(a["price"]), "size": float(a["size"])}
                        for a in pb.get("asks", [])[:10]
                    ]
                    bid_vol = sum(b["size"] for b in bids)
                    ask_vol = sum(a["size"] for a in asks)
                    total_vol = bid_vol + ask_vol
                    obi = (
                        ((bid_vol - ask_vol) / total_vol) * 100.0
                        if total_vol > 0
                        else 0.0
                    )
                    self.l2_books[pid] = {
                        "product_id": pid,
                        "bids": bids,
                        "asks": asks,
                        "bid_depth_10": round(bid_vol, 4),
                        "ask_depth_10": round(ask_vol, 4),
                        "obi_pct": round(obi, 2),
                        "updated_at": time.time(),
                    }
                    if bids and asks and pid in self.tickers:
                        bb = bids[0]["price"]
                        ba = asks[0]["price"]
                        if bb > 0 and ba >= bb:
                            mid = (bb + ba) / 2.0
                            self.tickers[pid]["best_bid"] = bb
                            self.tickers[pid]["best_ask"] = ba
                            self.tickers[pid]["spread_bps"] = round(((ba - bb) / mid) * 10000.0, 2)
                            self.tickers[pid]["has_live_bbo"] = True
            except Exception:
                pass

        await asyncio.gather(*(_fetch_book(pid) for pid in batch_pids))

    def _update_candle_from_tick(self, pid: str, price: float, vol_delta: float = 0.0) -> None:
        if price <= 0:
            return
        now_i = int(time.time())
        for step_s, store in (
            (60, self.candles_1m),
            (900, self.candles_15m),
            (3600, self.candles_1h),
        ):
            bucket = (now_i // step_s) * step_s
            dq = store[pid]
            if not dq and step_s == 60:
                self._seed_candles_if_empty(pid)
            if not dq or dq[-1]["time"] < bucket:
                dq.append(
                    {
                        "time": bucket,
                        "open": price,
                        "high": price,
                        "low": price,
                        "close": price,
                        "volume": max(0.0, vol_delta),
                    }
                )
            else:
                cur = dq[-1]
                cur["high"] = max(cur["high"], price)
                cur["low"] = min(cur["low"], price)
                cur["close"] = price
                cur["volume"] += max(0.0, vol_delta)

    async def run_ws_loop(self) -> None:
        """Continuous WebSocket ingestion from wss://advanced-trade-ws.coinbase.com."""
        while True:
            try:
                async with websockets.connect(
                    WS_URL,
                    ping_interval=20,
                    ping_timeout=20,
                    max_size=8 * 1024 * 1024,
                ) as ws:
                    self.ws_connected = True
                    subscribed: set[str] = set()

                    async def _sync_subscriptions() -> None:
                        missing = [p for p in ALL_PRODUCT_IDS if p not in subscribed]
                        if not missing:
                            return
                        for i in range(0, len(missing), 90):
                            chunk = missing[i : i + 90]
                            for ch in ("ticker", "market_trades"):
                                await ws.send(
                                    json.dumps(
                                        {
                                            "type": "subscribe",
                                            "product_ids": chunk,
                                            "channel": ch,
                                        }
                                    )
                                )
                            await asyncio.sleep(0.05)
                        if not subscribed:
                            await ws.send(
                                json.dumps(
                                    {
                                        "type": "subscribe",
                                        "product_ids": ALL_PRODUCT_IDS[:20],
                                        "channel": "heartbeats",
                                    }
                                )
                            )
                        subscribed.update(missing)
                        logger.info(
                            "Subscribed Coinbase WebSocket to %d total instruments (+%d new)",
                            len(subscribed),
                            len(missing),
                        )

                    await _sync_subscriptions()

                    async for raw_msg in ws:
                        if len(ALL_PRODUCT_IDS) > len(subscribed):
                            await _sync_subscriptions()
                        now = time.time()
                        self.ws_last_msg_ts = now
                        self.ws_msg_count += 1
                        self._msg_window.append(now)
                        while self._msg_window and self._msg_window[0] < now - 5.0:
                            self._msg_window.popleft()
                        self.ws_msgs_per_sec = round(len(self._msg_window) / 5.0, 1)

                        data = json.loads(raw_msg)
                        channel = data.get("channel")

                        if channel == "ticker":
                            for ev in data.get("events", []):
                                for tk in ev.get("tickers", []):
                                    pid = tk.get("product_id")
                                    if pid not in self.tickers:
                                        continue
                                    t = self.tickers[pid]
                                    raw_price = float(tk.get("price") or t["price"] or 0.0)
                                    best_bid = float(tk.get("best_bid") or t["best_bid"] or raw_price)
                                    best_ask = float(tk.get("best_ask") or t["best_ask"] or raw_price)
                                    mid = (best_bid + best_ask) / 2.0 if (best_bid > 0 and best_ask >= best_bid) else 0.0
                                    spread_bps_ws = ((best_ask - best_bid) / mid) * 10000.0 if mid > 0 else 25.0
                                    if raw_price <= 0 and mid > 0:
                                        price = round(mid, 6)
                                    elif (
                                        mid > 0
                                        and spread_bps_ws <= 15.0
                                        and (raw_price < best_bid or raw_price > best_ask)
                                    ):
                                        price = round(mid, 6)
                                    else:
                                        price = raw_price
                                    if price <= 0:
                                        continue
                                    prev_vol = t["volume_24h"]
                                    new_vol = float(tk.get("volume_24_h") or prev_vol or 0.0)
                                    vol_delta = (
                                        max(0.0, new_vol - prev_vol)
                                        if prev_vol > 0 and new_vol >= prev_vol
                                        else 0.0
                                    )

                                    t["price"] = price
                                    t["volume_24h"] = new_vol
                                    t["quote_volume_24h"] = (
                                        new_vol
                                        * price
                                        * (
                                            t["contract_size"]
                                            if t["contract_type"] == "PERP_FUTURE"
                                            else 1.0
                                        )
                                    )
                                    t["low_24h"] = float(tk.get("low_24_h") or t["low_24h"] or price)
                                    t["high_24h"] = float(
                                        tk.get("high_24_h") or t["high_24h"] or price
                                    )
                                    t["change_24h_pct"] = float(
                                        tk.get("price_percent_chg_24_h")
                                        or t["change_24h_pct"]
                                        or 0.0
                                    )
                                    t["best_bid"] = best_bid
                                    t["best_ask"] = best_ask
                                    if mid > 0 and best_ask >= best_bid:
                                        t["spread_bps"] = round(
                                            ((best_ask - best_bid) / mid) * 10000.0, 2
                                        )
                                        if float(tk.get("best_bid") or 0.0) > 0 and float(tk.get("best_ask") or 0.0) > 0:
                                            t["has_live_bbo"] = True

                                    # Update synthetic L2 OBI slightly from top-of-book bid/ask qty if L2 book not yet polled
                                    bid_q = float(tk.get("best_bid_quantity") or 0.0)
                                    ask_q = float(tk.get("best_ask_quantity") or 0.0)
                                    if pid not in self.l2_books and (bid_q + ask_q) > 0:
                                        obi = ((bid_q - ask_q) / (bid_q + ask_q)) * 100.0
                                        self.l2_books[pid] = {
                                            "product_id": pid,
                                            "bids": [{"price": best_bid, "size": bid_q}],
                                            "asks": [{"price": best_ask, "size": ask_q}],
                                            "obi_pct": round(obi, 2),
                                            "updated_at": now,
                                        }

                                    t["updated_at"] = now
                                    self._update_candle_from_tick(pid, price, vol_delta)

                                    for cb in self._tick_callbacks:
                                        try:
                                            res = cb(pid, t)
                                            if asyncio.iscoroutine(res):
                                                asyncio.create_task(res)
                                        except Exception:
                                            pass

                        elif channel == "market_trades":
                            for ev in data.get("events", []):
                                for tr in ev.get("trades", [])[:15]:
                                    pid = tr.get("product_id")
                                    if pid not in self.tickers:
                                        continue
                                    price = float(tr.get("price") or 0.0)
                                    size = float(tr.get("size") or 0.0)
                                    # Coinbase Advanced Trade market_trades reports the resting MAKER side:
                                    # maker="SELL" means an aggressive TAKER BUY lifted the ask;
                                    # maker="BUY" means an aggressive TAKER SELL hit the bid.
                                    maker_side = (tr.get("side") or "SELL").upper()
                                    tk_ref = self.tickers.get(pid, {})
                                    b_bid = float(tk_ref.get("best_bid") or 0.0)
                                    b_ask = float(tk_ref.get("best_ask") or 0.0)
                                    if b_bid > 0 and b_ask > b_bid and price > 0:
                                        mid_px = (b_bid + b_ask) * 0.5
                                        if price > mid_px:
                                            side = "BUY"
                                        elif price < mid_px:
                                            side = "SELL"
                                        else:
                                            side = "BUY" if maker_side == "SELL" else "SELL"
                                    else:
                                        side = "BUY" if maker_side == "SELL" else "SELL"
                                    meta = INSTRUMENT_MAP[pid]
                                    notional = (
                                        price
                                        * size
                                        * (
                                            meta["contract_size"]
                                            if meta["contract_type"] == "PERP_FUTURE"
                                            else 1.0
                                        )
                                    )
                                    trade_item = {
                                        "trade_id": str(tr.get("trade_id") or secrets.token_hex(4)),
                                        "product_id": pid,
                                        "display_name": meta["display_name"],
                                        "contract_type": meta["contract_type"],
                                        "price": price,
                                        "size": size,
                                        "notional_usd": round(notional, 2),
                                        "side": side,
                                        "time": tr.get("time") or "",
                                        "ts": now,
                                    }
                                    self.recent_trades.appendleft(trade_item)
                                    self.product_trades[pid].append(trade_item)
                                    for cb in self._trade_callbacks:
                                        try:
                                            res = cb(trade_item)
                                            if asyncio.iscoroutine(res):
                                                asyncio.create_task(res)
                                        except Exception:
                                            pass

            except Exception as exc:
                self.ws_connected = False
                self.ws_reconnects += 1
                logger.warning("Coinbase WS disconnected (%s); reconnecting in 2s...", exc)
                await asyncio.sleep(2.0)

    async def verify_live_credentials(self) -> dict[str, Any]:
        """Test the configured Coinbase CDP API Key against /api/v3/brokerage/accounts."""
        if not settings.coinbase_configured:
            return {
                "ok": False,
                "configured": False,
                "error": "No Coinbase CDP API Key configured yet.",
            }
        try:
            path = "/api/v3/brokerage/accounts"
            token = build_cdp_jwt("GET", path)
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(
                    f"{REST_BASE}{path}?limit=250",
                    headers={"Authorization": f"Bearer {token}"},
                )
                cfm_summary = {}
                try:
                    cfm_path = "/api/v3/brokerage/cfm/balance_summary"
                    cfm_token = build_cdp_jwt("GET", cfm_path)
                    r_cfm = await client.get(
                        f"{REST_BASE}{cfm_path}",
                        headers={"Authorization": f"Bearer {cfm_token}"},
                    )
                    if r_cfm.status_code == 200:
                        cfm_summary = r_cfm.json().get("balance_summary") or {}
                except Exception:
                    pass
            if resp.status_code != 200:
                return {
                    "ok": False,
                    "configured": True,
                    "error": f"Coinbase returned HTTP {resp.status_code}: {resp.text[:200]}",
                }
            accounts = resp.json().get("accounts", [])
            balances = []
            for a in accounts:
                val = float((a.get("available_balance") or {}).get("value") or 0.0)
                hold = float((a.get("hold") or {}).get("value") or 0.0)
                tot = val + hold
                cur = (a.get("available_balance") or {}).get("currency") or a.get("currency")
                if tot > 0:
                    balances.append(
                        {
                            "currency": cur,
                            "available": round(val, 6),
                            "hold": round(hold, 6),
                            "name": a.get("name"),
                        }
                    )
            balances.sort(key=lambda x: (1 if x["currency"] == "USD" else 0, x["available"]), reverse=True)
            tot_usd = float((cfm_summary.get("total_usd_balance") or {}).get("value") or 0.0)
            fut_bp = float((cfm_summary.get("futures_buying_power") or {}).get("value") or 0.0)
            cfm_equity = tot_usd if tot_usd > 0 else fut_bp
            return {
                "ok": True,
                "configured": True,
                "account_count": len(accounts),
                "futures_buying_power_usd": round(cfm_equity, 2),
                "free_buying_power_usd": round(fut_bp, 2),
                "balances": balances[:12],
            }
        except Exception as exc:
            return {
                "ok": False,
                "configured": True,
                "error": f"{type(exc).__name__}: {exc}",
            }

    async def fetch_live_cfm_state(self) -> dict[str, Any]:
        """Fetch live Coinbase CFM balance summary, open futures positions, resting open orders, and live fills."""
        if not settings.coinbase_configured:
            return {"ok": False, "positions": [], "balance_summary": {}, "open_orders": [], "fills": []}
        try:
            pos_path = "/api/v3/brokerage/cfm/positions"
            bal_path = "/api/v3/brokerage/cfm/balance_summary"
            ord_path = "/api/v3/brokerage/orders/historical/batch"
            fil_path = "/api/v3/brokerage/orders/historical/fills"
            pos_tok = build_cdp_jwt("GET", pos_path)
            bal_tok = build_cdp_jwt("GET", bal_path)
            ord_tok = build_cdp_jwt("GET", ord_path)
            fil_tok = build_cdp_jwt("GET", fil_path)
            client = self._get_http_client()
            r_pos, r_bal, r_ord, r_fil = await asyncio.gather(
                client.get(f"{REST_BASE}{pos_path}", headers={"Authorization": f"Bearer {pos_tok}"}),
                client.get(f"{REST_BASE}{bal_path}", headers={"Authorization": f"Bearer {bal_tok}"}),
                client.get(
                    f"{REST_BASE}{ord_path}?order_status=OPEN",
                    headers={"Authorization": f"Bearer {ord_tok}"},
                ),
                client.get(
                    f"{REST_BASE}{fil_path}?limit=100",
                    headers={"Authorization": f"Bearer {fil_tok}"},
                ),
                return_exceptions=True,
            )
            positions_ok = not isinstance(r_pos, Exception) and r_pos.status_code == 200
            positions = []
            if positions_ok:
                positions = r_pos.json().get("positions") or []
            balance_ok = not isinstance(r_bal, Exception) and r_bal.status_code == 200
            bal = {}
            if balance_ok:
                bal = r_bal.json().get("balance_summary") or {}
            orders_ok = not isinstance(r_ord, Exception) and r_ord.status_code == 200
            open_orders = []
            if orders_ok:
                open_orders = r_ord.json().get("orders") or []
            fills = []
            if not isinstance(r_fil, Exception) and r_fil.status_code == 200:
                fil_json = r_fil.json()
                fills = fil_json.get("fills") or []
                if not hasattr(self, "_cached_comp_fills"):
                    self._cached_comp_fills: dict[str, dict[str, Any]] = {}
                    cursor = str(fil_json.get("cursor") or "")
                    for _ in range(3):
                        if not cursor or not fills:
                            break
                        if str(fills[-1].get("trade_time") or "") < "2026-11-04T00:00:00Z":
                            break
                        p_tok = build_cdp_jwt("GET", fil_path)
                        r_p2 = await client.get(
                            f"{REST_BASE}{fil_path}?limit=100&cursor={cursor}",
                            headers={"Authorization": f"Bearer {p_tok}"},
                        )
                        if r_p2.status_code != 200:
                            break
                        p2_json = r_p2.json()
                        p2_fills = p2_json.get("fills") or []
                        if not p2_fills:
                            break
                        fills.extend(p2_fills)
                        cursor = str(p2_json.get("cursor") or "")
                for fl in fills:
                    fid = str(fl.get("entry_id") or fl.get("trade_id") or f"{fl.get('order_id')}_{fl.get('trade_time')}")
                    if fid and str(fl.get("trade_time") or "") >= "2026-11-03T00:00:00Z":
                        self._cached_comp_fills[fid] = fl
                fills = sorted(
                    self._cached_comp_fills.values(),
                    key=lambda x: str(x.get("trade_time") or ""),
                    reverse=True,
                )
            return {
                "ok": positions_ok or balance_ok,
                "positions_ok": positions_ok,
                "balance_ok": balance_ok,
                "orders_ok": orders_ok,
                "positions": positions,
                "balance_summary": bal,
                "open_orders": open_orders,
                "fills": fills,
            }
        except Exception as exc:
            logger.debug("fetch_live_cfm_state failed: %s", exc)
            return {
                "ok": False,
                "positions_ok": False,
                "balance_ok": False,
                "orders_ok": False,
                "positions": [],
                "balance_summary": {},
                "open_orders": [],
                "fills": [],
            }

    async def cancel_live_coinbase_orders(self, order_ids: list[str]) -> dict[str, Any]:
        """Cancel one or more resting open orders on Coinbase v3 brokerage API."""
        if not order_ids:
            return {"ok": True, "results": []}
        path = "/api/v3/brokerage/orders/batch_cancel"
        token = build_cdp_jwt("POST", path)
        client = self._get_http_client()
        resp = await client.post(
            f"{REST_BASE}{path}",
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            },
            json={"order_ids": order_ids},
        )
        if resp.status_code not in (200, 201):
            raise RuntimeError(f"Coinbase Cancel Order HTTP {resp.status_code}: {resp.text[:200]}")
        return resp.json()

    @staticmethod
    def _format_increment(value: float, increment: float, mode: str = "nearest") -> str:
        if increment <= 0:
            return f"{value:.6f}".rstrip("0").rstrip(".")
        steps = value / increment
        if mode == "floor":
            q_steps = math.floor(steps + 1e-9)
        elif mode == "ceil":
            q_steps = math.ceil(steps - 1e-9)
        else:
            q_steps = round(steps)
        quantized = q_steps * increment
        inc_str = f"{increment:.10f}".rstrip("0")
        decimals = len(inc_str.split(".")[1]) if "." in inc_str and inc_str.split(".")[1] else 0
        if decimals == 0:
            return str(int(round(quantized)))
        return f"{quantized:.{decimals}f}"

    async def place_live_coinbase_order(
        self,
        product_id: str,
        side: str,
        base_size: float,
        post_only: bool = True,
        limit_price: float | None = None,
    ) -> dict[str, Any]:
        """Submit a real order to Coinbase Advanced Trade v3 API (Post-Only Maker Limit by default, Market IOC fallback)."""
        path = "/api/v3/brokerage/orders"
        meta = INSTRUMENT_MAP.get(product_id, {})
        tk = self.tickers.get(product_id, {})
        side_up = side.upper()
        base_inc = float(tk.get("base_increment") or meta.get("base_increment") or 0.000001)
        quote_inc = float(tk.get("quote_increment") or meta.get("quote_increment") or 0.01)

        if meta.get("contract_type") == "PERP_FUTURE":
            size_str = str(max(1, int(round(base_size))))
        else:
            size_str = self._format_increment(base_size, base_inc, mode="floor")

        best_bid = float(tk.get("best_bid") or 0.0)
        best_ask = float(tk.get("best_ask") or 0.0)
        mark_px = float(tk.get("price") or limit_price or 0.0)

        if side_up == "BUY":
            ref_bid = best_bid if best_bid > 0 else mark_px
            passive_px = min(limit_price, ref_bid) if (limit_price and ref_bid > 0) else (ref_bid or limit_price or 0.0)
            px_str = self._format_increment(passive_px, quote_inc, mode="floor")
        else:
            ref_ask = best_ask if best_ask > 0 else mark_px
            passive_px = max(limit_price, ref_ask) if (limit_price and ref_ask > 0) else (ref_ask or limit_price or 0.0)
            px_str = self._format_increment(passive_px, quote_inc, mode="ceil")

        if post_only and passive_px > 0:
            order_config: dict[str, Any] = {
                "limit_limit_gtc": {
                    "base_size": size_str,
                    "limit_price": px_str,
                    "post_only": True,
                }
            }
        else:
            order_config = {
                "market_market_ioc": {
                    "base_size": size_str,
                }
            }

        client = self._get_http_client()
        token = build_cdp_jwt("POST", path)
        payload = {
            "client_order_id": secrets.token_hex(12),
            "product_id": product_id,
            "side": side_up,
            "order_configuration": order_config,
        }
        resp = await client.post(
            f"{REST_BASE}{path}",
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            },
            json=payload,
        )
        if resp.status_code not in (200, 201):
            raise RuntimeError(
                f"Coinbase Live Order HTTP {resp.status_code}: {resp.text[:250]}"
            )
        data = resp.json()
        if not data.get("success", False):
            err = data.get("error_response") or data
            # If post_only limit price crossed the book due to a micro-tick, fall back to Market IOC
            if post_only and "POST_ONLY" in str(err).upper():
                fallback_token = build_cdp_jwt("POST", path)
                fallback_payload = {
                    "client_order_id": secrets.token_hex(12),
                    "product_id": product_id,
                    "side": side_up,
                    "order_configuration": {"market_market_ioc": {"base_size": size_str}},
                }
                resp2 = await client.post(
                    f"{REST_BASE}{path}",
                    headers={
                        "Authorization": f"Bearer {fallback_token}",
                        "Content-Type": "application/json",
                    },
                    json=fallback_payload,
                )
                if resp2.status_code in (200, 201):
                    data2 = resp2.json()
                    if data2.get("success", False):
                        return data2
            raise RuntimeError(f"Coinbase rejected order: {err}")
        return data


market_hub = CoinbaseMarketHub()
