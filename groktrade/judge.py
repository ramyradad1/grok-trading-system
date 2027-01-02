"""JUDGE — bull vs bear debate before approval (TradingAgents-style). One NO kills the idea."""
from __future__ import annotations

import json
import time
import urllib.request

from groktrade import config


def _llm_debate(candidate: dict) -> dict | None:
    provider, key = config.llm_key()
    if not key:
        return None
    prompt = (
        "You are a trading JUDGE. Run a short BULL vs BEAR debate on this candidate trade. "
        "Reply JSON only: {\"bull\": \"...\", \"bear\": \"...\", \"verdict\": \"approve\"|\"reject\", \"reason\": \"...\"}. "
        "Prefer reject when edge is unclear after fees.\n\nCANDIDATE:\n"
        + json.dumps(candidate, default=str)[:3000]
    )
    try:
        if provider == "xai":
            url = "https://api.x.ai/v1/chat/completions"
            model = "grok-2-latest"
        else:
            url = "https://api.openai.com/v1/chat/completions"
            model = "gpt-4o-mini"
        body = json.dumps({
            "model": model,
            "messages": [
                {"role": "system", "content": "Return strict JSON only."},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.2,
        }).encode("utf-8")
        req = urllib.request.Request(
            url, data=body,
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=25) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        text = data["choices"][0]["message"]["content"]
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            parsed = json.loads(text[start : end + 1])
            parsed["mode"] = "llm"
            parsed["provider"] = provider
            return parsed
    except Exception as exc:
        return {"mode": "llm_error", "verdict": "reject", "reason": f"llm failed: {type(exc).__name__}", "bull": "", "bear": str(exc)}
    return None


def _rule_debate(candidate: dict) -> dict:
    """Rule-based bull/bear when no LLM key — explicitly disclosed."""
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
    # Finder never approves: judge is separate. Default reject on any bear point or non-positive EV.
    reject = (ev <= 0) or (len(bear_bits) > len(bull_bits)) or strength < 0.4
    return {
        "mode": "rule_based",
        "note": "No LLM key — rule-based bull/bear debate (TradingAgents pattern, degraded brain)",
        "bull": "; ".join(bull_bits) or "No strong bull case",
        "bear": "; ".join(bear_bits) or "No strong bear case",
        "verdict": "reject" if reject else "approve",
        "reason": "bear case wins or EV<=0" if reject else "bull case clears costs",
    }


def debate(candidate: dict) -> dict:
    """Returns transcript + verdict. Reject is final for this idea."""
    result = _llm_debate(candidate) or _rule_debate(candidate)
    result["ts"] = int(time.time() * 1000)
    result["role"] = "JUDGE"
    result["symbol"] = candidate.get("symbol")
    result["side"] = candidate.get("side")
    result["finder"] = candidate.get("finder")  # agent that found it — never self-approves
    result["approved"] = str(result.get("verdict", "")).lower() == "approve"
    result["transcript"] = (
        f"BULL: {result.get('bull', '')}\nBEAR: {result.get('bear', '')}\n"
        f"VERDICT: {result.get('verdict')} — {result.get('reason', '')}"
        + (f"\n[{result.get('note')}]" if result.get("note") else "")
    )
    return result
