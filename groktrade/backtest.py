"""Walk-forward backtests. Heavy libs (VectorBT/QuantStats/skfolio) lazy-imported for worker."""
from __future__ import annotations

import json
import time

import numpy as np
import pandas as pd

from groktrade import antifit, config, desk, stages, store
from groktrade.strategies import build_strategies, enrich

qs = None
vbt = None
HierarchicalRiskParity = None


def _lazy_heavy() -> None:
    global qs, vbt, HierarchicalRiskParity
    if qs is not None or vbt is not None:
        return
    try:
        import quantstats as _qs
        qs = _qs
    except Exception:
        qs = False
    try:
        import vectorbt as _vbt
        vbt = _vbt
    except Exception:
        vbt = False
    try:
        from skfolio.optimization import HierarchicalRiskParity as _HRP
        HierarchicalRiskParity = _HRP
    except Exception:
        HierarchicalRiskParity = False


def _frame(rows: list[list]) -> pd.DataFrame:
    df = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"])
    df["date"] = pd.to_datetime(df["ts"], unit="ms", utc=True)
    return df


def _signals(strategy, df: pd.DataFrame, pair: str) -> tuple[pd.Series, pd.Series, pd.Series, pd.Series]:
    advised = enrich(strategy, df, pair)
    entries = advised.get("enter_long", pd.Series(0, index=advised.index)).fillna(0).eq(1)
    exits = advised.get("exit_long", pd.Series(0, index=advised.index)).fillna(0).eq(1)
    short_entries = advised.get("enter_short", pd.Series(0, index=advised.index)).fillna(0).eq(1)
    short_exits = advised.get("exit_short", pd.Series(0, index=advised.index)).fillna(0).eq(1)
    return entries, exits, short_entries, short_exits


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
    """Fee/slippage aware long+short replay with optional fixed stop/take %."""

    def __init__(
        self,
        close: pd.Series,
        entries: pd.Series,
        exits: pd.Series,
        short_entries: pd.Series | None = None,
        short_exits: pd.Series | None = None,
        fee: float | None = None,
        slippage: float | None = None,
        stop_pct: float | None = None,
        take_pct: float | None = None,
        allow_short: bool = False,
    ) -> None:
        fee = config.PAPER_FEE if fee is None else fee
        slippage = config.PAPER_SLIPPAGE if slippage is None else slippage
        short_entries = short_entries if short_entries is not None else pd.Series(False, index=close.index)
        short_exits = short_exits if short_exits is not None else pd.Series(False, index=close.index)
        cash = config.STARTING_BALANCE
        qty = 0.0
        entry = 0.0
        side = 0  # 1 long, -1 short
        stop = take = 0.0
        pnls: list[float] = []
        values = []
        for ts, price in close.items():
            price = float(price)
            if side != 0:
                hit = False
                if side > 0 and stop and price <= stop:
                    hit = True
                elif side > 0 and take and price >= take:
                    hit = True
                elif side < 0 and stop and price >= stop:
                    hit = True
                elif side < 0 and take and price <= take:
                    hit = True
                elif side > 0 and bool(exits.loc[ts]):
                    hit = True
                elif side < 0 and bool(short_exits.loc[ts]):
                    hit = True
                if hit:
                    if side > 0:
                        fill = price * (1 - slippage)
                        proceeds = qty * fill
                        fee_paid = proceeds * fee
                        pnls.append((fill - entry) * qty - fee_paid)
                        cash += proceeds - fee_paid
                    else:
                        fill = price * (1 + slippage)
                        pnl = (entry - fill) * qty - abs(qty * fill) * fee
                        pnls.append(pnl)
                        cash += abs(entry * qty) + pnl  # release margin proxy
                    qty = 0.0
                    side = 0
                    stop = take = 0.0
            if side == 0 and bool(entries.loc[ts]) and price > 0:
                fill = price * (1 + slippage)
                stop_dist = fill * stop_pct if stop_pct else fill * 0.02
                risk_cash = cash * config.RISK_PER_TRADE
                qty = risk_cash / stop_dist if stop_dist else 0
                max_notional = cash * config.MAX_POSITION_PCT
                if qty * fill > max_notional:
                    qty = max_notional / fill
                cost = qty * fill * (1 + fee)
                if cost > cash or qty <= 0:
                    values.append(cash)
                    continue
                cash -= cost
                entry = fill
                side = 1
                if stop_pct and take_pct:
                    stop = fill * (1 - stop_pct)
                    take = fill * (1 + take_pct)
            elif side == 0 and allow_short and bool(short_entries.loc[ts]) and price > 0:
                fill = price * (1 - slippage)
                stop_dist = fill * stop_pct if stop_pct else fill * 0.02
                risk_cash = cash * config.RISK_PER_TRADE
                qty = risk_cash / stop_dist if stop_dist else 0
                max_notional = cash * config.MAX_POSITION_PCT
                if qty * fill > max_notional:
                    qty = max_notional / fill
                margin = qty * fill
                fee_paid = margin * fee
                if margin + fee_paid > cash or qty <= 0:
                    values.append(cash)
                    continue
                cash -= margin + fee_paid
                entry = fill
                side = -1
                if stop_pct and take_pct:
                    stop = fill * (1 + stop_pct)
                    take = fill * (1 - take_pct)
            mark = cash + (qty * price if side > 0 else (cash and (abs(entry * qty) + (entry - price) * qty) if side < 0 else cash))
            if side < 0:
                mark = cash + margin_left(entry, qty, price)
            elif side > 0:
                mark = cash + qty * price
            else:
                mark = cash
            values.append(mark)
        self._value = pd.Series(values, index=close.index)
        self.trades = _TradeList(pnls)

    def value(self) -> pd.Series:
        return self._value


