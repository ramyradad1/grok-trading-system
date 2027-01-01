"""Bounded adaptation of agent weights from out-of-sample and closed-trade results."""
from __future__ import annotations

import json
import time

from groktrade import config, store

DEFAULT = {name: 1 / len(config.AGENT_IDS) for name in config.AGENT_IDS}


def load() -> dict[str, float]:
    raw = store.meta_get("weights")
    if not raw:
        return dict(DEFAULT)
    try:
        data = json.loads(raw)
        return {name: float(data.get(name, DEFAULT[name])) for name in config.AGENT_IDS}
    except Exception:
        return dict(DEFAULT)


def save(weights: dict[str, float]) -> None:
    store.meta_set("weights", json.dumps(weights))


def _clip_step(old: float, target: float) -> float:
    delta = max(-config.WEIGHT_MAX_STEP, min(config.WEIGHT_MAX_STEP, target - old))
    nxt = old + delta
    return max(config.WEIGHT_MIN, min(config.WEIGHT_MAX, nxt))


def adapt(oos_sharpe: dict[str, float], live_pnl: dict[str, float]) -> dict[str, float]:
    current = load()
    scores = {}
    for name in config.AGENT_IDS:
        scores[name] = 0.65 * float(oos_sharpe.get(name, 0)) + 0.35 * float(live_pnl.get(name, 0))
    # Shift so the worst score is not negative before normalizing.
    floor = min(scores.values())
    shifted = {k: (v - floor) + 0.05 for k, v in scores.items()}
    total = sum(shifted.values()) or 1
    target = {k: v / total for k, v in shifted.items()}
    updated = {}
    now = int(time.time() * 1000)
    for name in config.AGENT_IDS:
        nxt = _clip_step(current[name], target[name])
        updated[name] = nxt
        if abs(nxt - current[name]) > 1e-6:
            store.execute(
                "INSERT INTO weight_log VALUES (?, ?, ?, ?, ?)",
                [now, name, current[name], nxt, f"oos={oos_sharpe.get(name, 0):.3f} live={live_pnl.get(name, 0):.3f}"],
            )
    norm = sum(updated.values()) or 1
    updated = {k: v / norm for k, v in updated.items()}
    # Renormalize can nudge a weight outside the band; clip once more and renormalize.
    updated = {k: max(config.WEIGHT_MIN, min(config.WEIGHT_MAX, v)) for k, v in updated.items()}
    norm = sum(updated.values()) or 1
    updated = {k: round(v / norm, 4) for k, v in updated.items()}
    save(updated)
    return updated
