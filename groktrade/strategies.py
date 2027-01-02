"""Signal strategies. Freqtrade IStrategy when the worker has it; pure fallback for live."""
from __future__ import annotations

import numpy as np
import pandas as pd

from groktrade import config, indicators

try:
    from freqtrade.enums import RunMode
    from freqtrade.strategy.interface import IStrategy
    FREQTRADE_AVAILABLE = True
except Exception:
    FREQTRADE_AVAILABLE = False

    class RunMode:
        DRY_RUN = "dry_run"

    class IStrategy:
        def __init__(self, config: dict) -> None:
            self.config = config


try:
    import talib as _talib
    TALIB_AVAILABLE = True
except Exception:
    _talib = None
    TALIB_AVAILABLE = False


def _cfg() -> dict:
    return {
        "stake_currency": "USDT",
        "dry_run": True,
        "dry_run_wallet": config.STARTING_BALANCE,
        "timeframe": config.TIMEFRAME,
        "runmode": RunMode.DRY_RUN,
        "trading_mode": "spot",
        "exchange": {"name": "binance"},
    }


class _Base(IStrategy):
    INTERFACE_VERSION = 3
    timeframe = config.TIMEFRAME
    can_short = False
    process_only_new_candles = True
    startup_candle_count = 60
    minimal_roi = {"0": 0.08}
    stoploss = -0.06
    use_exit_signal = True

    def populate_indicators(self, dataframe: pd.DataFrame, metadata: dict) -> pd.DataFrame:
        if TALIB_AVAILABLE:
            close = dataframe["close"].to_numpy(dtype=float)
            high = dataframe["high"].to_numpy(dtype=float)
            low = dataframe["low"].to_numpy(dtype=float)
            volume = dataframe["volume"].to_numpy(dtype=float)
            dataframe["rsi"] = _talib.RSI(close, 14)
            dataframe["ema12"] = _talib.EMA(close, 12)
            dataframe["ema26"] = _talib.EMA(close, 26)
            dataframe["ema50"] = _talib.EMA(close, 50)
            dataframe["sma20"] = _talib.SMA(close, 20)
            macd, signal, hist = _talib.MACD(close, 12, 26, 9)
            dataframe["macd"] = macd
            dataframe["macdsignal"] = signal
            dataframe["macdhist"] = hist
            upper, mid, lower = _talib.BBANDS(close, 20, 2, 2)
            dataframe["bb_upper"] = upper
            dataframe["bb_mid"] = mid
            dataframe["bb_lower"] = lower
            dataframe["atr"] = _talib.ATR(high, low, close, 14)
            dataframe["adx"] = _talib.ADX(high, low, close, 14)
            dataframe["roc"] = _talib.ROC(close, 10)
            dataframe["vol_sma"] = _talib.SMA(volume, 20)
        else:
            dataframe = indicators.enrich_frame(dataframe)
            dataframe["ema50"] = indicators.ema(dataframe["close"], 50)
            dataframe["sma20"] = dataframe["close"].rolling(20).mean()
            dataframe["roc"] = dataframe["close"].pct_change(10) * 100
            dataframe["vol_sma"] = dataframe["volume"].rolling(20).mean()
        dataframe["hh20"] = dataframe["high"].rolling(20).max().shift(1)
        return dataframe


class TrendStrategy(_Base):
    def populate_entry_trend(self, dataframe: pd.DataFrame, metadata: dict) -> pd.DataFrame:
        dataframe.loc[
            (dataframe["ema12"] > dataframe["ema26"])
            & (dataframe["ema12"].shift(1) <= dataframe["ema26"].shift(1))
            & (dataframe["close"] > dataframe["ema50"])
            & (dataframe["adx"] > 18),
            "enter_long",
        ] = 1
        return dataframe

    def populate_exit_trend(self, dataframe: pd.DataFrame, metadata: dict) -> pd.DataFrame:
        dataframe.loc[
            (dataframe["ema12"] < dataframe["ema26"]) | (dataframe["close"] < dataframe["ema50"]),
            "exit_long",
        ] = 1
        return dataframe


class MeanRevStrategy(_Base):
    def populate_entry_trend(self, dataframe: pd.DataFrame, metadata: dict) -> pd.DataFrame:
        dataframe.loc[
            (dataframe["rsi"] < 32)
            & (dataframe["close"] < dataframe["bb_lower"])
            & (dataframe["adx"] < 25),
            "enter_long",
        ] = 1
        return dataframe

    def populate_exit_trend(self, dataframe: pd.DataFrame, metadata: dict) -> pd.DataFrame:
        dataframe.loc[
            (dataframe["rsi"] > 55) | (dataframe["close"] > dataframe["bb_mid"]),
            "exit_long",
        ] = 1
        return dataframe


