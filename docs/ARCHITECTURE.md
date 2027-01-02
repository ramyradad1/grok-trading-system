# ARCHITECTURE

## Services / processes

| Process | Entry | Role |
|---------|-------|------|
| Live app | `main.py` → FastAPI `app` + uvicorn | HUD/API, paper/testnet loop, scheduler |
| Research worker | `scripts/research_worker.py` | Full-lib backtests + research lab → DuckDB + `groktrade/seed_lab.json` |
| Published host | Cursor `publish-app` | Same FastAPI; Postgres via `DATABASE_URL` |

One user-facing dashboard. Worker is invisible; results appear in `/api/state`.

## Data flow

```
Public markets (Binance Vision REST/WS, Cryptofeed, yfinance/Stooq equities,
                Binance futures public, Hyperliquid Info)
        │
        ▼
  market.py / futures_data.py / hyperliquid_feed.py / registry.py
        │
        ▼
  engine.refresh_market → STATE candles (5m + 15m) + equity candles
        │
        ▼
  strategies (Freqtrade IStrategy shape) → votes / indicators / regime
        │
        ▼
  pipeline (ANALYST → GUARD → JUDGE → BANKER → SNIPER → SCRIBE → BOSS)
        │ one NO kills
        ▼
  risk.approve_entry (hard limits + Dredd0x 6 rules)  ← AI cannot raise these
        │
        ▼
  execution.PaperBroker | TestnetBroker | HL testnet helper
        │
        ▼
  DuckDB (fills, journal, equity, signals, experiments, …)
        │  checkpoint every 45s → Postgres if DATABASE_URL
        ▼
  /api/state → static HUD / DESK / MEME
```

## Scheduler (UTC, APScheduler)

| Job | Timing | Function |
|-----|--------|----------|
| market | every 12s | `refresh_market` |
| exits | every 5s | `manage_exits` (stops/takes + trail-in-favour) |
| strategy | every 30s | `strategy_cycle` |
| backtest | every 30 min | `run_backtests` (lazy heavy libs / seed fallback) |
| research_lab | cron 02:15 | `run_research_lab` |
| commentary | every 5 min | `run_commentary` |
| whales | every 15 min | `run_whales` |
| meme | every 20 min | `run_meme` |
| checkpoint | every 45s | `store.checkpoint` |
| probe | every 10 min | testnet reachability |

Startup also kicks backtest, research lab, commentary, whales, meme on threads.

## DuckDB schema (high level)

See `groktrade/store.py` `SCHEMA`:

- `candles(symbol, timeframe, ts, ohlcv)` PK
- `ticks`, `signals`, `journal`, `orders`, `fills`, `positions`, `equity`
- `weight_log`, `backtests`, `commentary`
- `experiments` (research lab library)
- `strategy_stages` (research→paper→testnet_small→testnet_normal)
- `briefs`, `meta`

Postgres table (migration): `engine_checkpoint` for DuckDB file blob.

## Libraries (10 open-source stack + 3)

### Original “10” style stack (live/research)

| Lib | Use |
|-----|-----|
| **CCXT** | Public OHLCV/tickers; Binance/Bybit **sandbox** testnet orders |
| **Cryptofeed** | Live trades (VisionBinance / Coinbase fallback) |
| **DuckDB** | Primary trading store |
| **APScheduler** | Background jobs |
| **TA-Lib** | Indicators when installed; else pure `indicators.py` |
| **Freqtrade** | `IStrategy` interface for signal agents (worker/full env) |
| **VectorBT** | Portfolio from signals when installed; else `_SimpleBook` |
| **QuantStats** | Sharpe/vol/MDD when installed; else numpy fallback |
| **skfolio** | HierarchicalRiskParity allocation caps; else inverse-vol |
| **FastAPI / uvicorn** | HTTP API + static HUD |

### +3 additions

| Lib | Use |
|-----|-----|
| **hyperliquid-python-sdk** | Public mids/meta/funding; whale fills; optional **testnet** Exchange only |
| **yfinance** | SPY/QQQ/NVDA daily bars (signals only) |
| **eth-account** | HL testnet wallet from private key |

Install: `requirements.txt` (publish-sized) vs `requirements-full.txt` (adds TA-Lib, quantstats, skfolio, vectorbt, freqtrade).

## LLM layer (`groktrade/llm.py`)

- Env: `LLM_BASE_URL` (default `https://api.mwapi.dev/v1`), `LLM_API_KEY`, `LLM_MODEL` (`claude-opus-5`), `LLM_FAST_MODEL` (`claude-sonnet-5`)
- Startup: `GET /models` → pick best Claude if configured id missing
- Call: `POST /chat/completions` then Anthropic-style `POST /messages`
- Used by: commentary (fast), JUDGE debate (opus), research-lab hypothesis planning (opus)
- Sanitizes keys/balances from prompts
- Rule-based fallback if no key / 429 / quota
- Status exposed on `/api/state` → `llm` and DESK `llmHint`
- **AI cannot change risk limits or place orders** (enforced by not exposing those controls; risk/execution are code gates)

## Modes & mainnet lock

| Mode | Broker | Shorts | Leverage |
|------|--------|--------|----------|
| `paper` | `PaperBroker` | yes | ≤3× |
| `testnet` | Binance/Bybit sandbox CCXT | no (spot) | 1× |
| `hl-testnet` | HL Exchange on **testnet URL only** | per HL | testnet |

`ALLOW_MAINNET = False`. Sandbox URL lock + `MAINNET_HOST_MARKERS` refuse mainnet hosts for CEXes. HL Exchange constructed only with `TESTNET_API_URL`.

## Four validation filters (`antifit.four_filters`)

1. Out-of-sample holdout (min trades + OOS Sharpe)
2. Walk-forward stability (+ research gate)
3. Monte Carlo shuffle (~95% beat rate, 200 shuffles)
4. Cost/param stress (1.5× fees+slippage; neighbour params)

Plus DSR / hypothesis-count penalty. Breakout15 needs validator pass before weight.

## Staged deployment (`stages.py`)

`research` → `paper` → `testnet_small` → `testnet_normal`  
Promote by metrics; demote on drawdown ≥8%. `testnet_small` caps notional at $50.

## Research lab (`research_lab.py`)

Nightly/on-demand event studies (e.g. BTC drop >2%/3% in 1h → recovery 4/12/24h; volume spikes). Every experiment stored in DuckDB. LLM may **plan** hypotheses only; engine computes numbers.
