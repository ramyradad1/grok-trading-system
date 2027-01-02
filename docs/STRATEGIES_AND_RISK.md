# STRATEGIES AND RISK

Timeframe default **5m** except Breakout15 (**15m**). Starting paper balance **10_000 USDT**.

## Signal strategies (Freqtrade-shaped)

### trend
- Enter long: EMA12 crosses above EMA26, close > EMA50, ADX > 18
- Exit: EMA12 < EMA26 or close < EMA50

### meanrev
- Enter: RSI < 32, close < BB lower, ADX < 25
- Exit: RSI > 55 or close > BB mid

### breakout
- Enter: close > prior 20-bar high, volume > SMA20×1.4, close > EMA26
- Exit: close < EMA12

### momentum
- Enter: MACD hist crosses > 0, ROC > 0, 50 < RSI < 72
- Exit: MACD hist < 0 or RSI > 78

### volatility
- Enter: BB width was squeezed (prior width < 40-bar 25% quantile), close > BB upper, ATR > ATR SMA20
- Exit: close < BB mid

### breakout15 (Source B / @0xZayaaa)
- TF 15m; long and short
- Close outside prior bar high/low
- Volume ≥ **2.5×** prior 30m average (`volume.shift(1).rolling(2).mean()`)
- BTC not moving against (2-bar BTC return threshold ±0.1%)
- Stop **1.5%**, take **+2.2%**
- Focus symbols: XLM, UNI, HBAR (also evaluated on full crypto watchlist)
- **Must pass Validator** before any live weight; author noted same rules lost in 466/589 windows since Dec 4
- Paper shorts OK; leverage never 20× (cap 3×)

### Regime filter
- TREND / RANGE / HIGH_VOL from ADX & ATR%
- `regime_allows` gates which agents may vote; breakout15 allowed in all three

## Voting / weights

- Coordinator score = Σ signed strength × weight (masked by validator `weight_mask` / stage)
- Entry threshold ~0.18; exit vote ~−0.12
- Weights adapt from OOS Sharpe + live PnL (`weights.py`), clipped to [0.08, 0.40], max step 0.03
- Trust flag: `TRUST_AFTER_TRADES = 30`

## Seven desk agents (UI 00–06)

| Code | Role |
|------|------|
| 00 CHIEF | Owner channel; kill flattens all |
| 01 SCOUT | Trend, vol regime, Hurst, RSI — **never recommends trades** |
| 02 RESEARCH | Pitches strategies; research gates |
| 03 VALIDATE | Re-test @ 1.5× costs; can only reject |
| 04 PORTFOLIO | Correlated strategies count as one bet (corr cap 0.70) |
| 05 RISK | Drawdown throttle, 2% daily halt, veto final |
| 06 EXECUTE | Only placer; logs fee/slippage |

### Dredd0x fold-in pipeline
ANALYST (per asset class) → GUARD (EV after fees/funding > 0) → JUDGE (bull/bear) → BANKER (size) → SNIPER (orders) → SCRIBE (journal) → BOSS (no skipped steps). **One NO kills.**

## Dredd0x 6 hard rules (risk.py)

1. Never add to a losing trade  
2. Never move a stop against the trade (trail in favour OK)  
3. Never hold two trades on the same market  
4. Never trade a market not watched ≥ **60 minutes**  
5. The agent that finds a trade never approves it (`finder` ≠ `approver`)  
6. No revenge trading (cooldown after losses; no size bump to win back)

## Risk limits (numbers)

| Parameter | Value |
|-----------|-------|
| RISK_PER_TRADE | 1% |
| ATR_STOP_MULT | 1.6 |
| ATR_TAKE_MULT | 2.8 |
| MAX_POSITION_PCT | 18% |
| MAX_GROSS_EXPOSURE | 55% |
| MAX_CONCURRENT | 4 |
| DAILY_LOSS_LIMIT | **2%** |
| MAX_DRAWDOWN | 15% (throttle → 0 flattens) |
| COOLDOWN_SECONDS | 20×60 |
| COOLDOWN_AFTER_LOSSES | 2 |
| PAPER_FEE | 0.10% |
| PAPER_SLIPPAGE | 0.05% |
| PAPER_MAX_LEVERAGE | **3.0** |
| Size formula | risk_cash / stop_distance (BANKER / Source C) |

## Validation thresholds (abbrev.)

Research: ≥20 trades, OOS Sharpe ≥0.3, max DD ≤35%, DSR ≥0.5  
Validator: 1.5× costs, ≥20 trades, OOS Sharpe ≥0.5, DSR ≥0.90, drift z ≥ −2  
Monte Carlo: beat ≥95% of 200 shuffles  
Stages: promote ≥30 trades & Sharpe ≥0.4; demote DD ≥8%
