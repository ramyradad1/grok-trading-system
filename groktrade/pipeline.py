"""Dredd0x hedge-fund pipeline folded into the 7-agent desk. One NO kills the idea."""
from __future__ import annotations

import time
from typing import Any

from groktrade import config, judge


def asset_class_of(symbol: str, hl_perps: dict | None = None) -> str:
    base = symbol.split("/")[0].upper()
    if base in {"SPY", "QQQ", "NVDA", "TSLA", "AAPL"}:
        return "stocks"
    if base in {"GOLD", "XAU"}:
        return "gold"
    if hl_perps and base in hl_perps:
        return (hl_perps[base] or {}).get("asset_class") or "crypto"
    return "crypto"


def analyst_note(symbol: str, vote: dict, regime: str, asset_class: str) -> dict:
    """Separate analysts per asset class (ai-hedge-fund style ideas, deterministic)."""
    side = vote.get("side") or "flat"
    strength = float(vote.get("strength") or 0)
    thesis = {
        "crypto": "On-chain/spot momentum and regime filter",
        "stocks": "Equity beta / session brief only — paper signals, no stock execution",
        "gold": "Macro hedge / HL gold perp if listed — paper or HL testnet only",
    }.get(asset_class, "generic")
    return {
        "role": "ANALYST",
        "asset_class": asset_class,
        "symbol": symbol,
        "side": side,
        "strength": strength,
        "regime": regime,
        "thesis": thesis,
        "passed": side in {"buy", "short"} and strength >= 0.35,
    }


def guard_ev(candidate: dict, funding_rate: float = 0.0) -> dict:
    """GUARD — pass only if expected value after fees and funding is positive."""
    strength = float(candidate.get("strength") or 0)
    stop_pct = float(candidate.get("stop_pct") or (config.ATR_STOP_MULT * 0.01))
    take_pct = float(candidate.get("take_pct") or (config.ATR_TAKE_MULT * 0.01))
    # Crude EV: p_win * take - (1-p_win)*stop - fees - funding
    p_win = min(0.72, max(0.35, 0.45 + (strength - 0.5) * 0.4))
    fee = 2 * config.PAPER_FEE + 2 * config.PAPER_SLIPPAGE
    # funding: shorts pay when funding > 0 (longs crowded); apply one period cost proxy
    side = candidate.get("side")
    fund_cost = abs(funding_rate) * (1 if (side == "buy" and funding_rate > 0) or (side == "short" and funding_rate < 0) else -0.5)
    ev = p_win * take_pct - (1 - p_win) * stop_pct - fee - max(0.0, fund_cost)
    return {
        "role": "GUARD",
        "passed": ev > 0,
        "expected_value": round(ev, 6),
        "p_win": round(p_win, 3),
        "fee_drag": fee,
        "funding_rate": funding_rate,
        "fund_cost": round(fund_cost, 6),
        "reason": "EV>0 after fees/funding" if ev > 0 else "EV<=0 after fees/funding",
    }


def run_pipeline(
    *,
    symbol: str,
    vote: dict,
    regime: str,
    finder: str,
    funding_rate: float = 0.0,
    stop_pct: float | None = None,
    take_pct: float | None = None,
    hl_perps: dict | None = None,
) -> dict:
    """BOSS enforces every step. One NO anywhere kills the idea."""
    steps: list[dict[str, Any]] = []
    asset_class = asset_class_of(symbol, hl_perps)
    analyst = analyst_note(symbol, vote, regime, asset_class)
    steps.append(analyst)
    if not analyst["passed"]:
        return _kill(steps, "ANALYST", "no actionable signal")

    cand = {
        "symbol": symbol,
        "side": vote.get("side"),
        "strength": vote.get("strength"),
        "regime": regime,
        "rsi": vote.get("rsi"),
        "finder": finder,
        "stop_pct": stop_pct if stop_pct is not None else (config.BREAKOUT15["stop_pct"] if finder == "breakout15" else None),
        "take_pct": take_pct if take_pct is not None else (config.BREAKOUT15["take_pct"] if finder == "breakout15" else None),
        "asset_class": asset_class,
    }
    if cand["stop_pct"] is None:
        cand["stop_pct"] = 0.01 * config.ATR_STOP_MULT
        cand["take_pct"] = 0.01 * config.ATR_TAKE_MULT

    guard = guard_ev(cand, funding_rate)
    cand["expected_value"] = guard["expected_value"]
    steps.append(guard)
    if not guard["passed"]:
        return _kill(steps, "GUARD", guard["reason"], cand)

    debate = judge.debate(cand)
    steps.append({"role": "JUDGE", "passed": debate["approved"], "transcript": debate["transcript"], "mode": debate.get("mode")})
    if not debate["approved"]:
        return _kill(steps, "JUDGE", debate.get("reason") or "rejected", cand, debate=debate)

    # BANKER / SNIPER / SCRIBE / BOSS markers — sizing and execution happen in engine/risk
    steps.append({"role": "BANKER", "passed": True, "note": "size = risk / stop distance; Risk Officer hard limits apply"})
    steps.append({"role": "SNIPER", "passed": True, "note": "only SNIPER/06 EXECUTE may place orders"})
    steps.append({"role": "SCRIBE", "passed": True, "note": "journal + debate transcript required"})
    steps.append({"role": "BOSS", "passed": True, "note": "all prior steps passed; no skip allowed"})

    return {
        "ok": True,
        "killed": False,
        "steps": steps,
        "candidate": cand,
        "debate": debate,
        "asset_class": asset_class,
        "ts": int(time.time() * 1000),
    }


def _kill(steps, by: str, reason: str, cand: dict | None = None, debate: dict | None = None) -> dict:
    steps.append({"role": "BOSS", "passed": False, "killed_by": by, "reason": reason})
    return {
        "ok": False,
        "killed": True,
        "killed_by": by,
        "reason": reason,
        "steps": steps,
        "candidate": cand,
        "debate": debate,
        "ts": int(time.time() * 1000),
    }
