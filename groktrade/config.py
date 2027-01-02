"""Hard limits and runtime settings. Mainnet trading stays impossible."""
from __future__ import annotations

import ipaddress
import os
from urllib.parse import urlparse

APP_NAME = "GROK // TRADING SYSTEM v2.0"

# Crypto watchlist (spot / paper). Includes Breakout15 focus names.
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
    "XLM/USDT",
    "UNI/USDT",
    "HBAR/USDT",
]

# Equities: scout + paper signals only. Never sent to exchange execution.
EQUITY_SYMBOLS = ["SPY", "QQQ", "NVDA"]

TIMEFRAME = "5m"
BREAKOUT_TIMEFRAME = "15m"
STARTING_BALANCE = 10_000.0

# Risk limits enforced in risk.py / desk Risk Officer. Independent of AI.
RISK_PER_TRADE = 0.01
ATR_STOP_MULT = 1.6
ATR_TAKE_MULT = 2.8
MAX_POSITION_PCT = 0.18
MAX_GROSS_EXPOSURE = 0.55
MAX_CONCURRENT = 4
DAILY_LOSS_LIMIT = 0.02  # Risk Officer: 2% daily loss halt
MAX_DRAWDOWN = 0.15
COOLDOWN_SECONDS = 20 * 60
COOLDOWN_AFTER_LOSSES = 2
PAPER_FEE = 0.001
PAPER_SLIPPAGE = 0.0005
PAPER_MAX_LEVERAGE = 3.0  # never 20x; article recommends lower leverage
TRUST_AFTER_TRADES = 30  # Source C: wait for 30+ closed trades before trusting

# Breakout15 (Source B). TP +2.2% as requested; stop 1.5%.
BREAKOUT15 = {
    "lookback": 1,  # prior 15m bar high/low
    "volume_mult": 2.5,
    "volume_avg_bars": 2,  # 30 minutes on 15m bars
    "stop_pct": 0.015,
    "take_pct": 0.022,
    "btc_against_bars": 2,
}

# Adaptive coordinator weights stay inside these bounds.
WEIGHT_MIN = 0.08
WEIGHT_MAX = 0.40
WEIGHT_MAX_STEP = 0.03

# Research / validator gates (Source A) + anti-overfit (Virginia / pukocharts)
RESEARCH_MIN_TRADES = 20
RESEARCH_MIN_SHARPE_IS = 0.0
RESEARCH_MIN_SHARPE_OOS = 0.3
RESEARCH_MAX_DRAWDOWN = 0.35
RESEARCH_MIN_WF_STABILITY = 0.0  # OOS/IS sharpe ratio floor when IS > 0
RESEARCH_MIN_DSR = 0.5
VALIDATOR_COST_MULT = 1.5
VALIDATOR_MIN_TRADES = 20
VALIDATOR_MIN_SHARPE_OOS = 0.5
VALIDATOR_MIN_STRESS_SHARPE = 0.0
VALIDATOR_MIN_DSR = 0.90
VALIDATOR_MAX_DRIFT_Z = -2.0
PORTFOLIO_CORR_CAP = 0.70
MONTE_CARLO_SHUFFLES = 200
MONTE_CARLO_PCTL = 0.95  # real result must beat ~95% of shuffles
PARAM_NEIGHBOR_TOL = 0.15  # neighbouring params must also work within this band
HYPOTHESIS_PENALTY_FLOOR = 1  # DSR / multiple-testing uses tested hypothesis count

# Staged deployment (research -> paper -> testnet_small -> testnet_normal)
STAGE_ORDER = ("research", "paper", "testnet_small", "testnet_normal")
STAGE_DEMOTE_DRAWDOWN = 0.08
STAGE_PROMOTE_MIN_TRADES = 30
STAGE_PROMOTE_MIN_SHARPE = 0.4
TESTNET_SMALL_NOTIONAL_CAP = 50.0  # USDT per order while in testnet_small

