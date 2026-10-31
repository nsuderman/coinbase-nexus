"""Quantitative Feature Matrix, Volatility Scanner, and Multi-Factor Alpha Engine."""

from __future__ import annotations

import math
import time
from typing import Any

from backend.coinbase_client import ALL_PRODUCT_IDS, INSTRUMENT_MAP, market_hub


def _ema_series(values: list[float], period: int) -> list[float]:
    if not values:
        return []
    k = 2.0 / (period + 1.0)
    out = [values[0]]
    for v in values[1:]:
        out.append(v * k + out[-1] * (1.0 - k))
    return out


def _compute_rsi(closes: list[float], period: int = 14) -> float:
    if len(closes) < 3:
        return 50.0
    deltas = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    window = deltas[-period:] if len(deltas) >= period else deltas
    gains = [d if d > 0 else 0.0 for d in window]
    losses = [-d if d < 0 else 0.0 for d in window]
    avg_gain = sum(gains) / len(window)
    avg_loss = sum(losses) / len(window)
    if avg_loss == 0:
        return 75.0 if avg_gain > 0 else 50.0
    rs = avg_gain / avg_loss
    return max(5.0, min(95.0, 100.0 - (100.0 / (1.0 + rs))))


def _clamp(val: float, lo: float = -100.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, val))


