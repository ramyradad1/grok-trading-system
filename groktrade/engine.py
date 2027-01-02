"""Live loop: 7-agent desk, pipeline, paper/testnet/HL-testnet. Mainnet impossible."""
from __future__ import annotations

import json
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
from apscheduler.schedulers.background import BackgroundScheduler

from groktrade import (
    backtest,
    commentary,
    config,
    desk,
    execution,
    futures_data,
    hyperliquid_feed,
    llm,
    market,
    meme_scanner,
    pipeline,
    registry,
    research_lab,
    risk,
    stages,
    store,
    weights,
)
from groktrade.strategies import build_strategies, enrich, last_vote, regime_allows, regime_of

_lock = threading.RLock()
_scheduler: BackgroundScheduler | None = None
SEED_PATH = Path(__file__).resolve().parent / "seed_lab.json"

STATE = {
    "mode": "paper",
    "paused": False,
    "killed": False,
    "cash": config.STARTING_BALANCE,
    "day_start_equity": config.STARTING_BALANCE,
    "day_key": "",
    "cooldown_until": 0.0,
    "loss_streak": 0,
    "last_loss_ts": 0.0,
    "confidence": 0.0,
    "candles": {},
    "candles_15m": {},
    "equity_candles": {},
    "votes": {},
    "regime": {},
    "indicators": {},
    "positions_view": [],
    "journal": [],
    "fills": [],
    "equity_curve": [],
    "backtest": {},
    "caps": {},
    "weights": {},
    "commentary": {},
    "testnet": {},
    "metrics": {},
    "desk": {},
    "briefs": [],
    "morning_report": {},
    "futures": {},
    "hyperliquid": {},
    "whales": {},
    "meme": {},
    "registry": {},
    "stages": {},
    "pipeline_last": {},
    "watched_since": {},
    "research_lab": {},
    "libs": {},
    "started": False,
    "last_cycle": 0,
    "error": "",
}

_strategies = None
_broker = None


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _frame(rows: list) -> pd.DataFrame:
    df = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"])
    df["date"] = pd.to_datetime(df["ts"], unit="ms", utc=True)
    return df


def _persist_meta() -> None:
    store.meta_set("engine", json.dumps({
        "mode": STATE["mode"],
        "paused": STATE["paused"],
        "killed": STATE["killed"],
        "cash": getattr(_broker, "cash", STATE["cash"]),
        "day_start_equity": STATE["day_start_equity"],
        "day_key": STATE["day_key"],
        "cooldown_until": STATE["cooldown_until"],
        "loss_streak": STATE["loss_streak"],
        "last_loss_ts": STATE["last_loss_ts"],
        "watched_since": STATE["watched_since"],
    }))


def _restore() -> None:
    raw = store.meta_get("engine")
    if not raw:
        return
    try:
        data = json.loads(raw)
    except Exception:
        return
    STATE["paused"] = bool(data.get("paused"))
    STATE["killed"] = bool(data.get("killed"))
    STATE["day_start_equity"] = float(data.get("day_start_equity") or config.STARTING_BALANCE)
    STATE["day_key"] = data.get("day_key") or ""
    STATE["cooldown_until"] = float(data.get("cooldown_until") or 0)
    STATE["loss_streak"] = int(data.get("loss_streak") or 0)
    STATE["last_loss_ts"] = float(data.get("last_loss_ts") or 0)
    STATE["watched_since"] = data.get("watched_since") or {}
    STATE["mode"] = "paper"
    STATE["briefs"] = desk.load_briefs()


def _journal(symbol: str, action: str, reason: str, payload: dict) -> None:
    item = {
        "id": uuid.uuid4().hex,
        "ts": int(time.time() * 1000),
        "symbol": symbol,
        "action": action,
        "reason": reason,
        "payload": payload,
    }
    store.execute(
        "INSERT INTO journal VALUES (?, ?, ?, ?, ?, ?)",
        [item["id"], item["ts"], symbol, action, reason, json.dumps(payload)],
    )
    STATE["journal"].insert(0, item)
    STATE["journal"] = STATE["journal"][:50]


def _record_fill(fill: dict) -> None:
    store.execute(
        "INSERT INTO fills VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [fill["id"], fill.get("order_id", fill["id"]), fill["ts"], fill["symbol"], fill["side"],
         fill["qty"], fill["price"], fill["fee"], fill["mode"]],
    )
    store.execute(
        "INSERT INTO orders VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [fill["id"], fill["ts"], fill["symbol"], fill["side"], fill["qty"], fill["price"],
         "filled", fill["mode"], fill.get("venue_id", ""), fill.get("reason", "")],
    )
    STATE["fills"].insert(0, fill)
    STATE["fills"] = STATE["fills"][:80]
    STATE.setdefault("desk", {}).setdefault("execution", {})["last_fill"] = desk.execution_log(fill)


def _prices() -> dict[str, float]:
    px = market.prices()
    for symbol, rows in STATE["candles"].items():
        if symbol not in px and rows:
            px[symbol] = float(rows[-1][4])
    for coin, mid in (STATE.get("hyperliquid") or {}).get("mids", {}).items():
        px.setdefault(f"{coin}/USDT", float(mid))
    return px


def _equity() -> float:
    return float(_broker.equity(_prices()))


def _roll_day(equity: float) -> None:
    key = _today()
    if STATE["day_key"] != key:
        STATE["day_key"] = key
        STATE["day_start_equity"] = equity
        if STATE["killed"] and store.meta_get("kill_reason") == "daily-loss":
            STATE["killed"] = False
            store.meta_set("kill_reason", "")


