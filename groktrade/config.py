"""Hard limits and runtime settings. Mainnet trading stays impossible."""
from __future__ import annotations

import os

APP_NAME = "GROK // TRADING SYSTEM v2.0"

SYMBOLS = [
    "BTC/USDT",
    "ETH/USDT",
    "SOL/USDT",
    "BNB/USDT",
    "XRP/USDT",
    "ADA/USDT",
    "DOGE/USDT",
    "AVAX/USDT",
    "LINK/USDT",
]

TIMEFRAME = "5m"
STARTING_BALANCE = 10_000.0

# Risk limits enforced in risk.py, independent of strategy votes.
RISK_PER_TRADE = 0.01
ATR_STOP_MULT = 1.6
ATR_TAKE_MULT = 2.8
MAX_POSITION_PCT = 0.18
MAX_GROSS_EXPOSURE = 0.55
MAX_CONCURRENT = 4
DAILY_LOSS_LIMIT = 0.03
COOLDOWN_SECONDS = 20 * 60
COOLDOWN_AFTER_LOSSES = 2
PAPER_FEE = 0.001
PAPER_SLIPPAGE = 0.0005

# Adaptive coordinator weights stay inside these bounds.
WEIGHT_MIN = 0.08
WEIGHT_MAX = 0.40
WEIGHT_MAX_STEP = 0.03

# Mainnet is refused in code. There is no switch that turns it on.
ALLOW_MAINNET = False

SANDBOX_BINANCE_HOST = "testnet.binance.vision"
SANDBOX_BYBIT_HOST = "api-testnet.bybit.com"
PUBLIC_BINANCE_REST = "https://data-api.binance.vision"
PUBLIC_BINANCE_WS = "wss://data-stream.binance.vision"

MAINNET_HOST_MARKERS = (
    "api.binance.com",
    "api1.binance.com",
    "api2.binance.com",
    "api3.binance.com",
    "api.binance.us",
    "api.bybit.com",
    "api.bytick.com",
)

AGENT_IDS = ("trend", "meanrev", "breakout", "momentum", "volatility")
AGENT_LABELS = {
    "trend": "01 TREND",
    "meanrev": "02 MEANREV",
    "breakout": "03 BREAKOUT",
    "momentum": "04 MOMENTUM",
    "volatility": "05 VOLATILITY",
    "coordinator": "06 COORDINATOR",
}


def env(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def published() -> bool:
    return env("CURSOR_APP_ID") != ""


def admin_token() -> str:
    return env("TRADING_ADMIN_TOKEN")


def binance_testnet_keys() -> tuple[str, str]:
    return env("BINANCE_TESTNET_API_KEY"), env("BINANCE_TESTNET_API_SECRET")


def bybit_testnet_keys() -> tuple[str, str]:
    return env("BYBIT_TESTNET_API_KEY"), env("BYBIT_TESTNET_API_SECRET")


def llm_key() -> tuple[str, str]:
    if env("XAI_API_KEY"):
        return "xai", env("XAI_API_KEY")
    if env("OPENAI_API_KEY"):
        return "openai", env("OPENAI_API_KEY")
    return "", ""
