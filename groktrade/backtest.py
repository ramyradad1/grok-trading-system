"""Walk-forward backtests with VectorBT, QuantStats metrics, and skfolio caps."""
from __future__ import annotations

import json
import time

import numpy as np
import pandas as pd

from groktrade import config, store
from groktrade.strategies import build_strategies, enrich

try:
    import quantstats as qs
except Exception:
    qs = None
try:
    import vectorbt as vbt
except Exception:
    vbt = None
try:
    from skfolio.optimization import HierarchicalRiskParity
except Exception:
    HierarchicalRiskParity = None


def _frame(rows: list[list]) -> pd.DataFrame:
    df = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"])
    df["date"] = pd.to_datetime(df["ts"], unit="ms", utc=True)
    return df


def _signals(strategy, df: pd.DataFrame, pair: str) -> tuple[pd.Series, pd.Series]:
    advised = enrich(strategy, df, pair)
    entries = advised.get("enter_long", pd.Series(0, index=advised.index)).fillna(0).eq(1)
    exits = advised.get("exit_long", pd.Series(0, index=advised.index)).fillna(0).eq(1)
    return entries, exits


class _TradeList:
    def __init__(self, pnls: list[float]) -> None:
        self._pnls = pnls

    def count(self) -> int:
        return len(self._pnls)

    @property
    def pnl(self):
        return self

    @property
    def values(self):
        return np.asarray(self._pnls, dtype=float)


class _SimpleBook:
    """Fee and slippage aware long-only replay used when VectorBT is not installed."""

    def __init__(self, close: pd.Series, entries: pd.Series, exits: pd.Series) -> None:
        cash = config.STARTING_BALANCE
        qty = 0.0
        entry = 0.0
        pnls: list[float] = []
        values = []
        for ts, price in close.items():
            price = float(price)
            if qty == 0 and bool(entries.loc[ts]) and price > 0:
                fill = price * (1 + config.PAPER_SLIPPAGE)
                qty = (cash * 0.98) / (fill * (1 + config.PAPER_FEE))
                cash -= qty * fill * (1 + config.PAPER_FEE)
                entry = fill
            elif qty > 0 and bool(exits.loc[ts]):
                fill = price * (1 - config.PAPER_SLIPPAGE)
                proceeds = qty * fill
                fee = proceeds * config.PAPER_FEE
                pnls.append((fill - entry) * qty - fee)
                cash += proceeds - fee
                qty = 0.0
            values.append(cash + qty * price)
        self._value = pd.Series(values, index=close.index)
        self.trades = _TradeList(pnls)

    def value(self) -> pd.Series:
        return self._value


def _portfolio(close: pd.Series, entries: pd.Series, exits: pd.Series):
    if vbt is not None:
        return vbt.Portfolio.from_signals(
            close,
            entries,
            exits,
            fees=config.PAPER_FEE,
            slippage=config.PAPER_SLIPPAGE,
            init_cash=config.STARTING_BALANCE,
            freq="5min",
        )
    return _SimpleBook(close, entries, exits)


def _metrics(equity: pd.Series, trades: int, wins: int) -> dict:
    equity = equity.dropna()
    if len(equity) < 3:
        return {
            "total_pnl": 0.0,
            "win_rate": 0.0,
            "sharpe": 0.0,
            "max_drawdown": 0.0,
            "volatility": 0.0,
            "trades": trades,
        }
    rets = equity.pct_change().dropna()
    rets.index = pd.to_datetime(rets.index)
    sharpe = 0.0
    vol = 0.0
    mdd = 0.0
    try:
        if qs is None:
            raise RuntimeError("quantstats unavailable")
        sharpe = float(qs.stats.sharpe(rets) or 0)
        vol = float(qs.stats.volatility(rets) or 0)
        mdd = float(qs.stats.max_drawdown(equity) or 0)
    except Exception:
        if rets.std() > 0:
            sharpe = float(rets.mean() / rets.std() * np.sqrt(365 * 24 * 12))
        vol = float(rets.std() * np.sqrt(365 * 24 * 12))
        peak = equity.cummax()
        mdd = float(((equity - peak) / peak).min())
    pnl = float(equity.iloc[-1] - equity.iloc[0])
    win_rate = (wins / trades) if trades else 0.0
    return {
        "total_pnl": round(pnl, 2),
        "win_rate": round(win_rate, 4),
        "sharpe": round(sharpe, 3) if np.isfinite(sharpe) else 0.0,
        "max_drawdown": round(mdd, 4) if np.isfinite(mdd) else 0.0,
        "volatility": round(vol, 4) if np.isfinite(vol) else 0.0,
        "trades": int(trades),
        "end_equity": round(float(equity.iloc[-1]), 2),
    }