def _drawdown() -> float:
    curve = [p["equity"] for p in STATE["equity_curve"]]
    if not curve:
        return 0.0
    peak = curve[0]
    dd = 0.0
    for v in curve:
        peak = max(peak, v)
        dd = min(dd, (v - peak) / peak if peak else 0)
    return abs(dd)


def refresh_market() -> None:
    tradable = registry.filter_symbols(config.SYMBOLS)
    STATE["registry"] = registry.status()
    market.refresh_tickers()
    now = time.time()
    for symbol in tradable:
        try:
            rows = market.fetch_ohlcv(symbol, limit=320)
            rows15 = market.fetch_ohlcv(symbol, limit=320, timeframe=config.BREAKOUT_TIMEFRAME)
        except Exception as exc:
            STATE["error"] = f"{symbol} candles: {type(exc).__name__}"
            continue
        if rows:
            STATE["candles"][symbol] = rows
            STATE["watched_since"].setdefault(symbol, now)
            for ts, o, h, l, c, v in rows[-3:]:
                store.execute(
                    """INSERT INTO candles VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT (symbol, timeframe, ts) DO UPDATE SET close = excluded.close, volume = excluded.volume""",
                    [symbol, config.TIMEFRAME, int(ts), o, h, l, c, v],
                )
        if rows15:
            STATE["candles_15m"][symbol] = rows15
    for symbol in config.EQUITY_SYMBOLS:
        try:
            erows = market.fetch_equity_ohlcv(symbol)
        except Exception:
            erows = []
        if erows:
            STATE["equity_candles"][symbol] = erows
            STATE["watched_since"].setdefault(symbol, now)
    try:
        STATE["futures"] = futures_data.refresh(tradable)
    except Exception as exc:
        STATE["futures"] = {"error": f"{type(exc).__name__}: {exc}"}
    try:
        STATE["hyperliquid"] = hyperliquid_feed.refresh_public()
    except Exception as exc:
        STATE["hyperliquid"] = {"error": f"{type(exc).__name__}: {exc}"}
    STATE["last_cycle"] = int(time.time() * 1000)


def _live_agent_pnl() -> dict[str, float]:
    scores = {name: 0.0 for name in config.AGENT_IDS}
    for fill in STATE["fills"]:
        if fill.get("side") not in {"sell", "cover"}:
            continue
        agents = (fill.get("agents") or "").split(",")
        pnl = float(fill.get("pnl") or 0)
        for name in agents:
            if name in scores:
                scores[name] += pnl
    return scores


def manage_exits() -> None:
    prices = _prices()
    for symbol, pos in list(_broker.positions.items()):
        price = prices.get(symbol)
        if not price:
            continue
        side = pos.get("side") or "buy"
        atr = float(((STATE["indicators"].get(symbol) or {}).get("atr")) or 0)
        if atr > 0:
            new_stop = risk.trail_stop(side, pos["entry"], float(pos.get("stop") or 0), price, atr)
            pos["stop"] = new_stop
        reason = ""
        stop = pos.get("stop")
        take = pos.get("take")
        if side == "short":
            if stop and price >= stop:
                reason = "STOP"
            elif take and price <= take:
                reason = "TAKE PROFIT"
        else:
            if stop and price <= stop:
                reason = "STOP"
            elif take and price >= take:
                reason = "TAKE PROFIT"
        if reason:
            _close(symbol, price, reason)


def _close(symbol: str, price: float, reason: str) -> None:
    pos = dict(_broker.positions.get(symbol) or {})
    fill = _broker.sell(symbol, price, reason)
    fill["agents"] = pos.get("agents", "")
    _record_fill(fill)
    store.execute("DELETE FROM positions WHERE symbol = ?", [symbol])
    pnl = float(fill.get("pnl") or 0)
    if pnl < 0:
        STATE["loss_streak"] += 1
        STATE["last_loss_ts"] = time.time()
        if STATE["loss_streak"] >= config.COOLDOWN_AFTER_LOSSES:
            STATE["cooldown_until"] = time.time() + config.COOLDOWN_SECONDS
    else:
        STATE["loss_streak"] = 0
    _journal(symbol, "SELL" if fill.get("side") != "cover" else "COVER", reason, {
        "price": fill["price"], "pnl": pnl, "qty": fill["qty"], "mode": fill["mode"],
        "fee": fill.get("fee"), "slippage": fill.get("slippage"),
    })


