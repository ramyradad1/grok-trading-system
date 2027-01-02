"""Paper fills locally. Testnet orders go only to hardcoded sandbox hosts. Mainnet is refused."""
from __future__ import annotations

import time
import uuid
from urllib.parse import urlparse

import ccxt

from groktrade import config


class MainnetRefused(RuntimeError):
    pass


def _hosts_of(exchange) -> list[str]:
    hosts = []
    urls = exchange.urls or {}
    stack = [urls]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            stack.extend(item.values())
        elif isinstance(item, str) and item.startswith("http"):
            hosts.append(urlparse(item).hostname or "")
    return hosts


def lock_sandbox_urls(exchange, venue: str) -> None:
    """Force spot trading URLs onto the sandbox host. Leftover mainnet URLs are rewritten or removed."""
    api = exchange.urls.get("api") if isinstance(exchange.urls, dict) else None
    if venue.startswith("bybit"):
        if isinstance(api, str):
            exchange.urls["api"] = "https://api-testnet.bybit.com"
        elif isinstance(api, dict):
            for key, value in list(api.items()):
                if isinstance(value, str):
                    api[key] = "https://api-testnet.bybit.com"
        return
    if not isinstance(api, dict):
        raise MainnetRefused("binance url map missing")
    api["public"] = "https://testnet.binance.vision/api/v3"
    api["private"] = "https://testnet.binance.vision/api/v3"
    api["v1"] = "https://testnet.binance.vision/api/v1"
    for key, value in list(api.items()):
        if isinstance(value, str) and any(marker in value for marker in config.MAINNET_HOST_MARKERS):
            # Spot testnet has no portfolio or futures mainnet route. Drop the route.
            api[key] = "https://testnet.binance.vision/api/v3"


def assert_sandbox(exchange, allowed_host: str) -> None:
    if config.ALLOW_MAINNET:
        raise MainnetRefused("mainnet flag must stay false")
    api = exchange.urls.get("api") if isinstance(exchange.urls, dict) else None
    checked = []
    if isinstance(api, dict):
        checked = [str(api.get("public") or ""), str(api.get("private") or "")]
    elif isinstance(api, str):
        checked = [api]
    if not any(checked):
        raise MainnetRefused("exchange urls missing")
    for url in checked:
        host = urlparse(url).hostname or ""
        if any(marker in host for marker in config.MAINNET_HOST_MARKERS):
            raise MainnetRefused(f"mainnet host refused: {host}")
        if allowed_host not in host:
            raise MainnetRefused(f"sandbox host {allowed_host} not locked, saw {url}")


def probe_testnet() -> dict:
    """Check whether a sandbox account can be reached. Never contacts mainnet."""
    key, secret = config.binance_testnet_keys()
    result = {
        "binance_keys": bool(key and secret),
        "bybit_keys": all(config.bybit_testnet_keys()),
        "binance_reachable": False,
        "bybit_reachable": False,
        "binance_error": "",
        "bybit_error": "",
        "venue": "",
    }
    try:
        public = ccxt.binance({"enableRateLimit": True, "timeout": 12000, "options": {"defaultType": "spot"}})
        public.set_sandbox_mode(True)
        lock_sandbox_urls(public, "binance")
        assert_sandbox(public, config.SANDBOX_BINANCE_HOST)
        public.fetch_time()
        result["binance_reachable"] = True
    except Exception as exc:
        result["binance_error"] = _short_err(exc)
    try:
        bybit = ccxt.bybit({"enableRateLimit": True, "timeout": 12000})
        bybit.set_sandbox_mode(True)
        lock_sandbox_urls(bybit, "bybit")
        assert_sandbox(bybit, config.SANDBOX_BYBIT_HOST)
        bybit.fetch_time()
        result["bybit_reachable"] = True
    except Exception as exc:
        result["bybit_error"] = _short_err(exc)
    if result["binance_keys"] and result["binance_reachable"]:
        result["venue"] = "binance-spot-testnet"
    elif result["bybit_keys"] and result["bybit_reachable"]:
        result["venue"] = "bybit-testnet"
    return result


def _short_err(exc: Exception) -> str:
    text = str(exc).replace("\n", " ")
    if "restricted location" in text or "451" in text:
        return "geo-blocked from this host"
    if "403" in text:
        return "blocked from this host"
    return f"{type(exc).__name__}: {text[:160]}"


