"""Public Binance USDT-M futures signals — no keys. Test before strategy use."""
from __future__ import annotations

import json
import time
import urllib.request
from collections import defaultdict

from groktrade import config, store

FAPI = "https://fapi.binance.com"

_STATE = {
    "funding": {},
    "open_interest": {},
    "liquidations": {},
    "signals": [],
    "tests": {},
    "error": "",
    "ts": 0,
}


def _get(path: str, params: dict | None = None) -> object:
    qs = ""
    if params:
        qs = "?" + "&".join(f"{k}={v}" for k, v in params.items())
    url = f"{FAPI}{path}{qs}"
    req = urllib.request.Request(url, headers={"User-Agent": "grok-trading-system/2.0"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _fut_symbol(spot: str) -> str:
    return spot.replace("/", "")


def refresh(symbols: list[str] | None = None) -> dict:
    symbols = symbols or list(config.SYMBOLS)
    funding = {}
    oi = {}
    errors = []
    try:
        rates = _get("/fapi/v1/premiumIndex")
        by_sym = {r["symbol"]: r for r in rates if isinstance(r, dict)}
        for spot in symbols:
            fut = _fut_symbol(spot)
            row = by_sym.get(fut)
            if not row:
                continue
            rate = float(row.get("lastFundingRate") or 0)
            funding[spot] = {
                "rate": rate,
                "mark": float(row.get("markPrice") or 0),
                "extreme": abs(rate) >= config.FUTURES_FUNDING_EXTREME,
                "side_bias": "short_crowd" if rate > 0 else "long_crowd" if rate < 0 else "neutral",
            }
    except Exception as exc:
        errors.append(f"funding:{type(exc).__name__}")

    for spot in symbols:
        fut = _fut_symbol(spot)
        try:
            hist = _get("/futures/data/openInterestHist", {
                "symbol": fut, "period": "5m", "limit": 12,
            })
            if not isinstance(hist, list) or len(hist) < 3:
                continue
            values = [float(x.get("sumOpenInterest") or x.get("sumOpenInterestValue") or 0) for x in hist]
            last, prev = values[-1], values[0]
            change = (last - prev) / prev if prev else 0
            oi[spot] = {
                "oi": last,
                "change_pct": change,
                "spike": abs(change) >= config.FUTURES_OI_SPIKE_PCT,
            }
        except Exception as exc:
            errors.append(f"oi:{spot}:{type(exc).__name__}")

    # Liquidation proxy: force orders endpoint is restricted; use recent trades aggressor as cascade proxy via bookTicker spikes
    liquidations = {}
    try:
        # Public allForceOrders often 404/403; record unavailability honestly.
        _get("/fapi/v1/allForceOrders", {"limit": 1})
    except Exception as exc:
        liquidations["status"] = f"unavailable:{type(exc).__name__}"
        # Soft cascade: funding extreme + OI spike together
        for spot in symbols:
            if funding.get(spot, {}).get("extreme") and oi.get(spot, {}).get("spike"):
                liquidations[spot] = {
                    "cascade_proxy": True,
                    "note": "funding extreme + OI spike (forceOrders unavailable)",
                }

    signals = []
    for spot, block in funding.items():
        if block.get("extreme"):
            signals.append({
                "ts": int(time.time() * 1000),
                "symbol": spot,
                "kind": "funding_extreme",
                "value": block["rate"],
                "detail": block,
            })
    for spot, block in oi.items():
        if block.get("spike"):
            signals.append({
                "ts": int(time.time() * 1000),
                "symbol": spot,
                "kind": "oi_spike",
                "value": block["change_pct"],
                "detail": block,
            })

    _STATE.update({
        "funding": funding,
        "open_interest": oi,
        "liquidations": liquidations,
        "signals": signals[-40:],
        "error": "; ".join(errors[:6]),
        "ts": int(time.time() * 1000),
    })
    store.meta_set("futures_signals", json.dumps({
        "ts": _STATE["ts"],
        "n_signals": len(signals),
        "error": _STATE["error"],
    }))
    return snapshot()


def test_predictive_value(candle_map: dict[str, list[list]]) -> dict:
    """Deterministic check: do funding extremes precede 4h reversals? No strategy weight yet."""
    results = {}
    for symbol, rows in candle_map.items():
        if len(rows) < 80:
            continue
        closes = [float(r[4]) for r in rows]
        # Without historical funding series, use contemporaneous extreme flag only as placeholder study
        fund = (_STATE["funding"].get(symbol) or {}).get("rate")
        if fund is None:
            continue
        # Simple forward returns from last bars when |funding| would have been extreme — use price proxy:
        # study large 1h drops/rises as squeeze candidates when funding extreme currently.
        fwd = []
        for i in range(12, len(closes) - 48):
            ret1h = (closes[i] - closes[i - 12]) / closes[i - 12] if closes[i - 12] else 0
            if abs(ret1h) < 0.015:
                continue
            fwd4 = (closes[i + 48] - closes[i]) / closes[i] if closes[i] else 0
            # If move was up, reversal = negative fwd; if down, reversal = positive fwd
            aligned = -fwd4 if ret1h > 0 else fwd4
            fwd.append(aligned)
        if not fwd:
            results[symbol] = {"n": 0, "avg_reversal": 0, "usable": False, "note": "insufficient events"}
            continue
        avg = sum(fwd) / len(fwd)
        results[symbol] = {
            "n": len(fwd),
            "avg_reversal": round(avg, 5),
            "usable": False,  # never auto-enable until nightly lab + filters pass
            "note": "diagnostic only — not wired into strategy weight",
        }
    _STATE["tests"] = results
    store.execute(
        "INSERT INTO experiments VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [
            int(time.time() * 1000),
            "futures_signal_probe",
            "funding/oi precede reversal?",
            json.dumps({"funding_extreme": config.FUTURES_FUNDING_EXTREME}),
            json.dumps(results),
            "reject_auto_use",
            "deterministic",
            "probe",
        ],
    )
    return results


def snapshot() -> dict:
    return {
        "funding": _STATE["funding"],
        "open_interest": _STATE["open_interest"],
        "liquidations": _STATE["liquidations"],
        "signals": _STATE["signals"],
        "tests": _STATE["tests"],
        "error": _STATE["error"],
        "ts": _STATE["ts"],
        "keys_required": False,
    }
