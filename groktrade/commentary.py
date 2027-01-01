"""Short market commentary. Uses an LLM key when present, otherwise rules."""
from __future__ import annotations

import time

import httpx

from groktrade import config, store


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
        top = max(regime, key=lambda s: 1)
        parts.append(f"BTC REGIME {regime.get('BTC/USDT', 'UNKNOWN')}.")
        parts.append(f"SAMPLE {top} {regime.get(top)}.")
    parts.append(f"COORDINATOR CONFIDENCE {conf:.0f}.")
    parts.append("PAPER AND TESTNET ONLY. MAINNET ORDERS ARE REFUSED.")
    return " ".join(parts)


def maybe_llm(snapshot: dict) -> tuple[str, str]:
    provider, key = config.llm_key()
    base = rule_commentary(snapshot)
    if not key:
        return "rules", base
    prompt = (
        "Write two short uppercase sentences of crypto market commentary from these facts. "
        "Do not invent prices. Facts: " + base
    )
    try:
        if provider == "xai":
            url = "https://api.x.ai/v1/chat/completions"
            model = "grok-3-mini"
        else:
            url = "https://api.openai.com/v1/chat/completions"
            model = "gpt-4o-mini"
        response = httpx.post(
            url,
            headers={"Authorization": f"Bearer {key}"},
            json={"model": model, "messages": [{"role": "user", "content": prompt}], "max_tokens": 80},
            timeout=12,
        )
        response.raise_for_status()
        text = response.json()["choices"][0]["message"]["content"].strip()
        if text:
            return provider, text[:400]
    except Exception as exc:
        print(f"llm commentary skipped: {type(exc).__name__}")
    return "rules", base


def publish(snapshot: dict) -> dict:
    source, text = maybe_llm(snapshot)
    store.execute("INSERT INTO commentary VALUES (?, ?, ?)", [int(time.time() * 1000), source, text])
    return {"source": source, "text": text, "ts": int(time.time() * 1000)}
