"""Seven-role trading desk (Source A) + SCOUT/DOUBT/SIZE/EXIT/DIARY pipeline (Source C)."""
from __future__ import annotations

import json
import math
import time
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from groktrade import config, store


def _now_ms() -> int:
    return int(time.time() * 1000)


def _utc() -> datetime:
    return datetime.now(timezone.utc)


def hurst_exponent(closes: list[float], min_lag: int = 2, max_lag: int = 20) -> float:
    """Rescaled-range style Hurst estimate. Scout only — never recommends trades."""
    series = np.asarray(closes, dtype=float)
    series = series[np.isfinite(series)]
    if len(series) < max_lag + 5:
        return 0.5
    lags = range(min_lag, min(max_lag, len(series) // 3))
    tau = []
    lag_x = []
    for lag in lags:
        diffs = series[lag:] - series[:-lag]
        std = np.std(diffs)
        if std <= 0 or not np.isfinite(std):
            continue
        tau.append(np.log(std))
        lag_x.append(np.log(lag))
    if len(tau) < 3:
        return 0.5
    slope = float(np.polyfit(lag_x, tau, 1)[0])
    return float(max(0.0, min(1.0, slope)))


def rsi_last(closes: list[float], period: int = 14) -> float:
    if len(closes) < period + 2:
        return 50.0
    arr = np.asarray(closes, dtype=float)
    delta = np.diff(arr)
    up = np.where(delta > 0, delta, 0.0)
    down = np.where(delta < 0, -delta, 0.0)
    roll_up = pd.Series(up).rolling(period).mean().iloc[-1]
    roll_down = pd.Series(down).rolling(period).mean().iloc[-1]
    if roll_down == 0 or not np.isfinite(roll_down):
        return 100.0 if roll_up > 0 else 50.0
    rs = float(roll_up / roll_down)
    return float(100 - (100 / (1 + rs)))


def volatility_regime(closes: list[float]) -> str:
    if len(closes) < 40:
        return "UNKNOWN"
    arr = np.asarray(closes, dtype=float)
    rets = np.diff(np.log(arr[-80:]))
    vol = float(np.std(rets) * math.sqrt(365 * 24 * 12)) if len(rets) else 0.0
    if vol > 0.85:
        return "HIGH_VOL"
    if vol < 0.35:
        return "LOW_VOL"
    return "MID_VOL"


def trend_label(closes: list[float]) -> str:
    if len(closes) < 30:
        return "FLAT"
    c = np.asarray(closes[-60:], dtype=float)
    ema_fast = pd.Series(c).ewm(span=12).mean().iloc[-1]
    ema_slow = pd.Series(c).ewm(span=26).mean().iloc[-1]
    slope = (c[-1] - c[0]) / c[0] if c[0] else 0
    if ema_fast > ema_slow and slope > 0.01:
        return "UP"
    if ema_fast < ema_slow and slope < -0.01:
        return "DOWN"
    return "FLAT"


def scout_market(candle_map: dict[str, list[list]], equity_map: dict[str, list[list]] | None = None) -> dict:
    """01 MARKET SCOUT — hourly trend, vol regime, Hurst, RSI. Never recommends trades."""
    symbols = {}
    for symbol, rows in candle_map.items():
        closes = [float(r[4]) for r in rows if r and r[4]]
        symbols[symbol] = {
            "trend": trend_label(closes),
            "vol_regime": volatility_regime(closes),
            "hurst": round(hurst_exponent(closes), 3),
            "rsi": round(rsi_last(closes), 2),
            "last": closes[-1] if closes else None,
            "bars": len(closes),
            "kind": "crypto",
        }
    for symbol, rows in (equity_map or {}).items():
        closes = [float(r[4]) for r in rows if r and r[4]]
        symbols[symbol] = {
            "trend": trend_label(closes),
            "vol_regime": volatility_regime(closes),
            "hurst": round(hurst_exponent(closes), 3),
            "rsi": round(rsi_last(closes), 2),
            "last": closes[-1] if closes else None,
            "bars": len(closes),
            "kind": "equity",
            "execution": "signals-only",
        }
    brief = {
        "ts": _now_ms(),
        "role": "01 SCOUT",
        "pipeline": "SCOUT",
        "note": "Market map only — no trade recommendations",
        "symbols": symbols,
    }
    store.meta_set("scout", json.dumps(brief))
    return brief


def deflated_sharpe(sharpe: float, n_obs: int, n_trials: int = 6, skew: float = 0.0, kurt: float = 3.0) -> float:
    """Simple DSR approximation (Bailey & Lopez de Prado style)."""
    if n_obs < 2 or not np.isfinite(sharpe):
        return 0.0
    sr0 = math.sqrt(2 * math.log(max(n_trials, 2))) / math.sqrt(max(n_obs - 1, 1))
    # Non-normal correction factor
    adj = 1 - (skew * sharpe) / 3 + ((kurt - 3) * sharpe * sharpe) / 24
    se = math.sqrt(max(1e-9, (1 - skew * sharpe + ((kurt - 1) / 4.0) * sharpe * sharpe) / max(n_obs - 1, 1)))
    z = (sharpe - sr0 * max(adj, 0.1)) / se if se > 0 else 0.0
    # Map z to [0,1] via normal CDF approximation
    return float(max(0.0, min(1.0, 0.5 * (1 + math.erf(z / math.sqrt(2))))))


def research_gate(agent: str, is_m: dict, oos_m: dict, n_trials: int = 6) -> tuple[bool, list[str]]:
    """02 STRATEGY RESEARCHER — 7 tests. Failures listed; all must pass."""
    fails: list[str] = []
    trades = int(oos_m.get("trades") or 0)
    sharpe_is = float(is_m.get("sharpe") or 0)
    sharpe_oos = float(oos_m.get("sharpe") or 0)
    mdd = abs(float(oos_m.get("max_drawdown") or 0))
    if trades < config.RESEARCH_MIN_TRADES:
        fails.append(f"trades {trades} < {config.RESEARCH_MIN_TRADES}")
    if sharpe_is < config.RESEARCH_MIN_SHARPE_IS:
        fails.append(f"IS sharpe {sharpe_is:.2f}")
    if sharpe_oos < config.RESEARCH_MIN_SHARPE_OOS:
        fails.append(f"OOS sharpe {sharpe_oos:.2f} < {config.RESEARCH_MIN_SHARPE_OOS}")
    if mdd > config.RESEARCH_MAX_DRAWDOWN:
        fails.append(f"drawdown {mdd:.2%} > {config.RESEARCH_MAX_DRAWDOWN:.0%}")
    stability = (sharpe_oos / sharpe_is) if sharpe_is > 0 else (1.0 if sharpe_oos > 0 else 0.0)
    if stability < config.RESEARCH_MIN_WF_STABILITY:
        fails.append(f"WF stability {stability:.2f}")
    dsr = deflated_sharpe(sharpe_oos, max(trades, 2), n_trials=n_trials)
    if dsr < config.RESEARCH_MIN_DSR:
        fails.append(f"DSR {dsr:.2f} < {config.RESEARCH_MIN_DSR}")
    # Profitability after fees already in metrics; require non-negative OOS pnl
    if float(oos_m.get("total_pnl") or 0) < 0:
        fails.append("OOS pnl negative")
    return (len(fails) == 0), fails


def validate_candidate(agent: str, stress_m: dict, oos_m: dict, research_sharpe: float) -> tuple[bool, list[str]]:
    """03 VALIDATOR — can only reject. Fresh data / 1.5x costs already applied by caller."""
    fails: list[str] = []
    trades = int(stress_m.get("trades") or 0)
    sharpe = float(stress_m.get("sharpe") or 0)
    if trades < config.VALIDATOR_MIN_TRADES:
        fails.append(f"trades {trades} < {config.VALIDATOR_MIN_TRADES}")
    if sharpe < config.VALIDATOR_MIN_SHARPE_OOS:
        fails.append(f"1.5x-cost OOS sharpe {sharpe:.2f} < {config.VALIDATOR_MIN_SHARPE_OOS}")
    if float(stress_m.get("total_pnl") or 0) < 0 and sharpe < config.VALIDATOR_MIN_STRESS_SHARPE:
        fails.append("stress pnl/sharpe failed")
    dsr = deflated_sharpe(sharpe, max(trades, 2), n_trials=len(config.SIGNAL_IDS))
    if dsr < config.VALIDATOR_MIN_DSR:
        fails.append(f"DSR {dsr:.2f} < {config.VALIDATOR_MIN_DSR}")
    # Drift: today's (stress) sharpe vs research sharpe
    se = 1.0 / math.sqrt(max(trades, 2))
    z = (sharpe - float(research_sharpe or 0)) / se if se else 0.0
    if z < config.VALIDATOR_MAX_DRIFT_Z:
        fails.append(f"drift z {z:.2f} < {config.VALIDATOR_MAX_DRIFT_Z}")
    return (len(fails) == 0), fails + ([f"drift_z={z:.2f}"] if "z" in dir() else [])


def portfolio_select(candidates: dict[str, dict], return_series: dict[str, pd.Series]) -> dict:
    """04 PORTFOLIO MANAGER — correlated strategies count as one bet; keep the best."""
    approved = [k for k, v in candidates.items() if v.get("validated")]
    kept = []
    dropped = []
    for name in sorted(approved, key=lambda n: float(candidates[n].get("oos_sharpe") or 0), reverse=True):
        series = return_series.get(name)
        if series is None or series.empty:
            kept.append(name)
            continue
        correlated = False
        for other in kept:
            other_s = return_series.get(other)
            if other_s is None or other_s.empty:
                continue
            joined = pd.concat([series, other_s], axis=1, join="inner").dropna()
            if len(joined) < 20:
                continue
            corr = float(joined.iloc[:, 0].corr(joined.iloc[:, 1]))
            if np.isfinite(corr) and corr >= config.PORTFOLIO_CORR_CAP:
                correlated = True
                dropped.append({"agent": name, "with": other, "corr": round(corr, 3)})
                break
        if not correlated:
            kept.append(name)
    result = {"ts": _now_ms(), "role": "04 PORTFOLIO", "kept": kept, "dropped": dropped, "corr_cap": config.PORTFOLIO_CORR_CAP}
    store.meta_set("portfolio", json.dumps(result))
    return result


def risk_status(*, day_pnl_pct: float, drawdown: float, killed: bool, paused: bool) -> dict:
    """05 RISK OFFICER — drawdown throttle, 2% daily halt, kill switch. Veto is final."""
    throttle = max(0.0, 1.0 - max(0.0, drawdown) / config.MAX_DRAWDOWN) if config.MAX_DRAWDOWN else 1.0
    daily_halt = day_pnl_pct <= -config.DAILY_LOSS_LIMIT
    status = {
        "ts": _now_ms(),
        "role": "05 RISK",
        "pipeline": "SIZE",
        "day_pnl_pct": round(day_pnl_pct, 4),
        "drawdown": round(drawdown, 4),
        "throttle": round(throttle, 3),
        "daily_loss_limit": config.DAILY_LOSS_LIMIT,
        "daily_halt": daily_halt,
        "killed": killed,
        "paused": paused,
        "veto_final": True,
        "max_leverage_paper": config.PAPER_MAX_LEVERAGE,
    }
    store.meta_set("risk_officer", json.dumps(status))
    return status


def execution_log(fill: dict) -> dict:
    """06 EXECUTION TRADER — every fill logged with fee and slippage."""
    entry = float(fill.get("entry") or fill.get("price") or 0)
    price = float(fill.get("price") or 0)
    side = fill.get("side")
    if entry and price and side in {"buy", "sell", "short", "cover"}:
        raw_slip = (price - entry) / entry if side in {"buy", "cover"} else (entry - price) / entry
    else:
        raw_slip = config.PAPER_SLIPPAGE
    note = {
        "ts": fill.get("ts") or _now_ms(),
        "role": "06 EXECUTE",
        "symbol": fill.get("symbol"),
        "side": side,
        "qty": fill.get("qty"),
        "price": price,
        "fee": fill.get("fee"),
        "slippage": round(float(raw_slip), 6),
        "leverage": fill.get("leverage", 1),
        "mode": fill.get("mode"),
        "reason": fill.get("reason"),
    }
    return note


def chief_status(desk: dict) -> dict:
    """00 CHIEF OF STAFF — only owner-facing summary; 'kill' stops everything."""
    return {
        "ts": _now_ms(),
        "role": "00 CHIEF",
        "message": "Desk online. Say kill to flatten and halt.",
        "pipeline": list(config.PIPELINE),
        "agents": {k: v["label"] for k, v in config.DESK_AGENTS.items()},
        "scout_ts": (desk.get("scout") or {}).get("ts"),
        "research_ts": (desk.get("research") or {}).get("ts"),
        "validator_ts": (desk.get("validator") or {}).get("ts"),
        "portfolio_kept": (desk.get("portfolio") or {}).get("kept") or [],
        "risk": desk.get("risk") or {},
        "briefs": len(desk.get("briefs") or []),
        "trust_after_trades": config.TRUST_AFTER_TRADES,
    }


def us_session_flags(now: datetime | None = None) -> dict:
    now = now or _utc()
    # Approximate US cash session in UTC (no DST table — good enough for briefs).
    # Regular hours ~13:30–20:00 UTC winter, 14:30–21:00 summer; use 13:30–20:00.
    minutes = now.hour * 60 + now.minute
    pre = 13 * 60 + 15 <= minutes < 13 * 60 + 35  # ~13:15–13:35 UTC
    post = 20 * 60 <= minutes < 20 * 60 + 20
    sunday = now.weekday() == 6 and now.hour == 16 and now.minute < 10
    return {"pre_us_open": pre, "post_us_close": post, "sunday_report": sunday, "weekday": now.weekday()}


def build_brief(kind: str, scout: dict, risk: dict, metrics: dict, equities: dict) -> dict:
    lines = []
    if kind == "pre_us_open":
        lines.append("Pre-US-open brief")
    elif kind == "post_us_close":
        lines.append("Post-close brief")
    elif kind == "sunday":
        lines.append("Weekly Sunday desk report")
    elif kind == "morning":
        lines.append("Morning diary report")
    else:
        lines.append(kind)
    for sym in config.EQUITY_SYMBOLS:
        block = (scout.get("symbols") or {}).get(sym) or (equities or {}).get(sym) or {}
        if block:
            lines.append(
                f"{sym}: trend={block.get('trend')} rsi={block.get('rsi')} hurst={block.get('hurst')} vol={block.get('vol_regime')}"
            )
    lines.append(
        f"Risk: day={risk.get('day_pnl_pct')} throttle={risk.get('throttle')} halt={risk.get('daily_halt')} killed={risk.get('killed')}"
    )
    lines.append(
        f"Book: equity={metrics.get('equity')} pnl={metrics.get('pnl')} trades={metrics.get('trades')} win={metrics.get('win_rate')}"
    )
    if int(metrics.get("trades") or 0) < config.TRUST_AFTER_TRADES:
        lines.append(f"DIARY: results untrusted until {config.TRUST_AFTER_TRADES}+ closed trades.")
    brief = {
        "id": f"{kind}-{_now_ms()}",
        "ts": _now_ms(),
        "kind": kind,
        "role": "00 CHIEF" if kind != "morning" else "DIARY",
        "text": " | ".join(lines),
        "lines": lines,
    }
    return brief


def append_brief(briefs: list[dict], brief: dict, limit: int = 40) -> list[dict]:
    briefs = [brief] + [b for b in briefs if b.get("id") != brief.get("id")]
    store.meta_set("briefs", json.dumps(briefs[:limit]))
    store.meta_set("last_brief_" + brief["kind"], json.dumps(brief))
    return briefs[:limit]


def load_briefs() -> list[dict]:
    raw = store.meta_get("briefs")
    if not raw:
        return []
    try:
        data = json.loads(raw)
        return data if isinstance(data, list) else []
    except Exception:
        return []


def agent_panel(desk: dict) -> list[dict]:
    """UI cards for 00–06 with live status lights."""
    scout = desk.get("scout") or {}
    research = desk.get("research") or {}
    validator = desk.get("validator") or {}
    portfolio = desk.get("portfolio") or {}
    risk = desk.get("risk") or {}
    execution = desk.get("execution") or {}
    chief = desk.get("chief") or {}

    def light(ok: bool | None) -> str:
        if ok is True:
            return "buy"
        if ok is False:
            return "sell"
        return "flat"

    research_ok = None
    if research.get("candidates"):
        research_ok = any(v.get("passed") for v in research["candidates"].values())
    validate_ok = None
    if validator.get("results"):
        validate_ok = any(v.get("approved") for v in validator["results"].values())

    return [
        {"code": "00", "id": "chief", "label": "00 CHIEF", "role": "Chief of Staff",
         "status": light(not risk.get("killed")), "detail": chief.get("message") or "Owner channel"},
        {"code": "01", "id": "scout", "label": "01 SCOUT", "role": "Market Scout",
         "status": light(bool(scout.get("symbols"))), "detail": f"{len(scout.get('symbols') or {})} markets mapped"},
        {"code": "02", "id": "research", "label": "02 RESEARCH", "role": "Strategy Researcher",
         "status": light(research_ok), "detail": f"{len(research.get('candidates') or {})} pitched"},
        {"code": "03", "id": "validate", "label": "03 VALIDATE", "role": "Validator",
         "status": light(validate_ok), "detail": f"approved {sum(1 for v in (validator.get('results') or {}).values() if v.get('approved'))}"},
        {"code": "04", "id": "portfolio", "label": "04 PORTFOLIO", "role": "Portfolio Manager",
         "status": light(bool(portfolio.get("kept"))), "detail": ",".join(portfolio.get("kept") or []) or "none"},
        {"code": "05", "id": "risk", "label": "05 RISK", "role": "Risk Officer",
         "status": "sell" if risk.get("daily_halt") or risk.get("killed") else "buy",
         "detail": f"throttle {risk.get('throttle', 1)} · halt 2%"},
        {"code": "06", "id": "execute", "label": "06 EXECUTE", "role": "Execution Trader",
         "status": light(bool(execution.get("last_fill"))), "detail": (execution.get("last_fill") or {}).get("reason") or "waiting"},
    ]
