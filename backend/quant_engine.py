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
    """Institutional Wilder's exponentially smoothed RSI(14)."""
    if len(closes) < 3:
        return 50.0
    deltas = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    if len(deltas) <= period:
        gains = [max(0.0, d) for d in deltas]
        losses = [max(0.0, -d) for d in deltas]
        avg_gain = sum(gains) / len(deltas)
        avg_loss = sum(losses) / len(deltas)
    else:
        avg_gain = sum(max(0.0, d) for d in deltas[:period]) / period
        avg_loss = sum(max(0.0, -d) for d in deltas[:period]) / period
        for d in deltas[period:]:
            avg_gain = (avg_gain * (period - 1.0) + max(0.0, d)) / period
            avg_loss = (avg_loss * (period - 1.0) + max(0.0, -d)) / period
    if avg_loss == 0:
        return 75.0 if avg_gain > 0 else 50.0
    rs = avg_gain / avg_loss
    return max(5.0, min(95.0, 100.0 - (100.0 / (1.0 + rs))))


def _clamp(val: float, lo: float = -100.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, val))


def _compute_efficiency_ratio(closes: list[float], period: int = 20) -> float:
    """Kaufman Efficiency Ratio (0 = pure sideways chop, 1 = pure directional trend)."""
    win = closes[-(period + 1) :] if len(closes) >= period + 1 else closes
    if len(win) < 4:
        return 0.20
    net_move = abs(win[-1] - win[0])
    path_len = sum(abs(win[i] - win[i - 1]) for i in range(1, len(win)))
    if path_len <= 1e-12:
        return 0.15
    return max(0.0, min(1.0, net_move / path_len))


def _gauss_ll(x: float, mu: float, sigma: float) -> float:
    z = (x - mu) / max(sigma, 1e-6)
    return -0.5 * z * z - math.log(max(sigma, 1e-6))


def _hmm_forward_step(
    prior: tuple[float, float, float],
    drift_norm: float,
    er: float,
    flow_norm: float,
) -> tuple[float, float, float]:
    """3-State Gaussian HMM forward filter over (BULL, CHOP, BEAR).

    States:
      0 = BULL (positive drift, high efficiency ratio, positive orderflow)
      1 = CHOP (near-zero drift, low efficiency ratio / sideways oscillation)
      2 = BEAR (negative drift, high efficiency ratio, negative orderflow)
    """
    # Sticky transition matrix A[from][to] so regimes persist across micro-ticks
    A = (
        (0.88, 0.10, 0.02),
        (0.07, 0.86, 0.07),
        (0.02, 0.10, 0.88),
    )
    pred = [
        prior[0] * A[0][k] + prior[1] * A[1][k] + prior[2] * A[2][k]
        for k in range(3)
    ]
    # Emission log-likelihoods for (drift_norm in [-3,3], er in [0,1], flow_norm in [-1,1])
    ll_bull = (
        _gauss_ll(drift_norm, 1.10, 0.80)
        + _gauss_ll(er, 0.52, 0.22)
        + _gauss_ll(flow_norm, 0.40, 0.42)
    )
    ll_chop = (
        _gauss_ll(drift_norm, 0.00, 0.50)
        + _gauss_ll(er, 0.16, 0.14)
        + _gauss_ll(flow_norm, 0.00, 0.35)
    )
    ll_bear = (
        _gauss_ll(drift_norm, -1.10, 0.80)
        + _gauss_ll(er, 0.52, 0.22)
        + _gauss_ll(flow_norm, -0.40, 0.42)
    )
    lls = (ll_bull, ll_chop, ll_bear)
    max_ll = max(lls)
    unnorm = [max(1e-9, pred[k]) * math.exp(lls[k] - max_ll) for k in range(3)]
    total = sum(unnorm) or 1.0
    return (unnorm[0] / total, unnorm[1] / total, unnorm[2] / total)