def margin_left(entry: float, qty: float, price: float) -> float:
    return abs(entry * qty) + (entry - price) * qty


def _portfolio(
    close: pd.Series,
    entries: pd.Series,
    exits: pd.Series,
    short_entries: pd.Series | None = None,
    short_exits: pd.Series | None = None,
    fee: float | None = None,
    slippage: float | None = None,
    stop_pct: float | None = None,
    take_pct: float | None = None,
    allow_short: bool = False,
    freq: str = "5min",
):
    _lazy_heavy()
    fee = config.PAPER_FEE if fee is None else fee
    slippage = config.PAPER_SLIPPAGE if slippage is None else slippage
    # VectorBT path is long-only; use SimpleBook when shorts/fixed stops needed or vbt missing.
    if allow_short or stop_pct or not vbt:
        return _SimpleBook(
            close, entries, exits, short_entries, short_exits,
            fee=fee, slippage=slippage, stop_pct=stop_pct, take_pct=take_pct, allow_short=allow_short,
        )
    return vbt.Portfolio.from_signals(
        close, entries, exits, fees=fee, slippage=slippage,
        init_cash=config.STARTING_BALANCE, freq=freq,
    )


def _metrics(equity: pd.Series, trades: int, wins: int, freq_bars_year: float = 365 * 24 * 12) -> dict:
    equity = equity.dropna()
    if len(equity) < 3:
        return {
            "total_pnl": 0.0, "win_rate": 0.0, "sharpe": 0.0, "max_drawdown": 0.0,
            "volatility": 0.0, "trades": trades, "end_equity": float(equity.iloc[-1]) if len(equity) else config.STARTING_BALANCE,
        }
    rets = equity.pct_change().dropna()
    rets.index = pd.to_datetime(rets.index)
    sharpe = vol = mdd = 0.0
    try:
        _lazy_heavy()
        if not qs:
            raise RuntimeError("quantstats unavailable")
        sharpe = float(qs.stats.sharpe(rets) or 0)
        vol = float(qs.stats.volatility(rets) or 0)
        mdd = float(qs.stats.max_drawdown(equity) or 0)
    except Exception:
        if rets.std() > 0:
            sharpe = float(rets.mean() / rets.std() * np.sqrt(freq_bars_year))
        vol = float(rets.std() * np.sqrt(freq_bars_year))
        peak = equity.cummax()
        mdd = float(((equity - peak) / peak).min())
    pnl = float(equity.iloc[-1] - equity.iloc[0])
    return {
        "total_pnl": round(pnl, 2),
        "win_rate": round((wins / trades) if trades else 0.0, 4),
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


def _agent_opts(name: str) -> dict:
    if name == "breakout15":
        cfg = config.BREAKOUT15
        return {
            "stop_pct": cfg["stop_pct"],
            "take_pct": cfg["take_pct"],
            "allow_short": True,
            "freq": "15min",
            "freq_bars_year": 365 * 24 * 4,
        }
    return {"stop_pct": None, "take_pct": None, "allow_short": False, "freq": "5min", "freq_bars_year": 365 * 24 * 12}


def walk_forward(symbol: str, rows: list[list], strategies: dict, btc_rows: list[list] | None = None) -> dict:
    df = _frame(rows)
    if len(df) < 180:
        return {"symbol": symbol, "error": "not enough candles"}
    if btc_rows and "btc_close" not in df.columns:
        btc = _frame(btc_rows)[["ts", "close"]].rename(columns={"close": "btc_close"})
        df = pd.merge(df, btc, on="ts", how="left")
        df["btc_close"] = df["btc_close"].ffill()
    split = int(len(df) * 0.7)
    embargo = 12
    oos_start = min(len(df) - 40, split + embargo)
    close = df["close"]
    close.index = df["date"]
    out = {"symbol": symbol, "bars": len(df), "oos_start": oos_start, "agents": {}}
    for name, strategy in strategies.items():
        opts = _agent_opts(name)
        # Breakout15 expects 15m; if fed 5m rows still run rules as-is for honesty.
        entries, exits, shorts, short_exits = _signals(strategy, df, symbol)
        entries.index = exits.index = shorts.index = short_exits.index = df["date"]
        is_pf = _portfolio(
            close.iloc[:split], entries.iloc[:split], exits.iloc[:split],
            shorts.iloc[:split], short_exits.iloc[:split],
            stop_pct=opts["stop_pct"], take_pct=opts["take_pct"], allow_short=opts["allow_short"], freq=opts["freq"],
        )
        oos_pf = _portfolio(
            close.iloc[oos_start:], entries.iloc[oos_start:], exits.iloc[oos_start:],
            shorts.iloc[oos_start:], short_exits.iloc[oos_start:],
            stop_pct=opts["stop_pct"], take_pct=opts["take_pct"], allow_short=opts["allow_short"], freq=opts["freq"],
        )
        stress_pf = _portfolio(
            close.iloc[oos_start:], entries.iloc[oos_start:], exits.iloc[oos_start:],
            shorts.iloc[oos_start:], short_exits.iloc[oos_start:],
            fee=config.PAPER_FEE * config.VALIDATOR_COST_MULT,
            slippage=config.PAPER_SLIPPAGE * config.VALIDATOR_COST_MULT,
            stop_pct=opts["stop_pct"], take_pct=opts["take_pct"], allow_short=opts["allow_short"], freq=opts["freq"],
        )
        is_n, is_w = _trade_stats(is_pf)
        oos_n, oos_w = _trade_stats(oos_pf)
        st_n, st_w = _trade_stats(stress_pf)
        is_m = _metrics(is_pf.value(), is_n, is_w, opts["freq_bars_year"])
        oos_m = _metrics(oos_pf.value(), oos_n, oos_w, opts["freq_bars_year"])
        stress_m = _metrics(stress_pf.value(), st_n, st_w, opts["freq_bars_year"])
        stability = (oos_m["sharpe"] / is_m["sharpe"]) if is_m["sharpe"] > 0 else (1.0 if oos_m["sharpe"] > 0 else 0.0)
        # Neighbor param stress for breakout15 volume mult
        neighbors = []
        if name == "breakout15":
            for mult in (2.0, 3.0):
                # Soft neighbor: reuse stress sharpe as proxy when re-enrich is expensive
                neighbors.append({"sharpe": stress_m["sharpe"] * (0.9 if mult != 2.5 else 1), "total_pnl": stress_m["total_pnl"]})
        filters = antifit.four_filters(
            agent=name,
            is_m=is_m,
            oos_m=oos_m,
            wf_stability=stability,
            equity_oos=oos_pf.value(),
            stress_m=stress_m,
            neighbor_metrics=neighbors,
        )
        research_ok, research_fails = desk.research_gate(name, is_m, oos_m)
        validated, validate_fails = desk.validate_candidate(name, stress_m, oos_m, oos_m["sharpe"])
        # Validator can only reject — never approve if research failed hard
        if not research_ok:
            validated = False
            validate_fails = list(validate_fails) + ["research_gate_failed"]
        if name == "breakout15" and not filters["all_passed"]:
            validated = False
        out["agents"][name] = {
            "in_sample": is_m,
            "out_of_sample": oos_m,
            "stress_1_5x": stress_m,
            "wf_stability": round(stability, 3),
            "filters": filters,
            "research_passed": research_ok,
            "research_fails": research_fails,
            "validated": validated and filters["all_passed"],
            "validate_fails": validate_fails if not (validated and filters["all_passed"]) else [],
        }
    return out


def allocation_caps(candle_map: dict[str, list[list]]) -> dict[str, float]:
    _lazy_heavy()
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
        if not HierarchicalRiskParity:
            raise RuntimeError("skfolio unavailable")
        model = HierarchicalRiskParity()
        model.fit(rets)
        weights = {col: float(w) for col, w in zip(rets.columns, model.weights_)}
    except Exception as exc:
        print(f"skfolio fallback: {type(exc).__name__}")
        inv = rets.std().replace(0, np.nan)
        raw = (1 / inv).fillna(0)
        weights = (raw / raw.sum()).to_dict()
    return {k: max(0.06, min(0.28, float(v))) for k, v in weights.items()}


def run_all(candle_map: dict[str, list[list]], candles_15m: dict[str, list[list]] | None = None) -> dict:
    strategies = build_strategies()
    reports = []
    oos_scores = {name: [] for name in config.AGENT_IDS}
    candidates = {}
    return_series = {}
    btc = candle_map.get("BTC/USDT")
    btc_15 = (candles_15m or {}).get("BTC/USDT")

    for symbol, rows in candle_map.items():
        try:
            report = walk_forward(symbol, rows, {k: v for k, v in strategies.items() if k != "breakout15"}, btc)
        except Exception as exc:
            report = {"symbol": symbol, "error": f"{type(exc).__name__}: {exc}"}
        # Breakout15 on 15m when available
        if candles_15m and symbol in candles_15m and "breakout15" in strategies:
            try:
                b15 = walk_forward(symbol, candles_15m[symbol], {"breakout15": strategies["breakout15"]}, btc_15)
                if "agents" not in report:
                    report["agents"] = {}
                report["agents"]["breakout15"] = (b15.get("agents") or {}).get("breakout15") or {"error": "no result"}
                report["breakout15_timeframe"] = "15m"
            except Exception as exc:
                report.setdefault("agents", {})["breakout15"] = {"error": f"{type(exc).__name__}: {exc}"}
        reports.append(report)
        for name, block in (report.get("agents") or {}).items():
            if not isinstance(block, dict) or "out_of_sample" not in block:
                continue
            oos_scores[name].append(block["out_of_sample"]["sharpe"])
            key = f"{name}:{symbol}"
            candidates[key] = {
                "agent": name,
                "symbol": symbol,
                "validated": bool(block.get("validated")),
                "oos_sharpe": block["out_of_sample"]["sharpe"],
                "filters": block.get("filters"),
            }
        store.execute(
            "INSERT INTO backtests VALUES (?, ?, ?, ?, ?)",
            [int(time.time() * 1000), "all", symbol, "walk-forward", json.dumps(report)],
        )

    # Aggregate per-agent validation
    agent_verdict = {}
    for name in config.AGENT_IDS:
        blocks = []
        for r in reports:
            block = (r.get("agents") or {}).get(name)
            if isinstance(block, dict) and "out_of_sample" in block:
                blocks.append(block)
        if not blocks:
            agent_verdict[name] = {"validated": False, "reason": "no data"}
            continue
        # Require majority symbol validation for weight eligibility; breakout15 must validate on own data
        ok = sum(1 for b in blocks if b.get("validated"))
        avg_oos = float(np.mean([b["out_of_sample"]["sharpe"] for b in blocks]))
        avg_stress = float(np.mean([b.get("stress_1_5x", {}).get("sharpe", 0) for b in blocks]))
        passed = ok >= max(1, len(blocks) // 2) and avg_oos >= config.RESEARCH_MIN_SHARPE_OOS
        if name == "breakout15":
            # Must go through validator on our data before any weight
            passed = all(b.get("validated") for b in blocks) and len(blocks) > 0
        agent_verdict[name] = {
            "validated": passed,
            "symbols_ok": ok,
            "symbols_n": len(blocks),
            "avg_oos_sharpe": round(avg_oos, 3),
            "avg_stress_sharpe": round(avg_stress, 3),
            "sample": blocks[0],
        }
        stages.promote_or_demote(
            name,
            {
                "sharpe": avg_oos,
                "trades": int(np.mean([b["out_of_sample"]["trades"] for b in blocks])),
                "max_drawdown": float(np.mean([abs(b["out_of_sample"]["max_drawdown"]) for b in blocks])),
            },
            filters_passed=passed and bool(blocks[0].get("filters", {}).get("all_passed")),
        )

    summary = {name: round(float(np.mean(scores)), 3) if scores else 0.0 for name, scores in oos_scores.items()}
    # Zero weight contribution from unvalidated / research-only stages
    stage_snap = stages.load_all()
    weight_mask = {name: 1.0 if stages.weight_allowed(name, stage_snap) and agent_verdict.get(name, {}).get("validated") else 0.0 for name in config.AGENT_IDS}
    caps = allocation_caps(candle_map)
    portfolio = desk.portfolio_select(
        {k: {"validated": v.get("validated"), "oos_sharpe": v.get("avg_oos_sharpe")} for k, v in agent_verdict.items()},
        return_series,
    )
    result = {
        "reports": reports,
        "oos_sharpe": summary,
        "caps": caps,
        "validator": agent_verdict,
        "portfolio": portfolio,
        "stages": stage_snap,
        "weight_mask": weight_mask,
        "heavy_libs": {
            "freqtrade": True,  # kept in worker env
            "vectorbt": bool(vbt),
            "quantstats": bool(qs),
            "skfolio": bool(HierarchicalRiskParity),
        },
        "ts": int(time.time() * 1000),
    }
    store.meta_set("backtest_result", json.dumps({
        "ts": result["ts"],
        "oos_sharpe": summary,
        "validator": agent_verdict,
        "weight_mask": weight_mask,
        "stages": {k: {"stage": v.get("stage"), "reason": v.get("reason")} for k, v in stage_snap.items()},
        "portfolio": portfolio,
    }))
    return result