class PaperBroker:
    mode = "paper"

    def __init__(self) -> None:
        self.cash = config.STARTING_BALANCE
        self.positions: dict[str, dict] = {}

    def equity(self, prices: dict[str, float]) -> float:
        total = self.cash
        for symbol, pos in self.positions.items():
            mark = float(prices.get(symbol) or pos["entry"])
            side = pos.get("side") or "buy"
            lev = float(pos.get("leverage") or 1)
            if side == "short":
                # Margin locked + unrealized PnL
                margin = float(pos.get("margin") or (pos["qty"] * pos["entry"] / lev))
                total += margin + (pos["entry"] - mark) * pos["qty"]
            else:
                total += pos["qty"] * mark
        return total

    def buy(self, symbol: str, qty: float, price: float, reason: str, leverage: float = 1.0) -> dict:
        lev = max(1.0, min(float(leverage or 1.0), config.PAPER_MAX_LEVERAGE))
        fill_price = price * (1 + config.PAPER_SLIPPAGE)
        notional = qty * fill_price
        margin = notional / lev
        fee = notional * config.PAPER_FEE
        if margin + fee > self.cash + 1e-9:
            raise RuntimeError("insufficient paper cash")
        self.cash -= margin + fee
        self.positions[symbol] = {
            "qty": qty,
            "entry": fill_price,
            "stop": 0.0,
            "take": 0.0,
            "opened_ts": int(time.time() * 1000),
            "side": "buy",
            "leverage": lev,
            "margin": margin,
        }
        fill = _fill(symbol, "buy", qty, fill_price, fee, "paper", reason)
        fill["leverage"] = lev
        fill["slippage"] = config.PAPER_SLIPPAGE
        return fill

    def short(self, symbol: str, qty: float, price: float, reason: str, leverage: float = 1.0) -> dict:
        """Paper-only short. Spot testnet cannot short."""
        lev = max(1.0, min(float(leverage or 1.0), config.PAPER_MAX_LEVERAGE))
        fill_price = price * (1 - config.PAPER_SLIPPAGE)
        notional = qty * fill_price
        margin = notional / lev
        fee = notional * config.PAPER_FEE
        if margin + fee > self.cash + 1e-9:
            raise RuntimeError("insufficient paper cash")
        self.cash -= margin + fee
        self.positions[symbol] = {
            "qty": qty,
            "entry": fill_price,
            "stop": 0.0,
            "take": 0.0,
            "opened_ts": int(time.time() * 1000),
            "side": "short",
            "leverage": lev,
            "margin": margin,
        }
        fill = _fill(symbol, "short", qty, fill_price, fee, "paper", reason)
        fill["leverage"] = lev
        fill["slippage"] = config.PAPER_SLIPPAGE
        return fill

    def sell(self, symbol: str, price: float, reason: str) -> dict:
        pos = self.positions.pop(symbol)
        side = pos.get("side") or "buy"
        lev = float(pos.get("leverage") or 1)
        margin = float(pos.get("margin") or (pos["qty"] * pos["entry"] / max(lev, 1)))
        if side == "short":
            fill_price = price * (1 + config.PAPER_SLIPPAGE)
            fee = abs(pos["qty"] * fill_price) * config.PAPER_FEE
            pnl = (pos["entry"] - fill_price) * pos["qty"] - fee
            self.cash += margin + pnl
            fill = _fill(symbol, "cover", pos["qty"], fill_price, fee, "paper", reason)
        else:
            fill_price = price * (1 - config.PAPER_SLIPPAGE)
            proceeds = pos["qty"] * fill_price
            fee = proceeds * config.PAPER_FEE
            # Return mark-to-market: release leftover after margin accounting
            pnl = (fill_price - pos["entry"]) * pos["qty"] - fee
            self.cash += margin + pnl
            fill = _fill(symbol, "sell", pos["qty"], fill_price, fee, "paper", reason)
        fill["entry"] = pos["entry"]
        fill["pnl"] = pnl
        fill["leverage"] = lev
        fill["slippage"] = config.PAPER_SLIPPAGE
        return fill


