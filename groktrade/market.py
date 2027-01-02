"""Public market data via CCXT, with Cryptofeed for the live trade stream."""
from __future__ import annotations

import threading
import time
from collections import deque

import ccxt

from groktrade import config

_lock = threading.Lock()
_last_prices: dict[str, float] = {}
_last_tickers: dict[str, dict] = {}
_trades: deque = deque(maxlen=80)
_feed_status = {"source": "starting", "cryptofeed": "starting", "updates": 0, "last_ts": 0}
_exchange = None
_exchange_name = ""


def feed_status() -> dict:
    with _lock:
        return dict(_feed_status)


def recent_trades() -> list[dict]:
    with _lock:
        return list(_trades)


def prices() -> dict[str, float]:
    with _lock:
        return dict(_last_prices)


def tickers() -> dict[str, dict]:
    with _lock:
        return dict(_last_tickers)


def _note_trade(symbol: str, price: float, amount: float, side: str, source: str) -> None:
    now = int(time.time() * 1000)
    with _lock:
        _last_prices[symbol] = price
        _trades.appendleft({
            "ts": now,
            "symbol": symbol,
            "price": price,
            "amount": amount,
            "side": side,
            "source": source,
        })
        _feed_status["updates"] += 1
        _feed_status["last_ts"] = now
        _feed_status["source"] = source


def _binance_public():
    ex = ccxt.binance({
        "enableRateLimit": True,
        "timeout": 20000,
        "options": {"defaultType": "spot", "fetchMarkets": ["spot"]},
    })
    api = ex.urls.get("api") or {}
    if isinstance(api, dict):
        for key, value in list(api.items()):
            if isinstance(value, str) and "api.binance.com" in value:
                api[key] = value.replace("https://api.binance.com", config.PUBLIC_BINANCE_REST)
        ex.urls["api"] = api
    return ex


def _pick_exchange():
    global _exchange, _exchange_name
    candidates = []
    try:
        bn = _binance_public()
        bn.load_markets()
        bn.fetch_ticker("BTC/USDT")
        candidates.append(("binance-public", bn))
    except Exception as exc:
        print(f"binance public unavailable: {type(exc).__name__}")
    if not candidates:
        for name, factory, symbol in (
            ("coinbase", lambda: ccxt.coinbase({"enableRateLimit": True, "timeout": 15000}), "BTC/USD"),
            ("kraken", lambda: ccxt.kraken({"enableRateLimit": True, "timeout": 15000}), "BTC/USD"),
        ):
            try:
                ex = factory()
                ex.load_markets()
                ex.fetch_ticker(symbol)
                candidates.append((name, ex))
                break
            except Exception as exc:
                print(f"{name} unavailable: {type(exc).__name__}")
    if not candidates:
        raise RuntimeError("no public market data source reachable")
    _exchange_name, _exchange = candidates[0]
    with _lock:
        _feed_status["rest"] = _exchange_name
    return _exchange


def exchange():
    global _exchange
    if _exchange is None:
        _pick_exchange()
    return _exchange


def market_symbol(symbol: str) -> str:
    ex = exchange()
    if symbol in ex.markets:
        return symbol
    alt = symbol.replace("/USDT", "/USD")
    if alt in ex.markets:
        return alt
    return symbol


def fetch_ohlcv(symbol: str, limit: int = 300, timeframe: str | None = None) -> list[list]:
    ex = exchange()
    mapped = market_symbol(symbol)
    rows = ex.fetch_ohlcv(mapped, timeframe or config.TIMEFRAME, limit=limit)
    return rows or []


def fetch_equity_ohlcv(symbol: str, limit: int = 120) -> list[list]:
    """Daily equity bars for SPY/QQQ/NVDA — scout + paper signals only, never executed."""
    try:
        import yfinance as yf
        hist = yf.Ticker(symbol).history(period="6mo", interval="1d")
        if hist is None or hist.empty:
            return []
        rows = []
        for ts, row in hist.tail(limit).iterrows():
            rows.append([
                int(ts.timestamp() * 1000),
                float(row["Open"]), float(row["High"]), float(row["Low"]),
                float(row["Close"]), float(row.get("Volume") or 0),
            ])
        return rows
    except Exception as exc:
        print(f"equity {symbol}: {type(exc).__name__}: {exc}")
        return _equity_stooq(symbol, limit)


