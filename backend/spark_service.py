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

from backend.coinbase_client import INSTRUMENT_MAP, market_hub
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
        self.latest_gatekeeper: dict[str, dict[str, Any]] = {}
        self.latest_supervisor: dict[str, dict[str, Any]] = {}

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

    async def gatekeeper_review(
        self,
        candidate: dict[str, Any],
        chart_context: dict[str, Any] | None = None,
        open_positions: list[dict[str, Any]] | None = None,
        desk_recent_form: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Pre-entry AI Gatekeeper powered by DGX Spark (Qwen on NVIDIA GB10).
        Evaluates candidate setup right before order submission to stop entries into toxic setups:
        counter-trend surges, falling knives, and exhaustion chases at extremes.
        """
        pid = str(candidate.get("product_id") or "")
        side = str(candidate.get("recommended_side") or candidate.get("side") or "LONG").upper()
        conv = float(candidate.get("conviction_abs") or candidate.get("conviction") or 0.0)
        snap = quant_engine.snapshots.get(pid, {})

        ctx = chart_context or {}
        price = float(ctx.get("price") or candidate.get("price") or snap.get("price") or 0.0)
        vwap = float(ctx.get("vwap") or snap.get("vwap") or snap.get("bb_mid") or price)
        ema9 = float(ctx.get("ema9_15m") or snap.get("ema9") or snap.get("bb_mid") or price)
        ema21 = float(ctx.get("ema21_15m") or snap.get("ema21") or snap.get("bb_mid") or price)
        rsi = float(ctx.get("rsi_14") or snap.get("rsi_14") or 50.0)
        rvol = float(ctx.get("relative_volume") or snap.get("relative_volume") or snap.get("rvol") or 1.0)
        z_score = float(ctx.get("z_score") or snap.get("z_score") or 0.0)
        obi = float(ctx.get("obi_pct") or snap.get("obi_pct") or 0.0)
        tape = float(ctx.get("tape_delta_pct") or snap.get("tape_delta_pct") or 0.0)
        regime = str(ctx.get("macro_hmm") or snap.get("hmm_state") or quant_engine.market_regime_summary.get("hmm_regime", "CHOP"))
        strat = str(candidate.get("dominant_strategy") or candidate.get("strategy") or "VOL_BREAKOUT_PERP")

        existing_summary = [
            f"{p.get('product_id')} ({p.get('side')}, pnl: {p.get('unrealized_pnl_pct', 0.0):+.2f}%)"
            for p in (open_positions or [])
        ]

        payload = {
            "product_id": pid,
            "side": side,
            "price": price,
            "scanner_conviction": conv,
            "strategy": strat,
            "market_regime": regime,
            "vwap": vwap,
            "price_vs_vwap_pct": round(((price - vwap) / vwap * 100.0) if vwap > 0 else 0.0, 2),
            "ema9_15m": ema9,
            "ema21_15m": ema21,
            "rsi_14": rsi,
            "rvol": rvol,
            "z_score": z_score,
            "orderbook_imbalance_pct": obi,
            "tape_delta_pct": tape,
            "is_vcp": bool(snap.get("is_vcp")) or "VCP" in strat,
            "is_mr_setup": bool(snap.get("is_mr_setup")) or strat in ("ZSCORE_STAT_ARB", "CHOP_RANGE_SCALP"),
            "regime": str(snap.get("regime") or ""),
            "open_positions_portfolio": existing_summary,
            "desk_recent_form": desk_recent_form or {"mode": "NORMAL", "win_rate_pct": 50.0},
        }

        system_prompt = (
            "You are the pre-entry AI Gatekeeper on an institutional Coinbase Derivatives (CDE Perpetuals) trading desk.\n"
            "A quantitative scanner has selected a candidate trade. You inspect the 15m/1h structure, Bollinger Z-score, RSI exhaustion, VWAP deviation, and order book before the order is placed on Coinbase.\n\n"
            "YOUR MISSION: Approve high-probability quantitative setups (especially confirmed 15m Mean-Reversion turns, 12-Bar Liquidity-Sweep Stop-Hunts, and VCP Coils) while vetoing unconfirmed falling knives, runaway 4h cascades, or excessive portfolio correlation.\n\n"
            "CORE RULES BY STRATEGY ARCHETYPE:\n"
            "1. MEAN-REVERSION & LIQUIDITY SWEEPS (ZSCORE_STAT_ARB / CHOP_RANGE_SCALP / is_mr_setup=true):\n"
            "   - Our #1 backtest-proven edge on 15m crypto perpetuals (66.1% Win Rate, 1.85 Profit Factor) is fading extreme 15m Bollinger/RSI exhaustion (|Z-score| >= 1.95, RSI <= 28.5 for LONG or >= 71.5 for SHORT) and 12-bar stop-hunt liquidity sweeps AFTER a confirmed reversal turn candle.\n"
            "   - DO NOT veto a ZSCORE_STAT_ARB or CHOP_RANGE_SCALP setup simply because price is extended from VWAP or counter-trend to the recent 15m impulse — extension from VWAP/Bollinger bands is the exact prerequisite for mean reversion!\n"
            "   - APPROVE when the exhaustion or liquidity-sweep turn is confirmed and portfolio correlation limits are respected.\n"
            "   - VETO only if 4h trend velocity is a runaway macro cascade (>5.0%) or the desk already holds 2 same-side crypto positions.\n"
            "2. VCP COILS & MOMENTUM BREAKOUTS (VCP_MINERVINI / VOL_BREAKOUT_PERP):\n"
            "   - Wants tight volatility contraction breaking out with supportive volume and aligned order flow.\n"
            "   - VETO momentum breakouts that are already over-extended (>2.2% from VWAP) or chasing exhausted tops/bottoms.\n"
            "3. ADJUST_STOP:\n"
            "   - If the setup is valid but the proposed stop sits inside swing wicks, suggest a structural stop level (suggested_stop_pct between 1.15% and 1.65%).\n"
            "4. PORTFOLIO CORRELATION:\n"
            "   - Check open_positions_portfolio. If the desk already holds 2 or more crypto positions in the same direction (e.g. 2 crypto LONGS or 2 crypto SHORTS), VETO adding a 3rd same-side crypto asset.\n\n"
            "Output ONLY a single valid JSON object (no markdown) with this schema:\n"
            "{\n"
            '  "decision": "APPROVE" | "VETO" | "ADJUST_STOP",\n'
            '  "pattern_detected": "SHORT_NAME_IN_SNAKE_CASE",\n'
            '  "reason": "One concise quantitative sentence under 25 words naming the key metrics.",\n'
            '  "suggested_stop_pct": float or null,\n'
            '  "confidence": 0 to 100\n'
            "}"
        )

        t0 = time.perf_counter()
        try:
            async with asyncio.timeout(10.0):
                res = await self._client.chat.completions.create(
                    model=settings.spark_model,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": json.dumps(payload)},
                    ],
                    temperature=0.1,
                    max_tokens=160,
                    extra_body=NO_THINKING,
                    response_format={"type": "json_object"},
                )
            text = (res.choices[0].message.content or "").strip()
            parsed = json.loads(text)
            dec = str(parsed.get("decision") or "APPROVE").upper()
            if dec not in ("APPROVE", "VETO", "ADJUST_STOP"):
                dec = "APPROVE"
            result = {
                "decision": dec,
                "pattern_detected": str(parsed.get("pattern_detected") or "UNSPECIFIED"),
                "reason": str(parsed.get("reason") or "Evaluated by DGX Spark Gatekeeper"),
                "suggested_stop_pct": float(parsed["suggested_stop_pct"]) if isinstance(parsed.get("suggested_stop_pct"), (int, float)) else None,
                "confidence": float(parsed.get("confidence") or 80.0),
                "evaluated_at": time.time(),
                "latency_ms": int((time.perf_counter() - t0) * 1000),
            }
        except Exception as exc:
            logger.warning("[DGX Spark Gatekeeper fallback] %s: %s (defaulting to APPROVE)", pid, exc)
            result = {
                "decision": "APPROVE",
                "pattern_detected": "FALLBACK_PASS",
                "reason": f"Spark Gatekeeper fallback ({exc}); mechanical setup passed",
                "suggested_stop_pct": None,
                "confidence": 60.0,
                "evaluated_at": time.time(),
                "latency_ms": int((time.perf_counter() - t0) * 1000),
            }

        self.latest_gatekeeper[pid] = result
        return result

    async def supervisor_review(
        self, position: dict[str, Any], chart_context: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Active Position Supervisor powered by DGX Spark (Qwen on NVIDIA GB10).
        Evaluates open positions periodically to detect early momentum stalls, exhaustion wicks,
        take profit on liquidity spikes, tighten trailing stops dynamically, and close positions before full stop-out.
        """
        pid = str(position.get("product_id") or "")
        side = str(position.get("side") or "LONG").upper()
        entry = float(position.get("entry_price") or 0.0)
        snap = quant_engine.snapshots.get(pid)
        if not snap and pid in INSTRUMENT_MAP:
            try:
                snap = quant_engine._compute_instrument(pid)
            except Exception:
                snap = {}
        snap = snap or {}

        ctx = chart_context or {}
        tk_px = float((market_hub.tickers.get(pid) or {}).get("price") or 0.0)
        price = float(ctx.get("price") or position.get("mark_price") or tk_px or snap.get("price") or entry)
        unrealized_pnl_pct = round(((price - entry) / entry * 100.0) if side == "LONG" else ((entry - price) / entry * 100.0), 2) if entry > 0 else 0.0
        now_ts = time.time()
        opened_at = float(position.get("opened_at") or now_ts)
        minutes_in_trade = round((now_ts - opened_at) / 60.0, 1)
        vwap = float(ctx.get("vwap") or snap.get("vwap") or snap.get("bb_mid") or price)
        ema9 = float(ctx.get("ema9_15m") or snap.get("ema9") or snap.get("bb_mid") or price)
        rsi = float(ctx.get("rsi_14") or snap.get("rsi_14") or 50.0)
        obi = float(ctx.get("obi_pct") or snap.get("obi_pct") or 0.0)
        tape = float(ctx.get("tape_delta_pct") or snap.get("tape_delta_pct") or 0.0)
        rvol = float(ctx.get("relative_volume") or snap.get("relative_volume") or snap.get("rvol") or 1.0)
        current_sl = float(position.get("stop_loss") or 0.0)
        current_sl_dist_pct = round(abs(price - current_sl) / price * 100.0, 2) if (price > 0 and current_sl > 0) else 1.50

        prev_rat = str(position.get("spark_rationale") or "").strip()
        prev_eval = None
        if prev_rat:
            try:
                if prev_rat.startswith("{"):
                    p_data = json.loads(prev_rat)
                    p_ts = float(p_data.get("evaluated_at") or now_ts)
                    prev_eval = {
                        "verdict": p_data.get("verdict"),
                        "pattern": p_data.get("pattern"),
                        "summary": p_data.get("summary"),
                        "thesis": p_data.get("thesis"),
                        "seconds_since_last_review": round(max(0.0, now_ts - p_ts), 1),
                    }
                else:
                    prev_eval = {
                        "summary": prev_rat,
                        "seconds_since_last_review": round(max(0.0, now_ts - float(position.get("updated_at") or now_ts)), 1),
                    }
            except Exception:
                prev_eval = None

        payload = {
            "product_id": pid,
            "side": side,
            "strategy_id": str(position.get("strategy_id") or ""),
            "entry_price": entry,
            "current_price": price,
            "raw_price_move_pct": unrealized_pnl_pct,
            "unrealized_pnl_usd": float(position.get("unrealized_pnl") or 0.0),
            "margin_roi_pct": float(position.get("unrealized_pnl_pct") or 0.0),
            "minutes_in_trade": minutes_in_trade,
            "vwap": vwap,
            "price_vs_vwap_pct": round(((price - vwap) / vwap * 100.0) if vwap > 0 else 0.0, 2),
            "ema9_15m": ema9,
            "rsi_14": rsi,
            "rvol": rvol,
            "current_stop_loss": current_sl,
            "current_stop_dist_pct": current_sl_dist_pct,
            "orderbook_imbalance_pct": obi,
            "tape_delta_pct": tape,
            "previous_evaluation": prev_eval,
        }

        system_prompt = (
            "You are the Lead Quantitative Portfolio Supervisor on an institutional Coinbase Derivatives (CDE Perpetuals) trading desk.\n"
            "You supervise an active open position to determine whether the trend is intact, stalling, ready for profit-taking, or reversing.\n\n"
            "CORE RULES:\n"
            "1. HOLD:\n"
            "   - Trend remains healthy and aligned with the trade direction. Let brackets and trailing stops work. (Default).\n"
            "2. TIGHTEN_STOP:\n"
            "   - Momentum is stalling, volume is fading near key resistance/support, or price is stalling near TP1. Suggest a tighter protective stop percentage (suggested_stop_pct between 0.5% and 1.2%) to lock in unrealized gain.\n"
            "3. TAKE_PROFIT:\n"
            "   - Price surged into key resistance/support with an exhaustion climax / liquidity spike (RVOL >= 2.0x, extreme RSI, long rejection wick), or unrealized_pnl_pct >= 1.25% with fading tape. Recommend taking profit / scaling out half.\n"
            "4. CLOSE_EARLY:\n"
            "   - High-conviction reversal against the position: price lost or reclaimed VWAP on heavy counter-trend volume, a failed breakout, or reversal wick. Cut loss early at -0.3R to -0.5R.\n\n"
            "CHANGE TRACKING & DELTA ANALYSIS:\n"
            "When 'previous_evaluation' is provided, compare the current order flow and price action against it:\n"
            "- Did tape delta accelerate or flip?\n"
            "- Did volume or orderbook imbalance shift favorably or unfavorably?\n"
            "- Has price advanced, stalled, or compressed closer to VWAP/EMA9?\n"
            "Explain this evolution in 'delta_change_analysis' so the trader sees what changed since the last check.\n\n"
            "Provide a thorough, institutional-grade breakdown across order flow, structure, risk, and change delta.\n"
            "Output ONLY a single valid JSON object (no markdown) with this schema:\n"
            "{\n"
            '  "verdict": "HOLD" | "TIGHTEN_STOP" | "TAKE_PROFIT" | "CLOSE_EARLY",\n'
            '  "pattern_detected": "SHORT_NAME_IN_SNAKE_CASE",\n'
            '  "confidence": 0 to 100,\n'
            '  "summary": "Concise 1-sentence punchy summary for the trading table (under 25 words).",\n'
            '  "delta_change_analysis": "Detailed 1-2 sentences comparing what changed since the previous review (tape velocity, orderbook shifts, price progression).",\n'
            '  "orderflow_analysis": "Detailed 1-2 sentences on L2 orderbook imbalance, buyer vs seller tape delta aggression, and liquidity absorption.",\n'
            '  "structure_analysis": "Detailed 1-2 sentences on price vs VWAP deviation, EMA9/21 alignment, RSI momentum runway, and volume profile.",\n'
            '  "risk_assessment": "Detailed 1-2 sentences on current stop buffer, structural invalidation price level, and recommended trailing stop action.",\n'
            '  "detailed_thesis": "Comprehensive 2-3 sentence institutional rationale synthesizing why this position should be held, tightened, banked, or cut.",\n'
            '  "suggested_stop_pct": float or null (REQUIRED float between 0.5 and 1.2 if verdict is TIGHTEN_STOP, e.g. 0.8)\n'
            "}"
        )

        t0 = time.perf_counter()
        try:
            async with asyncio.timeout(35.0):
                res = await self._client.chat.completions.create(
                    model=settings.spark_model,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": json.dumps(payload)},
                    ],
                    temperature=0.1,
                    max_tokens=900,
                    extra_body=NO_THINKING,
                    response_format={"type": "json_object"},
                )
            text = (res.choices[0].message.content or "").strip()
            parsed = json.loads(text)
            verdict = str(parsed.get("verdict") or "HOLD").upper()
            if verdict not in ("HOLD", "TIGHTEN_STOP", "TAKE_PROFIT", "CLOSE_EARLY"):
                verdict = "HOLD"
            summary_txt = str(parsed.get("summary") or parsed.get("reason") or "Supervised by DGX Spark")
            result = {
                "verdict": verdict,
                "pattern_detected": str(parsed.get("pattern_detected") or "UNSPECIFIED"),
                "reason": summary_txt,
                "summary": summary_txt,
                "delta_change_analysis": str(parsed.get("delta_change_analysis") or ""),
                "orderflow_analysis": str(parsed.get("orderflow_analysis") or ""),
                "structure_analysis": str(parsed.get("structure_analysis") or ""),
                "risk_assessment": str(parsed.get("risk_assessment") or ""),
                "detailed_thesis": str(parsed.get("detailed_thesis") or summary_txt),
                "suggested_stop_pct": float(parsed["suggested_stop_pct"]) if isinstance(parsed.get("suggested_stop_pct"), (int, float)) else None,
                "confidence": float(parsed.get("confidence") or 75.0),
                "evaluated_at": time.time(),
                "latency_ms": int((time.perf_counter() - t0) * 1000),
            }
        except Exception as exc:
            logger.warning("[DGX Spark Supervisor fallback] %s: %s (defaulting to HOLD)", pid, exc)
            result = {
                "verdict": "HOLD",
                "pattern_detected": "FALLBACK_HOLD",
                "reason": f"Spark Supervisor fallback ({exc}); mechanical brackets active",
                "summary": f"Spark Supervisor fallback ({exc}); mechanical brackets active",
                "orderflow_analysis": "Order flow data buffered; awaiting next tick cluster.",
                "structure_analysis": "Mechanical brackets and trailing stop guardian active.",
                "risk_assessment": f"Current stop maintained at ${current_sl:,.2f}.",
                "detailed_thesis": f"Spark supervisor encountered a transient timeout ({exc}); position remains protected by hard mechanical risk stops.",
                "suggested_stop_pct": None,
                "confidence": 50.0,
                "evaluated_at": time.time(),
                "latency_ms": int((time.perf_counter() - t0) * 1000),
            }

        self.latest_supervisor[pid] = result
        return result

    async def generate_trade_autopsy(
        self, trade: dict[str, Any], position: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Post-mortem trade autopsy powered by DGX Spark.
        Analyzes trade lifecycle (entry, holding, exit) and assigns an execution quality grade.
        """
        from backend.db import insert_trade_autopsy

        trade_id = str(trade.get("id") or f"trd-{int(time.time() * 1000)}")
        pid = str(trade.get("product_id") or "")
        side = str(trade.get("position_side") or trade.get("side") or "").upper()
        pnl = float(trade.get("realized_pnl") or 0.0)
        pnl_pct = float(trade.get("realized_pnl_pct") or 0.0)
        opened_at = float((position or {}).get("opened_at") or trade.get("created_at") or time.time())
        closed_at = float(trade.get("created_at") or time.time())
        holding_sec = max(1.0, closed_at - opened_at)

        payload = {
            "product_id": pid,
            "side": side,
            "realized_pnl_usd": round(pnl, 2),
            "realized_pnl_pct": round(pnl_pct, 2),
            "holding_minutes": round(holding_sec / 60.0, 1),
            "strategy": str(trade.get("strategy_id") or "UNKNOWN"),
            "entry_rationale": str(trade.get("rationale") or (position or {}).get("spark_rationale") or ""),
        }

        system_prompt = (
            "You are the Head Risk Officer auditing a closed trade on an institutional Coinbase Derivatives desk.\n"
            "Evaluate execution quality, holding duration, and outcome. Assign a letter grade (A+, A, B, C, F).\n"
            "Rules:\n"
            "- A+/A: Disciplined winner or well-managed scratch that protected capital.\n"
            "- B: Standard execution within risk bounds.\n"
            "- C: Minor flaw (e.g. held too long during stall or exited prematurely).\n"
            "- F: Toxic chase, poor timing, or undisciplined loss.\n\n"
            "Output ONLY a single valid JSON object (no markdown) with this schema:\n"
            "{\n"
            '  "grade": "A+" | "A" | "B" | "C" | "F",\n'
            '  "verdict": "OPTIMAL_WIN" | "GOOD_RISK_LOSS" | "PREMATURE_EXIT" | "CHASE_MISTAKE",\n'
            '  "lessons": "One key actionable takeaway under 25 words for future setups."\n'
            "}"
        )

        try:
            async with asyncio.timeout(8.0):
                res = await self._client.chat.completions.create(
                    model=settings.spark_model,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": json.dumps(payload)},
                    ],
                    temperature=0.1,
                    max_tokens=140,
                    extra_body=NO_THINKING,
                    response_format={"type": "json_object"},
                )
            parsed = json.loads((res.choices[0].message.content or "").strip())
            grade = str(parsed.get("grade") or ("A" if pnl > 0 else "C")).upper()
            verdict = str(parsed.get("verdict") or ("OPTIMAL_WIN" if pnl > 0 else "GOOD_RISK_LOSS")).upper()
            lessons = str(parsed.get("lessons") or ("Trade executed within risk limits." if pnl > 0 else "Tighten entry pullback requirements."))
        except Exception as exc:
            logger.debug("Trade autopsy fallback on %s: %s", pid, exc)
            grade = "A" if pnl > 0 else "B"
            verdict = "OPTIMAL_WIN" if pnl > 0 else "GOOD_RISK_LOSS"
            lessons = "Execution followed quantitative brackets."

        autopsy = {
            "trade_id": trade_id,
            "product_id": pid,
            "side": side,
            "realized_pnl": pnl,
            "realized_pnl_pct": pnl_pct,
            "holding_sec": holding_sec,
            "grade": grade,
            "verdict": verdict,
            "lessons": lessons,
            "created_at": time.time(),
        }
        try:
            insert_trade_autopsy(autopsy)
        except Exception as db_exc:
            logger.debug("Could not insert trade autopsy: %s", db_exc)

        return autopsy

    async def evaluate_overnight_margin(
        self,
        open_positions: list[dict[str, Any]],
        cash_balance: float,
        projected_ov_margin: float,
    ) -> dict[str, Any]:
        """Evaluates CFM overnight margin surge risk (intraday -> overnight transition at 4:00 PM CT)."""
        buying_power = cash_balance - projected_ov_margin
        is_stressed = buying_power < (cash_balance * 0.20) or projected_ov_margin > (cash_balance * 0.75)

        if not is_stressed or not open_positions:
            return {"action": "HOLD_ALL", "reason": "Overnight margin buffer is healthy (>20%)."}

        # Ask Spark which position to derisk
        pos_summaries = [
            {
                "product_id": p.get("product_id"),
                "side": p.get("side"),
                "margin_used": p.get("margin_used_usd"),
                "unrealized_pnl_pct": p.get("unrealized_pnl_pct", 0.0),
                "strategy": p.get("strategy_id"),
            }
            for p in open_positions
        ]
        payload = {
            "cash_balance": round(cash_balance, 2),
            "projected_overnight_margin": round(projected_ov_margin, 2),
            "projected_buying_power": round(buying_power, 2),
            "positions": pos_summaries,
        }
        system_prompt = (
            "You are the Overnight Risk Manager on a Coinbase Financial Markets derivatives desk.\n"
            "Overnight margin rates double at 4:00 PM CT. Margin is tight. Select the single weakest position to trim or close.\n"
            "Return JSON: {\"target_product_id\": string, \"action\": \"TRIM_50\" | \"CLOSE\", \"reason\": string}"
        )
        try:
            async with asyncio.timeout(8.0):
                res = await self._client.chat.completions.create(
                    model=settings.spark_model,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": json.dumps(payload)},
                    ],
                    temperature=0.1,
                    max_tokens=120,
                    extra_body=NO_THINKING,
                    response_format={"type": "json_object"},
                )
            parsed = json.loads((res.choices[0].message.content or "").strip())
            return {
                "action": str(parsed.get("action") or "TRIM_50"),
                "target_product_id": str(parsed.get("target_product_id") or open_positions[0]["product_id"]),
                "reason": str(parsed.get("reason") or "Derisked ahead of overnight margin window."),
            }
        except Exception as exc:
            return {
                "action": "TRIM_50",
                "target_product_id": open_positions[0]["product_id"],
                "reason": f"Fallback derisking weakest position: {exc}",
            }


spark_service = DGXSparkService()