def _trade_stats(pf) -> tuple[int, int]:
    try:
        count = int(pf.trades.count())
    except Exception:
        count = 0
    wins = 0
    try:
        pnl = pf.trades.pnl.values
        wins = int((np.asarray(pnl) > 0).sum())
    except Exception:
        wins = 0
    return count, wins


def walk_forward(symbol: str, rows: list[list], strategies: dict) -> dict:
    df = _frame(rows)
    if len(df) < 180:
        return {"symbol": symbol, "error": "not enough candles"}
    split = int(len(df) * 0.7)
    # Embargo one day of 5m bars between in-sample and out-of-sample.
    embargo = 12
    oos_start = min(len(df) - 40, split + embargo)
    close = df["close"]
    close.index = df["date"]
    out = {"symbol": symbol, "bars": len(df), "oos_start": oos_start, "agents": {}}
    for name, strategy in strategies.items():
        entries, exits = _signals(strategy, df, symbol)
        entries.index = df["date"]
        exits.index = df["date"]
        is_pf = _portfolio(close.iloc[:split], entries.iloc[:split], exits.iloc[:split])
        oos_pf = _portfolio(close.iloc[oos_start:], entries.iloc[oos_start:], exits.iloc[oos_start:])
        is_n, is_w = _trade_stats(is_pf)
        oos_n, oos_w = _trade_stats(oos_pf)
        out["agents"][name] = {
            "in_sample": _metrics(is_pf.value(), is_n, is_w),
            "out_of_sample": _metrics(oos_pf.value(), oos_n, oos_w),
        }
    return out


def allocation_caps(candle_map: dict[str, list[list]]) -> dict[str, float]:
    series = {}
    for symbol, rows in candle_map.items():
        if len(rows) < 40:
            continue
        close = pd.Series([r[4] for r in rows], dtype=float)
        series[symbol] = close.pct_change()
    if len(series) < 2:
        n = max(1, len(config.SYMBOLS))
        return {s: 1 / n for s in config.SYMBOLS}
    rets = pd.DataFrame(series).dropna()
    if len(rets) < 30:
        n = len(series)
        return {s: 1 / n for s in series}
    try:
        model = HierarchicalRiskParity()
        model.fit(rets)
        weights = {col: float(w) for col, w in zip(rets.columns, model.weights_)}
    except Exception as exc:
        print(f"skfolio fallback: {type(exc).__name__}")
        inv = rets.std().replace(0, np.nan)
        raw = (1 / inv).fillna(0)
        weights = (raw / raw.sum()).to_dict()
    # Caps are allocation weights, floored so a quiet asset can still be sized by the 1% rule.
    return {k: max(0.06, min(0.28, float(v))) for k, v in weights.items()}


def run_all(candle_map: dict[str, list[list]]) -> dict:
    strategies = build_strategies()
    reports = []
    oos_scores = {name: [] for name in config.AGENT_IDS}
    for symbol, rows in candle_map.items():
        try:
            report = walk_forward(symbol, rows, strategies)
        except Exception as exc:
            report = {"symbol": symbol, "error": f"{type(exc).__name__}: {exc}"}
        reports.append(report)
        for name, block in (report.get("agents") or {}).items():
            oos_scores[name].append(block["out_of_sample"]["sharpe"])
        store.execute(
            "INSERT INTO backtests VALUES (?, ?, ?, ?, ?)",
            [int(time.time() * 1000), "all", symbol, "walk-forward", json.dumps(report)],
        )
    summary = {}
    for name, scores in oos_scores.items():
        summary[name] = round(float(np.mean(scores)), 3) if scores else 0.0
    caps = allocation_caps(candle_map)
    return {"reports": reports, "oos_sharpe": summary, "caps": caps, "ts": int(time.time() * 1000)}
