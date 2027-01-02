"""Optional Solana memecoin scanner — paper only. Public DexScreener / Rugcheck."""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

from groktrade import config

_STATE = {
    "ok": False,
    "reachable": False,
    "error": "",
    "candidates": [],
    "rejected": [],
    "ts": 0,
}


def _get(url: str) -> object:
    req = urllib.request.Request(url, headers={"User-Agent": "grok-trading-system/2.0"})
    with urllib.request.urlopen(req, timeout=18) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _rugcheck(mint: str) -> dict:
    try:
        data = _get(f"{config.RUGCHECK_BASE}/tokens/{mint}/report")
        return data if isinstance(data, dict) else {}
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}


def scan(limit: int = 20) -> dict:
    if not config.MEME_SCAN_ENABLED:
        _STATE.update({"ok": False, "reachable": False, "error": "disabled", "candidates": [], "rejected": [], "ts": int(time.time() * 1000)})
        return snapshot()
    try:
        # Boosted / latest profiles as a public discovery surface
        payload = _get(f"{config.DEXSCREENER_BASE}/search?q=SOL")
        pairs = payload.get("pairs") if isinstance(payload, dict) else None
        if not pairs:
            # fallback token profiles
            profiles = _get("https://api.dexscreener.com/token-profiles/latest/v1")
            pairs = []
            if isinstance(profiles, list):
                for p in profiles[:limit]:
                    if (p.get("chainId") or "").lower() != "solana":
                        continue
                    pairs.append({
                        "chainId": "solana",
                        "baseToken": {"address": p.get("tokenAddress"), "name": p.get("description") or "meme"},
                        "liquidity": {"usd": 0},
                        "url": p.get("url"),
                    })
        _STATE["reachable"] = True
    except Exception as exc:
        _STATE.update({
            "ok": False,
            "reachable": False,
            "error": f"public data unreachable: {type(exc).__name__}: {exc}",
            "candidates": [],
            "rejected": [],
            "ts": int(time.time() * 1000),
        })
        return snapshot()

    candidates = []
    rejected = []
    for pair in (pairs or [])[:80]:
        if str(pair.get("chainId") or "").lower() not in {"solana", "sol"}:
            continue
        base = pair.get("baseToken") or {}
        mint = base.get("address") or ""
        liq = float(((pair.get("liquidity") or {}).get("usd")) or 0)
        name = base.get("symbol") or base.get("name") or mint[:8]
        reasons = []
        if liq and liq < config.MEME_MIN_LIQUIDITY_USD:
            reasons.append(f"liquidity ${liq:,.0f} < ${config.MEME_MIN_LIQUIDITY_USD:,.0f}")
        elif not liq:
            reasons.append("liquidity unknown/missing")

        rug = _rugcheck(mint) if mint else {"error": "no mint"}
        if rug.get("error"):
            reasons.append(f"rugcheck {rug['error']}")
        else:
            # Rugcheck fields vary; treat conservatively
            mint_auth = rug.get("mintAuthority") or rug.get("tokenMeta", {}).get("mintAuthority")
            if mint_auth not in (None, "", "null") and mint_auth is not False:
                # if present and not revoked/null
                if str(mint_auth).lower() not in {"revoked", "none", "null"}:
                    reasons.append("mint authority not revoked")
            lp_locked = rug.get("markets") or rug.get("lpLockedPct")
            # If markets list exists, check locked
            if isinstance(rug.get("markets"), list) and rug["markets"]:
                locked = any(float(m.get("lp", {}).get("lpLockedPct") or 0) >= 95 for m in rug["markets"] if isinstance(m, dict))
                if not locked:
                    reasons.append("unlocked liquidity")
            top = rug.get("topHolders") or []
            if isinstance(top, list) and top:
                pct = sum(float(h.get("pct") or 0) for h in top[:5])
                if pct >= 40:
                    reasons.append(f"concentrated holders top5={pct:.1f}%")
            risks = rug.get("risks") or []
            if any("bundler" in str(r).lower() or "linked" in str(r).lower() for r in risks):
                reasons.append("linked/bundled holders risk")

        txns = pair.get("txns") or {}
        h1 = txns.get("h1") or {}
        buys, sells = float(h1.get("buys") or 0), float(h1.get("sells") or 0)
        if buys + sells > 20:
            ratio = buys / max(sells, 1)
            if ratio > 8 or ratio < 0.15:
                reasons.append(f"abnormal buy/sell ratio {ratio:.2f}")

        item = {
            "name": name,
            "mint": mint,
            "liquidity_usd": liq,
            "price_usd": pair.get("priceUsd"),
            "url": pair.get("url"),
            "paper_only": True,
            "fully_at_risk": True,
            "reasons": reasons,
        }
        if reasons:
            rejected.append(item)
        else:
            candidates.append(item)
        if len(candidates) + len(rejected) >= limit:
            break

    _STATE.update({
        "ok": True,
        "reachable": True,
        "error": "",
        "candidates": candidates[:limit],
        "rejected": rejected[:limit],
        "ts": int(time.time() * 1000),
    })
    return snapshot()


def snapshot() -> dict:
    return {
        "ok": _STATE["ok"],
        "reachable": _STATE["reachable"],
        "error": _STATE["error"],
        "candidates": _STATE["candidates"],
        "rejected": _STATE["rejected"],
        "ts": _STATE["ts"],
        "paper_only": True,
        "execution": "never — signals/research only",
        "min_liquidity_usd": config.MEME_MIN_LIQUIDITY_USD,
    }