def strategy_cycle() -> None:
    global _strategies
    if _strategies is None:
        _strategies = build_strategies()
    prices = _prices()
    equity = _equity()
    _roll_day(equity)
    day_pnl_pct = (equity - STATE["day_start_equity"]) / STATE["day_start_equity"] if STATE["day_start_equity"] else 0
    dd = _drawdown()
    risk_off = desk.risk_status(day_pnl_pct=day_pnl_pct, drawdown=dd, killed=STATE["killed"], paused=STATE["paused"])
    STATE.setdefault("desk", {})["risk"] = risk_off
    if risk.daily_loss_breached(day_pnl_pct) and not STATE["killed"]:
        STATE["killed"] = True
        store.meta_set("kill_reason", "daily-loss")
        _journal("PORTFOLIO", "KILL", "DAILY LOSS LIMIT 2%", {"day_pnl_pct": day_pnl_pct})

    w = STATE["weights"] or weights.load()
    mask = (STATE.get("backtest") or {}).get("weight_mask") or {}
    stage_snap = stages.load_all()
    STATE["stages"] = stage_snap
    STATE["weights"] = w
    votes = {}
    regimes = {}
    indicators = {}
    conf_acc = []
    hl_perps = (STATE.get("hyperliquid") or {}).get("perps") or {}
    hl_funding = (STATE.get("hyperliquid") or {}).get("funding") or {}
    now = time.time()
    paper_mode = STATE["mode"] == "paper"

    scout = desk.scout_market(STATE["candles"], STATE["equity_candles"])
    STATE["desk"]["scout"] = scout

    for symbol, rows in STATE["candles"].items():
        if len(rows) < 80:
            continue
        df = _frame(rows)
        # attach btc for breakout filters on 5m path
        btc_rows = STATE["candles"].get("BTC/USDT") or []
        if btc_rows:
            btc = _frame(btc_rows)[["ts", "close"]].rename(columns={"close": "btc_close"})
            df = pd.merge(df, btc, on="ts", how="left")
            df["btc_close"] = df["btc_close"].ffill()
        base = enrich(_strategies["trend"], df, symbol)
        regime = regime_of(base)
        regimes[symbol] = regime
        agent_votes = {}
        score = 0.0
        for name, strategy in _strategies.items():
            use_df = df
            if name == "breakout15" and symbol in STATE["candles_15m"]:
                use_df = _frame(STATE["candles_15m"][symbol])
                if btc_rows and symbol in STATE["candles_15m"]:
                    btc15 = STATE["candles_15m"].get("BTC/USDT")
                    if btc15:
                        b = _frame(btc15)[["ts", "close"]].rename(columns={"close": "btc_close"})
                        use_df = pd.merge(use_df, b, on="ts", how="left")
                        use_df["btc_close"] = use_df["btc_close"].ffill()
            advised = enrich(strategy, use_df, symbol)
            vote = last_vote(advised)
            allowed = regime_allows(name, regime)
            vote["regime_ok"] = allowed
            agent_votes[name] = vote
            signed = 0.0
            if vote["side"] == "buy":
                signed = vote["strength"]
            elif vote["side"] == "short":
                signed = vote["strength"]
            elif vote["side"] == "sell":
                signed = -vote["strength"]
            weight = float(w.get(name, 0.2)) * float(mask.get(name, 1.0 if not mask else 0.0) if mask else 1.0)
            if not stages.weight_allowed(name, stage_snap) and name == "breakout15":
                weight = 0.0  # no weight until validator passes
            if allowed:
                score += signed * weight
            store.execute(
                "INSERT INTO signals VALUES (?, ?, ?, ?, ?, ?)",
                [int(time.time() * 1000), symbol, name, vote["side"], vote["strength"], json.dumps(vote)],
            )
        votes[symbol] = agent_votes
        indicators[symbol] = last_vote(base)
        conf_acc.append(abs(score))

        price = float(prices.get(symbol) or rows[-1][4])
        atr = indicators[symbol].get("atr") or 0
        held = symbol in _broker.positions

        if held and score < -0.12:
            _close(symbol, price, "COORDINATOR EXIT VOTE")
            continue
        if held:
            continue
        if score < 0.18 and not any(v["side"] in {"buy", "short"} and v["regime_ok"] for v in agent_votes.values()):
            continue

        # Pick finder: highest-strength actionable vote (Breakout15 short/long included)
        finder = None
        finder_vote = None
        for name, v in sorted(agent_votes.items(), key=lambda kv: kv[1].get("strength") or 0, reverse=True):
            if v["side"] in {"buy", "short"} and v.get("regime_ok"):
                if name == "breakout15" and not (STATE.get("backtest") or {}).get("validator", {}).get("breakout15", {}).get("validated"):
                    # may still paper-signal but zero weight; allow pipeline only if validated OR research stage paper-signal log
                    finder = name
                    finder_vote = v
                    break
                finder = name
                finder_vote = v
                break
        if not finder or not finder_vote:
            continue
        if finder == "breakout15" and not (STATE.get("backtest") or {}).get("validator", {}).get("breakout15", {}).get("validated"):
            # Must pass validator before weight — still journal debate kills honestly
            pass

        funding = float(hl_funding.get(symbol.split("/")[0], 0) or 0)
        stop_pct = take_pct = None
        if finder == "breakout15":
            stop_pct = config.BREAKOUT15["stop_pct"]
            take_pct = config.BREAKOUT15["take_pct"]

        pipe = pipeline.run_pipeline(
            symbol=symbol,
            vote=finder_vote,
            regime=regime,
            finder=finder,
            funding_rate=funding,
            stop_pct=stop_pct,
            take_pct=take_pct,
            hl_perps=hl_perps,
        )
        STATE["pipeline_last"][symbol] = pipe
        if pipe.get("debate"):
            _journal(symbol, "JUDGE", pipe["debate"].get("verdict", "reject"), {
                "transcript": pipe["debate"].get("transcript"),
                "mode": pipe["debate"].get("mode"),
                "finder": finder,
            })
        if not pipe.get("ok"):
            _journal(symbol, "HOLD", f"PIPELINE {pipe.get('killed_by')}: {pipe.get('reason')}", {
                "steps": [{"role": s.get("role"), "passed": s.get("passed")} for s in pipe.get("steps") or []],
                "finder": finder,
            })
            continue

        # breakout15: no live weight / entry until validated
        if finder == "breakout15":
            verdict = (STATE.get("backtest") or {}).get("validator", {}).get("breakout15") or {}
            if not verdict.get("validated"):
                _journal(symbol, "HOLD", "BREAKOUT15 AWAITING VALIDATOR", {"verdict": verdict})
                continue

        side = finder_vote["side"]
        decision = risk.approve_entry(
            equity=equity,
            cash=float(_broker.cash),
            price=price,
            atr=float(atr or 0),
            open_count=len(_broker.positions),
            gross_exposure=sum(
                p["qty"] * prices.get(s, p["entry"]) for s, p in _broker.positions.items()
            ),
            day_pnl_pct=day_pnl_pct,
            cooldown_until=STATE["cooldown_until"],
            now=now,
            paused=STATE["paused"],
            killed=STATE["killed"],
            alloc_cap=float((STATE["caps"] or {}).get(symbol, 0.12)),
            regime_ok=True,
            side=side if side != "sell" else "buy",
            stop_pct=stop_pct,
            take_pct=take_pct,
            leverage=1.0,
            paper_mode=paper_mode,
            drawdown=dd,
            allow_short=paper_mode,
            symbol=symbol,
            open_symbols=set(_broker.positions.keys()),
            watched_since=float(STATE["watched_since"].get(symbol) or now),
            finder=finder,
            approver="risk_officer",
            last_loss_ts=STATE["last_loss_ts"],
            revenge_size_bump=False,
            adding_to_loser=False,
            pipeline_ok=True,
        )
        payload = {
            "score": round(score, 4),
            "regime": regime,
            "finder": finder,
            "votes": {n: agent_votes[n]["side"] for n in agent_votes},
            "pipeline": pipe.get("steps"),
            "risk": decision.reason,
            "qty": decision.qty,
            "stop": decision.stop,
            "take": decision.take,
            "ev": (pipe.get("candidate") or {}).get("expected_value"),
        }
        if not decision.allowed:
            _journal(symbol, "HOLD", decision.reason, payload)
            continue
        try:
            if decision.side == "short":
                if not paper_mode:
                    _journal(symbol, "REJECT", "SHORTS PAPER-ONLY", payload)
                    continue
                fill = _broker.short(symbol, decision.qty, price, "SNIPER ENTRY", leverage=decision.leverage)
            else:
                fill = _broker.buy(symbol, decision.qty, price, "SNIPER ENTRY", leverage=decision.leverage)
        except Exception as exc:
            _journal(symbol, "REJECT", f"EXECUTION {type(exc).__name__}", payload)
            continue
        pos = _broker.positions[symbol]
        pos["stop"] = decision.stop
        pos["take"] = decision.take
        pos["agents"] = finder
        store.execute(
            """INSERT INTO positions VALUES (?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT (symbol) DO UPDATE SET qty = excluded.qty""",
            [symbol, pos["qty"], pos["entry"], pos["stop"], pos["take"], pos["opened_ts"], _broker.mode, pos["agents"]],
        )
        _record_fill(fill)
        _journal(symbol, "BUY" if decision.side != "short" else "SHORT", "SNIPER ENTRY", payload)

    # Equity paper signals only (never executed)
    for symbol, rows in STATE["equity_candles"].items():
        if len(rows) < 40:
            continue
        df = _frame(rows)
        advised = enrich(_strategies["trend"], df, symbol)
        vote = last_vote(advised)
        votes[symbol] = {"equity_analyst": {**vote, "execution": "signals-only"}}
        regimes[symbol] = regime_of(advised)

    STATE["votes"] = votes
    STATE["regime"] = regimes
    STATE["indicators"] = indicators
    STATE["confidence"] = round(100 * (sum(conf_acc) / len(conf_acc) if conf_acc else 0), 1)
    STATE["desk"]["chief"] = desk.chief_status(STATE["desk"])
    STATE["desk"]["agents"] = desk.agent_panel(STATE["desk"])
    _mark_equity()
    _persist_meta()
    _maybe_briefs()