class TestnetBroker:
    mode = "testnet"

    def __init__(self, venue: str) -> None:
        self.venue = venue
        self.exchange = _sandbox_client(venue)
        self.positions: dict[str, dict] = {}
        self.cash = 0.0
        self.refresh_balances()

    def refresh_balances(self) -> dict:
        bal = self.exchange.fetch_balance()
        free = bal.get("free") or {}
        self.cash = float(free.get("USDT") or free.get("USD") or 0)
        return {"cash": self.cash, "free": {k: float(v) for k, v in free.items() if v}}

    def equity(self, prices: dict[str, float]) -> float:
        total = self.cash
        for symbol, pos in self.positions.items():
            total += pos["qty"] * float(prices.get(symbol) or pos["entry"])
        return total

    def buy(self, symbol: str, qty: float, price: float, reason: str) -> dict:
        assert_sandbox(self.exchange, _host_for(self.venue))
        market = self.exchange.market(symbol)
        amount = float(self.exchange.amount_to_precision(symbol, qty))
        if amount <= 0:
            raise RuntimeError("testnet amount rounds to zero")
        order = self.exchange.create_order(symbol, "market", "buy", amount)
        filled = float(order.get("filled") or amount)
        avg = float(order.get("average") or order.get("price") or price)
        fee = _fee_of(order, filled * avg)
        self.positions[symbol] = {
            "qty": filled,
            "entry": avg,
            "stop": 0.0,
            "take": 0.0,
            "opened_ts": int(time.time() * 1000),
            "venue_id": str(order.get("id") or ""),
        }
        self.refresh_balances()
        fill = _fill(symbol, "buy", filled, avg, fee, "testnet", reason)
        fill["venue_id"] = str(order.get("id") or "")
        fill["market"] = market.get("symbol")
        return fill

    def sell(self, symbol: str, price: float, reason: str) -> dict:
        assert_sandbox(self.exchange, _host_for(self.venue))
        pos = self.positions[symbol]
        amount = float(self.exchange.amount_to_precision(symbol, pos["qty"]))
        order = self.exchange.create_order(symbol, "market", "sell", amount)
        filled = float(order.get("filled") or amount)
        avg = float(order.get("average") or order.get("price") or price)
        fee = _fee_of(order, filled * avg)
        self.positions.pop(symbol, None)
        self.refresh_balances()
        fill = _fill(symbol, "sell", filled, avg, fee, "testnet", reason)
        fill["entry"] = pos["entry"]
        fill["pnl"] = (avg - pos["entry"]) * filled - fee
        fill["venue_id"] = str(order.get("id") or "")
        return fill


def _host_for(venue: str) -> str:
    return config.SANDBOX_BYBIT_HOST if venue.startswith("bybit") else config.SANDBOX_BINANCE_HOST


def _sandbox_client(venue: str):
    if venue.startswith("bybit"):
        key, secret = config.bybit_testnet_keys()
        if not key or not secret:
            raise RuntimeError("bybit testnet keys missing")
        ex = ccxt.bybit({"apiKey": key, "secret": secret, "enableRateLimit": True, "timeout": 20000})
    else:
        key, secret = config.binance_testnet_keys()
        if not key or not secret:
            raise RuntimeError("binance testnet keys missing")
        ex = ccxt.binance({
            "apiKey": key,
            "secret": secret,
            "enableRateLimit": True,
            "timeout": 20000,
            "options": {"defaultType": "spot", "fetchMarkets": ["spot"]},
        })
    ex.set_sandbox_mode(True)
    lock_sandbox_urls(ex, venue)
    assert_sandbox(ex, _host_for(venue))
    # Prove the key is a sandbox key: a mainnet key fails here and is never retried on mainnet.
    ex.fetch_balance()
    return ex


def _fee_of(order: dict, notional: float) -> float:
    fee = order.get("fee") or {}
    if isinstance(fee, dict) and fee.get("cost") is not None:
        return float(fee["cost"])
    return notional * config.PAPER_FEE


def _fill(symbol, side, qty, price, fee, mode, reason) -> dict:
    return {
        "id": uuid.uuid4().hex,
        "ts": int(time.time() * 1000),
        "symbol": symbol,
        "side": side,
        "qty": qty,
        "price": price,
        "fee": fee,
        "mode": mode,
        "reason": reason,
    }
