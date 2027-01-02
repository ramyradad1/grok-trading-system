"""Short market commentary. Uses LLM when configured; otherwise rules. Never sends balances/keys."""
from __future__ import annotations

import time

from groktrade import config, llm, store


def rule_commentary(snapshot: dict) -> str:
    prices = snapshot.get("prices") or {}
    regime = snapshot.get("regime") or {}
    conf = snapshot.get("confidence") or 0
    mode = snapshot.get("mode") or "paper"
    btc = prices.get("BTC/USDT")
    parts = [f"MODE {mode.upper()}."]
    if btc:
        parts.append(f"BTC {btc:.2f} USDT.")
    if regime:
        top = next(iter(regime), None)
        parts.append(f"BTC REGIME {regime.get('BTC/USDT', 'UNKNOWN')}.")
        if top:
            parts.append(f"SAMPLE {top} {regime.get(top)}.")
    parts.append(f"COORDINATOR CONFIDENCE {conf:.0f}.")
    parts.append("PAPER AND TESTNET ONLY. MAINNET ORDERS ARE REFUSED.")
    llm_st = snapshot.get("llm") or llm.status()
    if llm_st.get("quota"):
        parts.append(f"LLM QUOTA {llm_st['quota']}.")
    elif llm_st.get("error") and not llm_st.get("has_key"):
        parts.append("LLM RULES MODE.")
    return " ".join(parts)


def maybe_llm(snapshot: dict) -> tuple[str, str]:
    base = rule_commentary(snapshot)
    # Facts only — no cash/equity/keys.
    facts = {
        "mode": snapshot.get("mode"),
        "btc": (snapshot.get("prices") or {}).get("BTC/USDT"),
        "btc_regime": (snapshot.get("regime") or {}).get("BTC/USDT"),
        "confidence": snapshot.get("confidence"),
        "mainnet": False,
    }
    result = llm.chat(
        [
            {
                "role": "system",
                "content": (
                    "Write two short uppercase sentences of crypto market commentary from the facts. "
                    "Do not invent prices. Do not mention balances, keys, or place orders. "
                    "You cannot change risk limits."
                ),
            },
            {"role": "user", "content": f"Facts: {facts}. Fallback text: {base}"},
        ],
        fast=True,
        max_tokens=80,
        purpose="commentary",
    )
    if result.get("ok") and result.get("text"):
        return result.get("model") or "llm", str(result["text"])[:400]
    return "rules", base


def publish(snapshot: dict) -> dict:
    source, text = maybe_llm(snapshot)
    store.execute("INSERT INTO commentary VALUES (?, ?, ?)", [int(time.time() * 1000), source, text])
    st = llm.status()
    return {
        "source": source,
        "text": text,
        "ts": int(time.time() * 1000),
        "llm_mode": st.get("mode"),
        "llm_error": st.get("error") or "",
        "llm_quota": st.get("quota") or "",
    }
