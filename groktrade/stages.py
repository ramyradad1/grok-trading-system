"""Staged deployment: research -> paper -> testnet_small -> testnet_normal."""
from __future__ import annotations

import json
import time

from groktrade import config, store


def _now() -> int:
    return int(time.time() * 1000)


def load_all() -> dict[str, dict]:
    rows = store.query("SELECT agent, stage, updated_ts, metrics, reason FROM strategy_stages")
    out = {}
    for agent, stage, ts, metrics, reason in rows:
        out[agent] = {
            "agent": agent,
            "stage": stage,
            "updated_ts": ts,
            "metrics": json.loads(metrics) if metrics else {},
            "reason": reason,
        }
    for agent in config.SIGNAL_IDS:
        if agent not in out:
            out[agent] = {"agent": agent, "stage": "research", "updated_ts": 0, "metrics": {}, "reason": "default"}
    return out


def set_stage(agent: str, stage: str, metrics: dict | None = None, reason: str = "") -> dict:
    if stage not in config.STAGE_ORDER:
        raise ValueError(f"unknown stage {stage}")
    row = {
        "agent": agent,
        "stage": stage,
        "updated_ts": _now(),
        "metrics": metrics or {},
        "reason": reason,
    }
    store.execute(
        """INSERT INTO strategy_stages VALUES (?, ?, ?, ?, ?)
           ON CONFLICT (agent) DO UPDATE SET stage = excluded.stage, updated_ts = excluded.updated_ts,
           metrics = excluded.metrics, reason = excluded.reason""",
        [agent, stage, row["updated_ts"], json.dumps(row["metrics"]), reason],
    )
    return row


def promote_or_demote(agent: str, live_metrics: dict, filters_passed: bool) -> dict:
    """Promote only by metrics; demote automatically on drawdown."""
    current = load_all().get(agent) or {"stage": "research"}
    stage = current.get("stage") or "research"
    dd = abs(float(live_metrics.get("max_drawdown") or 0))
    trades = int(live_metrics.get("trades") or 0)
    sharpe = float(live_metrics.get("sharpe") or 0)
    reason = "hold"

    if dd >= config.STAGE_DEMOTE_DRAWDOWN and stage != "research":
        idx = config.STAGE_ORDER.index(stage)
        stage = config.STAGE_ORDER[max(0, idx - 1)]
        reason = f"demote drawdown {dd:.2%}"
    elif filters_passed and trades >= config.STAGE_PROMOTE_MIN_TRADES and sharpe >= config.STAGE_PROMOTE_MIN_SHARPE:
        idx = config.STAGE_ORDER.index(stage) if stage in config.STAGE_ORDER else 0
        if idx < len(config.STAGE_ORDER) - 1:
            stage = config.STAGE_ORDER[idx + 1]
            reason = f"promote sharpe={sharpe:.2f} trades={trades}"
    elif not filters_passed and stage == "research":
        reason = "awaiting four filters"
    return set_stage(agent, stage, live_metrics, reason)


def weight_allowed(agent: str, stages: dict[str, dict] | None = None) -> bool:
    """Research-only candidates get zero live weight until paper+."""
    stages = stages or load_all()
    stage = (stages.get(agent) or {}).get("stage") or "research"
    return stage in {"paper", "testnet_small", "testnet_normal"}


def notional_cap(agent: str, stages: dict[str, dict] | None = None) -> float | None:
    stages = stages or load_all()
    stage = (stages.get(agent) or {}).get("stage") or "research"
    if stage == "testnet_small":
        return config.TESTNET_SMALL_NOTIONAL_CAP
    return None


def snapshot() -> dict:
    return {"stages": load_all(), "order": list(config.STAGE_ORDER)}