class BreakoutStrategy(_Base):
    def populate_entry_trend(self, dataframe: pd.DataFrame, metadata: dict) -> pd.DataFrame:
        dataframe.loc[
            (dataframe["close"] > dataframe["hh20"])
            & (dataframe["volume"] > dataframe["vol_sma"] * 1.4)
            & (dataframe["close"] > dataframe["ema26"]),
            "enter_long",
        ] = 1
        return dataframe

    def populate_exit_trend(self, dataframe: pd.DataFrame, metadata: dict) -> pd.DataFrame:
        dataframe.loc[dataframe["close"] < dataframe["ema12"], "exit_long"] = 1
        return dataframe


class MomentumStrategy(_Base):
    def populate_entry_trend(self, dataframe: pd.DataFrame, metadata: dict) -> pd.DataFrame:
        dataframe.loc[
            (dataframe["macdhist"] > 0)
            & (dataframe["macdhist"].shift(1) <= 0)
            & (dataframe["roc"] > 0)
            & (dataframe["rsi"] > 50)
            & (dataframe["rsi"] < 72),
            "enter_long",
        ] = 1
        return dataframe

    def populate_exit_trend(self, dataframe: pd.DataFrame, metadata: dict) -> pd.DataFrame:
        dataframe.loc[
            (dataframe["macdhist"] < 0) | (dataframe["rsi"] > 78),
            "exit_long",
        ] = 1
        return dataframe


class VolatilityStrategy(_Base):
    def populate_entry_trend(self, dataframe: pd.DataFrame, metadata: dict) -> pd.DataFrame:
        width = (dataframe["bb_upper"] - dataframe["bb_lower"]) / dataframe["bb_mid"]
        squeezed = width.shift(1) < width.rolling(40).quantile(0.25).shift(1)
        dataframe.loc[
            squeezed
            & (dataframe["close"] > dataframe["bb_upper"])
            & (dataframe["atr"] > dataframe["atr"].rolling(20).mean()),
            "enter_long",
        ] = 1
        return dataframe

    def populate_exit_trend(self, dataframe: pd.DataFrame, metadata: dict) -> pd.DataFrame:
        dataframe.loc[dataframe["close"] < dataframe["bb_mid"], "exit_long"] = 1
        return dataframe


class Breakout15Strategy(_Base):
    """Source B: 15m close outside prior high/low, 2.5x 30m volume, BTC not against, ± 1.5% / TP 2.2%."""

    timeframe = config.BREAKOUT_TIMEFRAME
    can_short = True
    startup_candle_count = 40

    def populate_indicators(self, dataframe: pd.DataFrame, metadata: dict) -> pd.DataFrame:
        dataframe = super().populate_indicators(dataframe, metadata)
        cfg = config.BREAKOUT15
        dataframe["prior_high"] = dataframe["high"].shift(1)
        dataframe["prior_low"] = dataframe["low"].shift(1)
        avg_n = max(2, int(cfg["volume_avg_bars"]))
        # Prior completed bars only — avoids look-ahead in the 30m volume average.
        dataframe["vol_avg30"] = dataframe["volume"].shift(1).rolling(avg_n).mean()
        if "btc_close" in dataframe.columns:
            dataframe["btc_ret"] = dataframe["btc_close"].pct_change(cfg["btc_against_bars"])
        else:
            dataframe["btc_ret"] = 0.0
        dataframe["enter_long"] = 0
        dataframe["enter_short"] = 0
        dataframe["exit_long"] = 0
        dataframe["exit_short"] = 0
        return dataframe

    def populate_entry_trend(self, dataframe: pd.DataFrame, metadata: dict) -> pd.DataFrame:
        cfg = config.BREAKOUT15
        vol_ok = dataframe["volume"] >= dataframe["vol_avg30"] * cfg["volume_mult"]
        long_break = dataframe["close"] > dataframe["prior_high"]
        short_break = dataframe["close"] < dataframe["prior_low"]
        btc_not_against_long = dataframe["btc_ret"].fillna(0) >= -0.001
        btc_not_against_short = dataframe["btc_ret"].fillna(0) <= 0.001
        dataframe.loc[long_break & vol_ok & btc_not_against_long, "enter_long"] = 1
        dataframe.loc[short_break & vol_ok & btc_not_against_short, "enter_short"] = 1
        return dataframe

    def populate_exit_trend(self, dataframe: pd.DataFrame, metadata: dict) -> pd.DataFrame:
        # Fixed stop/take handled by execution; signal exits when price crosses prior mid.
        mid = (dataframe["prior_high"] + dataframe["prior_low"]) / 2
        dataframe.loc[dataframe["close"] < mid, "exit_long"] = 1
        dataframe.loc[dataframe["close"] > mid, "exit_short"] = 1
        return dataframe