def _equity_stooq(symbol: str, limit: int) -> list[list]:
    import csv
    import io
    import urllib.request
    url = f"https://stooq.com/q/d/l/?s={symbol.lower()}.us&i=d"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "grok-trading-system/2.0"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            text = resp.read().decode("utf-8", errors="ignore")
        reader = csv.DictReader(io.StringIO(text))
        rows = []
        for row in reader:
            try:
                from datetime import datetime, timezone
                dt = datetime.strptime(row["Date"], "%Y-%m-%d").replace(tzinfo=timezone.utc)
                rows.append([
                    int(dt.timestamp() * 1000),
                    float(row["Open"]), float(row["High"]), float(row["Low"]),
                    float(row["Close"]), float(row.get("Volume") or 0),
                ])
            except Exception:
                continue
        return rows[-limit:]
    except Exception as exc:
        print(f"stooq {symbol}: {type(exc).__name__}")
        return []


def refresh_tickers() -> None:
    ex = exchange()
    for symbol in config.SYMBOLS:
        mapped = market_symbol(symbol)
        try:
            ticker = ex.fetch_ticker(mapped)
        except Exception:
            continue
        last = float(ticker.get("last") or 0)
        if last <= 0:
            continue
        quote_vol = ticker.get("quoteVolume")
        if quote_vol is None and ticker.get("baseVolume") is not None:
            quote_vol = float(ticker["baseVolume"]) * last
        with _lock:
            _last_prices[symbol] = last
            _last_tickers[symbol] = {
                "last": last,
                "bid": ticker.get("bid"),
                "ask": ticker.get("ask"),
                "percentage": ticker.get("percentage"),
                "quoteVolume": float(quote_vol or 0),
                "high": ticker.get("high"),
                "low": ticker.get("low"),
            }
            _feed_status["updates"] += 1
            _feed_status["last_ts"] = int(time.time() * 1000)
            if _feed_status.get("cryptofeed") != "live":
                _feed_status["source"] = _exchange_name


def start_cryptofeed() -> None:
    thread = threading.Thread(target=_run_cryptofeed, name="cryptofeed", daemon=True)
    thread.start()


def _run_cryptofeed() -> None:
    try:
        from cryptofeed import FeedHandler
        from cryptofeed.connection import RestEndpoint, Routes, WebsocketEndpoint
        from cryptofeed.defines import TRADES
        from cryptofeed.exchanges import Binance, Coinbase

        class VisionBinance(Binance):
            websocket_endpoints = [WebsocketEndpoint(config.PUBLIC_BINANCE_WS)]
            rest_endpoints = [RestEndpoint(
                config.PUBLIC_BINANCE_REST,
                routes=Routes(
                    "/api/v3/exchangeInfo",
                    l2book="/api/v3/depth?symbol={}&limit={}",
                    authentication="/api/v3/userDataStream",
                ),
            )]

        async def on_trade(trade, receipt_timestamp):
            raw = str(trade.symbol)
            symbol = raw.replace("-", "/")
            if symbol.endswith("/USD") and not symbol.endswith("/USDT"):
                symbol = symbol + "T" if symbol.replace("/USD", "/USDT") in config.SYMBOLS else symbol
            if symbol not in config.SYMBOLS and symbol.replace("/USD", "/USDT") in config.SYMBOLS:
                symbol = symbol.replace("/USD", "/USDT")
            side = "buy" if str(trade.side).lower() in {"buy", "b"} else "sell"
            _note_trade(symbol, float(trade.price), float(trade.amount), side, "cryptofeed")
            with _lock:
                _feed_status["cryptofeed"] = "live"

        handler = FeedHandler()
        symbols = [s.replace("/", "-") for s in config.SYMBOLS]
        try:
            handler.add_feed(VisionBinance(symbols=symbols, channels=[TRADES], callbacks={TRADES: on_trade}))
            with _lock:
                _feed_status["cryptofeed"] = "connecting-binance-vision"
        except Exception as exc:
            print(f"cryptofeed binance vision failed: {type(exc).__name__}: {exc}")
            cb_symbols = [s.replace("/USDT", "-USD") for s in config.SYMBOLS]
            handler.add_feed(Coinbase(symbols=cb_symbols, channels=[TRADES], callbacks={TRADES: on_trade}))
            with _lock:
                _feed_status["cryptofeed"] = "connecting-coinbase"
        handler.run(start_loop=True, install_signal_handlers=False)
    except Exception as exc:
        with _lock:
            _feed_status["cryptofeed"] = f"down:{type(exc).__name__}"
        print(f"cryptofeed stopped: {type(exc).__name__}: {exc}")