# Futures public signals (no keys)
FUTURES_FUNDING_EXTREME = 0.001  # |funding| >= 0.1%
FUTURES_OI_SPIKE_PCT = 0.08
FUTURES_LIQ_CASCADE_MULT = 3.0

# Memecoin scanner (Solana, paper only)
MEME_MIN_LIQUIDITY_USD = 50_000
MEME_SCAN_ENABLED = True
DEXSCREENER_BASE = "https://api.dexscreener.com/latest/dex"
RUGCHECK_BASE = "https://api.rugcheck.xyz/v1"

# Event-study defaults for nightly research lab
EVENT_BTC_DROP_PCTS = (0.02, 0.03)
EVENT_HORIZONS_H = (4, 12, 24)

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

# Signal strategies the Strategy Researcher pitches (plus Breakout15).
SIGNAL_IDS = ("trend", "meanrev", "breakout", "momentum", "volatility", "breakout15")

# Seven-role desk (Source A). UI shows 00-06.
DESK_AGENTS = {
    "00": {"id": "chief", "label": "00 CHIEF", "role": "Chief of Staff"},
    "01": {"id": "scout", "label": "01 SCOUT", "role": "Market Scout"},
    "02": {"id": "research", "label": "02 RESEARCH", "role": "Strategy Researcher"},
    "03": {"id": "validate", "label": "03 VALIDATE", "role": "Validator"},
    "04": {"id": "portfolio", "label": "04 PORTFOLIO", "role": "Portfolio Manager"},
    "05": {"id": "risk", "label": "05 RISK", "role": "Risk Officer"},
    "06": {"id": "execute", "label": "06 EXECUTE", "role": "Execution Trader"},
}

# Source C pipeline labels mapped onto the desk (separation of duties).
PIPELINE = ("SCOUT", "DOUBT", "SIZE", "EXIT", "DIARY")

# Dredd0x hedge-fund pipeline folded into the 7-agent desk (one NO kills the idea).
# BOSS=00, analysts under 01/02, GUARD+JUDGE=03, BANKER=05, SNIPER=06, SCRIBE=diary.
HF_PIPELINE = ("ANALYST", "GUARD", "JUDGE", "BANKER", "SNIPER", "SCRIBE", "BOSS")
ASSET_ANALYSTS = ("crypto", "stocks", "gold")
WATCH_MINUTES_BEFORE_TRADE = 60  # never trade a market not watched ≥60 minutes
WHALE_WALLETS = (
    "0xe657c2b5c2c985f40d1dda3bab6b10220cf3f300",
)

# Hyperliquid — public data always; TESTNET execution optional; mainnet refused.
HYPERLIQUID_TESTNET_URL = "https://api.hyperliquid-testnet.xyz"
HYPERLIQUID_MAINNET_URL = "https://api.hyperliquid.xyz"  # data OK; trading refused
HL_WATCH = ("BTC", "ETH", "SOL", "NVDA", "TSLA", "GOLD")  # perps if listed

AGENT_IDS = SIGNAL_IDS  # backward-compatible weights keys
AGENT_LABELS = {
    "trend": "TREND",
    "meanrev": "MEANREV",
    "breakout": "BREAKOUT",
    "momentum": "MOMENTUM",
    "volatility": "VOLATILITY",
    "breakout15": "BREAKOUT15",
    "coordinator": "COORDINATOR",
}