class QuantEngine:
    """Computes real-time quantitative indicators, volatility rankings, and Long/Short signals."""

    def __init__(self) -> None:
        self.snapshots: dict[str, dict[str, Any]] = {}
        self._hmm_posteriors: dict[str, tuple[float, float, float]] = {}
        self._global_hmm_posterior: tuple[float, float, float] = (0.25, 0.50, 0.25)
        self.last_compute_ts: float = 0.0
        self.compute_count: int = 0
        self.compute_duration_ms: float = 1.2
        self.market_regime_summary: dict[str, Any] = {
            "global_regime": "INITIALIZING",
            "hmm_regime": "CHOP",
            "hmm_confidence": 50.0,
            "hmm_probs": {"bull": 0.25, "chop": 0.50, "bear": 0.25},
            "efficiency_ratio": 0.20,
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
            try:
                snap = self._compute_instrument(pid)
                self.snapshots[pid] = snap
                results.append(snap)
            except Exception:
                prev_snap = self.snapshots.get(pid)
                if prev_snap:
                    results.append(prev_snap)

        # Sort by absolute alpha conviction + volatility opportunity
        results.sort(
            key=lambda x: (x["conviction_abs"] * 0.75 + min(100.0, x["realized_vol_ann_pct"]) * 0.25),
            reverse=True,
        )

        # Compute global market regime summary + 3-State Macro HMM (BULL / CHOP / BEAR)
        vols = [r["realized_vol_ann_pct"] for r in results if r["price"] > 0]
        avg_vol = sum(vols) / len(vols) if vols else 0.0
        bulls = sum(1 for r in results if r["hmm_state"] == "BULL")
        bears = sum(1 for r in results if r["hmm_state"] == "BEAR")
        neutrals = len(results) - bulls - bears

        perps = [r for r in results if r["contract_type"] == "PERP_FUTURE"]
        liquid_perps = [
            r
            for r in perps
            if r.get("category") == "Crypto Perp" and r["price"] > 0
        ] or perps or results

        # Macro HMM observation vector anchored to BTC/ETH 1h+15m structural trend + Crypto Perp HMM breadth
        btc_snap = self.snapshots.get("BIP-20DEC30-CDE") or self.snapshots.get("BTC-USD")
        eth_snap = self.snapshots.get("ETP-20DEC30-CDE") or self.snapshots.get("ETH-USD")
        anchor_snaps = [s for s in (btc_snap, eth_snap) if s] or liquid_perps[:4]
        anchor_drift = (
            sum(
                _clamp(
                    (s["ema_trend_bps"] / 22.0)
                    + (s["velocity_2h_pct"] * 0.55)
                    + (s["velocity_15m_pct"] * 0.65)
                    + (s["velocity_5m_pct"] * 0.85)
                    + (s["vwap_dev_pct"] * 0.35),
                    -3.0,
                    3.0,
                )
                for s in anchor_snaps
            )
            / len(anchor_snaps)
            if anchor_snaps
            else 0.0
        )
        p_bull_cnt = sum(1 for r in liquid_perps if r["hmm_state"] == "BULL")
        p_bear_cnt = sum(1 for r in liquid_perps if r["hmm_state"] == "BEAR")
        p_chop_cnt = sum(1 for r in liquid_perps if r["hmm_state"] == "CHOP")
        directional_cnt = max(1, p_bull_cnt + p_bear_cnt)
        breadth_skew = (p_bull_cnt - p_bear_cnt) / max(6, len(liquid_perps))
        macro_drift = _clamp(anchor_drift * 0.40 + breadth_skew * 3.0 * 0.60, -3.0, 3.0)
        trending_perps = [r for r in liquid_perps if r["hmm_state"] in ("BULL", "BEAR")]
        macro_er = (
            (
                sum(r["efficiency_ratio"] for r in trending_perps) / len(trending_perps) * 0.65
                + sum(r["efficiency_ratio"] for r in liquid_perps) / len(liquid_perps) * 0.35
            )
            if trending_perps
            else (
                sum(r["efficiency_ratio"] for r in liquid_perps) / len(liquid_perps)
                if liquid_perps
                else 0.22
            )
        )
        macro_flow = _clamp(
            sum((r["obi_pct"] * 0.55 + r["tape_delta_pct"] * 0.45) / 55.0 for r in liquid_perps)
            / max(1, len(liquid_perps)),
            -1.0,
            1.0,
        )
        g_bull, g_chop, g_bear = _hmm_forward_step(
            self._global_hmm_posterior, macro_drift, macro_er, macro_flow
        )
        self._global_hmm_posterior = (g_bull, g_chop, g_bear)

        anchor_has_bull = any(s.get("hmm_state") == "BULL" for s in anchor_snaps)
        anchor_has_bear = any(s.get("hmm_state") == "BEAR" for s in anchor_snaps)
        if (
            g_bull >= 0.48
            and g_bull > g_bear
            and macro_er >= 0.23
            and p_bull_cnt >= p_bear_cnt
            and (anchor_has_bull or p_bull_cnt >= max(4, int(len(liquid_perps) * 0.30)))
        ):
            hmm_regime = "BULL"
            hmm_conf = round(g_bull * 100.0, 1)
            global_regime = (
                f"HMM BULL REGIME ({hmm_conf:.0f}%)"
                if avg_vol <= 65.0
                else f"HMM HIGH-VOL BULL ({hmm_conf:.0f}%)"
            )
        elif (
            g_bear >= 0.48
            and g_bear > g_bull
            and macro_er >= 0.23
            and p_bear_cnt >= p_bull_cnt
            and (anchor_has_bear or p_bear_cnt >= max(4, int(len(liquid_perps) * 0.30)))
        ):
            hmm_regime = "BEAR"
            hmm_conf = round(g_bear * 100.0, 1)
            global_regime = (
                f"HMM BEAR REGIME ({hmm_conf:.0f}%)"
                if avg_vol <= 65.0
                else f"HMM HIGH-VOL BEAR ({hmm_conf:.0f}%)"
            )
        else:
            hmm_regime = "CHOP"
            chop_ratio = p_chop_cnt / max(1, len(liquid_perps))
            hmm_conf = round(max(g_chop, chop_ratio, 1.0 - max(g_bull, g_bear)) * 100.0, 1)
            global_regime = f"HMM SIDEWAYS CHOP ({hmm_conf:.0f}%)"

        long_candidates = sorted(
            [r for r in (perps or results) if r["hmm_state"] == "BULL"] or (perps or results),
            key=lambda r: r["alpha_score"],
            reverse=True,
        )
        short_candidates = sorted(
            [r for r in (perps or results) if r["hmm_state"] == "BEAR"] or (perps or results),
            key=lambda r: r["alpha_score"],
        )

        self.market_regime_summary = {
            "global_regime": global_regime,
            "hmm_regime": hmm_regime,
            "hmm_confidence": hmm_conf,
            "hmm_probs": {
                "bull": round(g_bull, 3),
                "chop": round(g_chop, 3),
                "bear": round(g_bear, 3),
            },
            "efficiency_ratio": round(macro_er, 3),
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
        candles_1m = list(market_hub.candles_1m.get(pid, []))
        candles_15m = list(market_hub.candles_15m.get(pid, []))
        candles_1h = list(market_hub.candles_1h.get(pid, []))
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
        if price <= 0 and candles_1m:
            price = candles_1m[-1]["close"]

        def _scale_spot_series(
            own_series: list[dict[str, float]],
            spot_store: dict[str, Any],
        ) -> list[dict[str, float]]:
            if meta["contract_type"] == "PERP_FUTURE" and spot_pair != pid:
                sp_c = list(spot_store.get(spot_pair, []))
                if len(sp_c) >= 12 and sp_c[-1]["close"] > 0 and price > 0:
                    sc = price / sp_c[-1]["close"]
                    return [
                        {
                            "time": c["time"],
                            "open": round(c["open"] * sc, 6),
                            "high": round(c["high"] * sc, 6),
                            "low": round(c["low"] * sc, 6),
                            "close": round(c["close"] * sc, 6),
                            "volume": c["volume"],
                        }
                        for c in sp_c
                    ]
            return own_series

        candles_15m = _scale_spot_series(candles_15m, market_hub.candles_15m)
        candles_1h = _scale_spot_series(candles_1h, market_hub.candles_1h)
        candles_1m = _scale_spot_series(candles_1m, market_hub.candles_1m)

        # Primary execution timeframe is 15m (falls back to 1m only while 15m is warming)
        candles = candles_15m if len(candles_15m) >= 12 else candles_1m
        closes = [c["close"] for c in candles if c["close"] > 0]
        if price > 0:
            if not closes:
                closes.append(price)
            else:
                closes[-1] = price

        # Structural regime timeframe is 1h (24h–48h lookback)
        struct_candles = candles_1h if len(candles_1h) >= 12 else candles
        closes_1h = [c["close"] for c in struct_candles if c["close"] > 0]
        if price > 0:
            if not closes_1h:
                closes_1h.append(price)
            else:
                closes_1h[-1] = price

        highs = [c["high"] for c in candles if c["high"] > 0]
        lows = [c["low"] for c in candles if c["low"] > 0]
        vols = [c["volume"] for c in candles]

        # 1. Swing Velocities: vel_5m = 15m bar impulse (%), vel_15m = 1h (4x15m) impulse (%), vel_2h = 2h (8x15m) impulse (%)
        vel_5m = 0.0
        vel_15m = 0.0
        vel_2h = 0.0
        if len(closes) >= 2 and closes[-2] > 0:
            vel_5m = ((price - closes[-2]) / closes[-2]) * 100.0
        if len(closes) >= 5 and closes[-5] > 0:
            vel_15m = ((price - closes[-5]) / closes[-5]) * 100.0
        else:
            vel_15m = vel_5m * 1.5
        if len(closes) >= 9 and closes[-9] > 0:
            vel_2h = ((price - closes[-9]) / closes[-9]) * 100.0
        else:
            vel_2h = vel_15m * 1.3

        vel_4h = (
            ((price - closes_1h[-5]) / closes_1h[-5]) * 100.0
            if len(closes_1h) >= 5 and closes_1h[-5] > 0
            else vel_15m * 1.6
        )
        vel_12h = (
            ((price - closes_1h[-13]) / closes_1h[-13]) * 100.0
            if len(closes_1h) >= 13 and closes_1h[-13] > 0
            else vel_4h * 1.4
        )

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
        bars_per_year = 35040.0 if len(candles_15m) >= 12 else 525600.0
        log_rets = []
        for i in range(1, len(closes)):
            if closes[i - 1] > 0 and closes[i] > 0:
                log_rets.append(math.log(closes[i] / closes[i - 1]))
        if len(log_rets) >= 4:
            mean_r = sum(log_rets) / len(log_rets)
            var_r = sum((r - mean_r) ** 2 for r in log_rets) / len(log_rets)
            std_bar = math.sqrt(var_r)
            realized_vol_ann = std_bar * math.sqrt(bars_per_year) * 100.0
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

        # Relative Volume (RVOL): recent 15m bar participation vs 20-bar baseline average
        if len(vols) >= 6:
            baseline_vols = [v for v in vols[-22:-2] if v > 0] or [v for v in vols[:-1] if v > 0]
            avg_vol_20 = (sum(baseline_vols) / len(baseline_vols)) if baseline_vols else 0.0
            recent_vol = max(vols[-1], vols[-2] if len(vols) >= 2 else vols[-1])
            relative_volume = round(min(5.0, max(0.05, recent_vol / avg_vol_20)), 2) if avg_vol_20 > 0 else 1.0
        else:
            relative_volume = 1.0

        # 5. RSI (14), EMA 9/21, MACD (12, 26, 9)
        rsi_14 = _compute_rsi(closes, 14)
        ema9_list = _ema_series(closes, 9)
        ema21_list = _ema_series(closes, 21)
        ema9 = ema9_list[-1] if ema9_list else price
        ema21 = ema21_list[-1] if ema21_list else price
        ema_trend_bps = ((ema9 - ema21) / ema21) * 10000.0 if ema21 > 0 else 0.0
        ema9_dist_pct = ((price - ema9) / ema9) * 100.0 if ema9 > 0 else 0.0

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

        # 8. 3-State Gaussian HMM Regime Filter on Multi-Horizon Structural Candles (6h/12h/24h 1h + 2h/3.5h/5h 15m)
        # Taking max across (6h, 12h, 24h) and (2h, 3.5h, 5h) prevents a clean 2h–12h morning trend reversal
        # from being misclassified as CHOP just because price returned near yesterday's 24h-ago level.
        er_1h = max(
            _compute_efficiency_ratio(closes_1h, 6),
            _compute_efficiency_ratio(closes_1h, 12),
            _compute_efficiency_ratio(closes_1h, 24),
        )
        er_15m = max(
            _compute_efficiency_ratio(closes, 8),
            _compute_efficiency_ratio(closes, 14),
            _compute_efficiency_ratio(closes, 20),
        )
        er_20 = er_1h * 0.55 + er_15m * 0.45 if len(candles_1h) >= 6 else er_15m

        ema9_1h_list = _ema_series(closes_1h, 9)
        ema21_1h_list = _ema_series(closes_1h, 21)
        ema9_1h = ema9_1h_list[-1] if ema9_1h_list else price
        ema21_1h = ema21_1h_list[-1] if ema21_1h_list else price
        ema_trend_1h_bps = ((ema9_1h - ema21_1h) / ema21_1h) * 10000.0 if ema21_1h > 0 else 0.0

        drift_norm = _clamp(
            (ema_trend_1h_bps / 26.0)
            + (vel_4h * 0.55)
            + (vel_12h * 0.25)
            + (ema_trend_bps / 24.0)
            + (vel_15m * 0.45),
            -3.0,
            3.0,
        )
        flow_norm = _clamp((obi_pct * 0.55 + tape_delta_pct * 0.45) / 55.0, -1.0, 1.0)
        prior_hmm = self._hmm_posteriors.get(pid, (0.25, 0.50, 0.25))
        p_bull, p_chop, p_bear = _hmm_forward_step(prior_hmm, drift_norm, er_20, flow_norm)
        self._hmm_posteriors[pid] = (p_bull, p_chop, p_bear)

        # Require active multi-timeframe alignment (24h/4h + 2h + 1h + 15m) AND proximity to the 2-hour
        # structural high/low so post-spike rollovers (lower highs after a blow-off top) immediately classify
        # as CHOP instead of staying BULL/BEAR while lagging 2h point-to-point velocity catches up.
        hi_2h = max(highs[-9:]) if highs else price
        lo_2h = min(lows[-9:]) if lows else price
        dd_from_2h_high_pct = ((hi_2h - price) / hi_2h) * 100.0 if hi_2h > 0 else 0.0
        bounce_from_2h_low_pct = ((price - lo_2h) / lo_2h) * 100.0 if lo_2h > 0 else 0.0
        vel_30m = (
            ((price - closes[-3]) / closes[-3]) * 100.0
            if len(closes) >= 3 and closes[-3] > 0
            else vel_5m
        )
        bull_pullback_aligned = (
            vel_15m >= -0.25
            and vel_30m >= -0.10
            and vel_2h >= 0.40
            and dd_from_2h_high_pct <= 0.75
            and price >= ema21
            and ema_trend_bps >= 5.0
            and ema_trend_1h_bps >= 0.0
            and z_score >= 0.0
        )
        bear_pullback_aligned = (
            vel_15m <= 0.25
            and vel_30m <= 0.10
            and vel_2h <= -0.40
            and bounce_from_2h_low_pct <= 0.75
            and price <= ema21
            and ema_trend_bps <= -5.0
            and ema_trend_1h_bps <= 0.0
            and z_score <= 0.0
        )
        mtf_bull_aligned = (
            (vel_15m > 0.02 or bull_pullback_aligned)
            and vel_30m >= -0.10
            and vel_2h > 0.0
            and dd_from_2h_high_pct <= 0.85
            and ema_trend_bps >= 0.0
            and z_score >= 0.0
        )
        mtf_bear_aligned = (
            (vel_15m < -0.02 or bear_pullback_aligned)
            and vel_30m <= 0.10
            and vel_2h < 0.0
            and bounce_from_2h_low_pct <= 0.85
            and ema_trend_bps <= 0.0
            and z_score <= 0.0
        )

        if p_bull >= 0.50 and p_bull > p_bear and er_20 >= 0.25 and drift_norm > 0.15 and mtf_bull_aligned:
            hmm_state = "BULL"
            hmm_confidence = round(p_bull * 100.0, 1)
        elif p_bear >= 0.50 and p_bear > p_bull and er_20 >= 0.25 and drift_norm < -0.15 and mtf_bear_aligned:
            hmm_state = "BEAR"
            hmm_confidence = round(p_bear * 100.0, 1)
        else:
            hmm_state = "CHOP"
            hmm_confidence = round(
                max(p_chop, 0.65 + max(0.0, 0.25 - er_20) * 1.4) * 100.0, 1
            )

        # 9. Multi-Factor Swing Alpha Scoring (-100 to +100) requiring 1h/4h + 15m/1h/2h Trend Alignment
        f_impulse_15m = _clamp(
            vel_5m * 14.0
            + vel_15m * 12.0
            + vel_2h * 7.5
            + ema_trend_bps * 0.65
            + macd_hist_bps * 1.8
        )
        hmm_struct_boost = (hmm_confidence * 0.36) * min(1.30, er_20 / 0.28)
        if hmm_state == "BULL":
            f_struct_1h = _clamp(
                ema_trend_1h_bps * 0.80 + vel_4h * 9.5 + vel_12h * 4.5 + hmm_struct_boost
            )
            f_momentum = _clamp(f_struct_1h * 0.50 + f_impulse_15m * 0.50)
        elif hmm_state == "BEAR":
            f_struct_1h = _clamp(
                ema_trend_1h_bps * 0.80 + vel_4h * 9.5 + vel_12h * 4.5 - hmm_struct_boost
            )
            f_momentum = _clamp(f_struct_1h * 0.50 + f_impulse_15m * 0.50)
        else:
            f_momentum = _clamp(
                vel_5m * 12.0
                + vel_15m * 10.0
                + vel_2h * 6.5
                + vel_4h * 5.0
                + ema_trend_bps * 0.55
                + ema_trend_1h_bps * 0.35
                + macd_hist_bps * 1.5
            )

        f_obi = _clamp(obi_pct * 1.25)
        f_tape = _clamp(tape_delta_pct * 1.15)

        # Directional Z-Score & Aziz EMA9 Value-Zone Factor:
        # Reward pullbacks / consolidations near 15m EMA9 (Z in [0.05..1.25], within 0.35% of EMA9)
        # instead of peaking at the Upper/Lower Bollinger Band (Z = 1.5..1.8) right before mean reversion.
        abs_z = abs(z_score)
        z_sign = 1.0 if z_score >= 0 else -1.0
        is_high_rvol_breakout = (
            hmm_state in ("BULL", "BEAR")
            and hmm_confidence >= 75.0
            and er_20 >= 0.28
            and relative_volume >= 1.35
            and abs(vwap_dev_pct) <= 2.10
            and abs(ema9_dist_pct) <= 1.20
            and abs(vel_2h) <= 4.50
        )
        in_bull_ema9_value_zone = (
            hmm_state == "BULL"
            and -0.25 <= ema9_dist_pct <= 0.95
            and 0.0 <= z_score <= 1.55
            and 50.0 <= rsi_14 <= 67.5
        )
        in_bear_ema9_value_zone = (
            hmm_state == "BEAR"
            and -0.95 <= ema9_dist_pct <= 0.25
            and -1.55 <= z_score <= 0.0
            and 32.5 <= rsi_14 <= 50.0
        )
        z_taper_ceil = 2.05 if is_high_rvol_breakout else 1.75
        if in_bull_ema9_value_zone:
            f_zscore = _clamp(28.0 + (1.55 - abs_z) * 12.0 + (rsi_14 - 50.0) * 0.70)
        elif in_bear_ema9_value_zone:
            f_zscore = _clamp(-(28.0 + (1.55 - abs_z) * 12.0) + (rsi_14 - 50.0) * 0.70)
        elif abs_z <= 1.25:
            raw_fz = z_score * 20.0 + (rsi_14 - 50.0) * 0.75
            if abs(ema9_dist_pct) > 1.20:
                raw_fz *= 0.45
            f_zscore = _clamp(raw_fz)
        elif abs_z <= z_taper_ceil:
            taper = (z_taper_ceil - abs_z) / max(0.3, z_taper_ceil - 1.25)
            base_boost = 10.0 if is_high_rvol_breakout else 0.0
            f_zscore = _clamp(
                z_sign * (base_boost + taper * 12.0) + (rsi_14 - 50.0) * 0.25 * taper
            )
        else:
            rev_mag = (abs_z - z_taper_ceil) * 48.0
            f_zscore = _clamp(-z_sign * rev_mag + (50.0 - rsi_14) * 1.1)

        f_volatility = _clamp((realized_vol_ann - 25.0) * 1.2, 0.0, 100.0)

        # Basis/Funding factor: negative funding + slight discount supports squeeze LONG;
        # overheated positive funding + high premium supports SHORT (only for true 2030 perpetuals, not dated monthly futures)
        is_true_perp = "DEC30" in pid
        f_basis = _clamp(-basis_bps * 1.8 - funding_bps_hr * 25.0) if is_true_perp else 0.0

        # Determine regime & strategy fit (only trigger ZSCORE_STAT_ARB on true exhaustion
        # when orderflow is not aggressively opposing the mean reversion and not in a high-RVOL breakout)
        flow_impulse = f_obi * 0.55 + f_tape * 0.45
        rev_z_thresh = 2.95 if is_high_rvol_breakout else 2.35
        is_overbought_rev = (
            z_score >= rev_z_thresh
            and rsi_14 >= (89.5 if is_high_rvol_breakout else 74.0)
            and flow_impulse <= 25.0
        )
        is_oversold_rev = (
            z_score <= -rev_z_thresh
            and rsi_14 <= (10.5 if is_high_rvol_breakout else 26.0)
            and flow_impulse >= -25.0
        )
        t1_r = 0.0
        t3_r = 0.0
        vcp_tag = ""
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
        elif abs(basis_bps) >= 18.0 and meta["contract_type"] == "PERP_FUTURE" and is_true_perp:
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
            vcp_src = candles if len(candles) >= 28 else candles_1h
            if len(candles_1h) >= 28 and len(candles) >= 28 and price > 0:
                h1_chk = [float(c["high"]) for c in candles_1h[-28:]]
                l1_chk = [float(c["low"]) for c in candles_1h[-28:]]
                h15_chk = [float(c["high"]) for c in candles[-28:]]
                l15_chk = [float(c["low"]) for c in candles[-28:]]
                cr1 = (max(h1_chk[20:]) - min(l1_chk[20:])) / max(1e-9, max(h1_chk[:10]) - min(l1_chk[:10]))
                cr15 = (max(h15_chk[20:]) - min(l15_chk[20:])) / max(1e-9, max(h15_chk[:10]) - min(l15_chk[:10]))
                vcp_src = candles_1h if cr1 <= cr15 else candles
            is_vcp_coil = False
            vcp_bull_pivot_ok = False
            vcp_bear_pivot_ok = False
            vcp_boost = 0.0
            vcp_tag = ""
            t1_r = 0.0
            t3_r = 0.0
            if len(vcp_src) >= 28 and price > 0:
                v_highs = [float(c["high"]) for c in vcp_src[-28:]]
                v_lows = [float(c["low"]) for c in vcp_src[-28:]]
                t1_r = (max(v_highs[:10]) - min(v_lows[:10])) / price * 100.0
                t2_r = (max(v_highs[10:20]) - min(v_lows[10:20])) / price * 100.0
                t3_r = (max(v_highs[20:]) - min(v_lows[20:])) / price * 100.0
                t3_hi = max(v_highs[20:])
                t3_lo = min(v_lows[20:])
                t3_mid = (t3_hi + t3_lo) * 0.5
                if t1_r > 0 and t3_r < t1_r * 0.78 and t3_r <= t2_r * 0.92 and relative_volume >= 1.10:
                    is_vcp_coil = True
                    vcp_bull_pivot_ok = (
                        ema9 >= ema21
                        and ema9_1h >= ema21_1h * 0.999
                        and price >= t3_mid
                        and price >= t3_hi * 0.9980
                        and -0.15 <= ema9_dist_pct <= 0.60
                    )
                    vcp_bear_pivot_ok = (
                        ema9 <= ema21
                        and ema9_1h <= ema21_1h * 1.001
                        and price <= t3_mid
                        and price <= t3_lo * 1.0020
                        and -0.60 <= ema9_dist_pct <= 0.15
                    )
                    vol_bonus = 3.5 if (relative_volume >= 1.15 or float(tk.get("quote_volume_24h") or 0.0) >= 15_000_000.0) else 0.0
                    vcp_boost = min(13.0, (1.0 - (t3_r / t1_r)) * 14.0 + vol_bonus)
                    vcp_tag = f"VCP {t1_r:.1f}%→{t2_r:.1f}%→{t3_r:.1f}%, "
            alpha_raw = (
                f_momentum * 0.46
                + f_zscore * 0.22
                + f_obi * 0.18
                + f_tape * 0.14
            )
            if hmm_state == "BULL":
                if is_vcp_coil and vcp_bull_pivot_ok and alpha_raw > 0:
                    alpha_raw += vcp_boost
                    regime = "VCP_MINERVINI_UP"
                else:
                    regime = "VOL_BREAKOUT_UP" if realized_vol_ann >= 50.0 and alpha_raw >= 35.0 else "TRENDING_BULL"
            elif hmm_state == "BEAR":
                if is_vcp_coil and vcp_bear_pivot_ok and alpha_raw < 0:
                    alpha_raw -= vcp_boost
                    regime = "VCP_MINERVINI_DOWN"
                else:
                    regime = "VOL_BREAKOUT_DOWN" if realized_vol_ann >= 50.0 and alpha_raw <= -35.0 else "TRENDING_BEAR"
            else:
                regime = "BALANCED_RANGE"

        # Standalone Fallback Chop Range Scalp (15m 12-Bar Liquidity-Sweep Reclaim or Pure-Chop RSI-3 Snapback)
        # Only evaluates when hmm_state == "CHOP" and no VCP is active, on liquid CDE Perps with lot_usd >= $180.
        is_chop_scalp = False
        chop_scalp_side = ""
        chop_scalp_tag = ""
        lot_usd_val = price * float(tk.get("contract_size") or meta.get("contract_size") or 1.0)
        er_14_15m = _compute_efficiency_ratio(closes, 14)
        if (
            hmm_state == "CHOP"
            and regime not in ("VCP_MINERVINI_UP", "VCP_MINERVINI_DOWN")
            and meta["contract_type"] == "PERP_FUTURE"
            and lot_usd_val >= 180.0
            and float(tk.get("quote_volume_24h") or 0.0) >= 1_000_000.0
            and len(candles) >= 15
            and price > 0
        ):
            # 1) 15m 12-Bar Liquidity-Sweep Reclaim ("Stop-Hunt Bounce") in Chop (ER_14 <= 0.28, BBW >= 0.85%, 1.15x <= RVOL <= 2.60x)
            if er_14_15m <= 0.28 and bb_width_pct >= 0.85 and 1.15 <= relative_volume <= 2.60:
                prev_12_low = min(float(c["low"]) for c in candles[-14:-2])
                prev_12_high = max(float(c["high"]) for c in candles[-14:-2])
                b1, b2 = candles[-1], candles[-2]
                b1_green = float(b1["close"]) > float(b1["open"])
                b1_red = float(b1["close"]) < float(b1["open"])
                for b_chk in (b1, b2):
                    b_hi = float(b_chk["high"])
                    b_lo = float(b_chk["low"])
                    b_op = float(b_chk["open"])
                    b_cl = float(b_chk["close"])
                    b_rng = b_hi - b_lo
                    if b_rng <= 0:
                        continue
                    lw_ratio = (min(b_op, b_cl) - b_lo) / b_rng
                    uw_ratio = (b_hi - max(b_op, b_cl)) / b_rng
                    swept_low = min(float(b1["low"]), float(b2["low"])) <= prev_12_low * 1.0012
                    swept_high = max(float(b1["high"]), float(b2["high"])) >= prev_12_high * 0.9988
                    if (
                        swept_low
                        and price > prev_12_low
                        and b1_green
                        and flow_impulse >= -12.0
                        and (b_cl > b_op or lw_ratio >= 0.55)
                        and lw_ratio >= 0.35
                        and rsi_14 <= 45.0
                    ):
                        is_chop_scalp = True
                        chop_scalp_side = "LONG"
                        chop_scalp_tag = f"Chop Sweep Reclaim (Wick {lw_ratio*100:.0f}%, ER {er_14_15m:.2f}), "
                        break
                    elif (
                        swept_high
                        and price < prev_12_high
                        and b1_red
                        and flow_impulse <= 12.0
                        and (b_cl < b_op or uw_ratio >= 0.55)
                        and uw_ratio >= 0.35
                        and rsi_14 >= 55.0
                    ):
                        is_chop_scalp = True
                        chop_scalp_side = "SHORT"
                        chop_scalp_tag = f"Chop Sweep Reject (Wick {uw_ratio*100:.0f}%, ER {er_14_15m:.2f}), "
                        break
            # 2) Pure Flat Chop Connors RSI-3 Snapback (ER_14 <= 0.16, BBW >= 0.75%, RVOL <= 2.40x)
            if not is_chop_scalp and er_14_15m <= 0.16 and bb_width_pct >= 0.75 and relative_volume <= 2.40 and len(closes) >= 50:
                ema50_val = sum(closes[-50:]) / 50.0
                rsi_3_val = _compute_rsi(closes, 3)
                b_last = candles[-1]
                if (
                    price >= ema50_val * 0.994
                    and rsi_3_val < 14.0
                    and z_score <= -1.0
                    and flow_impulse >= -12.0
                    and float(b_last["close"]) > float(b_last["open"])
                ):
                    is_chop_scalp = True
                    chop_scalp_side = "LONG"
                    chop_scalp_tag = f"Flat-Chop RSI3={rsi_3_val:.0f} Snapback (ER {er_14_15m:.2f}), "
                elif (
                    price <= ema50_val * 1.006
                    and rsi_3_val > 86.0
                    and z_score >= 1.0
                    and flow_impulse <= 12.0
                    and float(b_last["close"]) < float(b_last["open"])
                ):
                    is_chop_scalp = True
                    chop_scalp_side = "SHORT"
                    chop_scalp_tag = f"Flat-Chop RSI3={rsi_3_val:.0f} Snapback (ER {er_14_15m:.2f}), "

        # Dampen raw alpha when HMM detects sideways CHOP, when 15m RSI/Z-score is genuinely overextended
        # (unless confirmed by High-RVOL Breakout Ignition), or when short-term velocity rolls over
        exhaustion_mult = 1.0
        if is_high_rvol_breakout:
            if (alpha_raw < 0 and (rsi_14 < 10.5 or z_score < -2.90)) or (
                alpha_raw > 0 and (rsi_14 > 89.5 or z_score > 2.90)
            ):
                exhaustion_mult = 0.55
            elif (alpha_raw < 0 and (rsi_14 < 14.0 or z_score < -2.65)) or (
                alpha_raw > 0 and (rsi_14 > 86.0 or z_score > 2.65)
            ):
                exhaustion_mult = 0.85
        else:
            if alpha_raw < 0:
                if rsi_14 < 22.0 or z_score < -2.25:
                    exhaustion_mult = 0.45
                elif rsi_14 < 27.0 or z_score < -1.95:
                    exhaustion_mult = 0.72
            elif alpha_raw > 0:
                if rsi_14 > 78.0 or z_score > 2.25:
                    exhaustion_mult = 0.45
                elif rsi_14 > 74.0 or z_score > 1.95:
                    exhaustion_mult = 0.72
        decel_mult = 1.0
        bull_ema_pullback_ok = hmm_state == "BULL" and price >= ema21 and vel_5m >= -0.40 and vel_15m >= -0.35 and vel_2h >= 0.40
        bear_ema_pullback_ok = hmm_state == "BEAR" and price <= ema21 and vel_5m <= 0.40 and vel_15m <= 0.35 and vel_2h <= -0.40
        if alpha_raw > 0 and (
            (vel_15m <= 0.0 and not bull_ema_pullback_ok)
            or vel_2h <= 0.0
            or (not bull_ema_pullback_ok and vel_5m < -0.05 and macd_hist_bps < 0.0)
        ):
            decel_mult = 0.45
        elif alpha_raw < 0 and (
            (vel_15m >= 0.0 and not bear_ema_pullback_ok)
            or vel_2h >= 0.0
            or (not bear_ema_pullback_ok and vel_5m > 0.05 and macd_hist_bps > 0.0)
        ):
            decel_mult = 0.45
        chop_dampener = 0.65 if hmm_state == "CHOP" else (1.0 + min(0.22, (er_20 - 0.25) * 0.45))
        vol_mult = 1.0 + min(0.20, (realized_vol_ann / 220.0))
        if relative_volume < 0.55:
            rvol_mult = 0.50
        elif relative_volume < 0.75:
            rvol_mult = 0.72
        elif relative_volume >= 2.00:
            rvol_mult = 1.15
        elif relative_volume >= 1.35:
            rvol_mult = 1.08
        else:
            rvol_mult = 1.0
        alpha_score = round(_clamp(alpha_raw * vol_mult * chop_dampener * exhaustion_mult * decel_mult * rvol_mult), 1)
        if is_chop_scalp:
            dominant_strategy = "CHOP_RANGE_SCALP"
            regime = "CHOP_SWEEP_UP" if chop_scalp_side == "LONG" else "CHOP_SWEEP_DOWN"
            scalp_mag = round(min(65.0, 59.5 + max(0.0, (relative_volume - 1.0) * 3.0)), 1)
            alpha_score = scalp_mag if chop_scalp_side == "LONG" else -scalp_mag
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
        vcp_prefix = (
            vcp_tag
            if regime in ("VCP_MINERVINI_UP", "VCP_MINERVINI_DOWN")
            else (chop_scalp_tag if is_chop_scalp else "")
        )
        quant_summary = (
            f"{meta['display_name']} [{regime}]: Alpha {alpha_score:+.1f} ({signal}) | "
            f"{vcp_prefix}Z={z_score:+.2f}σ, RSI={rsi_14:.1f}, OBI={obi_pct:+.1f}%, "
            f"TapeΔ={tape_delta_pct:+.1f}%, RVOL={relative_volume:.2f}x, RV={realized_vol_ann:.1f}% → Favor {direction_word}"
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
            "has_real_candles": (
                len(candles_15m) >= 20
                and len(candles_1h) >= 12
                and (pid in market_hub._real_15m_loaded or spot_pair in market_hub._real_15m_loaded)
            ),
            "change_24h_pct": round(tk["change_24h_pct"], 2),
            "volume_24h": round(tk["volume_24h"], 2),
            "quote_volume_24h": round(tk["quote_volume_24h"], 0),
            "relative_volume": relative_volume,
            "rvol": relative_volume,
            "high_24h": tk["high_24h"],
            "low_24h": tk["low_24h"],
            "range_24h_pct": round(range_24h_pct, 2),
            # Quantitative Indicators
            "velocity_5m_pct": round(vel_5m, 3),
            "velocity_15m_pct": round(vel_15m, 3),
            "velocity_2h_pct": round(vel_2h, 3),
            "velocity_4h_pct": round(vel_4h, 3),
            "realized_vol_ann_pct": round(realized_vol_ann, 1),
            "atr_pct": round(atr_pct, 3),
            "z_score": round(z_score, 2),
            "rsi_14": round(rsi_14, 1),
            "vwap": round(vwap, 4),
            "vwap_dev_pct": round(vwap_dev_pct, 3),
            "ema_9": round(ema9, 4),
            "ema_21": round(ema21, 4),
            "ema9_dist_pct": round(ema9_dist_pct, 3),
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
            "is_vcp": regime in ("VCP_MINERVINI_UP", "VCP_MINERVINI_DOWN"),
            "is_chop_scalp": is_chop_scalp,
            "vcp_t1_pct": round(t1_r, 3),
            "vcp_t3_pct": round(t3_r, 3),
            "hmm_state": hmm_state,
            "hmm_confidence": hmm_confidence,
            "hmm_probs": {
                "bull": round(p_bull, 3),
                "chop": round(p_chop, 3),
                "bear": round(p_bear, 3),
            },
            "efficiency_ratio": round(er_20, 3),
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
            "candles": enriched[-300:],
            "orderbook": market_hub.l2_books.get(pid, {"bids": [], "asks": [], "obi_pct": 0.0}),
            "recent_trades": list(market_hub.product_trades.get(pid, []))[:30],
        }


quant_engine = QuantEngine()
