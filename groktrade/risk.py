"""Hard risk gate. Strategy code cannot raise these limits. Risk Officer veto is final.

Dredd0x 6 rules (hardcoded):
1) never add to a losing trade
2) never move a stop against the trade (trailing in favour OK)
3) never hold two trades on the same market
4) never trade a market not watched for at least 60 minutes
5) the agent that finds a trade never approves it
6) no revenge trading (cooldown after a loss; no size increase to win it back)
"""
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
    leverage: float = 1.0
    side: str = "buy"
    margin: float = 0.0
    throttle: float = 1.0


def drawdown_throttle(drawdown: float) -> float:
    if config.MAX_DRAWDOWN <= 0:
        return 1.0
    return max(0.0, 1.0 - max(0.0, drawdown) / config.MAX_DRAWDOWN)


def size_from_stop(equity: float, price: float, stop_dist: float, leverage: float = 1.0) -> float:
    """Source C / BANKER: size = chosen risk / stop distance."""
    if equity <= 0 or price <= 0 or stop_dist <= 0:
        return 0.0
    lev = max(1.0, min(float(leverage or 1.0), config.PAPER_MAX_LEVERAGE))
    risk_cash = equity * config.RISK_PER_TRADE
    qty = risk_cash / stop_dist
    max_margin = equity * config.MAX_POSITION_PCT
    max_notional = max_margin * lev
    if qty * price > max_notional:
        qty = max_notional / price
    return qty


def position_size(equity: float, price: float, atr: float, alloc_cap: float) -> tuple[float, float, float]:
    if equity <= 0 or price <= 0 or atr <= 0:
        return 0.0, 0.0, 0.0
    stop_dist = atr * config.ATR_STOP_MULT
    qty = size_from_stop(equity, price, stop_dist, 1.0)
    max_notional = equity * min(config.MAX_POSITION_PCT, max(alloc_cap, 0.05))
    if qty * price > max_notional:
        qty = max_notional / price
    stop = price - stop_dist
    take = price + atr * config.ATR_TAKE_MULT
    return qty, stop, take


