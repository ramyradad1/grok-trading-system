"""Live loop: candles, six agents, risk gate, paper or testnet execution."""
from __future__ import annotations

import json
import threading
import time
import uuid
from datetime import datetime, timezone

import pandas as pd
from apscheduler.schedulers.background import BackgroundScheduler

from groktrade import backtest, commentary, config, execution, market, risk, store, weights
from groktrade.strategies import build_strategies, enrich, last_vote, regime_allows, regime_of

_lock = threading.RLock()
_scheduler: BackgroundScheduler | None = None

STATE = {
    "mode": "paper",
    "paused": False,
    "killed": False,
    "cash": config.STARTING_BALANCE,
    "day_start_equity": config.STARTING_BALANCE,
    "day_key": "",
    "cooldown_until": 0.0,
    "loss_streak": 0,
    "confidence": 0.0,
    "candles": {},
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
    # Always boot in paper. Testnet is entered only by an admin action after keys work.
    STATE["mode"] = "paper"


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
    STATE["journal"] = STATE["journal"][:40]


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
    STATE["fills"] = STATE["fills"][:60]


def _prices() -> dict[str, float]:
    px = market.prices()
    for symbol, rows in STATE["candles"].items():
        if symbol not in px and rows:
            px[symbol] = float(rows[-1][4])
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


def refresh_market() -> None:
    market.refresh_tickers()
    for symbol in config.SYMBOLS:
        try:
            rows = market.fetch_ohlcv(symbol, limit=320)
        except Exception as exc:
            STATE["error"] = f"{symbol} candles: {type(exc).__name__}"
            continue
        if not rows:
            continue
        STATE["candles"][symbol] = rows
        for ts, o, h, l, c, v in rows[-3:]:
            store.execute(
                """INSERT INTO candles VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT (symbol, timeframe, ts) DO UPDATE SET close = excluded.close, volume = excluded.volume""",
                [symbol, config.TIMEFRAME, int(ts), o, h, l, c, v],
            )
    STATE["last_cycle"] = int(time.time() * 1000)


def _live_agent_pnl() -> dict[str, float]:
    scores = {name: 0.0 for name in config.AGENT_IDS}
    for fill in STATE["fills"]:
        if fill.get("side") != "sell":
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
        reason = ""
        if pos.get("stop") and price <= pos["stop"]:
            reason = "ATR STOP"
        elif pos.get("take") and price >= pos["take"]:
            reason = "ATR TAKE PROFIT"
        if not reason:
            continue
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
        if STATE["loss_streak"] >= config.COOLDOWN_AFTER_LOSSES:
            STATE["cooldown_until"] = time.time() + config.COOLDOWN_SECONDS
    else:
        STATE["loss_streak"] = 0
    _journal(symbol, "SELL", reason, {"price": fill["price"], "pnl": pnl, "qty": fill["qty"], "mode": fill["mode"]})


def strategy_cycle() -> None:
    global _strategies
    if _strategies is None:
        _strategies = build_strategies()
    prices = _prices()
    equity = _equity()
    _roll_day(equity)
    day_pnl_pct = (equity - STATE["day_start_equity"]) / STATE["day_start_equity"] if STATE["day_start_equity"] else 0
    if risk.daily_loss_breached(day_pnl_pct) and not STATE["killed"]:
        STATE["killed"] = True
        store.meta_set("kill_reason", "daily-loss")
        _journal("PORTFOLIO", "KILL", "DAILY LOSS LIMIT", {"day_pnl_pct": day_pnl_pct})

    w = STATE["weights"] or weights.load()
    STATE["weights"] = w
    votes = {}
    regimes = {}
    indicators = {}
    conf_acc = []

    for symbol, rows in STATE["candles"].items():
        if len(rows) < 80:
            continue
        df = _frame(rows)
        base = enrich(_strategies["trend"], df, symbol)
        regime = regime_of(base)
        regimes[symbol] = regime
        agent_votes = {}
        score = 0.0
        for name, strategy in _strategies.items():
            advised = enrich(strategy, df, symbol)
            vote = last_vote(advised)
            allowed = regime_allows(name, regime)
            vote["regime_ok"] = allowed
            agent_votes[name] = vote
            signed = vote["strength"] if vote["side"] == "buy" else (-vote["strength"] if vote["side"] == "sell" else 0)
            if allowed:
                score += signed * float(w.get(name, 0.2))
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
        if score < 0.18:
            last = STATE["journal"][0] if STATE["journal"] else None
            if symbol == "BTC/USDT" and not (last and last.get("action") == "HOLD" and last.get("symbol") == symbol):
                _journal(symbol, "HOLD", "COORDINATOR SCORE BELOW ENTRY", {
                    "score": round(score, 4), "regime": regime,
                    "votes": {n: agent_votes[n]["side"] for n in agent_votes},
                    "indicators": indicators[symbol], "weights": w,
                })
            continue

        voters = [n for n, v in agent_votes.items() if v["side"] == "buy" and v["regime_ok"]]
        decision = risk.approve_entry(
            equity=equity,
            cash=float(_broker.cash),
            price=price,
            atr=float(atr or 0),
            open_count=len(_broker.positions),
            gross_exposure=sum(p["qty"] * prices.get(s, p["entry"]) for s, p in _broker.positions.items()),
            day_pnl_pct=day_pnl_pct,
            cooldown_until=STATE["cooldown_until"],
            now=time.time(),
            paused=STATE["paused"],
            killed=STATE["killed"],
            alloc_cap=float((STATE["caps"] or {}).get(symbol, 0.12)),
            regime_ok=bool(voters),
        )
        payload = {
            "score": round(score, 4),
            "regime": regime,
            "voters": voters,
            "votes": {n: agent_votes[n]["side"] for n in agent_votes},
            "indicators": indicators[symbol],
            "weights": w,
            "risk": decision.reason,
            "qty": decision.qty,
            "stop": decision.stop,
            "take": decision.take,
        }
        if not decision.allowed:
            _journal(symbol, "HOLD", decision.reason, payload)
            continue
        try:
            fill = _broker.buy(symbol, decision.qty, price, "COORDINATOR ENTRY")
        except Exception as exc:
            _journal(symbol, "REJECT", f"EXECUTION {type(exc).__name__}", payload)
            continue
        pos = _broker.positions[symbol]
        pos["stop"] = decision.stop
        pos["take"] = decision.take
        pos["agents"] = ",".join(voters)
        store.execute(
            """INSERT INTO positions VALUES (?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT (symbol) DO UPDATE SET qty = excluded.qty""",
            [symbol, pos["qty"], pos["entry"], pos["stop"], pos["take"], pos["opened_ts"], _broker.mode, pos["agents"]],
        )
        _record_fill(fill)
        _journal(symbol, "BUY", "COORDINATOR ENTRY", payload)

    STATE["votes"] = votes
    STATE["regime"] = regimes
    STATE["indicators"] = indicators
    STATE["confidence"] = round(100 * (sum(conf_acc) / len(conf_acc) if conf_acc else 0), 1)
    _mark_equity()
    _persist_meta()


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
        STATE["positions_view"].append({
            "symbol": symbol,
            "qty": pos["qty"],
            "entry": pos["entry"],
            "mark": mark,
            "stop": pos.get("stop"),
            "take": pos.get("take"),
            "upnl": (mark - pos["entry"]) * pos["qty"],
            "agents": pos.get("agents", ""),
            "mode": _broker.mode,
        })
    STATE["metrics"] = performance()


def performance() -> dict:
    curve = [p["equity"] for p in STATE["equity_curve"]]
    sells = [f for f in STATE["fills"] if f.get("side") == "sell"]
    wins = [f for f in sells if float(f.get("pnl") or 0) > 0]
    equity = curve[-1] if curve else config.STARTING_BALANCE
    start = curve[0] if curve else config.STARTING_BALANCE
    rets = []
    for a, b in zip(curve, curve[1:]):
        if a:
            rets.append((b - a) / a)
    sharpe = 0.0
    vol = 0.0
    mdd = 0.0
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
    }


