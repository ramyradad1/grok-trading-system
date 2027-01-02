#!/usr/bin/env python3
"""In-repo research worker. Same dashboard consumes its DuckDB/Postgres/seed output.

Run with the full stack:
  pip install -r requirements-full.txt
  python scripts/research_worker.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from groktrade import config, market, registry, research_lab, store  # noqa: E402
from groktrade import backtest as bt  # noqa: E402
from groktrade import futures_data  # noqa: E402


def main() -> None:
    store.connect()
    registry.refresh(force=True)
    symbols = registry.filter_symbols(config.SYMBOLS)
    candles = {}
    candles_15m = {}
    for symbol in symbols:
        try:
            candles[symbol] = market.fetch_ohlcv(symbol, limit=1000)
            candles_15m[symbol] = market.fetch_ohlcv(symbol, limit=1000, timeframe=config.BREAKOUT_TIMEFRAME)
            print(f"fetched {symbol} {len(candles[symbol])} 5m / {len(candles_15m[symbol])} 15m")
        except Exception as exc:
            print(f"{symbol}: {type(exc).__name__}: {exc}")
    lab = research_lab.run_nightly(candles)
    futures_data.refresh(symbols)
    try:
        futures_data.test_predictive_value(candles)
    except Exception as exc:
        print(f"futures probe: {type(exc).__name__}")
    report = bt.run_all(candles, candles_15m)
    seed = {
        "ts": report.get("ts"),
        "backtest": report,
        "research_lab": lab,
    }
    out = ROOT / "groktrade" / "seed_lab.json"
    out.write_text(json.dumps(seed, default=str))
    print(json.dumps({
        "seed": str(out),
        "validator": {k: v.get("validated") for k, v in (report.get("validator") or {}).items()},
        "oos_sharpe": report.get("oos_sharpe"),
        "breakout15": (report.get("validator") or {}).get("breakout15"),
        "lab_experiments": (lab.get("summary") or {}).get("n_experiments"),
        "heavy_libs": report.get("heavy_libs"),
    }, indent=2, default=str))


if __name__ == "__main__":
    main()