def trail_stop(side: str, entry: float, current_stop: float, price: float, atr: float) -> float:
    """Trailing in favour only — never move a stop against the trade."""
    if side == "short":
        # stop is above price; can only move down (tighter) toward price, never up
        candidate = price + atr * config.ATR_STOP_MULT
        if current_stop <= 0:
            return candidate
        return min(current_stop, candidate)
    # long: stop below; can only move up, never down
    candidate = price - atr * config.ATR_STOP_MULT
    if current_stop <= 0:
        return candidate
    return max(current_stop, candidate)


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
    side: str = "buy",
    stop_pct: float | None = None,
    take_pct: float | None = None,
    leverage: float = 1.0,
    paper_mode: bool = True,
    drawdown: float = 0.0,
    allow_short: bool = False,
    # Dredd0x rules
    symbol: str = "",
    open_symbols: set[str] | list[str] | None = None,
    watched_since: float | None = None,
    finder: str = "",
    approver: str = "",
    last_loss_ts: float = 0.0,
    revenge_size_bump: bool = False,
    adding_to_loser: bool = False,
    pipeline_ok: bool = True,
    pipeline_reason: str = "",
) -> RiskDecision:
    throttle = drawdown_throttle(drawdown)
    if killed:
        return RiskDecision(False, 0, 0, 0, "KILL SWITCH ON", throttle=throttle)
    if paused:
        return RiskDecision(False, 0, 0, 0, "TRADING PAUSED", throttle=throttle)
    if not pipeline_ok:
        return RiskDecision(False, 0, 0, 0, f"BOSS/PIPELINE: {pipeline_reason or 'step failed'}", throttle=throttle)
    if throttle <= 0:
        return RiskDecision(False, 0, 0, 0, "DRAWDOWN FLATTEN", throttle=0.0)
    if not regime_ok:
        return RiskDecision(False, 0, 0, 0, "REGIME FILTER BLOCKED ENTRY", throttle=throttle)
    # Rule 6 — revenge / cooldown after loss
    if now < cooldown_until:
        return RiskDecision(False, 0, 0, 0, "COOLDOWN AFTER LOSSES (no revenge)", throttle=throttle)
    if revenge_size_bump:
        return RiskDecision(False, 0, 0, 0, "NO REVENGE SIZING", throttle=throttle)
    if day_pnl_pct <= -config.DAILY_LOSS_LIMIT:
        return RiskDecision(False, 0, 0, 0, "DAILY LOSS LIMIT 2%", throttle=throttle)
    # Rule 1 — never add to a losing trade
    if adding_to_loser:
        return RiskDecision(False, 0, 0, 0, "NEVER ADD TO LOSER", throttle=throttle)
    # Rule 3 — never two trades on same market
    open_symbols = set(open_symbols or [])
    if symbol and symbol in open_symbols:
        return RiskDecision(False, 0, 0, 0, "SAME MARKET ALREADY OPEN", throttle=throttle)
    # Rule 4 — watched ≥ 60 minutes
    if watched_since is not None:
        watched_min = (now - watched_since) / 60.0
        if watched_min < config.WATCH_MINUTES_BEFORE_TRADE:
            return RiskDecision(
                False, 0, 0, 0,
                f"WATCH {watched_min:.0f}m < {config.WATCH_MINUTES_BEFORE_TRADE}m",
                throttle=throttle,
            )
    # Rule 5 — finder never approves
    if finder and approver and finder == approver:
        return RiskDecision(False, 0, 0, 0, "FINDER CANNOT APPROVE", throttle=throttle)
    if open_count >= config.MAX_CONCURRENT:
        return RiskDecision(False, 0, 0, 0, "MAX CONCURRENT POSITIONS", throttle=throttle)
    if gross_exposure >= config.MAX_GROSS_EXPOSURE * equity:
        return RiskDecision(False, 0, 0, 0, "MAX GROSS EXPOSURE", throttle=throttle)
    if side == "short" and (not paper_mode or not allow_short):
        return RiskDecision(False, 0, 0, 0, "SHORTS PAPER-ONLY", throttle=throttle)

    lev = 1.0
    if paper_mode and leverage and leverage > 1:
        lev = min(float(leverage), config.PAPER_MAX_LEVERAGE)

    if stop_pct and take_pct:
        stop_dist = price * float(stop_pct)
        qty = size_from_stop(equity, price, stop_dist, lev) * throttle
        if side == "short":
            stop = price + stop_dist
            take = price * (1 - float(take_pct))
        else:
            stop = price - stop_dist
            take = price * (1 + float(take_pct))
    else:
        qty, stop, take = position_size(equity, price, atr, alloc_cap)
        qty *= throttle
        if side == "short":
            stop_dist = atr * config.ATR_STOP_MULT
            stop = price + stop_dist
            take = price - atr * config.ATR_TAKE_MULT

    if qty <= 0:
        return RiskDecision(False, 0, 0, 0, "SIZE OR STOP INVALID", throttle=throttle)

    notional = qty * price
    margin = notional / lev
    fee = notional * config.PAPER_FEE
    if margin + fee > cash + 1e-9:
        margin = max(0.0, cash * 0.98)
        notional = margin * lev
        qty = notional / price if price else 0
    if qty * price < 10:
        return RiskDecision(False, 0, 0, 0, "NOTIONAL BELOW 10 USDT", throttle=throttle)
    return RiskDecision(
        True, qty, stop, take, "RISK APPROVED", leverage=lev, side=side, margin=margin, throttle=throttle
    )


def daily_loss_breached(day_pnl_pct: float) -> bool:
    return day_pnl_pct <= -config.DAILY_LOSS_LIMIT