def run_backtests() -> None:
    if len(STATE["candles"]) < 3:
        return
    try:
        report = backtest.run_all(STATE["candles"])
        STATE["backtest"] = report
        STATE["caps"] = report.get("caps") or {}
        STATE["weights"] = weights.adapt(report.get("oos_sharpe") or {}, _live_agent_pnl())
    except Exception as exc:
        STATE["error"] = f"backtest: {type(exc).__name__}: {exc}"
        print(STATE["error"])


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


def snapshot() -> dict:
    with _lock:
        tickers = market.tickers()
        volume = sum(float(t.get("quoteVolume") or 0) for t in tickers.values())
        spread = None
        btc = tickers.get("BTC/USDT") or {}
        if btc.get("ask") and btc.get("bid"):
            spread = float(btc["ask"]) - float(btc["bid"])
        feed = market.feed_status()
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
            "feed": feed,
            "trades": market.recent_trades(),
            "votes": STATE["votes"],
            "regime": STATE["regime"],
            "indicators": STATE["indicators"],
            "confidence": STATE["confidence"],
            "weights": STATE["weights"],
            "caps": STATE["caps"],
            "positions": STATE["positions_view"],
            "fills": STATE["fills"][:30],
            "journal": STATE["journal"][:20],
            "equity": STATE["equity_curve"][-180:],
            "metrics": STATE["metrics"] or performance(),
            "backtest": _public_backtest(),
            "commentary": STATE["commentary"],
            "testnet": STATE["testnet"],
            "risk": {
                "risk_per_trade": config.RISK_PER_TRADE,
                "max_position_pct": config.MAX_POSITION_PCT,
                "max_concurrent": config.MAX_CONCURRENT,
                "daily_loss_limit": config.DAILY_LOSS_LIMIT,
                "cooldown_seconds": config.COOLDOWN_SECONDS,
                "atr_stop_mult": config.ATR_STOP_MULT,
                "starting_balance": config.STARTING_BALANCE,
            },
            "error": STATE["error"],
            "utc": datetime.now(timezone.utc).isoformat(),
        }


