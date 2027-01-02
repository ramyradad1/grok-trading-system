# HANDOFF — GROK // TRADING SYSTEM v2.0

**Origin repo:** https://origin.cursor.com/git/ramy-code/trading-system.git  
**GitHub repo:** https://github.com/ramyradad1/grok-trading-system  
**Note:** Origin `publish-repo` name `grok-trading-system` already resolved as **`trading-system`**. Agent Origin remote may still be `ramy-code/tmp-d520b4f182eeb245`.  
**GitHub privacy:** code+docs are on `main` (current tip). Making the repo **private** via API failed (`Resource not accessible by integration` / no admin scope on the Cursor GitHub token). Owner must flip **Settings → General → Danger Zone → Change repository visibility → Private** on GitHub.  
**Dual remotes:** push every change to **both** `origin` (Origin forge) and `github` (GitHub).  
**Branch:** `cursor/grok-trading-system-0853` (also mirrored to GitHub `main`)  
**Local preview:** `http://127.0.0.1:8765` (paper mode)

## Current status

Working paper-trading desk with live public crypto prices, 7-agent UI, Breakout15 + five classic strategies, research lab seed, Hyperliquid public data + whale watch, futures probes, meme scanner tab, provider-agnostic Claude LLM layer (mwapi), hard mainnet lock.

### What works
- FastAPI app (`main.py`) + sci-fi HUD / DESK / MEME tabs
- Paper broker with longs/shorts, fee/slippage, leverage ≤3× (paper only)
- Binance Spot Testnet path via CCXT sandbox (keys bound; this VM is often geo-blocked)
- Optional Hyperliquid **testnet** venue wiring (key optional; mainnet trading refused)
- 7 desk agents (00–06) on AI/AGENTS panel + Dredd0x pipeline (ANALYST→…→BOSS)
- Strategies: trend, meanrev, breakout, momentum, volatility, **breakout15**
- Watchlist includes XLM/UNI/HBAR; equities SPY/QQQ/NVDA signals-only
- Daily loss halt **2%**; Dredd0x 6 hard risk rules
- Research lab event studies → DuckDB `experiments`
- Four anti-overfit filters + staged deployment metadata
- Seeded backtest/validator results in `groktrade/seed_lab.json` (dashboard always shows them)
- Breakout15 **Validator REJECT** on our data (avg OOS Sharpe ≈ −0.71; no live weight)
- LLM: rule-based fallback without key; dashboard LLM status line

### Pending / blockers
1. **Publish live app** — prior `publish-app` hit host size (~1.5GB with Freqtrade/VectorBT/QuantStats/skfolio transitive deps vs ~500MB function limit). Owner wants all 4 libs **integrated** (results on same dashboard). `requirements.txt` is slim for publish; `requirements-full.txt` has the four. Seed + worker keep results visible. **Republish after size strategy confirmed.**
2. **Testnet live check** — after publish, verify Binance testnet connection + balance with bound keys (VM often 451/geo-blocked).
3. **LLM_API_KEY** — optional App Secret **or** paste via in-app **`/settings`** (admin-token gated). Settings encrypt at rest and override secrets.
4. **HYPERLIQUID_TESTNET_PRIVATE_KEY** — optional third venue.
5. **PR** — branch pushed; Create PR still pending user click on the agent card if not opened.
6. Rename repo to `grok-trading-system` — only possible in Origin settings if desired (publish-repo will not rename an already-published draft).

## How to run locally

```bash
cd /path/to/trading-system   # or tmp-d520b4f182eeb245 clone
python3 -m venv .venv
.venv/bin/pip install -r requirements-full.txt   # full libs + research
# or: .venv/bin/pip install -r requirements.txt  # dashboard-sized install
export TRADING_ADMIN_TOKEN=local-dev-token
# optional: LLM_API_KEY, LLM_BASE_URL, LLM_MODEL, LLM_FAST_MODEL
# optional: BINANCE_TESTNET_API_KEY/SECRET, HYPERLIQUID_TESTNET_PRIVATE_KEY
.venv/bin/uvicorn main:app --host 0.0.0.0 --port 8765
```

Research / seed refresh:
```bash
.venv/bin/python scripts/research_worker.py
# writes groktrade/seed_lab.json + DuckDB experiments/backtests
```

Admin controls (DESK tab): header `X-Admin-Token` or body `token` = `TRADING_ADMIN_TOKEN`.

## Deploy (Cursor / Grok Build publish-app)

- Project dir: `repos/tmp-d520b4f182eeb245` (agent) or repo root
- `cursor-app.json`: `{ "database": "postgres" }` → platform sets `DATABASE_URL`
- Bind secrets before/with publish (names below)
- Prefer private visibility
- If Lambda size fails: keep slim `requirements.txt`, run `scripts/research_worker.py` on a machine with `requirements-full.txt`, commit updated `seed_lab.json`, republish so dashboard still shows QuantStats/VectorBT/skfolio/Freqtrade **results**

## Env vars / secrets (names only)

| Name | Required | Purpose |
|------|----------|---------|
| `TRADING_ADMIN_PASSWORD` | yes for login | Owner-typed App Secret (any non-empty string, symbols OK). Login at `/login` → HttpOnly session cookie. 5 fails / 15 min → IP lockout. Legacy `TRADING_ADMIN_TOKEN` still accepted as fallback. |
| `BINANCE_TESTNET_API_KEY` | for Binance testnet | Spot testnet trading |
| `BINANCE_TESTNET_API_SECRET` | for Binance testnet | Spot testnet trading |
| `BYBIT_TESTNET_API_KEY` | optional | Alternate testnet |
| `BYBIT_TESTNET_API_SECRET` | optional | Alternate testnet |
| `HYPERLIQUID_TESTNET_PRIVATE_KEY` | optional | HL testnet only |
| `LLM_API_KEY` | optional | mwapi / OpenAI-compatible Claude (overridden by `/settings`) |
| `LLM_BASE_URL` | optional | default `https://api.mwapi.dev/v1` |
| `LLM_MODEL` | optional | default `claude-opus-5` |
| `LLM_FAST_MODEL` | optional | default `claude-sonnet-5` |
| `SETTINGS_ENCRYPTION_KEY` | optional generated | Fernet material for encrypted LLM settings at rest |
| `DATABASE_URL` | platform | Postgres checkpoint when published |
| `CURSOR_APP_ID` | platform | Set when published |

**Public site:** Log in at `/login` with `TRADING_ADMIN_PASSWORD`. Session cookie (`grok_admin_session`, HttpOnly) gates `/api/control` and `/api/settings/*`. Public `/api/state` never returns API keys. Settings UI: `/settings` (redirects to login if needed).

**Do not use / unbound:** `XAI_API_KEY`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`.

## Next steps (for the next developer/AI)

1. Add `LLM_API_KEY` in Apps → App Secrets if Claude commentary/debate desired.
2. Resolve publish size: republish with slim requirements + committed seed, or larger host if available; verify all four lib results still show on DESK backtest panel.
3. On published host: switch to testnet with admin token; report reachable + USDT balance (never paste keys).
4. Open/merge PR for `cursor/grok-trading-system-0853` → `main` if desired.
5. Optionally rename Origin repo display name to `grok-trading-system` in settings.
6. Keep pushing on `cursor/grok-trading-system-0853`.

## Doc index

- [ARCHITECTURE.md](./ARCHITECTURE.md)
- [DESIGN.md](./DESIGN.md)
- [STRATEGIES_AND_RISK.md](./STRATEGIES_AND_RISK.md)
- [PROMPTS.md](./PROMPTS.md)
- [DECISIONS.md](./DECISIONS.md)
