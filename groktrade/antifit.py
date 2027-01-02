"""Anti-overfitting gates: OOS holdout, walk-forward, Monte Carlo, cost/param stress."""
from __future__ import annotations

import json
from typing import Callable

import numpy as np
import pandas as pd

from groktrade import config, desk, research_lab


def monte_carlo_beat_rate(
    real_sharpe: float,
    equity: pd.Series,
    n: int | None = None,
    seed: int = 42,
) -> dict:
    """Shuffle returns; require real Sharpe to beat ~95% of shuffles."""
    n = n or config.MONTE_CARLO_SHUFFLES
    rets = equity.pct_change().dropna().values.astype(float)
    if len(rets) < 30 or not np.isfinite(real_sharpe):
        return {"beat_rate": 0.0, "n": 0, "passed": False, "reason": "insufficient_bars"}
    rng = np.random.default_rng(seed)
    beats = 0
    for _ in range(n):
        shuffled = rng.permutation(rets)
        std = shuffled.std()
        if std <= 0:
            continue
        fake = float(shuffled.mean() / std * np.sqrt(365 * 24 * 12))
        if real_sharpe > fake:
            beats += 1
    rate = beats / n
    return {
        "beat_rate": round(rate, 4),
        "n": n,
        "passed": rate >= config.MONTE_CARLO_PCTL,
        "threshold": config.MONTE_CARLO_PCTL,
    }


def cost_stress(metrics_1x: dict, metrics_1_5x: dict) -> dict:
    sharpe = float(metrics_1_5x.get("sharpe") or 0)
    trades = int(metrics_1_5x.get("trades") or 0)
    passed = trades >= config.VALIDATOR_MIN_TRADES and sharpe >= config.VALIDATOR_MIN_SHARPE_OOS
    return {
        "passed": passed,
        "sharpe_1x": metrics_1x.get("sharpe"),
        "sharpe_1_5x": metrics_1_5x.get("sharpe"),
        "trades_1_5x": trades,
    }


def param_neighbor_ok(
    center_metrics: dict,
    neighbor_metrics: list[dict],
) -> dict:
    """Neighbouring params must also work (soft: majority non-negative OOS sharpe)."""
    if not neighbor_metrics:
        return {"passed": False, "reason": "no_neighbors", "n": 0}
    ok = 0
    for m in neighbor_metrics:
        if float(m.get("sharpe") or 0) >= float(center_metrics.get("sharpe") or 0) * (1 - config.PARAM_NEIGHBOR_TOL) - 0.05:
            if float(m.get("total_pnl") or 0) >= 0 or float(m.get("sharpe") or 0) > 0:
                ok += 1
    ratio = ok / len(neighbor_metrics)
    return {"passed": ratio >= 0.5, "ok_ratio": round(ratio, 3), "n": len(neighbor_metrics)}


def four_filters(
    *,
    agent: str,
    is_m: dict,
    oos_m: dict,
    wf_stability: float,
    equity_oos: pd.Series | None,
    stress_m: dict,
    neighbor_metrics: list[dict] | None = None,
) -> dict:
    """All four must pass before a candidate may receive weight."""
    n_hyp = max(config.HYPOTHESIS_PENALTY_FLOOR, research_lab.hypothesis_count())
    research_ok, research_fails = desk.research_gate(agent, is_m, oos_m, n_trials=max(6, n_hyp))
    # 1) OOS holdout
    oos_pass = float(oos_m.get("sharpe") or 0) >= config.RESEARCH_MIN_SHARPE_OOS and int(oos_m.get("trades") or 0) >= config.RESEARCH_MIN_TRADES
    # 2) Walk-forward stability
    wf_pass = wf_stability >= config.RESEARCH_MIN_WF_STABILITY and research_ok
    # 3) Monte Carlo
    mc = monte_carlo_beat_rate(float(oos_m.get("sharpe") or 0), equity_oos if equity_oos is not None else pd.Series(dtype=float))
    # 4) Cost + param stress
    cost = cost_stress(oos_m, stress_m)
    neighbors = param_neighbor_ok(oos_m, neighbor_metrics or [])
    stress_pass = cost["passed"] and (neighbors["passed"] or neighbors.get("reason") == "no_neighbors")

    # Penalize for multiple testing via DSR already using n_hyp
    dsr = desk.deflated_sharpe(float(oos_m.get("sharpe") or 0), max(int(oos_m.get("trades") or 2), 2), n_trials=max(6, n_hyp))

    filters = {
        "oos_holdout": {"passed": oos_pass, "sharpe": oos_m.get("sharpe"), "trades": oos_m.get("trades")},
        "walk_forward": {"passed": wf_pass, "stability": round(wf_stability, 3), "research_fails": research_fails},
        "monte_carlo": mc,
        "cost_param_stress": {"passed": stress_pass, "cost": cost, "neighbors": neighbors},
        "hypothesis_count": n_hyp,
        "deflated_sharpe": round(dsr, 4),
    }
    filters["all_passed"] = all([
        filters["oos_holdout"]["passed"],
        filters["walk_forward"]["passed"],
        filters["monte_carlo"]["passed"],
        filters["cost_param_stress"]["passed"],
        dsr >= config.RESEARCH_MIN_DSR,
    ])
    filters["agent"] = agent
    return filters