def _public_backtest() -> dict:
    report = STATE["backtest"] or {}
    return {
        "oos_sharpe": report.get("oos_sharpe") or {},
        "caps": report.get("caps") or {},
        "ts": report.get("ts"),
        "reports": report.get("reports") or [],
    }


def candles_for(symbol: str) -> dict:
    rows = STATE["candles"].get(symbol) or []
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
        return {
            "ok": False,
            "error": "testnet unavailable",
            "testnet": probe,
            "mode": STATE["mode"],
        }
    try:
        broker = execution.TestnetBroker(probe["venue"])
    except Exception as exc:
        return {"ok": False, "error": execution._short_err(exc), "testnet": probe}
    _broker = broker
    STATE["mode"] = "testnet"
    _journal("PORTFOLIO", "MODE", f"TESTNET {probe['venue']}", {"cash": broker.cash})
    _persist_meta()
    return {"ok": True, "mode": "testnet", "cash": broker.cash, "venue": probe["venue"]}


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
            "opened_ts": opened, "agents": agents or "",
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
    store.connect()
    _restore()
    _broker = execution.PaperBroker()
    _restore_paper_positions()
    _strategies = build_strategies()
    STATE["weights"] = weights.load()
    market.start_cryptofeed()
    try:
        refresh_market()
        strategy_cycle()
    except Exception as exc:
        STATE["error"] = f"startup: {type(exc).__name__}: {exc}"
        print(STATE["error"])
    STATE["testnet"] = execution.probe_testnet()
    _scheduler = BackgroundScheduler(timezone="UTC")
    _scheduler.add_job(lambda: _cycle_safe(refresh_market), "interval", seconds=12, id="market")
    _scheduler.add_job(lambda: _cycle_safe(manage_exits), "interval", seconds=5, id="exits")
    _scheduler.add_job(lambda: _cycle_safe(strategy_cycle), "interval", seconds=30, id="strategy")
    _scheduler.add_job(lambda: _cycle_safe(run_backtests), "interval", minutes=30, id="backtest")
    _scheduler.add_job(lambda: _cycle_safe(run_commentary), "interval", minutes=5, id="commentary")
    _scheduler.add_job(store.checkpoint, "interval", seconds=45, id="checkpoint")
    _scheduler.add_job(lambda: _cycle_safe(lambda: STATE.update(testnet=execution.probe_testnet())), "interval", minutes=10, id="probe")
    _scheduler.start()
    threading.Thread(target=lambda: _cycle_safe(run_backtests), daemon=True).start()
    threading.Thread(target=lambda: _cycle_safe(run_commentary), daemon=True).start()
    STATE["started"] = True


def stop() -> None:
    if _scheduler:
        _scheduler.shutdown(wait=False)
    store.checkpoint()
