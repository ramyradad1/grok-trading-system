"""Hyperliquid public market data + optional TESTNET execution. Mainnet trading refused."""
from __future__ import annotations

import json
import time
from typing import Any

from groktrade import config

_STATE: dict[str, Any] = {
    "mids": {},
    "meta": [],
    "funding": {},
    "perps": {},
    "error": "",
    "ts": 0,
    "testnet_ready": False,
    "testnet_error": "",
}


def _info(testnet: bool = False):
    from hyperliquid.info import Info
    from hyperliquid.utils import constants
    url = constants.TESTNET_API_URL if testnet else constants.MAINNET_API_URL
    # Public read-only. Mainnet URL is allowed for info only — never for Exchange orders.
    return Info(url, skip_ws=True)


def refresh_public() -> dict:
    """Pull mids / meta from Hyperliquid public API (no keys)."""
    try:
        info = _info(testnet=False)
        meta = info.meta()
        mids = info.all_mids()
        universe = (meta or {}).get("universe") or []
        perps = {}
        funding = {}
        for i, asset in enumerate(universe):
            name = asset.get("name") or ""
            if name not in config.HL_WATCH and name not in {s.split("/")[0] for s in config.SYMBOLS}:
                # still keep watched + common
                if name not in ("BTC", "ETH", "SOL", "ATOM", "ARB", "DOGE"):
                    continue
            mid = float((mids or {}).get(name) or 0)
            perps[name] = {
                "mid": mid,
                "szDecimals": asset.get("szDecimals"),
                "maxLeverage": asset.get("maxLeverage"),
                "kind": "perp",
                "asset_class": _asset_class(name),
            }
            # funding via metaAndAssetCtxs when available
        try:
            ctx = info.meta_and_asset_ctxs()
            if isinstance(ctx, list) and len(ctx) >= 2:
                ctxs = ctx[1]
                for i, asset in enumerate(universe):
                    name = asset.get("name") or ""
                    if name not in perps:
                        continue
                    row = ctxs[i] if i < len(ctxs) else {}
                    fr = float(row.get("funding") or 0)
                    funding[name] = fr
                    perps[name]["funding"] = fr
                    perps[name]["open_interest"] = float(row.get("openInterest") or 0)
        except Exception:
            pass

        # Map stock/gold-style names if listed (NVDA, TSLA, GOLD/XYZ)
        for name in config.HL_WATCH:
            if name in (mids or {}) and name not in perps:
                perps[name] = {
                    "mid": float(mids[name]),
                    "kind": "perp",
                    "asset_class": _asset_class(name),
                    "listed": True,
                }

        _STATE.update({
            "mids": {k: float(v) for k, v in (mids or {}).items() if k in perps or k in config.HL_WATCH},
            "meta": [{"name": a.get("name"), "maxLeverage": a.get("maxLeverage")} for a in universe[:80]],
            "funding": funding,
            "perps": perps,
            "error": "",
            "ts": int(time.time() * 1000),
        })
    except Exception as exc:
        _STATE["error"] = f"{type(exc).__name__}: {exc}"
        _STATE["ts"] = int(time.time() * 1000)
    _probe_testnet()
    return snapshot()


def _asset_class(name: str) -> str:
    upper = name.upper()
    if upper in {"NVDA", "TSLA", "AAPL", "MSFT", "SPY", "QQQ"} or upper.startswith("XYZ"):
        return "stocks"
    if upper in {"GOLD", "XAU", "SILVER", "XAG"}:
        return "gold"
    return "crypto"


def _probe_testnet() -> None:
    key = config.hyperliquid_testnet_key()
    if not key:
        _STATE["testnet_ready"] = False
        _STATE["testnet_error"] = "HYPERLIQUID_TESTNET_PRIVATE_KEY missing"
        return
    try:
        info = _info(testnet=True)
        info.meta()
        _STATE["testnet_ready"] = True
        _STATE["testnet_error"] = ""
    except Exception as exc:
        _STATE["testnet_ready"] = False
        _STATE["testnet_error"] = f"{type(exc).__name__}: {exc}"


def place_testnet_order(coin: str, is_buy: bool, sz: float, limit_px: float | None = None) -> dict:
    """Optional third venue: Hyperliquid TESTNET only. Mainnet Exchange is refused."""
    if config.ALLOW_MAINNET:
        raise RuntimeError("mainnet flag must stay false")
    key = config.hyperliquid_testnet_key()
    if not key:
        return {"ok": False, "error": "HYPERLIQUID_TESTNET_PRIVATE_KEY missing"}
    from eth_account import Account
    from hyperliquid.exchange import Exchange
    from hyperliquid.utils import constants

    # Hard lock: Exchange client constructed ONLY with TESTNET_API_URL
    wallet = Account.from_key(key)
    exchange = Exchange(wallet, constants.TESTNET_API_URL)
    base = getattr(exchange, "base_url", "") or ""
    if "hyperliquid.xyz" in base and "testnet" not in base:
        raise RuntimeError("Hyperliquid mainnet trading refused")
    try:
        px = limit_px
        if px is None:
            mids = exchange.info.all_mids()
            px = float(mids.get(coin) or 0)
        if px <= 0 or sz <= 0:
            return {"ok": False, "error": "bad price/size"}
        result = exchange.order(coin, is_buy, sz, px, {"limit": {"tif": "Ioc"}})
        return {"ok": True, "result": result, "venue": "hyperliquid-testnet"}
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def whale_watch(addresses: tuple[str, ...] | None = None, limit: int = 25) -> dict:
    """Read-only public wallet fills/PnL. No copy-trading."""
    addresses = addresses or config.WHALE_WALLETS
    out = {"ts": int(time.time() * 1000), "wallets": [], "error": "", "copy_trading": False, "note": "research only"}
    try:
        info = _info(testnet=False)
        if not addresses:
            out["error"] = "no whale wallets configured"
            return out
        for addr in addresses:
            fills = []
            state = {}
            try:
                fills = info.user_fills(addr) or []
                if not isinstance(fills, list):
                    fills = []
            except Exception as exc:
                fills = [{"error": f"{type(exc).__name__}: {exc}"}]
            try:
                state = info.user_state(addr) or {}
                if not isinstance(state, dict):
                    state = {"raw": state}
            except Exception as exc:
                state = {"error": f"{type(exc).__name__}: {exc}"}
            margin = state.get("marginSummary") or {}
            out["wallets"].append({
                "address": addr,
                "account_value": margin.get("accountValue"),
                "total_ntl_pos": margin.get("totalNtlPos"),
                "total_raw_usd": margin.get("totalRawUsd"),
                "fills": [
                    {
                        "coin": f.get("coin"),
                        "side": f.get("side"),
                        "px": f.get("px"),
                        "sz": f.get("sz"),
                        "closedPnl": f.get("closedPnl"),
                        "time": f.get("time"),
                    }
                    for f in (fills[:limit] if isinstance(fills, list) else [])
                ],
            })
    except Exception as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"
    return out


def snapshot() -> dict:
    return {
        "mids": _STATE["mids"],
        "perps": _STATE["perps"],
        "funding": _STATE["funding"],
        "meta_sample": _STATE["meta"][:20],
        "error": _STATE["error"],
        "ts": _STATE["ts"],
        "testnet": {
            "ready": _STATE["testnet_ready"],
            "error": _STATE["testnet_error"],
            "mainnet_trading": False,
        },
    }
