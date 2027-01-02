"""Nightly RESEARCH LAB — deterministic event studies stored in DuckDB."""
from __future__ import annotations

import json
import time
import uuid
from typing import Any

import numpy as np
import pandas as pd

from groktrade import config, store


def _frame(rows: list[list]) -> pd.DataFrame:
    df = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"])
    df["date"] = pd.to_datetime(df["ts"], unit="ms", utc=True)
    return df


def _bars_per_hour(timeframe: str = "5m") -> int:
    if timeframe.endswith("m"):
        mins = int(timeframe[:-1] or 5)
        return max(1, 60 // mins)
    if timeframe.endswith("h"):
        return 1
    return 12


def event_study_btc_drop(
    candle_map: dict[str, list[list]],
    drop_pcts: tuple[float, ...] = config.EVENT_BTC_DROP_PCTS,
    horizons_h: tuple[int, ...] = config.EVENT_HORIZONS_H,
    timeframe: str = config.TIMEFRAME,
) -> list[dict]:
    """After BTC drops >X% in one hour, recovery probability / avg return in 4/12/24h across assets."""
    btc_rows = candle_map.get("BTC/USDT") or []
    if len(btc_rows) < 200:
        return []
    bph = _bars_per_hour(timeframe)
    btc = _frame(btc_rows)
    btc["ret_1h"] = btc["close"].pct_change(bph)
    experiments = []
    for drop in drop_pcts:
        event_idx = btc.index[btc["ret_1h"] <= -drop].tolist()
        for symbol, rows in candle_map.items():
            if len(rows) < 200:
                continue
            df = _frame(rows)
            # Align by timestamp
            merged = pd.merge(
                btc[["ts", "ret_1h"]],
                df[["ts", "close"]],
                on="ts",
                how="inner",
                suffixes=("_btc", ""),
            )
            if len(merged) < 100:
                continue
            hits = merged.index[merged["ret_1h"] <= -drop].tolist()
            for horizon in horizons_h:
                ahead = horizon * bph
                rets = []
                for i in hits:
                    j = i + ahead
                    if j >= len(merged):
                        continue
                    c0 = float(merged.loc[i, "close"])
                    c1 = float(merged.loc[j, "close"])
                    if c0 > 0:
                        rets.append((c1 - c0) / c0)
                if not rets:
                    verdict = "insufficient_events"
                    result = {"n": 0}
                else:
                    arr = np.asarray(rets, dtype=float)
                    prob_up = float((arr > 0).mean())
                    result = {
                        "n": int(len(arr)),
                        "prob_recovery": round(prob_up, 4),
                        "avg_return": round(float(arr.mean()), 5),
                        "median_return": round(float(np.median(arr)), 5),
                        "p25": round(float(np.percentile(arr, 25)), 5),
                        "p75": round(float(np.percentile(arr, 75)), 5),
                    }
                    # Soft verdict — lab never auto-trades
                    if result["n"] >= 20 and result["prob_recovery"] >= 0.55 and result["avg_return"] > 0:
                        verdict = "interesting"
                    elif result["n"] >= 20:
                        verdict = "weak_or_failed"
                    else:
                        verdict = "insufficient_events"
                hyp = f"After BTC drops >{drop:.0%} in 1h, {symbol} recovers over {horizon}h"
                params = {
                    "btc_drop": drop,
                    "horizon_h": horizon,
                    "symbol": symbol,
                    "timeframe": timeframe,
                    "regime": "all",
                }
                exp = _record(hyp, params, result, verdict, kind="event_study_btc_drop")
                experiments.append(exp)
    return experiments


def event_study_volume_spike(candle_map: dict[str, list[list]], mult: float = 3.0, horizon_h: int = 4) -> list[dict]:
    bph = _bars_per_hour()
    ahead = horizon_h * bph
    out = []
    for symbol, rows in candle_map.items():
        if len(rows) < 120:
            continue
        df = _frame(rows)
        avg = df["volume"].rolling(24).mean()
        spikes = df.index[(df["volume"] >= avg * mult) & avg.notna()].tolist()
        rets = []
        for i in spikes:
            j = i + ahead
            if j >= len(df):
                continue
            c0, c1 = float(df.loc[i, "close"]), float(df.loc[j, "close"])
            if c0:
                rets.append((c1 - c0) / c0)
        result = {
            "n": len(rets),
            "avg_return": round(float(np.mean(rets)), 5) if rets else 0.0,
            "prob_up": round(float(np.mean(np.asarray(rets) > 0)), 4) if rets else 0.0,
        }
        verdict = "interesting" if result["n"] >= 20 and result["avg_return"] > 0 else "weak_or_failed"
        out.append(_record(
            f"After {mult}x volume spike, {symbol} {horizon_h}h forward return",
            {"symbol": symbol, "mult": mult, "horizon_h": horizon_h},
            result,
            verdict,
            kind="event_study_volume",
        ))
    return out


def _record(hypothesis: str, params: dict, result: dict, verdict: str, kind: str) -> dict:
    ts = int(time.time() * 1000)
    eid = uuid.uuid4().hex[:16]
    row = {
        "ts": ts,
        "experiment_id": eid,
        "hypothesis": hypothesis,
        "params": params,
        "result": result,
        "verdict": verdict,
        "engine": "deterministic",
        "kind": kind,
    }
    store.execute(
        "INSERT INTO experiments VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [ts, eid, hypothesis, json.dumps(params), json.dumps(result), verdict, "deterministic", kind],
    )
    return row


def hypothesis_count() -> int:
    try:
        rows = store.query("SELECT COUNT(*) FROM experiments")
        return int(rows[0][0]) if rows else 0
    except Exception:
        return 0


def recent_experiments(limit: int = 40) -> list[dict]:
    try:
        rows = store.query(
            "SELECT ts, experiment_id, hypothesis, params, result, verdict, engine, kind "
            "FROM experiments ORDER BY ts DESC LIMIT ?",
            [limit],
        )
    except Exception:
        return []
    out = []
    for ts, eid, hyp, params, result, verdict, engine, kind in rows:
        out.append({
            "ts": ts,
            "experiment_id": eid,
            "hypothesis": hyp,
            "params": json.loads(params) if isinstance(params, str) else params,
            "result": json.loads(result) if isinstance(result, str) else result,
            "verdict": verdict,
            "engine": engine,
            "kind": kind,
        })
    return out


def run_nightly(candle_map: dict[str, list[list]]) -> dict:
    """Deterministic lab run. AI may propose hypotheses; numbers always computed here."""
    started = int(time.time() * 1000)
    studies = []
    studies.extend(event_study_btc_drop(candle_map))
    studies.extend(event_study_volume_spike(candle_map))
    planned: list[str] = []
    try:
        from groktrade import llm
        planned = llm.plan_research_hypotheses({
            "symbols": list(candle_map.keys())[:12],
            "regimes": {},
            "funding_extremes": [],
        })
        for hyp in planned:
            # Record the plan; verdict pending until a numeric engine study exists.
            studies.append(_record(
                hyp,
                {"source": "llm_plan", "executed": False},
                {"n": 0, "note": "hypothesis logged; deterministic engine must compute before use"},
                "planned_only",
                kind="llm_planned_hypothesis",
            ))
    except Exception as exc:
        planned = []
        print(f"research plan llm skipped: {type(exc).__name__}")
    summary = {
        "ts": started,
        "n_experiments": len(studies),
        "interesting": sum(1 for s in studies if s["verdict"] == "interesting"),
        "failed": sum(1 for s in studies if s["verdict"] == "weak_or_failed"),
        "planned": planned,
        "library_size": hypothesis_count(),
        "role_split": {
            "ai": "plans/picks hypotheses/interprets only",
            "engine": "computes all numbers; same data+params=same result",
            "ai_cannot": ["change risk limits", "edit results", "place orders"],
        },
    }
    store.meta_set("research_lab", json.dumps(summary))
    return {"summary": summary, "experiments": studies[-30:]}