class QuantEngine:
    """Computes real-time quantitative indicators, volatility rankings, and Long/Short signals."""

    def __init__(self) -> None:
        self.snapshots: dict[str, dict[str, Any]] = {}
        self.last_compute_ts: float = 0.0
        self.compute_count: int = 0
        self.compute_duration_ms: float = 1.2
        self.market_regime_summary: dict[str, Any] = {
            "global_regime": "INITIALIZING",
            "avg_volatility_ann_pct": 0.0,
            "bullish_count": 0,
            "bearish_count": 0,
            "neutral_count": 0,
            "top_long": None,
            "top_short": None,
        }

    def compute_all(self) -> list[dict[str, Any]]:
        t0 = time.perf_counter()
        results: list[dict[str, Any]] = []

        for pid in ALL_PRODUCT_IDS:
            snap = self._compute_instrument(pid)
            self.snapshots[pid] = snap
            results.append(snap)

        # Sort by absolute alpha conviction + volatility opportunity
        results.sort(
            key=lambda x: (x["conviction_abs"] * 0.75 + min(100.0, x["realized_vol_ann_pct"]) * 0.25),
            reverse=True,
        )

        # Compute global market regime summary
        vols = [r["realized_vol_ann_pct"] for r in results if r["price"] > 0]
        avg_vol = sum(vols) / len(vols) if vols else 0.0
        bulls = sum(1 for r in results if r["alpha_score"] >= 22)
        bears = sum(1 for r in results if r["alpha_score"] <= -22)
        neutrals = len(results) - bulls - bears

        perps = [r for r in results if r["contract_type"] == "PERP_FUTURE"]
        long_candidates = sorted(
            perps or results, key=lambda r: r["alpha_score"], reverse=True
        )
        short_candidates = sorted(
            perps or results, key=lambda r: r["alpha_score"]
        )

        if avg_vol > 65.0:
            global_regime = (
                "HIGH-VOL BULL EXPANSION"
                if bulls > bears
                else "HIGH-VOL BEAR CASCADE"
                if bears > bulls
                else "HIGH-VOL TWO-WAY DISPERSION"
            )
        else:
            global_regime = (
                "DIRECTIONAL BULL DRIFT"
                if bulls > bears + 2
                else "DIRECTIONAL BEAR PRESSURE"
                if bears > bulls + 2
                else "STAT-ARB ROTATION / DISPERSION"
            )

        self.market_regime_summary = {
            "global_regime": global_regime,
            "avg_volatility_ann_pct": round(avg_vol, 1),
            "bullish_count": bulls,
            "bearish_count": bears,
            "neutral_count": neutrals,
            "top_long": (
                {
                    "product_id": long_candidates[0]["product_id"],
                    "display_name": long_candidates[0]["display_name"],
                    "alpha_score": long_candidates[0]["alpha_score"],
                    "price": long_candidates[0]["price"],
                    "regime": long_candidates[0]["regime"],
                }
                if long_candidates
                else None
            ),
            "top_short": (
                {
                    "product_id": short_candidates[0]["product_id"],
                    "display_name": short_candidates[0]["display_name"],
                    "alpha_score": short_candidates[0]["alpha_score"],
                    "price": short_candidates[0]["price"],
                    "regime": short_candidates[0]["regime"],
                }
                if short_candidates
                else None
            ),
            "updated_at": time.time(),
        }

        self.compute_count += 1
        self.last_compute_ts = time.time()
        self.compute_duration_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return results

    def _compute_instrument(self, pid: str) -> dict[str, Any]:
        tk = market_hub.tickers[pid]
        meta = INSTRUMENT_MAP[pid]
        spot_pair = meta["spot_pair"]
        candles = list(market_hub.candles_1m.get(pid, []))
        book = market_hub.l2_books.get(pid, {})
        trades = list(market_hub.product_trades.get(pid, []))

        best_bid = float(tk.get("best_bid") or 0.0)
        best_ask = float(tk.get("best_ask") or 0.0)
        raw_px = float(tk.get("price") or 0.0)
        if best_bid > 0 and best_ask >= best_bid and (
            raw_px <= 0 or raw_px < best_bid or raw_px > best_ask or meta["contract_type"] == "PERP_FUTURE"
        ):
            price = round((best_bid + best_ask) / 2.0, 6)
        else:
            price = raw_px
        if price <= 0 and candles:
            price = candles[-1]["close"]

        # For CDE Perpetual Futures backed by a high-frequency Spot pair, anchor the 1m candle history
        # to the Spot candle series scaled to the Perp's live mid-price so indicators (Vel5m, Z, RSI, MACD)
        # never flatline between sparse CDE trade prints.
        if meta["contract_type"] == "PERP_FUTURE" and spot_pair != pid:
            spot_candles = list(market_hub.candles_1m.get(spot_pair, []))
            if len(spot_candles) >= 15 and spot_candles[-1]["close"] > 0 and price > 0:
                scale = price / spot_candles[-1]["close"]
                candles = [
                    {
                        "time": c["time"],
                        "open": round(c["open"] * scale, 6),
                        "high": round(c["high"] * scale, 6),
                        "low": round(c["low"] * scale, 6),
                        "close": round(c["close"] * scale, 6),
                        "volume": c["volume"],
                    }
                    for c in spot_candles
                ]

        closes = [c["close"] for c in candles if c["close"] > 0]
        if price > 0:
            if not closes:
                closes.append(price)
            else:
                closes[-1] = price

        highs = [c["high"] for c in candles if c["high"] > 0]
        lows = [c["low"] for c in candles if c["low"] > 0]
        vols = [c["volume"] for c in candles]

        # 1. Velocity 5m / 15m
        vel_5m = 0.0
        vel_15m = 0.0
        if len(closes) >= 6 and closes[-6] > 0:
            vel_5m = ((price - closes[-6]) / closes[-6]) * 100.0
        elif len(closes) >= 2 and closes[0] > 0:
            vel_5m = ((price - closes[0]) / closes[0]) * 100.0

        if len(closes) >= 16 and closes[-16] > 0:
            vel_15m = ((price - closes[-16]) / closes[-16]) * 100.0
        else:
            vel_15m = vel_5m * 1.35

        # 2. Bollinger Bands (20, 2.0) & Z-Score
        bb_window = closes[-20:] if len(closes) >= 20 else closes
        if len(bb_window) >= 3 and price > 0:
            sma20 = sum(bb_window) / len(bb_window)
            variance = sum((x - sma20) ** 2 for x in bb_window) / len(bb_window)
            std20 = math.sqrt(variance)
            # Floor std20 at 0.08% of price so quiet minutes don't divide by ~0
            effective_std = max(std20, price * 0.0008)
            z_score = (price - sma20) / effective_std
            bb_upper = sma20 + 2.0 * effective_std
            bb_lower = sma20 - 2.0 * effective_std
            bb_width_pct = ((bb_upper - bb_lower) / sma20) * 100.0 if sma20 > 0 else 0.5
        else:
            sma20 = price
            bb_upper = price * 1.005
            bb_lower = price * 0.995
            bb_width_pct = 1.0
            z_score = 0.0

        # 3. VWAP & Deviation
        if candles and sum(vols) > 0:
            pv = sum(((c["high"] + c["low"] + c["close"]) / 3.0) * c["volume"] for c in candles[-30:])
            vv = sum(c["volume"] for c in candles[-30:])
            vwap = pv / vv if vv > 0 else sma20
        else:
            vwap = sma20
        vwap_dev_pct = ((price - vwap) / vwap) * 100.0 if vwap > 0 else 0.0

        # 4. Realized Volatility (Annualized %) & ATR %
        log_rets = []
        for i in range(1, len(closes)):
            if closes[i - 1] > 0 and closes[i] > 0:
                log_rets.append(math.log(closes[i] / closes[i - 1]))
        if len(log_rets) >= 4:
            mean_r = sum(log_rets) / len(log_rets)
            var_r = sum((r - mean_r) ** 2 for r in log_rets) / len(log_rets)
            std_1m = math.sqrt(var_r)
            realized_vol_ann = std_1m * math.sqrt(525600.0) * 100.0
        else:
            # Estimate from 24h high-low Parkinson estimator
            h24 = float(tk.get("high_24h") or price)
            l24 = float(tk.get("low_24h") or price)
            if l24 > 0 and h24 > l24:
                realized_vol_ann = (
                    math.sqrt((math.log(h24 / l24) ** 2) / (4.0 * math.log(2.0)))
                    * math.sqrt(365.0)
                    * 100.0
                )
            else:
                realized_vol_ann = 42.0

        # Blend 1m realized vol with 24h range vol so it's always responsive & realistic
        h24 = float(tk.get("high_24h") or price)
        l24 = float(tk.get("low_24h") or price)
        range_24h_pct = ((h24 - l24) / price) * 100.0 if price > 0 and h24 >= l24 else 2.5
        realized_vol_ann = max(15.0, min(250.0, realized_vol_ann * 0.65 + range_24h_pct * 9.5 * 0.35))

        # ATR 14
        trs = []
        for i in range(1, min(len(candles), 16)):
            c_cur = candles[-i]
            c_prev = candles[-i - 1]
            tr = max(
                c_cur["high"] - c_cur["low"],
                abs(c_cur["high"] - c_prev["close"]),
                abs(c_cur["low"] - c_prev["close"]),
            )
            trs.append(tr)
        atr_val = (sum(trs) / len(trs)) if trs else (price * range_24h_pct / 100.0 / 12.0)
        atr_pct = (atr_val / price) * 100.0 if price > 0 else 0.35

        # 5. RSI (14), EMA 9/21, MACD (12, 26, 9)
        rsi_14 = _compute_rsi(closes, 14)
        ema9_list = _ema_series(closes, 9)
        ema21_list = _ema_series(closes, 21)
        ema9 = ema9_list[-1] if ema9_list else price
        ema21 = ema21_list[-1] if ema21_list else price
        ema_trend_bps = ((ema9 - ema21) / ema21) * 10000.0 if ema21 > 0 else 0.0

        ema12_list = _ema_series(closes, 12)
        ema26_list = _ema_series(closes, 26)
        macd_series = [a - b for a, b in zip(ema12_list, ema26_list)]
        sig_series = _ema_series(macd_series, 9)
        macd_line = macd_series[-1] if macd_series else 0.0
        macd_sig = sig_series[-1] if sig_series else 0.0
        macd_hist = macd_line - macd_sig
        macd_hist_bps = (macd_hist / price) * 10000.0 if price > 0 else 0.0

        # 6. Orderbook Imbalance (OBI) & Aggressive Trade Tape Delta
        obi_pct = float(book.get("obi_pct") or 0.0)
        if meta["contract_type"] == "PERP_FUTURE" and spot_pair != pid:
            spot_book = market_hub.l2_books.get(spot_pair, {})
            spot_obi = float(spot_book.get("obi_pct") or 0.0)
            if spot_obi != 0.0:
                obi_pct = obi_pct * 0.6 + spot_obi * 0.4

        now = time.time()
        recent_t = [t for t in trades if t["ts"] >= now - 300.0]
        if meta["contract_type"] == "PERP_FUTURE" and len(recent_t) < 10 and spot_pair != pid:
            spot_trades = list(market_hub.product_trades.get(spot_pair, []))
            recent_t = recent_t + [t for t in spot_trades if t["ts"] >= now - 300.0]
        if not recent_t:
            recent_t = trades[:20]
        buy_notional = sum(t["notional_usd"] for t in recent_t if t["side"] == "BUY")
        sell_notional = sum(t["notional_usd"] for t in recent_t if t["side"] == "SELL")
        tot_notional = buy_notional + sell_notional
        sample_confidence = min(1.0, len(recent_t) / 8.0)
        tape_delta_pct = (
            ((buy_notional - sell_notional) / tot_notional) * 100.0 * sample_confidence
            if tot_notional > 0
            else 0.0
        )

        # 7. Perpetual Basis (bps) & Funding Rate (compare live Perp mid vs live Spot mid)
        spot_tk = market_hub.tickers.get(spot_pair, {})
        s_bid = float(spot_tk.get("best_bid") or 0.0)
        s_ask = float(spot_tk.get("best_ask") or 0.0)
        spot_mid = (s_bid + s_ask) / 2.0 if (s_bid > 0 and s_ask >= s_bid) else 0.0
        spot_price = float(
            spot_mid or spot_tk.get("price") or tk.get("index_price") or price
        )
        if meta["contract_type"] == "PERP_FUTURE" and spot_price > 0 and price > 0:
            basis_bps = ((price - spot_price) / spot_price) * 10000.0
        else:
            basis_bps = 0.0

        funding_rate = float(tk.get("funding_rate") or 0.0)
        funding_bps_hr = funding_rate * 10000.0
        funding_apr_pct = funding_rate * 24.0 * 365.0 * 100.0

        # 8. Multi-Factor Directional Alpha Scoring (-100 to +100)
        f_momentum = _clamp(
            vel_5m * 38.0 + vel_15m * 16.0 + ema_trend_bps * 1.4 + macd_hist_bps * 3.5
        )
        f_obi = _clamp(obi_pct * 1.25)
        f_tape = _clamp(tape_delta_pct * 1.15)

        # Z-Score factor (continuous curve — avoids a sign-flip cliff around |Z|=2.05):
        # - |Z| <= 1.5: trend/momentum confirmation
        # - 1.5 < |Z| <= 2.2: momentum tapers smoothly to 0 as price approaches 2-sigma band
        # - |Z| > 2.2: mean-reversion pressure ramps smoothly with RSI exhaustion
        abs_z = abs(z_score)
        z_sign = 1.0 if z_score >= 0 else -1.0
        if abs_z <= 1.5:
            f_zscore = _clamp(z_score * 22.0 + (rsi_14 - 50.0) * 0.75)
        elif abs_z <= 2.2:
            taper = (2.2 - abs_z) / 0.7
            f_zscore = _clamp(z_sign * taper * 33.0 + (rsi_14 - 50.0) * 0.4 * taper)
        else:
            rev_mag = (abs_z - 2.2) * 48.0
            f_zscore = _clamp(-z_sign * rev_mag + (50.0 - rsi_14) * 1.1)

        f_volatility = _clamp((realized_vol_ann - 25.0) * 1.2, 0.0, 100.0)

        # Basis/Funding factor: negative funding + slight discount supports squeeze LONG;
        # overheated positive funding + high premium supports SHORT
        f_basis = _clamp(-basis_bps * 1.8 - funding_bps_hr * 25.0)

        # Determine regime & strategy fit (only trigger ZSCORE_STAT_ARB on true exhaustion
        # when orderflow is not aggressively opposing the mean reversion)
        flow_impulse = f_obi * 0.55 + f_tape * 0.45
        is_overbought_rev = z_score >= 2.35 and rsi_14 >= 72.0 and flow_impulse <= 25.0
        is_oversold_rev = z_score <= -2.35 and rsi_14 <= 28.0 and flow_impulse >= -25.0
        if is_overbought_rev or is_oversold_rev:
            dominant_strategy = "ZSCORE_STAT_ARB"
            regime = (
                "OVERBOUGHT_EXHAUSTION" if z_score > 0 else "OVERSOLD_CAPITULATION"
            )
            alpha_raw = (
                f_zscore * 0.52
                + f_obi * 0.20
                + f_tape * 0.16
                + f_basis * 0.12
            )
        elif abs(basis_bps) >= 18.0 and meta["contract_type"] == "PERP_FUTURE":
            dominant_strategy = "BASIS_FUNDING_CARRY"
            regime = "PERP_PREMIUM_DISLOCATION" if basis_bps > 0 else "PERP_DISCOUNT_SQUEEZE"
            alpha_raw = (
                f_basis * 0.40
                + f_momentum * 0.25
                + f_obi * 0.20
                + f_tape * 0.15
            )
        else:
            dominant_strategy = "VOL_BREAKOUT_PERP"
            alpha_raw = (
                f_momentum * 0.38
                + f_obi * 0.26
                + f_tape * 0.22
                + f_zscore * 0.14
            )
            if realized_vol_ann >= 50.0 and abs(alpha_raw) >= 35.0:
                regime = "VOL_BREAKOUT_UP" if alpha_raw > 0 else "VOL_BREAKOUT_DOWN"
            elif alpha_raw >= 25.0:
                regime = "TRENDING_BULL"
            elif alpha_raw <= -25.0:
                regime = "TRENDING_BEAR"
            else:
                regime = "BALANCED_RANGE"

        # Amplify slightly for high-volatility derivatives where opportunity is richest
        vol_mult = 1.0 + min(0.28, (realized_vol_ann / 180.0))
        alpha_score = round(_clamp(alpha_raw * vol_mult), 1)
        conviction_abs = round(abs(alpha_score), 1)

        if alpha_score >= 58.0:
            signal = "STRONG LONG"
            recommended_side = "LONG"
        elif alpha_score >= 25.0:
            signal = "LONG"
            recommended_side = "LONG"
        elif alpha_score <= -58.0:
            signal = "STRONG SHORT"
            recommended_side = "SHORT"
        elif alpha_score <= -25.0:
            signal = "SHORT"
            recommended_side = "SHORT"
        else:
            signal = "NEUTRAL"
            recommended_side = "LONG" if alpha_score >= 0 else "SHORT"

        direction_word = "LONG" if alpha_score >= 0 else "SHORT"
        quant_summary = (
            f"{meta['display_name']} [{regime}]: Alpha {alpha_score:+.1f} ({signal}) | "
            f"Z={z_score:+.2f}σ, RSI={rsi_14:.1f}, OBI={obi_pct:+.1f}%, "
            f"TapeΔ={tape_delta_pct:+.1f}%, RV={realized_vol_ann:.1f}% → Favor {direction_word}"
        )

        return {
            "product_id": pid,
            "display_name": meta["display_name"],
            "root_symbol": meta["root_symbol"],
            "spot_pair": spot_pair,
            "contract_type": meta["contract_type"],
            "contract_size": tk["contract_size"],
            "max_leverage": tk["max_leverage"],
            "category": meta["category"],
            "price": price,
            "spot_index_price": spot_price,
            "best_bid": tk["best_bid"],
            "best_ask": tk["best_ask"],
            "spread_bps": tk["spread_bps"],
            "has_live_bbo": bool(tk.get("has_live_bbo")),
            "has_real_candles": pid in market_hub._real_1m_loaded,
            "change_24h_pct": round(tk["change_24h_pct"], 2),
            "volume_24h": round(tk["volume_24h"], 2),
            "quote_volume_24h": round(tk["quote_volume_24h"], 0),
            "high_24h": tk["high_24h"],
            "low_24h": tk["low_24h"],
            "range_24h_pct": round(range_24h_pct, 2),
            # Quantitative Indicators
            "velocity_5m_pct": round(vel_5m, 3),
            "velocity_15m_pct": round(vel_15m, 3),
            "realized_vol_ann_pct": round(realized_vol_ann, 1),
            "atr_pct": round(atr_pct, 3),
            "z_score": round(z_score, 2),
            "rsi_14": round(rsi_14, 1),
            "vwap": round(vwap, 4),
            "vwap_dev_pct": round(vwap_dev_pct, 3),
            "ema_9": round(ema9, 4),
            "ema_21": round(ema21, 4),
            "ema_trend_bps": round(ema_trend_bps, 1),
            "macd_hist_bps": round(macd_hist_bps, 2),
            "bb_upper": round(bb_upper, 4),
            "bb_mid": round(sma20, 4),
            "bb_lower": round(bb_lower, 4),
            "bb_width_pct": round(bb_width_pct, 2),
            "obi_pct": round(obi_pct, 1),
            "tape_delta_pct": round(tape_delta_pct, 1),
            "basis_bps": round(basis_bps, 2),
            "funding_bps_hr": round(funding_bps_hr, 3),
            "funding_apr_pct": round(funding_apr_pct, 1),
            "open_interest": tk["open_interest"],
            # Multi-Factor Signal Output
            "alpha_score": alpha_score,
            "conviction_abs": conviction_abs,
            "signal": signal,
            "recommended_side": recommended_side,
            "dominant_strategy": dominant_strategy,
            "regime": regime,
            "quant_summary": quant_summary,
            "factors": {
                "momentum_impulse": round(f_momentum, 1),
                "orderflow_obi": round(f_obi, 1),
                "tape_aggression": round(f_tape, 1),
                "mean_reversion_z": round(f_zscore, 1),
                "volatility_expansion": round(f_volatility, 1),
                "perp_basis_carry": round(f_basis, 1),
            },
            "updated_at": time.time(),
        }

    def get_chart_series(
        self,
        product_id: str,
        custom_candles: list[dict[str, float]] | None = None,
        timeframe: str = "1m",
    ) -> dict[str, Any]:
        """Return enriched candlestick + Bollinger + EMA + VWAP + RSI series for charting."""
        pid = product_id if product_id in INSTRUMENT_MAP else "BIP-20DEC30-CDE"
        candles = (
            custom_candles
            if custom_candles is not None
            else list(market_hub.candles_1m.get(pid, []))
        )
        closes = [c["close"] for c in candles]
        ema9 = _ema_series(closes, 9)
        ema21 = _ema_series(closes, 21)

        enriched = []
        cum_pv = 0.0
        cum_v = 0.0
        for idx, c in enumerate(candles):
            win = closes[max(0, idx - 19) : idx + 1]
            sma = sum(win) / len(win) if win else c["close"]
            var = sum((x - sma) ** 2 for x in win) / len(win) if len(win) > 1 else 0.0
            std = math.sqrt(var)
            typ = (c["high"] + c["low"] + c["close"]) / 3.0
            vol = max(c["volume"], 0.01)
            cum_pv += typ * vol
            cum_v += vol
            vwap_val = cum_pv / cum_v if cum_v > 0 else sma
            rsi_slice = closes[max(0, idx - 15) : idx + 1]
            rsi_val = _compute_rsi(rsi_slice, 14)
            z_val = (c["close"] - sma) / std if std > 1e-9 else 0.0

            enriched.append(
                {
                    "time": c["time"],
                    "open": c["open"],
                    "high": c["high"],
                    "low": c["low"],
                    "close": c["close"],
                    "volume": c["volume"],
                    "ema9": round(ema9[idx], 6) if idx < len(ema9) else c["close"],
                    "ema21": round(ema21[idx], 6) if idx < len(ema21) else c["close"],
                    "bb_upper": round(sma + 2.0 * std, 6),
                    "bb_mid": round(sma, 6),
                    "bb_lower": round(sma - 2.0 * std, 6),
                    "vwap": round(vwap_val, 6),
                    "rsi": round(rsi_val, 2),
                    "z_score": round(max(-4.0, min(4.0, z_val)), 2),
                }
            )
        return {
            "product_id": pid,
            "timeframe": timeframe,
            "snapshot": self.snapshots.get(pid) or self._compute_instrument(pid),
            "candles": enriched[-120:],
            "orderbook": market_hub.l2_books.get(pid, {"bids": [], "asks": [], "obi_pct": 0.0}),
            "recent_trades": list(market_hub.product_trades.get(pid, []))[:30],
        }


quant_engine = QuantEngine()
