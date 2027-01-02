# GROK // TRADING SYSTEM v2.0

Paper and exchange-testnet crypto dashboard. Mainnet orders are refused in code.

**Origin:** https://origin.cursor.com/git/ramy-code/trading-system.git  
**GitHub:** https://github.com/ramyradad1/grok-trading-system  
*(Push to both remotes. Owner should set the GitHub repo Private in GitHub settings — agent token cannot change visibility.)*

## Documentation (handoff)

Read these before changing the system:

1. [docs/HANDOFF.md](docs/HANDOFF.md) — status, run/deploy, secrets (names only), next steps  
2. [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — services, data flow, schema, libs, LLM, filters, stages  
3. [docs/DESIGN.md](docs/DESIGN.md) — HUD/DESK/MEME colors, panels, motion, mobile  
4. [docs/STRATEGIES_AND_RISK.md](docs/STRATEGIES_AND_RISK.md) — strategies, Breakout15, agents, risk numbers  
5. [docs/PROMPTS.md](docs/PROMPTS.md) — owner instructions verbatim + app LLM prompts  
6. [docs/DECISIONS.md](docs/DECISIONS.md) — dated decision log  

## Run locally

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
# full research stack (Freqtrade/VectorBT/QuantStats/skfolio):
# .venv/bin/pip install -r requirements-full.txt
TRADING_ADMIN_TOKEN=local-dev-token .venv/bin/uvicorn main:app --host 0.0.0.0 --port 8765
```

Open `http://127.0.0.1:8765`. Desk controls need the admin token.

Refresh research seed (needs full deps when available):

```bash
.venv/bin/python scripts/research_worker.py
```

## Modes

- **Paper** (default): simulated 10,000 USDT wallet, fills with fee and slippage; leverage ≤ 3×.
- **Testnet**: Binance Spot Testnet via CCXT sandbox, or Bybit testnet if those keys are set and reachable. Optional Hyperliquid **testnet** venue.
- **Mainnet**: impossible. Sandbox hosts are locked and mainnet hosts are refused.

Until testnet keys are present and the sandbox answers, the system stays in paper mode.

## Secrets (names only)

`TRADING_ADMIN_TOKEN`, `BINANCE_TESTNET_API_KEY`, `BINANCE_TESTNET_API_SECRET`, optional `BYBIT_TESTNET_*`, `HYPERLIQUID_TESTNET_PRIVATE_KEY`, `LLM_API_KEY` / `LLM_BASE_URL` / `LLM_MODEL` / `LLM_FAST_MODEL`. Platform: `DATABASE_URL`. Do not bind Telegram tokens.
