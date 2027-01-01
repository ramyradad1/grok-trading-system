"""Hard risk gate. Strategy code cannot raise these limits."""
from __future__ import annotations

from dataclasses import dataclass

from groktrade import config


@dataclass
class RiskDecision:
    allowed: bool
    qty: float
    stop: float
    take: float
    reason: str


def position_size(equity: float, price: float, atr: float, alloc_cap: float) -> tuple[float, float, float]:
    if equity <= 0 or price <= 0 or atr <= 0:
        return 0.0, 0.0, 0.0
    stop_dist = atr * config.ATR_STOP_MULT
    risk_cash = equity * config.RISK_PER_TRADE
    qty = risk_cash / stop_dist
    max_notional = equity * min(config.MAX_POSITION_PCT, max(alloc_cap, 0.05))
    if qty * price > max_notional:
        qty = max_notional / price
    stop = price - stop_dist
    take = price + atr * config.ATR_TAKE_MULT
    return qty, stop, take


def approve_entry(
    *,
    equity: float,
    cash: float,
    price: float,
    atr: float,
    open_count: int,
    gross_exposure: float,
    day_pnl_pct: float,
    cooldown_until: float,
    now: float,
    paused: bool,
    killed: bool,
    alloc_cap: float,
    regime_ok: bool,
) -> RiskDecision:
    if killed:
        return RiskDecision(False, 0, 0, 0, "KILL SWITCH ON")
    if paused:
        return RiskDecision(False, 0, 0, 0, "TRADING PAUSED")
    if not regime_ok:
        return RiskDecision(False, 0, 0, 0, "REGIME FILTER BLOCKED ENTRY")
    if now < cooldown_until:
        return RiskDecision(False, 0, 0, 0, "COOLDOWN AFTER LOSSES")
    if day_pnl_pct <= -config.DAILY_LOSS_LIMIT:
        return RiskDecision(False, 0, 0, 0, "DAILY LOSS LIMIT")
    if open_count >= config.MAX_CONCURRENT:
        return RiskDecision(False, 0, 0, 0, "MAX CONCURRENT POSITIONS")
    if gross_exposure >= config.MAX_GROSS_EXPOSURE * equity:
        return RiskDecision(False, 0, 0, 0, "MAX GROSS EXPOSURE")
    qty, stop, take = position_size(equity, price, atr, alloc_cap)
    if qty <= 0 or stop <= 0 or stop >= price:
        return RiskDecision(False, 0, 0, 0, "SIZE OR STOP INVALID")
    notional = qty * price
    fee = notional * config.PAPER_FEE
    if notional + fee > cash:
        qty = max(0.0, (cash * 0.98) / (price * (1 + config.PAPER_FEE)))
        notional = qty * price
    if qty * price < 10:
        return RiskDecision(False, 0, 0, 0, "NOTIONAL BELOW 10 USDT")
    return RiskDecision(True, qty, stop, take, "RISK APPROVED")


def daily_loss_breached(day_pnl_pct: float) -> bool:
    return day_pnl_pct <= -config.DAILY_LOSS_LIMIT
