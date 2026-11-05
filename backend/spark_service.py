"""DGX Spark (NVIDIA GB10 / vLLM Qwen3.8-Flash-Next) Neural Quant Co-Pilot & Telemetry."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
import time
from typing import Any, Callable

import httpx
from openai import AsyncOpenAI

from backend.config import settings
from backend.db import insert_spark_decision, list_positions, list_spark_decisions
from backend.quant_engine import quant_engine

logger = logging.getLogger(__name__)

# Disabling reasoning tokens in vLLM Qwen3.8-Flash-Next yields ~8x faster latency (~1.2s)
NO_THINKING = {"chat_template_kwargs": {"enable_thinking": False}}


class DGXSparkService:
    """Manages connection, hardware telemetry, autonomous quant decisions, and live chat with DGX Spark."""

    def __init__(self) -> None:
        self._http_client = httpx.AsyncClient(
            verify=settings.spark_verify_ssl, timeout=60.0
        )
        self._client = AsyncOpenAI(
            base_url=settings.spark_base_url,
            api_key=settings.spark_api_key,
            timeout=60.0,
            max_retries=0,
            http_client=self._http_client,
        )
        self.telemetry: dict[str, Any] = {
            "online": True,
            "status": "ONLINE",
            "host": settings.spark_ssh_host,
            "base_url": settings.spark_base_url,
            "model": settings.spark_model,
            "gpu_name": "NVIDIA GB10 (DGX Spark)",
            "gpu_util_pct": 0.0,
            "gpu_temp_c": 42.0,
            "mem_used_gb": 115.0,
            "mem_total_gb": 122.6,
            "kv_cache_pct": 0.0,
            "spec_decode_accept_pct": 67.6,
            "prefix_cache_hit_pct": 8.9,
            "requests_running": 0,
            "requests_waiting": 0,
            "last_latency_ms": 940,
            "tokens_per_sec": 44.5,
            "total_inferences": 0,
            "total_tokens": 0,
            "is_inferring": False,
            "active_stream_type": "",
            "current_stream_text": "",
            "updated_at": time.time(),
        }
        self.is_inferring: bool = False
        self.current_stream_text: str = ""
        self.last_decision: dict[str, Any] | None = None
        self.chat_history: list[dict[str, Any]] = [
            {
                "id": "welcome-spark",
                "role": "assistant",
                "content": (
                    "DGX Spark Neural Quant Core (`qwen3.8-flash-next` on NVIDIA GB10) online and "
                    "synchronized with Coinbase Advanced Trade & CDE Derivatives WebSockets. "
                    "Ask me to analyze any Perpetual Future or Spot pair, identify high-conviction "
                    "LONG/SHORT volatility breakouts, or audit portfolio risk exposure."
                ),
                "ts": time.time(),
                "tokens": 0,
                "latency_ms": 0,
            }
        ]
        self._ws_broadcaster: Callable[[dict[str, Any]], Any] | None = None
        self.overnight_derisk_decision: dict[str, Any] | None = None
        self._last_overnight_eval_ts: float = 0.0

    def set_broadcaster(self, fn: Callable[[dict[str, Any]], Any]) -> None:
        self._ws_broadcaster = fn

    async def _broadcast(self, payload: dict[str, Any]) -> None:
        if self._ws_broadcaster:
            try:
                res = self._ws_broadcaster(payload)
                if asyncio.iscoroutine(res):
                    await res
            except Exception:
                pass

    async def refresh_telemetry(self) -> dict[str, Any]:
        """Poll vLLM /metrics and DGX Spark hardware stats over SSH."""
        metrics_url = settings.spark_base_url.removesuffix("/v1") + "/metrics"
        try:
            resp = await self._http_client.get(
                metrics_url,
                headers={"Authorization": f"Bearer {settings.spark_api_key}"},
                timeout=4.0,
            )
            if resp.status_code == 200:
                text = resp.text
                self.telemetry["online"] = True
                if not self.is_inferring:
                    self.telemetry["status"] = "ONLINE"

                def extract_metric(prefix: str) -> float | None:
                    for line in text.splitlines():
                        if line.startswith(prefix):
                            parts = line.rsplit(" ", 1)
                            if len(parts) == 2:
                                try:
                                    return float(parts[1])
                                except ValueError:
                                    pass
                    return None

                kv = extract_metric("vllm:kv_cache_usage_perc{")
                if kv is not None:
                    self.telemetry["kv_cache_pct"] = round(kv * 100.0, 2)
                running = extract_metric("vllm:num_requests_running{")
                if running is not None:
                    self.telemetry["requests_running"] = int(running)
                waiting = extract_metric("vllm:num_requests_waiting{")
                if waiting is not None:
                    self.telemetry["requests_waiting"] = int(waiting)

                drafts = extract_metric("vllm:spec_decode_num_draft_tokens_total{")
                accepted = extract_metric("vllm:spec_decode_num_accepted_tokens_total{")
                if drafts and accepted and drafts > 0:
                    self.telemetry["spec_decode_accept_pct"] = round(
                        (accepted / drafts) * 100.0, 1
                    )

                p_queries = extract_metric("vllm:prefix_cache_queries_total{")
                p_hits = extract_metric("vllm:prefix_cache_hits_total{")
                if p_queries and p_hits and p_queries > 0:
                    self.telemetry["prefix_cache_hit_pct"] = round(
                        (p_hits / p_queries) * 100.0, 1
                    )
        except Exception as exc:
            logger.debug("Spark /metrics poll error: %s", exc)
            self.telemetry["online"] = False
            self.telemetry["status"] = "UNREACHABLE"

        # Poll NVIDIA GB10 GPU temp & utilization + RAM via fast non-blocking SSH
        try:
            proc = await asyncio.create_subprocess_exec(
                "ssh",
                "-o",
                "BatchMode=yes",
                "-o",
                "ConnectTimeout=2",
                settings.spark_ssh_host,
                "nvidia-smi --query-gpu=name,utilization.gpu,temperature.gpu --format=csv,noheader,nounits; free -m | awk '/^Mem:/ {print $2, $3}'",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=3.0)
            lines = stdout.decode("utf-8", errors="ignore").strip().splitlines()
            if lines:
                gpu_parts = [p.strip() for p in lines[0].split(",")]
                if len(gpu_parts) >= 3:
                    self.telemetry["gpu_name"] = f"{gpu_parts[0]} (DGX Spark)"
                    try:
                        self.telemetry["gpu_util_pct"] = float(gpu_parts[1])
                    except ValueError:
                        pass
                    try:
                        self.telemetry["gpu_temp_c"] = float(gpu_parts[2])
                    except ValueError:
                        pass
            if len(lines) >= 2:
                mem_parts = lines[1].split()
                if len(mem_parts) >= 2:
                    self.telemetry["mem_total_gb"] = round(float(mem_parts[0]) / 1024.0, 1)
                    self.telemetry["mem_used_gb"] = round(float(mem_parts[1]) / 1024.0, 1)
        except Exception:
            pass

        self.telemetry["updated_at"] = time.time()
        return self.telemetry

    def _build_quant_context_prompt(self, user_query: str = "") -> tuple[str, dict[str, Any]]:
        """Assemble live Coinbase quantitative telemetry for DGX Spark (including any user-queried instruments)."""
        if not quant_engine.snapshots:
            quant_engine.compute_all()
        all_snaps = list(quant_engine.snapshots.values())
        macro_hmm = quant_engine.market_regime_summary.get("hmm_regime", "CHOP")
        hmm_probs = quant_engine.market_regime_summary.get("hmm_probs") or {"bull": 0.25, "chop": 0.50, "bear": 0.25}
        def _is_vcp_snap(s: dict[str, Any]) -> bool:
            return bool(s.get("is_vcp")) or str(s.get("regime") or "").startswith("VCP_MINERVINI")

        from backend.db import get_kv
        allow_spot = bool((get_kv("algo_config") or {}).get("allow_spot", False))
        positions = list_positions()
        open_pids = {p["product_id"] for p in positions}
        open_roots = {str(quant_engine.snapshots.get(p["product_id"], {}).get("root_symbol") or "") for p in positions}

        liquid_snaps = [
            s
            for s in all_snaps
            if s.get("has_live_bbo")
            and s.get("has_real_candles")
            and s.get("product_id") not in open_pids
            and str(s.get("root_symbol") or "") not in open_roots
            and float(s.get("conviction_abs") or 0.0) >= (54.0 if _is_vcp_snap(s) else 64.0)
            and float(s.get("rvol") or s.get("relative_volume") or 1.0) >= (1.10 if _is_vcp_snap(s) else 1.20)
            and abs(float(s.get("ema9_dist_pct") or 0.0)) <= (0.85 if _is_vcp_snap(s) else 0.50)
            and abs(float(s.get("vwap_dev_pct") or 0.0)) <= (1.85 if _is_vcp_snap(s) else 1.35)
            and s.get("hmm_state") in ("BULL", "BEAR")
            and float(s.get("efficiency_ratio") or 0.0) >= 0.28
            and float(s.get("hmm_confidence") or 0.0) >= 60.0
            and not (
                s.get("category") not in ("Macro / Index Perp", "Commodities", "FX / Macro")
                and macro_hmm == "CHOP"
                and (float(s.get("hmm_confidence") or 0.0) < 75.0 or float(s.get("efficiency_ratio") or 0.0) < 0.28)
            )
            and not (
                s.get("recommended_side") == "LONG"
                and (
                    s.get("hmm_state") != "BULL"
                    or (macro_hmm == "BEAR" and s.get("category") not in ("Macro / Index Perp", "Commodities", "FX / Macro"))
                )
            )
            and not (
                s.get("recommended_side") == "SHORT"
                and (
                    s.get("hmm_state") != "BEAR"
                    or (macro_hmm == "BULL" and s.get("category") not in ("Macro / Index Perp", "Commodities", "FX / Macro"))
                )
            )
            and not (
                s.get("recommended_side") == "LONG"
                and (
                    float(s.get("rsi_14") or 50.0) > (70.0 if _is_vcp_snap(s) else 64.0)
                    or float(s.get("rsi_14") or 50.0) < 48.0
                    or float(s.get("z_score") or 0.0) > (1.90 if _is_vcp_snap(s) else 1.45)
                    or float(s.get("z_score") or 0.0) < 0.0
                    or (float(s.get("velocity_15m_pct") or 0.0) <= -0.15 and float(s.get("velocity_2h_pct") or 0.0) <= 0.0)
                )
            )
            and not (
                s.get("recommended_side") == "SHORT"
                and (
                    float(s.get("rsi_14") or 50.0) < (30.0 if _is_vcp_snap(s) else 36.0)
                    or float(s.get("rsi_14") or 50.0) > 52.0
                    or float(s.get("z_score") or 0.0) < (-1.90 if _is_vcp_snap(s) else -1.45)
                    or float(s.get("z_score") or 0.0) > 0.0
                    or (float(s.get("velocity_15m_pct") or 0.0) >= 0.15 and float(s.get("velocity_2h_pct") or 0.0) >= 0.0)
                )
            )
            and (
                (
                    s.get("contract_type") in ("PERP_FUTURE", "DATED_FUTURE")
                    and float(s.get("quote_volume_24h") or 0.0) >= 6_000_000.0
                    and float(s.get("spread_bps") or 25.0) <= (
                        35.0 if s.get("category") in ("Macro / Index Perp", "Commodities") else 12.0
                    )
                )
                or (
                    allow_spot
                    and s.get("contract_type") == "SPOT"
                    and s.get("recommended_side") == "LONG"
                    and float(s.get("quote_volume_24h") or 0.0) >= (
                        500_000.0 if s.get("category") == "FX / Macro" else 2_500_000.0
                    )
                    and float(s.get("spread_bps") or 25.0) <= 10.0
                )
            )
        ]
        ranked = sorted(
            liquid_snaps,
            key=lambda x: (
                1 if _is_vcp_snap(x) else 0,
                float(x.get("conviction_abs") or 0.0)
                + min(8.0, max(0.0, (float(x.get("rvol") or 1.0) - 1.0) * 5.0))
                + (4.0 if float(x.get("quote_volume_24h") or 0.0) >= 20_000_000.0 else 0.0),
            ),
            reverse=True,
        )
        top_setups = ranked[:8]

        def _fmt_snap(s: dict[str, Any]) -> str:
            rt_fee_bps = 2.0 if s["contract_type"] == "PERP_FUTURE" else 5.0
            rt_total_hurdle_bps = round(rt_fee_bps + float(s.get("spread_bps") or 1.5), 1)
            vol_m = float(s.get("quote_volume_24h") or 0.0) / 1_000_000.0
            vcp_str = (
                f"VCP=YES({s.get('vcp_t1_pct', 0):.1f}%->{s.get('vcp_t2_pct', 0):.1f}%->{s.get('vcp_t3_pct', 0):.1f}%), "
                if _is_vcp_snap(s)
                else "VCP=NO, "
            )
            return (
                f"- {s['product_id']} ({s['display_name']}, {s['contract_type']}): "
                f"{vcp_str}1h_HMM={s.get('hmm_state', 'CHOP')} ({s.get('hmm_confidence', 50):.0f}% conf, ER={s.get('efficiency_ratio', 0.2):.2f}), "
                f"Price=${s['price']:.4g}, EMA9_Dist={s.get('ema9_dist_pct', 0.0):+.2f}%, 24h={s['change_24h_pct']:+.2f}%, 24hVol=${vol_m:.1f}M, RVOL={s.get('rvol', 1.0):.2f}x, "
                f"15mVel={s['velocity_5m_pct']:+.2f}%, RV={s['realized_vol_ann_pct']:.1f}%, "
                f"15m_Z={s['z_score']:+.2f}σ, 15m_RSI={s['rsi_14']:.1f}, OBI={s['obi_pct']:+.1f}%, "
                f"TapeΔ={s['tape_delta_pct']:+.1f}%, Basis={s['basis_bps']:+.1f}bps, "
                f"Spread={s.get('spread_bps', 1.5):.1f}bps, RT_Fee+Spread_Hurdle={rt_total_hurdle_bps:.1f}bps | "
                f"Alpha={s['alpha_score']:+.1f} ({s['signal']}) [{s['regime']}]"
            )

        lines = [
            f"GLOBAL REGIME: {quant_engine.market_regime_summary.get('global_regime')} | "
            f"3-State HMM={macro_hmm} (P_BULL={hmm_probs.get('bull', 0):.2f}, P_CHOP={hmm_probs.get('chop', 0):.2f}, P_BEAR={hmm_probs.get('bear', 0):.2f}, "
            f"Macro_ER={quant_engine.market_regime_summary.get('efficiency_ratio', 0.2):.2f}, Avg_RV={quant_engine.market_regime_summary.get('avg_volatility_ann_pct')}%, "
            f"Bull_Coins={quant_engine.market_regime_summary.get('bullish_count', 0)}, Chop_Coins={quant_engine.market_regime_summary.get('neutral_count', 0)}, Bear_Coins={quant_engine.market_regime_summary.get('bearish_count', 0)})",
            "FEE & SLIPPAGE SCHEDULE (Post-Only Maker Limit Execution): CDE Perp Futures = 1.0 bps Maker entry/TP1 (2.0 bps Maker round-trip, 4.0 bps Taker on emergency stop); Spot = 2.5 bps Maker entry/TP1 (5.0 bps Maker round-trip). Zero blockchain gas fees.",
        ]

        # If user asked about specific instruments in chat, inject their exact live telemetry first
        if user_query:
            q_up = user_query.upper()
            q_tokens = set(re.findall(r"[A-Z0-9-]+", q_up))
            matched_roots: set[str] = set()
            matched_snaps: list[dict[str, Any]] = []
            for s in all_snaps:
                pid_u = s["product_id"].upper()
                root_u = str(s.get("root_symbol") or "").upper()
                dname_u = str(s.get("display_name") or "").upper()
                if (
                    pid_u in q_up
                    or (len(root_u) >= 2 and root_u in q_tokens)
                    or (len(dname_u) >= 3 and dname_u.split()[0] in q_tokens)
                ):
                    matched_roots.add(root_u)
            if matched_roots:
                for s in all_snaps:
                    if str(s.get("root_symbol") or "").upper() in matched_roots:
                        matched_snaps.append(s)
                matched_snaps.sort(key=lambda x: (1 if x["contract_type"] == "PERP_FUTURE" else 0, x["conviction_abs"]), reverse=True)
                lines.append("\nREQUESTED INSTRUMENT LIVE TELEMETRY:")
                for s in matched_snaps[:6]:
                    lines.append(_fmt_snap(s))

        lines.append("\nTOP LIVE COINBASE DERIVATIVES & SPOT QUANT SETUPS (PASSING ALL VCP / RVOL / EMA9 PULLBACK GATES):")
        if not top_setups:
            lines.append(
                "- None currently passing the VCP/RVOL/EMA9 Pullback gates (YOU MUST OUTPUT action: HOLD on BIP-20DEC30-CDE)."
            )
        for s in top_setups:
            lines.append(_fmt_snap(s))

        # Only include unfiltered benchmark leaderboard during interactive user chat queries so autonomous cycles
        # never select an un-contracted or overextended instrument that failed the quant entry gates.
        if user_query:
            bench_ids = ["BIP-20DEC30-CDE", "ETP-20DEC30-CDE", "SLP-20DEC30-CDE", "XPP-20DEC30-CDE", "NER-20DEC30-CDE", "AVP-20DEC30-CDE"]
            leaderboard = sorted(
                [s for s in all_snaps if s.get("has_live_bbo") and s.get("has_real_candles")],
                key=lambda x: x["conviction_abs"],
                reverse=True,
            )[:10]
            seen_pids = {s["product_id"] for s in top_setups}
            extra_snaps: list[dict[str, Any]] = []
            for pid_b in bench_ids:
                sb = quant_engine.snapshots.get(pid_b)
                if sb and pid_b not in seen_pids:
                    extra_snaps.append(sb)
                    seen_pids.add(pid_b)
            for s in leaderboard:
                if s["product_id"] not in seen_pids and len(extra_snaps) < 12:
                    extra_snaps.append(s)
                    seen_pids.add(s["product_id"])
            if extra_snaps:
                lines.append("\nMARKET BENCHMARKS & HIGHEST-CONVICTION LEADERBOARD:")
                for s in extra_snaps:
                    lines.append(_fmt_snap(s))

        if positions:
            lines.append("\nCURRENT OPEN PORTFOLIO POSITIONS:")
            for p in positions:
                psnap = quant_engine.snapshots.get(p["product_id"], {})
                lines.append(
                    f"- {p['side']} {p['product_id']} ({p['display_name']}): "
                    f"Entry=${p['entry_price']:.4g}, Mark=${p['mark_price']:.4g}, SL=${p['stop_loss']:.4g}, TP=${p['take_profit']:.4g}, "
                    f"Lev={p['leverage']}x, Notional=${p['notional_usd']:.0f}, "
                    f"uPnL=${p['unrealized_pnl']:+.2f} ({p['unrealized_pnl_pct']:+.2f}%) | "
                    f"Live 1h_HMM={psnap.get('hmm_state', 'CHOP')} ({psnap.get('hmm_confidence', 50):.0f}%), "
                    f"15m_Alpha={psnap.get('alpha_score', 0):+.1f}, 15m_RSI={psnap.get('rsi_14', 50):.1f}, 15m_Z={psnap.get('z_score', 0):+.2f}σ"
                )
        else:
            lines.append("\nCURRENT OPEN PORTFOLIO POSITIONS: None (100% Cash Available)")

        snapshot_payload = {
            "global_regime": quant_engine.market_regime_summary.get("global_regime"),
            "top_candidates": [
                {
                    "product_id": s["product_id"],
                    "display_name": s["display_name"],
                    "price": s["price"],
                    "alpha_score": s["alpha_score"],
                    "signal": s["signal"],
                    "z_score": s["z_score"],
                    "rsi_14": s["rsi_14"],
                    "obi_pct": s["obi_pct"],
                    "realized_vol_ann_pct": s["realized_vol_ann_pct"],
                }
                for s in top_setups[:5]
            ],
        }
        return "\n".join(lines), snapshot_payload

    async def evaluate_market_decision(
        self, trigger_source: str = "AUTONOMOUS_CYCLE"
    ) -> dict[str, Any] | None:
        """Query DGX Spark (qwen3.8-flash-next) for a structured LONG/SHORT/HOLD/CLOSE decision."""
        if self.is_inferring and trigger_source == "AUTONOMOUS_CYCLE":
            return self.last_decision

        try:
            context_str, snapshot_payload = self._build_quant_context_prompt()
        except Exception as exc:
            logger.debug("Spark context build deferred (warming up): %s", exc)
            return self.last_decision

        self.is_inferring = True
        self.telemetry["status"] = "INFERRING"
        self.telemetry["is_inferring"] = True
        self.telemetry["active_stream_type"] = "eval"
        self.telemetry["current_stream_text"] = ""

        system_prompt = (
            "You are NEXUS-SPARK, an institutional crypto & derivatives quantitative trading AI "
            "running on an NVIDIA DGX Spark (GB10 GPU). You analyze real-time Coinbase Perpetual "
            "Futures (CDE contracts that can go LONG or SHORT with leverage) and Spot pairs.\n"
            "STRICT VCP & PULLBACK PRIORITY RULE: Always prioritize candidates with VCP=YES (Minervini Volatility Contraction Pattern T1->T2->T3) "
            "and RVOL >= 1.10x near 15m EMA9. ONLY select a product_id that appears under 'TOP LIVE COINBASE DERIVATIVES & SPOT QUANT SETUPS'. "
            "If that list is empty, you MUST output action: 'HOLD'.\n"
            "HMM REGIME & ANTI-CHASE RULE (1h Structural HMM + 15m Swing Entry): Never trade sideways chop and never chase extended candles. "
            "For VCP=YES setups, require 15m RSI 48-70 (LONG) or 30-52 (SHORT) and |EMA9_Dist| <= 0.85%. "
            "For VCP=NO setups, require Alpha >= 64, RVOL >= 1.20x, |EMA9_Dist| <= 0.50%, |15m_Z| <= 1.45, and 15m RSI 48-64 (LONG) or 36-52 (SHORT) — "
            "never short oversold bottoms (RSI < 36) or buy overbought tops (RSI > 64) without a VCP base.\n"
            "FEE HURDLE RULE: Only recommend LONG or SHORT if expected target move (take_profit_pct) is at least "
            "5x the instrument's RT_Fee+Spread_Hurdle; otherwise output HOLD.\n"
            "Respond ONLY with a single valid JSON object (no markdown fences) matching this exact schema:\n"
            "{\n"
            '  "regime": "Brief 3-5 word market regime classification",\n'
            '  "product_id": "Exact product_id from TOP LIVE COINBASE DERIVATIVES & SPOT QUANT SETUPS",\n'
            '  "action": "LONG" | "SHORT" | "HOLD" | "CLOSE",\n'
            '  "conviction": 0 to 100,\n'
            '  "recommended_leverage": 1.0 to 6.0,\n'
            '  "stop_loss_pct": 0.55 to 1.15,\n'
            '  "take_profit_pct": 1.50 to 2.60,\n'
            '  "thesis": "2 concise quantitative sentences citing VCP status, RVOL, Alpha, Z-score, EMA9_Dist, and RT Fee+Spread Hurdle",\n'
            '  "risk_notes": "1 concise sentence on invalidation level, fee drag, or funding risk"\n'
            "}"
        )

        t0 = time.perf_counter()
        decision_id = f"spk-{int(time.time())}-{secrets.token_hex(3)}"
        accumulated = ""
        prompt_tokens = 0
        completion_tokens = 0

        try:
            await self._broadcast(
                {
                    "type": "spark_eval_stream",
                    "decision_id": decision_id,
                    "trigger_source": trigger_source,
                    "status": "STARTED",
                    "delta": "",
                    "text": "",
                }
            )

            async with asyncio.timeout(45):
                stream = await self._client.chat.completions.create(
                    model=settings.spark_model,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": context_str},
                    ],
                    temperature=0.2,
                    max_tokens=360,
                    extra_body=NO_THINKING,
                    stream=True,
                    stream_options={"include_usage": True},
                )
                async for chunk in stream:
                    usage = getattr(chunk, "usage", None)
                    if usage:
                        prompt_tokens = usage.prompt_tokens or 0
                        completion_tokens = usage.completion_tokens or 0
                    if not chunk.choices:
                        continue
                    delta_obj = chunk.choices[0].delta
                    delta = (
                        getattr(delta_obj, "content", None)
                        or getattr(delta_obj, "reasoning_content", None)
                        or getattr(delta_obj, "reasoning", None)
                    )
                    if delta:
                        accumulated += delta
                        self.current_stream_text = accumulated
                        self.telemetry["current_stream_text"] = accumulated
                        await self._broadcast(
                            {
                                "type": "spark_eval_stream",
                                "decision_id": decision_id,
                                "trigger_source": trigger_source,
                                "status": "STREAMING",
                                "delta": delta,
                                "text": accumulated,
                            }
                        )
        except Exception as exc:
            logger.warning("DGX Spark evaluation failed: %s", exc)
            return None
        finally:
            self.is_inferring = False
            self.telemetry["is_inferring"] = False
            self.telemetry["status"] = "ONLINE"

        latency_ms = int((time.perf_counter() - t0) * 1000)
        self.telemetry["last_latency_ms"] = latency_ms
        self.telemetry["total_inferences"] += 1
        self.telemetry["total_tokens"] += prompt_tokens + completion_tokens
        if latency_ms > 0 and completion_tokens > 0:
            self.telemetry["tokens_per_sec"] = round(
                completion_tokens / (latency_ms / 1000.0), 1
            )

        # Parse JSON from accumulated text
        parsed: dict[str, Any] = {}
        cleaned = accumulated.strip()
        json_match = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if json_match:
            try:
                parsed = json.loads(json_match.group(0))
            except Exception:
                parsed = {}

        top_fallback = snapshot_payload["top_candidates"][0] if snapshot_payload["top_candidates"] else {}
        pid = str(parsed.get("product_id") or top_fallback.get("product_id") or "BIP-20DEC30-CDE")
        if pid not in quant_engine.snapshots:
            pid = top_fallback.get("product_id") or "BIP-20DEC30-CDE"

        snap = quant_engine.snapshots.get(pid, {})
        raw_action = str(parsed.get("action") or "").upper().strip()
        action = raw_action if raw_action in ("LONG", "SHORT", "HOLD", "CLOSE") else "HOLD"
        raw_lev = float(parsed.get("recommended_leverage") or 4.0)
        clamped_lev = max(1.0, min(4.0, raw_lev))

        record = {
            "id": decision_id,
            "trigger_source": trigger_source,
            "model": settings.spark_model,
            "regime": str(
                parsed.get("regime")
                or quant_engine.market_regime_summary.get("global_regime")
                or "VOLATILITY DISPERSION"
            ),
            "product_id": pid,
            "action": action,
            "conviction": max(0.0, min(100.0, float(parsed.get("conviction") or snap.get("conviction_abs") or 65.0))),
            "recommended_leverage": clamped_lev,
            "stop_loss_pct": float(parsed.get("stop_loss_pct") or 1.35),
            "take_profit_pct": float(parsed.get("take_profit_pct") or 2.85),
            "thesis": str(
                parsed.get("thesis")
                or snap.get("quant_summary")
                or cleaned[:280]
            ),
            "risk_notes": str(
                parsed.get("risk_notes")
                or "Monitor L2 orderbook imbalance and hard ATR stop-loss bracket."
            ),
            "quant_snapshot_json": json.dumps(snapshot_payload),
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "latency_ms": latency_ms,
            "executed": 0,
            "created_at": time.time(),
        }

        insert_spark_decision(record)
        out_record = dict(record)
        out_record["quant_snapshot"] = snapshot_payload
        out_record.pop("quant_snapshot_json", None)
        self.last_decision = out_record

        await self._broadcast(
            {
                "type": "spark_eval_stream",
                "decision_id": decision_id,
                "trigger_source": trigger_source,
                "status": "COMPLETED",
                "text": accumulated,
                "decision": out_record,
            }
        )
        return out_record

    async def evaluate_overnight_derisk_decision(
        self,
        positions: list[dict[str, Any]],
        cfm_margin_health: dict[str, Any],
        total_equity: float,
        force: bool = False,
    ) -> dict[str, Any] | None:
        """Ask DGX Spark which open CFM position to close before the 3:00 PM CT overnight margin step-up."""
        if len(positions) < 2:
            self.overnight_derisk_decision = None
            return None

        now = time.time()
        open_pids = sorted(str(p.get("product_id") or "") for p in positions)
        if (
            not force
            and self.overnight_derisk_decision
            and (now - self._last_overnight_eval_ts) < 300.0
            and self.overnight_derisk_decision.get("open_pids") == open_pids
            and self.overnight_derisk_decision.get("close_product_id") in open_pids
        ):
            return self.overnight_derisk_decision

        if not quant_engine.snapshots:
            quant_engine.compute_all()

        pos_lines: list[str] = []
        scored_fallback: list[tuple[float, dict[str, Any]]] = []
        for p in positions:
            pid = str(p.get("product_id") or "")
            side = str(p.get("side") or "SHORT").upper()
            snap = quant_engine.snapshots.get(pid, {})
            alpha = float(snap.get("alpha_score") or p.get("alpha_score") or 0.0)
            dir_edge = -alpha if side == "SHORT" else alpha
            upnl = float(p.get("unrealized_pnl") or 0.0)
            notional = float(p.get("notional_usd") or 0.0)
            scored_fallback.append((dir_edge, p))
            pos_lines.append(
                f"- {pid} ({p.get('display_name', pid)}): Side={side}, Contracts={p.get('contracts', 1):g}x, "
                f"Notional=${notional:,.2f}, Entry=${float(p.get('entry_price') or 0):,.4g}, "
                f"Mark=${float(p.get('mark_price') or 0):,.4g}, Gross_uPnL=${upnl:+.2f} | "
                f"Live_Alpha={alpha:+.1f} (Directional_Edge_For_{side}={dir_edge:+.1f}), "
                f"1h_HMM={snap.get('hmm_state', 'CHOP')} ({float(snap.get('hmm_confidence') or 50):.0f}% conf), "
                f"15m_Z={float(snap.get('z_score') or 0):+.2f}σ, 15m_RSI={float(snap.get('rsi_14') or 50):.1f}, "
                f"OBI={float(snap.get('obi_pct') or 0):+.1f}%, TapeΔ={float(snap.get('tape_delta_pct') or 0):+.1f}%, "
                f"RV={float(snap.get('realized_vol_ann_pct') or 0):.1f}%"
            )

        # Fallback weakest directional edge position
        scored_fallback.sort(key=lambda item: (item[0], float(item[1].get("unrealized_pnl") or 0.0)))
        fallback_close_pos = scored_fallback[0][1]
        fallback_keep_pos = scored_fallback[-1][1]

        ov_init = float(cfm_margin_health.get("overnight_initial_margin") or 0.0)
        ov_maint = float(cfm_margin_health.get("overnight_maintenance_margin") or 0.0)
        ov_buf = float(cfm_margin_health.get("overnight_liq_buffer_pct") or 0.0)
        mins_left = int(cfm_margin_health.get("minutes_to_overnight") or 0)

        prompt = (
            f"URGENT OVERNIGHT MARGIN DE-RISK AUDIT ({mins_left} minutes until 3:00 PM CT Coinbase CFM Overnight Margin window):\n"
            f"- Account Equity: ${total_equity:,.2f}\n"
            f"- Combined Overnight Initial Margin: ${ov_init:,.2f} | Combined Overnight Maintenance Margin: ${ov_maint:,.2f} "
            f"(Overnight Buffer: {ov_buf:+.1f}% -> CRITICAL LIQUIDATION RISK if both contracts are held past 3:00 PM CT).\n"
            f"- Closing 1 of the {len(positions)} contracts drops overnight maintenance margin to ~${ov_maint * 0.5:,.2f} (< ${total_equity:,.2f} equity), "
            f"completely eliminating overnight liquidation risk.\n\n"
            f"OPEN POSITIONS TO EVALUATE:\n" + "\n".join(pos_lines) + "\n\n"
            "Select the ONE position with the WEAKEST directional alpha / worst overnight risk-reward to CLOSE at 2:45 PM CT, "
            "and the STRONGER position to KEEP overnight.\n"
            "Output ONLY valid JSON matching:\n"
            "{\n"
            '  "close_product_id": "<exact product_id to CLOSE>",\n'
            '  "keep_product_id": "<exact product_id to KEEP>",\n'
            '  "conviction": 75 to 98,\n'
            '  "thesis": "1-2 concise sentences citing exact Alpha, HMM, Z-score/OBI, uPnL, and margin relief explaining why to close this contract and keep the other."\n'
            "}"
        )

        t0 = time.perf_counter()
        decision_id = f"spk-ov-{int(now)}-{secrets.token_hex(2)}"
        accumulated = ""
        prompt_tokens = 0
        completion_tokens = 0

        try:
            async with asyncio.timeout(25):
                resp = await self._client.chat.completions.create(
                    model=settings.spark_model,
                    messages=[
                        {
                            "role": "system",
                            "content": (
                                "You are NEXUS-SPARK, institutional quantitative risk engine on NVIDIA DGX Spark (`qwen3.8-flash-next`). "
                                "Compare the open futures positions and output ONLY valid JSON selecting which position to CLOSE before "
                                "Coinbase's 3:00 PM CT overnight margin rate step-up."
                            ),
                        },
                        {"role": "user", "content": prompt},
                    ],
                    temperature=0.1,
                    max_tokens=260,
                    extra_body=NO_THINKING,
                )
                if resp.choices:
                    msg = resp.choices[0].message
                    accumulated = (
                        getattr(msg, "content", None)
                        or getattr(msg, "reasoning_content", None)
                        or ""
                    )
                if getattr(resp, "usage", None):
                    prompt_tokens = resp.usage.prompt_tokens or 0
                    completion_tokens = resp.usage.completion_tokens or 0
        except Exception as exc:
            logger.warning("DGX Spark overnight derisk eval failed: %s", exc)

        latency_ms = int((time.perf_counter() - t0) * 1000)
        parsed: dict[str, Any] = {}
        json_match = re.search(r"\{.*\}", accumulated.strip(), re.DOTALL)
        if json_match:
            try:
                parsed = json.loads(json_match.group(0))
            except Exception:
                parsed = {}

        close_pid = str(parsed.get("close_product_id") or parsed.get("product_id") or fallback_close_pos["product_id"])
        if close_pid not in open_pids:
            close_pid = str(fallback_close_pos["product_id"])
        keep_pid = str(parsed.get("keep_product_id") or "")
        if keep_pid not in open_pids or keep_pid == close_pid:
            keep_pid = next((pid for pid in open_pids if pid != close_pid), str(fallback_keep_pos["product_id"]))

        close_pos = next((p for p in positions if p.get("product_id") == close_pid), fallback_close_pos)
        keep_pos = next((p for p in positions if p.get("product_id") == keep_pid), fallback_keep_pos)
        conviction = float(parsed.get("conviction") or 86.0)
        thesis = str(
            parsed.get("thesis")
            or (
                f"Close {close_pos.get('display_name', close_pid)} (Alpha {float(close_pos.get('alpha_score') or 0):+.1f}, "
                f"uPnL ${float(close_pos.get('unrealized_pnl') or 0):+.2f}) and keep {keep_pos.get('display_name', keep_pid)} "
                f"(Alpha {float(keep_pos.get('alpha_score') or 0):+.1f}) to drop overnight maintenance margin below ${total_equity:,.2f}."
            )
        )

        record = {
            "id": decision_id,
            "trigger_source": "OVERNIGHT_MARGIN_GUARDIAN",
            "model": settings.spark_model,
            "regime": str(quant_engine.market_regime_summary.get("global_regime") or "OVERNIGHT_DE_RISK"),
            "product_id": close_pid,
            "action": "CLOSE",
            "conviction": conviction,
            "recommended_leverage": 3.0,
            "stop_loss_pct": 1.65,
            "take_profit_pct": 5.0,
            "thesis": thesis,
            "risk_notes": f"Keep {keep_pid} ({keep_pos.get('display_name', keep_pid)}) overnight; closing {close_pid} restores positive overnight margin buffer.",
            "quant_snapshot_json": json.dumps({"open_pids": open_pids, "keep_product_id": keep_pid}),
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "latency_ms": latency_ms,
            "executed": 0,
            "created_at": now,
        }
        insert_spark_decision(record)

        self.overnight_derisk_decision = {
            "decision_id": decision_id,
            "close_product_id": close_pid,
            "close_display_name": str(close_pos.get("display_name") or close_pid),
            "keep_product_id": keep_pid,
            "keep_display_name": str(keep_pos.get("display_name") or keep_pid),
            "conviction": conviction,
            "thesis": thesis,
            "latency_ms": latency_ms,
            "open_pids": open_pids,
            "evaluated_at": now,
        }
        self._last_overnight_eval_ts = now
        return self.overnight_derisk_decision

    async def stream_interactive_chat(self, user_prompt: str) -> dict[str, Any]:
        """Interactive live chat with DGX Spark with token-by-token WebSocket broadcast."""
        user_msg = {
            "id": f"usr-{int(time.time() * 1000)}",
            "role": "user",
            "content": user_prompt,
            "ts": time.time(),
        }
        self.chat_history.append(user_msg)
        if len(self.chat_history) > 30:
            self.chat_history = self.chat_history[-30:]

        reply_id = f"spk-chat-{int(time.time() * 1000)}"
        context_str, _ = self._build_quant_context_prompt(user_prompt)

        sys_msg = (
            "You are NEXUS-SPARK, local quantitative crypto trading AI running "
            "on NVIDIA DGX Spark (`qwen3.8-flash-next` on NVIDIA GB10 GPU, 10.10.10.11:8443).\n"
            "You have live real-time telemetry from Coinbase Spot and Coinbase Derivatives (CDE Perpetual Futures).\n"
            "Always check the REQUESTED INSTRUMENT LIVE TELEMETRY, OPEN PORTFOLIO POSITIONS, "
            "ENTRY-ELIGIBLE SETUPS, and MARKET BENCHMARKS & HIGHEST-CONVICTION LEADERBOARD sections below.\n"
            "Be direct, quantitative, institutional, and cite exact numbers (price, 1h HMM regime, Z-score, RSI, OBI, "
            "Tape Delta, Realized Volatility, Perp Basis, Alpha score) from the live snapshot below.\n\n"
            f"=== LIVE COINBASE QUANT SNAPSHOT ===\n{context_str}"
        )

        messages: list[dict[str, str]] = [{"role": "system", "content": sys_msg}]
        for m in self.chat_history[-8:]:
            messages.append({"role": m["role"], "content": m["content"]})

        self.is_inferring = True
        self.telemetry["status"] = "INFERRING"
        self.telemetry["is_inferring"] = True
        self.telemetry["active_stream_type"] = "chat"
        self.telemetry["current_stream_text"] = ""
        t0 = time.perf_counter()
        accumulated = ""
        prompt_tokens = 0
        completion_tokens = 0

        await self._broadcast(
            {
                "type": "spark_chat_stream",
                "message_id": reply_id,
                "status": "STARTED",
                "user_message": user_msg,
                "delta": "",
                "content": "",
            }
        )

        try:
            async with asyncio.timeout(60):
                stream = await self._client.chat.completions.create(
                    model=settings.spark_model,
                    messages=messages,  # type: ignore[arg-type]
                    temperature=0.3,
                    max_tokens=700,
                    extra_body=NO_THINKING,
                    stream=True,
                    stream_options={"include_usage": True},
                )
                async for part in stream:
                    usage = getattr(part, "usage", None)
                    if usage:
                        prompt_tokens = usage.prompt_tokens or 0
                        completion_tokens = usage.completion_tokens or 0
                    if not part.choices:
                        continue
                    delta_obj = part.choices[0].delta
                    delta = (
                        getattr(delta_obj, "content", None)
                        or getattr(delta_obj, "reasoning_content", None)
                        or getattr(delta_obj, "reasoning", None)
                    )
                    if delta:
                        accumulated += delta
                        self.current_stream_text = accumulated
                        self.telemetry["current_stream_text"] = accumulated
                        await self._broadcast(
                            {
                                "type": "spark_chat_stream",
                                "message_id": reply_id,
                                "status": "STREAMING",
                                "delta": delta,
                                "content": accumulated,
                            }
                        )
        except Exception as exc:
            logger.warning("Spark chat stream error: %s", exc)
            if not accumulated:
                accumulated = f"⚠️ DGX Spark connection interrupted: {exc}"
        finally:
            self.is_inferring = False
            self.telemetry["is_inferring"] = False
            self.telemetry["status"] = "ONLINE"

        latency_ms = int((time.perf_counter() - t0) * 1000)
        self.telemetry["last_latency_ms"] = latency_ms
        self.telemetry["total_inferences"] += 1
        self.telemetry["total_tokens"] += prompt_tokens + completion_tokens
        if latency_ms > 0 and completion_tokens > 0:
            self.telemetry["tokens_per_sec"] = round(
                completion_tokens / (latency_ms / 1000.0), 1
            )

        assistant_msg = {
            "id": reply_id,
            "role": "assistant",
            "content": accumulated.strip(),
            "ts": time.time(),
            "tokens": completion_tokens,
            "latency_ms": latency_ms,
            "model": settings.spark_model,
        }
        self.chat_history.append(assistant_msg)

        await self._broadcast(
            {
                "type": "spark_chat_stream",
                "message_id": reply_id,
                "status": "COMPLETED",
                "content": accumulated.strip(),
                "message": assistant_msg,
            }
        )
        return assistant_msg


spark_service = DGXSparkService()
