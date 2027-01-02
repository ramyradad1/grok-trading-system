"""JUDGE — bull vs bear debate before approval (TradingAgents-style). One NO kills the idea."""
from __future__ import annotations

import json
import time

from groktrade import llm


def _safe_candidate(candidate: dict) -> dict:
    """Strip balances/keys before any LLM call. AI cannot change risk or place orders."""
    allow = {
        "symbol", "side", "strength", "regime", "rsi", "finder", "expected_value",
        "stop_pct", "take_pct", "asset_class", "adx", "atr",
    }
    return {k: candidate.get(k) for k in allow if k in candidate}


def _llm_debate(candidate: dict) -> dict | None:
    safe = _safe_candidate(candidate)
    prompt = (
        "You are a trading JUDGE. Run a short BULL vs BEAR debate on this candidate trade. "
        "Reply JSON only: {\"bull\": \"...\", \"bear\": \"...\", \"verdict\": \"approve\"|\"reject\", \"reason\": \"...\"}. "
        "Prefer reject when edge is unclear after fees. "
        "You cannot approve risk-limit changes or place orders.\n\nCANDIDATE:\n"
        + json.dumps(safe, default=str)[:2500]
    )
    result = llm.chat(
        [
            {"role": "system", "content": "Return strict JSON only. Never request keys or balances."},
            {"role": "user", "content": prompt},
        ],
        fast=False,  # opus-class for debate
        temperature=0.2,
        max_tokens=350,
        purpose="judge_debate",
    )
    if not result.get("ok"):
        if result.get("error"):
            return {
                "mode": "llm_error",
                "verdict": "reject",
                "reason": f"llm fallback: {result.get('error')}",
                "bull": "",
                "bear": result.get("quota") or result.get("error") or "",
                "quota": result.get("quota") or "",
            }
        return None
    text = result.get("text") or ""
    start, end = text.find("{"), text.rfind("}")
    if start >= 0 and end > start:
        try:
            parsed = json.loads(text[start : end + 1])
            parsed["mode"] = "llm"
            parsed["provider"] = "compatible"
            parsed["model"] = result.get("model")
            parsed["protocol"] = result.get("protocol")
            return parsed
        except Exception:
            pass
    return {
        "mode": "llm_parse_error",
        "verdict": "reject",
        "reason": "could not parse debate JSON",
        "bull": "",
        "bear": text[:240],
    }


def _rule_debate(candidate: dict) -> dict:
    """Rule-based bull/bear when no LLM key / quota — explicitly disclosed."""
    side = candidate.get("side") or "buy"
    strength = float(candidate.get("strength") or 0)
    regime = candidate.get("regime") or ""
    ev = float(candidate.get("expected_value") or 0)
    rsi = candidate.get("rsi")
    bull_bits = []
    bear_bits = []
    if strength >= 0.55:
        bull_bits.append(f"signal strength {strength:.2f}")
    else:
        bear_bits.append(f"weak strength {strength:.2f}")
    if regime in {"TREND", "HIGH_VOL"} and side in {"buy", "short"}:
        bull_bits.append(f"regime {regime} supports directional trade")
    if regime == "RANGE" and side in {"buy", "short"}:
        bear_bits.append("range regime — breakout risk of fakeout")
    if ev > 0:
        bull_bits.append(f"GUARD EV after fees/funding +{ev:.5f}")
    else:
        bear_bits.append(f"EV after costs not positive ({ev:.5f})")
    if rsi is not None:
        if side == "buy" and rsi > 72:
            bear_bits.append(f"RSI {rsi} overbought for long")
        if side == "short" and rsi < 28:
            bear_bits.append(f"RSI {rsi} oversold for short")
        if side == "buy" and 40 <= rsi <= 65:
            bull_bits.append(f"RSI {rsi} not extreme")
    reject = (ev <= 0) or (len(bear_bits) > len(bull_bits)) or strength < 0.4
    st = llm.status()
    note = "No LLM key — rule-based bull/bear debate (TradingAgents pattern)"
    if st.get("quota"):
        note = f"LLM quota/rate-limit — rule-based debate ({st['quota']})"
    elif st.get("error") and st.get("has_key"):
        note = f"LLM error — rule-based debate ({st['error'][:120]})"
    return {
        "mode": "rule_based",
        "note": note,
        "bull": "; ".join(bull_bits) or "No strong bull case",
        "bear": "; ".join(bear_bits) or "No strong bear case",
        "verdict": "reject" if reject else "approve",
        "reason": "bear case wins or EV<=0" if reject else "bull case clears costs",
        "quota": st.get("quota") or "",
    }


def debate(candidate: dict) -> dict:
    """Returns transcript + verdict. Reject is final for this idea."""
    result = _llm_debate(candidate)
    if result is None or result.get("mode") == "llm_error":
        # On hard LLM failure with partial payload, still prefer structured rule debate for verdict,
        # but keep the error note visible.
        ruled = _rule_debate(candidate)
        if result and result.get("mode") == "llm_error":
            ruled["note"] = result.get("reason") or ruled.get("note")
            ruled["quota"] = result.get("quota") or ruled.get("quota")
        result = ruled
    result["ts"] = int(time.time() * 1000)
    result["role"] = "JUDGE"
    result["symbol"] = candidate.get("symbol")
    result["side"] = candidate.get("side")
    result["finder"] = candidate.get("finder")
    result["approved"] = str(result.get("verdict", "")).lower() == "approve"
    result["transcript"] = (
        f"BULL: {result.get('bull', '')}\nBEAR: {result.get('bear', '')}\n"
        f"VERDICT: {result.get('verdict')} — {result.get('reason', '')}"
        + (f"\n[{result.get('note')}]" if result.get("note") else "")
    )
    return result