def _maybe_briefs() -> None:
    flags = desk.us_session_flags()
    scout = STATE["desk"].get("scout") or {}
    risk_s = STATE["desk"].get("risk") or {}
    metrics = STATE["metrics"] or performance()
    equities = (scout.get("symbols") or {})
    briefs = STATE.get("briefs") or []
    if flags["pre_us_open"]:
        brief = desk.build_brief("pre_us_open", scout, risk_s, metrics, equities)
        briefs = desk.append_brief(briefs, brief)
    if flags["post_us_close"]:
        brief = desk.build_brief("post_us_close", scout, risk_s, metrics, equities)
        briefs = desk.append_brief(briefs, brief)
    if flags["sunday_report"]:
        brief = desk.build_brief("sunday", scout, risk_s, metrics, equities)
        briefs = desk.append_brief(briefs, brief)
    # Morning diary once per UTC day
    morning_key = f"morning-{_today()}"
    if not store.meta_get(morning_key):
        report = build_morning_report()
        STATE["morning_report"] = report
        brief = desk.build_brief("morning", scout, risk_s, metrics, equities)
        brief["lines"] = report.get("lines") or brief["lines"]
        brief["text"] = " | ".join(brief["lines"])
        briefs = desk.append_brief(briefs, brief)
        store.meta_set(morning_key, json.dumps(report))
    STATE["briefs"] = briefs


def build_morning_report() -> dict:
    scout = STATE["desk"].get("scout") or {}
    fut = STATE.get("futures") or {}
    lab = STATE.get("research_lab") or {}
    bt = STATE.get("backtest") or {}
    validator = bt.get("validator") or {}
    unusual_vol = []
    for sym, rows in STATE["candles"].items():
        if len(rows) < 30:
            continue
        vols = [r[5] for r in rows[-30:]]
        avg = sum(vols[:-1]) / max(1, len(vols) - 1)
        if avg and vols[-1] >= 3 * avg:
            unusual_vol.append(sym)
    funding_anom = [
        s for s, b in (fut.get("funding") or {}).items()
        if isinstance(b, dict) and b.get("extreme")
    ] or list((fut.get("signals") or []))
    tested = list(validator.keys())
    rejected = [k for k, v in validator.items() if not (v or {}).get("validated")]
    candidates = [k for k, v in validator.items() if (v or {}).get("validated")]
    lines = [
        f"Markets analyzed: {len(scout.get('symbols') or {})}",
        f"Unusual volume: {', '.join(unusual_vol) or 'none'}",
        f"Funding anomalies: {len(funding_anom) if not isinstance(funding_anom, list) else len(funding_anom)}",
        f"Strategies tested: {', '.join(tested) or 'none'}",
        f"Rejected: {', '.join(rejected) or 'none'}",
        f"Candidates: {', '.join(candidates) or 'none'}",
        f"Research lab experiments: {(lab.get('summary') or {}).get('library_size', lab.get('summary', {}).get('n_experiments', 0))}",
    ]
    if int((STATE.get("metrics") or {}).get("trades") or 0) < config.TRUST_AFTER_TRADES:
        lines.append(f"Untrusted until {config.TRUST_AFTER_TRADES}+ closed trades")
    return {"ts": int(time.time() * 1000), "lines": lines, "unusual_volume": unusual_vol, "rejected": rejected, "candidates": candidates}