def env(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def published() -> bool:
    return env("CURSOR_APP_ID") != ""


def admin_password() -> str:
    """Owner-chosen App Secret. Any non-empty string (symbols OK). No format/length rules.

    Does not strip whitespace so the exact secret value is used.
    """
    for name in ("TRADING_ADMIN_PASSWORD", "TRADING_ADMIN_TOKEN"):
        if name not in os.environ:
            continue
        raw = os.environ.get(name)
        if raw is None or raw == "":
            continue
        return raw
    return ""


def admin_token() -> str:
    """Legacy alias — prefer admin_password() / session cookie login."""
    return admin_password()


def binance_testnet_keys() -> tuple[str, str]:
    return env("BINANCE_TESTNET_API_KEY"), env("BINANCE_TESTNET_API_SECRET")


def bybit_testnet_keys() -> tuple[str, str]:
    return env("BYBIT_TESTNET_API_KEY"), env("BYBIT_TESTNET_API_SECRET")


# Provider-agnostic LLM (OpenAI-compatible + Anthropic /messages). Default: mwapi Claude.
LLM_BASE_URL_DEFAULT = "https://api.mwapi.dev/v1"
LLM_MODEL_DEFAULT = "claude-opus-5"  # debate / research
LLM_FAST_MODEL_DEFAULT = "claude-sonnet-5"  # frequent cheap calls

# HTTPS-only allowlist for LLM base URLs (settings + runtime). Blocks SSRF to internal hosts.
LLM_BASE_URL_ALLOWED_HOSTS = frozenset({
    "api.mwapi.dev",
    "api.openai.com",
    "api.anthropic.com",
    "openrouter.ai",
    "api.x.ai",
})


class LlmBaseUrlRefused(ValueError):
    pass


def normalize_llm_base_url(raw: str) -> str:
    """Return stripped https base URL or raise LlmBaseUrlRefused."""
    url = (raw or LLM_BASE_URL_DEFAULT).strip().rstrip("/")
    if not url:
        url = LLM_BASE_URL_DEFAULT
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise LlmBaseUrlRefused("LLM base URL must be https with a public hostname")
    host = (parsed.hostname or "").lower()
    if not host or host in ("localhost",) or host.endswith(".local"):
        raise LlmBaseUrlRefused("LLM base URL host not permitted")
    try:
        ip = ipaddress.ip_address(host)
        if not ip.is_global:
            raise LlmBaseUrlRefused("LLM base URL must not target private or loopback addresses")
    except ValueError:
        pass
    allowed = set(LLM_BASE_URL_ALLOWED_HOSTS)
    extra = env("LLM_BASE_URL_ALLOW_EXTRA")
    if extra:
        allowed.update(h.strip().lower() for h in extra.split(",") if h.strip())
    if host not in allowed:
        raise LlmBaseUrlRefused("LLM base URL host not on allowlist")
    path = (parsed.path or "").rstrip("/")
    return f"https://{parsed.netloc.lower()}{path}"


def llm_base_url() -> str:
    # Settings page overrides env when a value is saved there.
    try:
        from groktrade import settings_store
        return settings_store.effective_base_url()
    except Exception:
        return env("LLM_BASE_URL") or LLM_BASE_URL_DEFAULT


def llm_api_key() -> str:
    # Settings override; then LLM_API_KEY; legacy names as silent fallbacks.
    try:
        from groktrade import settings_store
        return settings_store.effective_api_key()
    except Exception:
        return env("LLM_API_KEY") or env("ANTHROPIC_API_KEY") or env("OPENAI_API_KEY") or env("XAI_API_KEY")


def llm_model() -> str:
    try:
        from groktrade import settings_store
        return settings_store.effective_model()
    except Exception:
        return env("LLM_MODEL") or LLM_MODEL_DEFAULT


def llm_fast_model() -> str:
    try:
        from groktrade import settings_store
        return settings_store.effective_fast_model()
    except Exception:
        return env("LLM_FAST_MODEL") or LLM_FAST_MODEL_DEFAULT


def llm_key() -> tuple[str, str]:
    """Backward-compatible: (provider_label, api_key). Prefer llm_api_key() + llm module."""
    key = llm_api_key()
    if not key:
        return "", ""
    return "compatible", key


def hyperliquid_testnet_key() -> str:
    """Optional Hyperliquid TESTNET private key. Never used against mainnet."""
    return env("HYPERLIQUID_TESTNET_PRIVATE_KEY")
