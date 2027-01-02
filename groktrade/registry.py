"""Ticker registry from Binance public exchangeInfo. Skip non-tradable symbols."""
from __future__ import annotations

import json
import time
import urllib.request

from groktrade import config, store

_CACHE: dict = {"ts": 0, "symbols": {}, "ok": False, "error": ""}


def _fetch_exchange_info() -> dict:
    url = f"{config.PUBLIC_BINANCE_REST}/api/v3/exchangeInfo"
    req = urllib.request.Request(url, headers={"User-Agent": "grok-trading-system/2.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def refresh(force: bool = False) -> dict:
    now = time.time()
    if not force and _CACHE["ts"] and now - _CACHE["ts"] < 3600 and _CACHE["ok"]:
        return status()
    try:
        info = _fetch_exchange_info()
        tradable = {}
        for m in info.get("symbols") or []:
            symbol = f"{m.get('baseAsset')}/{m.get('quoteAsset')}"
            status_ok = m.get("status") == "TRADING"
            spot = m.get("isSpotTradingAllowed", True)
            if status_ok and spot:
                tradable[symbol] = {
                    "base": m.get("baseAsset"),
                    "quote": m.get("quoteAsset"),
                    "status": m.get("status"),
                    "permissions": m.get("permissions") or [],
                }
        _CACHE["symbols"] = tradable
        _CACHE["ts"] = now
        _CACHE["ok"] = True
        _CACHE["error"] = ""
        store.meta_set("ticker_registry", json.dumps({"ts": int(now * 1000), "count": len(tradable)}))
    except Exception as exc:
        _CACHE["ok"] = False
        _CACHE["error"] = f"{type(exc).__name__}: {exc}"
        # Keep previous symbols if any
    return status()


def is_tradable(symbol: str) -> bool:
    if not _CACHE["symbols"]:
        refresh()
    if not _CACHE["ok"] and not _CACHE["symbols"]:
        # Fail-open only for configured SYMBOLS when registry unreachable at boot.
        return symbol in config.SYMBOLS
    return symbol in _CACHE["symbols"]


def filter_symbols(symbols: list[str] | tuple[str, ...] | None = None) -> list[str]:
    refresh()
    wanted = list(symbols or config.SYMBOLS)
    return [s for s in wanted if is_tradable(s)]


def status() -> dict:
    return {
        "ok": _CACHE["ok"],
        "count": len(_CACHE["symbols"]),
        "ts": int(_CACHE["ts"] * 1000) if _CACHE["ts"] else 0,
        "error": _CACHE["error"],
        "watchlist_tradable": [s for s in config.SYMBOLS if s in _CACHE["symbols"] or (not _CACHE["ok"] and s in config.SYMBOLS)],
        "watchlist_skipped": [s for s in config.SYMBOLS if _CACHE["ok"] and s not in _CACHE["symbols"]],
    }