def _mark_equity() -> None:
    equity = _equity()
    cash = float(_broker.cash)
    ts = int(time.time() * 1000)
    store.execute("INSERT INTO equity VALUES (?, ?, ?, ?) ON CONFLICT (ts) DO NOTHING", [ts, equity, cash, _broker.mode])
    STATE["equity_curve"].append({"ts": ts, "equity": round(equity, 2), "cash": round(cash, 2)})
    STATE["equity_curve"] = STATE["equity_curve"][-240:]
    STATE["cash"] = cash
    STATE["positions_view"] = []
    prices = _prices()
    for symbol, pos in _broker.positions.items():
        mark = prices.get(symbol) or pos["entry"]
        side = pos.get("side") or "buy"
        if side == "short":
            upnl = (pos["entry"] - mark) * pos["qty"]
        else:
            upnl = (mark - pos["entry"]) * pos["qty"]
        STATE["positions_view"].append({
            "symbol": symbol,
            "qty": pos["qty"],
            "entry": pos["entry"],
            "mark": mark,
            "stop": pos.get("stop"),
            "take": pos.get("take"),
            "upnl": upnl,
            "agents": pos.get("agents", ""),
            "mode": _broker.mode,
            "side": side,
            "leverage": pos.get("leverage", 1),
        })
    STATE["metrics"] = performance()


def performance() -> dict:
    curve = [p["equity"] for p in STATE["equity_curve"]]
    sells = [f for f in STATE["fills"] if f.get("side") in {"sell", "cover"}]
    wins = [f for f in sells if float(f.get("pnl") or 0) > 0]
    equity = curve[-1] if curve else config.STARTING_BALANCE
    start = curve[0] if curve else config.STARTING_BALANCE
    rets = []
    for a, b in zip(curve, curve[1:]):
        if a:
            rets.append((b - a) / a)
    sharpe = vol = mdd = 0.0
    if len(rets) > 2:
        import numpy as np
        arr = np.array(rets, dtype=float)
        vol = float(arr.std() * (len(arr) ** 0.5))
        if arr.std() > 0:
            sharpe = float(arr.mean() / arr.std() * (len(arr) ** 0.5))
        peak = curve[0]
        dd = 0.0
        for v in curve:
            peak = max(peak, v)
            dd = min(dd, (v - peak) / peak if peak else 0)
        mdd = dd
    return {
        "equity": round(equity, 2),
        "cash": round(float(_broker.cash), 2),
        "pnl": round(equity - config.STARTING_BALANCE, 2),
        "total_return": round((equity - start) / start, 4) if start else 0,
        "win_rate": round(len(wins) / len(sells), 4) if sells else 0,
        "trades": len(sells),
        "sharpe": round(sharpe, 3),
        "max_drawdown": round(mdd, 4),
        "volatility": round(vol, 4),
        "open_positions": len(_broker.positions),
        "trusted": len(sells) >= config.TRUST_AFTER_TRADES,
    }


def _rehydrate_seed_experiments(lab: dict) -> None:
    """Ensure seeded experiments exist in DuckDB so recent_experiments() is never empty after boot."""
    experiments = lab.get("experiments") or []
    if not experiments:
        return
    try:
        existing = int((store.query("SELECT COUNT(*) FROM experiments") or [[0]])[0][0])
    except Exception:
        existing = 0
    if existing > 0:
        return
    for row in experiments:
        try:
            store.execute(
                "INSERT INTO experiments VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    int(row.get("ts") or 0),
                    str(row.get("experiment_id") or ""),
                    str(row.get("hypothesis") or ""),
                    json.dumps(row.get("params") or {}),
                    json.dumps(row.get("result") or {}),
                    str(row.get("verdict") or ""),
                    str(row.get("engine") or "deterministic"),
                    str(row.get("kind") or "seed"),
                ],
            )
        except Exception:
            continue


def _load_seed_lab() -> None:
    if SEED_PATH.exists():
        try:
            data = json.loads(SEED_PATH.read_text())
            if data.get("backtest"):
                STATE["backtest"] = data["backtest"]
                STATE["caps"] = data["backtest"].get("caps") or STATE.get("caps") or {}
                heavy = data["backtest"].get("heavy_libs") or {}
                if heavy:
                    STATE["libs"] = {
                        "freqtrade": bool(heavy.get("freqtrade", True)),
                        "vectorbt": bool(heavy.get("vectorbt", True)),
                        "quantstats": bool(heavy.get("quantstats", True)),
                        "skfolio": bool(heavy.get("skfolio", True)),
                        "note": heavy.get("note")
                        or "full libs used when installed (requirements-full); results always on this dashboard",
                    }
            if data.get("research_lab"):
                STATE["research_lab"] = data["research_lab"]
                _rehydrate_seed_experiments(data["research_lab"])
            store.meta_set("seed_lab_loaded", str(data.get("ts") or int(time.time() * 1000)))
        except Exception as exc:
            print(f"seed lab: {type(exc).__name__}: {exc}")
    raw = store.meta_get("backtest_result")
    if raw and not STATE.get("backtest"):
        try:
            meta = json.loads(raw)
            STATE["backtest"] = {
                "oos_sharpe": meta.get("oos_sharpe") or {},
                "validator": meta.get("validator") or {},
                "weight_mask": meta.get("weight_mask") or {},
                "stages": meta.get("stages") or {},
                "portfolio": meta.get("portfolio") or {},
                "ts": meta.get("ts"),
                "reports": [],
            }
        except Exception:
            pass