STRATEGY_CLASSES = {
    "trend": TrendStrategy,
    "meanrev": MeanRevStrategy,
    "breakout": BreakoutStrategy,
    "momentum": MomentumStrategy,
    "volatility": VolatilityStrategy,
    "breakout15": Breakout15Strategy,
}


def build_strategies() -> dict[str, IStrategy]:
    cfg = _cfg()
    return {name: cls(cfg) for name, cls in STRATEGY_CLASSES.items()}


def enrich(strategy: IStrategy, df: pd.DataFrame, pair: str) -> pd.DataFrame:
    meta = {"pair": pair}
    if FREQTRADE_AVAILABLE and hasattr(strategy, "advise_indicators"):
        out = strategy.advise_indicators(df.copy(), meta)
        out = strategy.advise_entry(out, meta)
        out = strategy.advise_exit(out, meta)
        return out
    out = strategy.populate_indicators(df.copy(), meta)
    out = strategy.populate_entry_trend(out, meta)
    out = strategy.populate_exit_trend(out, meta)
    return out


def last_vote(df: pd.DataFrame) -> dict:
    row = df.iloc[-1]
    enter = bool(row.get("enter_long") == 1)
    enter_short = bool(row.get("enter_short") == 1)
    exit_ = bool(row.get("exit_long") == 1)
    exit_short = bool(row.get("exit_short") == 1)
    if enter and not exit_:
        side = "buy"
    elif enter_short and not exit_short:
        side = "short"
    elif exit_ or exit_short:
        side = "sell"
    else:
        side = "flat"
    strength = 0.0
    rsi = float(row["rsi"]) if pd.notna(row.get("rsi")) else 50.0
    if side in {"buy", "short"}:
        strength = min(1.0, max(0.35, abs(rsi - 50) / 50 + 0.35))
    elif side == "sell":
        strength = min(1.0, 0.55)
    return {
        "side": side,
        "strength": round(strength, 3),
        "rsi": None if pd.isna(row.get("rsi")) else round(float(row["rsi"]), 2),
        "ema12": None if pd.isna(row.get("ema12")) else round(float(row["ema12"]), 6),
        "ema26": None if pd.isna(row.get("ema26")) else round(float(row["ema26"]), 6),
        "macdhist": None if pd.isna(row.get("macdhist")) else round(float(row["macdhist"]), 6),
        "atr": None if pd.isna(row.get("atr")) else round(float(row["atr"]), 6),
        "adx": None if pd.isna(row.get("adx")) else round(float(row["adx"]), 2),
        "bb_lower": None if pd.isna(row.get("bb_lower")) else round(float(row["bb_lower"]), 6),
        "bb_upper": None if pd.isna(row.get("bb_upper")) else round(float(row["bb_upper"]), 6),
    }


def regime_of(df: pd.DataFrame) -> str:
    row = df.iloc[-1]
    adx = float(row["adx"]) if pd.notna(row.get("adx")) else 0.0
    atr = float(row["atr"]) if pd.notna(row.get("atr")) else 0.0
    close = float(row["close"])
    atr_pct = atr / close if close else 0.0
    if atr_pct > 0.025:
        return "HIGH_VOL"
    if adx >= 22:
        return "TREND"
    return "RANGE"


def regime_allows(agent: str, regime: str) -> bool:
    if agent == "breakout15":
        return regime in {"TREND", "HIGH_VOL", "RANGE"}
    if regime == "TREND":
        return agent in {"trend", "momentum", "breakout", "volatility"}
    if regime == "RANGE":
        return agent in {"meanrev", "volatility"}
    if regime == "HIGH_VOL":
        return agent in {"volatility", "breakout"}
    return False


def finite(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not np.isfinite(number):
        return None
    return number