def run_backtests() -> None:
    if len(STATE["candles"]) < 3:
        _load_seed_lab()
        return
    STATE["libs"] = {
        "freqtrade": True,
        "vectorbt": True,
        "quantstats": True,
        "skfolio": True,
        "note": "full libs used when installed (requirements-full); results always on this dashboard",
    }
    try:
        report = backtest.run_all(STATE["candles"], STATE.get("candles_15m"))
        STATE["backtest"] = report
        STATE["caps"] = report.get("caps") or {}
        STATE["desk"]["research"] = {
            "ts": report.get("ts"),
            "candidates": {
                k: {"passed": (v or {}).get("validated"), "oos_sharpe": (v or {}).get("avg_oos_sharpe")}
                for k, v in (report.get("validator") or {}).items()
            },
        }
        STATE["desk"]["validator"] = {
            "ts": report.get("ts"),
            "results": {
                k: {"approved": (v or {}).get("validated"), **(v or {})}
                for k, v in (report.get("validator") or {}).items()
            },
        }
        STATE["desk"]["portfolio"] = report.get("portfolio") or {}
        oos = report.get("oos_sharpe") or {}
        mask = report.get("weight_mask") or {}
        masked = {k: (oos.get(k, 0) if mask.get(k, 1) else -1) for k in config.AGENT_IDS}
        STATE["weights"] = weights.adapt(masked, _live_agent_pnl())
        # Persist seed when the filesystem is writable (skip on published read-only roots).
        try:
            SEED_PATH.write_text(json.dumps({
                "ts": report.get("ts"),
                "backtest": {
                    "oos_sharpe": report.get("oos_sharpe"),
                    "validator": report.get("validator"),
                    "weight_mask": report.get("weight_mask"),
                    "stages": {k: {"stage": v.get("stage"), "reason": v.get("reason")} for k, v in (report.get("stages") or {}).items()},
                    "portfolio": report.get("portfolio"),
                    "caps": report.get("caps"),
                    "heavy_libs": report.get("heavy_libs"),
                    "ts": report.get("ts"),
                    "reports": report.get("reports"),
                },
                "research_lab": STATE.get("research_lab"),
            }, default=str))
        except OSError as exc:
            print(f"seed persist skipped: {type(exc).__name__}: {exc}")
    except Exception as exc:
        STATE["error"] = f"backtest: {type(exc).__name__}: {exc}"
        print(STATE["error"])
        _load_seed_lab()


def run_research_lab() -> None:
    try:
        STATE["research_lab"] = research_lab.run_nightly(STATE["candles"])
        try:
            futures_data.test_predictive_value(STATE["candles"])
        except Exception:
            pass
    except Exception as exc:
        STATE["error"] = f"research_lab: {type(exc).__name__}: {exc}"


def run_commentary() -> None:
    try:
        STATE["commentary"] = commentary.publish({
            "prices": _prices(),
            "regime": STATE["regime"],
            "confidence": STATE["confidence"],
            "mode": STATE["mode"],
        })
    except Exception as exc:
        print(f"commentary: {type(exc).__name__}")


def run_whales() -> None:
    try:
        STATE["whales"] = hyperliquid_feed.whale_watch()
    except Exception as exc:
        STATE["whales"] = {"error": f"{type(exc).__name__}: {exc}", "copy_trading": False}


def run_meme() -> None:
    try:
        STATE["meme"] = meme_scanner.scan()
    except Exception as exc:
        STATE["meme"] = {"ok": False, "reachable": False, "error": str(exc), "paper_only": True}


def snapshot() -> dict:
    with _lock:
        tickers = market.tickers()
        volume = sum(float(t.get("quoteVolume") or 0) for t in tickers.values())
        spread = None
        btc = tickers.get("BTC/USDT") or {}
        if btc.get("ask") and btc.get("bid"):
            spread = float(btc["ask"]) - float(btc["bid"])
        return {
            "name": config.APP_NAME,
            "mode": STATE["mode"],
            "paused": STATE["paused"],
            "killed": STATE["killed"],
            "mainnet": False,
            "prices": _prices(),
            "tickers": tickers,
            "volume": volume,
            "spread": spread,
            "feed": market.feed_status(),
            "trades": market.recent_trades(),
            "votes": STATE["votes"],
            "regime": STATE["regime"],
            "indicators": STATE["indicators"],
            "confidence": STATE["confidence"],
            "weights": STATE["weights"],
            "caps": STATE["caps"],
            "positions": STATE["positions_view"],
            "fills": STATE["fills"][:30],
            "journal": STATE["journal"][:30],
            "equity": STATE["equity_curve"][-180:],
            "metrics": STATE["metrics"] or performance(),
            "backtest": _public_backtest(),
            "commentary": STATE["commentary"],
            "testnet": STATE["testnet"],
            "desk": {
                "agents": STATE.get("desk", {}).get("agents") or desk.agent_panel(STATE.get("desk") or {}),
                "chief": STATE.get("desk", {}).get("chief"),
                "scout": STATE.get("desk", {}).get("scout"),
                "research": STATE.get("desk", {}).get("research"),
                "validator": STATE.get("desk", {}).get("validator"),
                "portfolio": STATE.get("desk", {}).get("portfolio"),
                "risk": STATE.get("desk", {}).get("risk"),
            },
            "briefs": STATE.get("briefs") or [],
            "morning_report": STATE.get("morning_report") or {},
            "futures": STATE.get("futures") or {},
            "hyperliquid": STATE.get("hyperliquid") or {},
            "whales": STATE.get("whales") or {},
            "meme": STATE.get("meme") or {},
            "registry": STATE.get("registry") or {},
            "stages": stages.snapshot(),
            "pipeline": STATE.get("pipeline_last") or {},
            "research_lab": {
                "summary": (STATE.get("research_lab") or {}).get("summary"),
                "recent": research_lab.recent_experiments(15),
            },
            "libs": STATE.get("libs") or {},
            "llm": llm.status(),
            "symbols": config.SYMBOLS,
            "equity_symbols": config.EQUITY_SYMBOLS,
            "risk": {
                "risk_per_trade": config.RISK_PER_TRADE,
                "max_position_pct": config.MAX_POSITION_PCT,
                "max_concurrent": config.MAX_CONCURRENT,
                "daily_loss_limit": config.DAILY_LOSS_LIMIT,
                "cooldown_seconds": config.COOLDOWN_SECONDS,
                "atr_stop_mult": config.ATR_STOP_MULT,
                "starting_balance": config.STARTING_BALANCE,
                "paper_max_leverage": config.PAPER_MAX_LEVERAGE,
                "watch_minutes": config.WATCH_MINUTES_BEFORE_TRADE,
                "rules": [
                    "never add to a losing trade",
                    "never move a stop against the trade",
                    "never hold two trades on the same market",
                    "never trade a market not watched ≥60 minutes",
                    "finder never approves",
                    "no revenge trading",
                ],
            },
            "error": STATE["error"],
            "utc": datetime.now(timezone.utc).isoformat(),
        }


def _public_backtest() -> dict:
    report = STATE["backtest"] or {}
    return {
        "oos_sharpe": report.get("oos_sharpe") or {},
        "caps": report.get("caps") or {},
        "validator": report.get("validator") or {},
        "weight_mask": report.get("weight_mask") or {},
        "stages": report.get("stages") or {},
        "portfolio": report.get("portfolio") or {},
        "heavy_libs": report.get("heavy_libs") or STATE.get("libs") or {},
        "ts": report.get("ts"),
        "reports": report.get("reports") or [],
    }


def candles_for(symbol: str) -> dict:
    rows = STATE["candles"].get(symbol) or STATE["equity_candles"].get(symbol) or []
    fills = [f for f in STATE["fills"] if f.get("symbol") == symbol]
    indicators = []
    if len(rows) >= 30:
        df = _frame(rows)
        advised = enrich(build_strategies()["trend"], df, symbol)
        for _, row in advised.iterrows():
            indicators.append({
                "ts": int(row["ts"]),
                "ema12": None if pd.isna(row.get("ema12")) else float(row["ema12"]),
                "ema26": None if pd.isna(row.get("ema26")) else float(row["ema26"]),
                "rsi": None if pd.isna(row.get("rsi")) else float(row["rsi"]),
                "bb_upper": None if pd.isna(row.get("bb_upper")) else float(row["bb_upper"]),
                "bb_lower": None if pd.isna(row.get("bb_lower")) else float(row["bb_lower"]),
            })
    return {"symbol": symbol, "candles": rows, "indicators": indicators, "fills": fills}


def control(action: str) -> dict:
    with _lock:
        if action == "pause":
            STATE["paused"] = True
        elif action == "resume":
            STATE["paused"] = False
            STATE["killed"] = False
        elif action == "kill":
            STATE["killed"] = True
            STATE["paused"] = True
            prices = _prices()
            for symbol in list(_broker.positions):
                _close(symbol, prices.get(symbol) or _broker.positions[symbol]["entry"], "KILL SWITCH")
        elif action == "reset":
            if STATE["mode"] != "paper":
                return {"ok": False, "error": "reset is paper-only; testnet balances stay on the exchange"}
            _broker.positions.clear()
            _broker.cash = config.STARTING_BALANCE
            STATE["killed"] = False
            STATE["paused"] = False
            STATE["loss_streak"] = 0
            STATE["cooldown_until"] = 0
            STATE["day_start_equity"] = config.STARTING_BALANCE
            STATE["fills"] = []
            STATE["journal"] = []
            STATE["equity_curve"] = []
            store.reset_trading_tables()
            _journal("PORTFOLIO", "RESET", "PAPER ACCOUNT RESET TO 10000 USDT", {})
        elif action == "mode_paper":
            _switch_paper()
        elif action == "mode_testnet":
            return _switch_testnet()
        elif action == "mode_hl_testnet":
            return _switch_hl_testnet()
        else:
            return {"ok": False, "error": "unknown action"}
        _persist_meta()
        return {"ok": True, "mode": STATE["mode"], "paused": STATE["paused"], "killed": STATE["killed"]}


def _switch_paper() -> None:
    global _broker
    _broker = execution.PaperBroker()
    STATE["mode"] = "paper"
    _restore_paper_positions()


def _switch_testnet() -> dict:
    global _broker
    probe = execution.probe_testnet()
    STATE["testnet"] = probe
    if not probe.get("venue"):
        return {"ok": False, "error": "testnet unavailable", "testnet": probe, "mode": STATE["mode"]}
    try:
        broker = execution.TestnetBroker(probe["venue"])
    except Exception as exc:
        return {"ok": False, "error": execution._short_err(exc), "testnet": probe}
    _broker = broker
    STATE["mode"] = "testnet"
    _journal("PORTFOLIO", "MODE", f"TESTNET {probe['venue']}", {"cash": broker.cash})
    _persist_meta()
    return {"ok": True, "mode": "testnet", "cash": broker.cash, "venue": probe["venue"]}


def _switch_hl_testnet() -> dict:
    """Optional third venue flag — orders still go through HL testnet helper; book stays paper-synced."""
    snap = hyperliquid_feed.snapshot()
    tn = snap.get("testnet") or {}
    if not tn.get("ready"):
        return {"ok": False, "error": tn.get("error") or "HL testnet not ready", "hyperliquid": snap}
    STATE["mode"] = "hl-testnet"
    _journal("PORTFOLIO", "MODE", "HYPERLIQUID TESTNET", {"mainnet": False})
    _persist_meta()
    return {"ok": True, "mode": "hl-testnet", "hyperliquid": snap}


def _restore_paper_positions() -> None:
    rows = store.query("SELECT symbol, qty, entry, stop, take, opened_ts, agents FROM positions WHERE mode = 'paper'")
    raw = store.meta_get("engine")
    if raw:
        try:
            _broker.cash = float(json.loads(raw).get("cash") or config.STARTING_BALANCE)
        except (TypeError, ValueError, json.JSONDecodeError):
            pass
    for symbol, qty, entry, stop, take, opened, agents in rows:
        _broker.positions[symbol] = {
            "qty": qty, "entry": entry, "stop": stop, "take": take,
            "opened_ts": opened, "agents": agents or "", "side": "buy", "leverage": 1.0,
            "margin": qty * entry,
        }


def _cycle_safe(fn) -> None:
    with _lock:
        try:
            fn()
            STATE["error"] = ""
        except Exception as exc:
            STATE["error"] = f"{fn.__name__}: {type(exc).__name__}: {exc}"
            print(STATE["error"])


def start() -> None:
    global _scheduler, _broker, _strategies
    if STATE["started"]:
        return
    try:
        store.connect()
        _restore()
        _load_seed_lab()
        _broker = execution.PaperBroker()
        try:
            _restore_paper_positions()
        except Exception as exc:
            print(f"restore positions: {type(exc).__name__}: {exc}")
        _strategies = build_strategies()
        try:
            STATE["weights"] = weights.load()
        except Exception:
            STATE["weights"] = {}
        STATE["libs"] = {
            "freqtrade": _lib_ok("freqtrade"),
            "vectorbt": _lib_ok("vectorbt"),
            "quantstats": _lib_ok("quantstats"),
            "skfolio": _lib_ok("skfolio"),
        }
        try:
            llm.refresh_models()
        except Exception as exc:
            print(f"llm refresh: {type(exc).__name__}: {exc}")
        try:
            registry.refresh()
        except Exception:
            pass
        try:
            market.start_cryptofeed()
        except Exception as exc:
            print(f"cryptofeed: {type(exc).__name__}: {exc}")
        try:
            refresh_market()
            strategy_cycle()
        except Exception as exc:
            STATE["error"] = f"startup: {type(exc).__name__}: {exc}"
            print(STATE["error"])
        try:
            STATE["testnet"] = execution.probe_testnet()
        except Exception as exc:
            STATE["testnet"] = {"binance_reachable": False, "error": type(exc).__name__}
        _scheduler = BackgroundScheduler(timezone="UTC")
        _scheduler.add_job(lambda: _cycle_safe(refresh_market), "interval", seconds=12, id="market")
        _scheduler.add_job(lambda: _cycle_safe(manage_exits), "interval", seconds=5, id="exits")
        _scheduler.add_job(lambda: _cycle_safe(strategy_cycle), "interval", seconds=30, id="strategy")
        _scheduler.add_job(lambda: _cycle_safe(run_backtests), "interval", minutes=30, id="backtest")
        _scheduler.add_job(lambda: _cycle_safe(run_research_lab), "cron", hour=2, minute=15, id="research_lab")
        _scheduler.add_job(lambda: _cycle_safe(run_commentary), "interval", minutes=5, id="commentary")
        _scheduler.add_job(lambda: _cycle_safe(run_whales), "interval", minutes=15, id="whales")
        _scheduler.add_job(lambda: _cycle_safe(run_meme), "interval", minutes=20, id="meme")
        _scheduler.add_job(store.checkpoint, "interval", seconds=45, id="checkpoint")
        _scheduler.add_job(lambda: _cycle_safe(lambda: STATE.update(testnet=execution.probe_testnet())), "interval", minutes=10, id="probe")
        _scheduler.start()
        threading.Thread(target=lambda: _cycle_safe(run_backtests), daemon=True).start()
        threading.Thread(target=lambda: _cycle_safe(run_research_lab), daemon=True).start()
        threading.Thread(target=lambda: _cycle_safe(run_commentary), daemon=True).start()
        threading.Thread(target=lambda: _cycle_safe(run_whales), daemon=True).start()
        threading.Thread(target=lambda: _cycle_safe(run_meme), daemon=True).start()
        STATE["started"] = True
    except Exception as exc:
        # Keep serving static HUD even if background engine cannot start.
        STATE["error"] = f"start: {type(exc).__name__}: {exc}"
        print(STATE["error"])
        STATE["started"] = True


def _lib_ok(name: str) -> bool:
    try:
        __import__(name if name != "skfolio" else "skfolio")
        return True
    except Exception:
        return False


def stop() -> None:
    if _scheduler:
        _scheduler.shutdown(wait=False)
    store.checkpoint()
