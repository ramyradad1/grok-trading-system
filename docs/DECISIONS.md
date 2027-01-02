# DECISIONS — dated log

Decisions made for GROK // TRADING SYSTEM. Reasons only; no secret values.

---

## 2026-12 / early session — Paper and testnet only; mainnet locked

**Decision:** Execution modes are `paper` (default) and `testnet` only. Mainnet exchange creation and real-funded paths are hard-blocked in code/config.

**Why:** Owner requirement from launch: sci-fi HUD with real *data*, never real money. Risk of accidental live trading outweighs any demo of “full” brokerage. CCXT sandbox / Binance Spot Testnet (+ optional Bybit sandbox, HL testnet later) only.

---

## Same period — Origin private repo

**Decision:** Work lives in an Origin private repo created for this run (draft → published as `trading-system`).

**Why:** Owner asked for Origin first so the system is durable and handoffable. Branch `cursor/grok-trading-system-0853` off `main`.

---

## Same period — Ten-library stack on the server

**Decision:** Integrate the named open-source stack (Freqtrade-style strategies, VectorBT, QuantStats, skfolio, CCXT, Cryptofeed/Vision, DuckDB, APScheduler, indicators/TA path, FastAPI HUD) rather than a thin mock dashboard.

**Why:** Launch brief required real research/backtest/metrics surfaces, not cosmetic panels.

---

## Same period — Risk envelope (initial → tightened)

**Decision:** Position sizing and halt rules live in a deterministic risk layer the LLM cannot edit. Daily loss halt moved from **3% → 2%** when adopting the @0xZayaaa desk.

**Why:** Owner risk rules + Source A Risk Officer semantics; AI must not approve its own risk changes.

---

## 2027-01 — 7-agent desk from grok-bot-trader

**Decision:** Restructure agents into roles 00–06 (Chief of Staff … Execution Trader), map Dredd0x pipeline names (Guard/Judge/Banker/Sniper/Scribe/Boss) onto that desk, show all seven on the HUD.

**Why:** Owner upgrade from @0xZayaaa Source A; Dredd0x roles fold in without inventing a second org chart.

---

## 2027-01 — Breakout15; 3× leverage cap, not 20×

**Decision:** Implement Breakout15 (15m breakout, 2.5× vol, BTC filter, 1.5% stop, +2.2% TP; XLM/UNI/HBAR on watchlist). Author’s 20× is **rejected**; `PAPER_MAX_LEVERAGE=3`. Strategy weight only after Validator; honest fail shown if OOS fails.

**Why:** Owner: “do NOT use 20x”; author’s own article recommends ~3×; historical 466/589 losing windows → must not auto-promote.

---

## 2027-01 — Source C separation of duties

**Decision:** Scout / Doubt / Size / Exit / Diary pipeline; size = risk budget / stop distance; 30+ closed trades before trusting live weight; weekly Sunday report; pre-US-open and post-close briefs; SPY/QQQ/NVDA watch (data/paper signals only).

**Why:** Owner Source C; prevents self-approval and oversized risk.

---

## 2027-01 — Research lab, antifit, stages, registry, morning, meme scanner

**Decision:** Add nightly research lab (event studies → DuckDB library), futures public probes, four validation filters, ticker registry from exchangeInfo, staged deployment (research → paper → testnet small → testnet normal), morning report panel, optional Solana meme scanner (paper, public APIs, hard reject rules).

**Why:** Owner batch from @Virginia01x / @pukocharts. Deterministic engine computes; AI only plans/interprets.

---

## 2027-01 — Keep all four heavy libraries; prefer one deploy

**Decision:** Keep Freqtrade, VectorBT, QuantStats, skfolio fully integrated in product UX. Prefer single deploy; only if host image size blocks publish, split research into a worker that writes the same DB so the dashboard does not degrade.

**Why:** Owner answered “keep all four”; later clarified user must not notice a split. Observed publish failure `LAMBDA_SIZE_EXCEEDED` (~1.15GB) → slim `requirements.txt` for live process + `requirements-full.txt` / `scripts/research_worker.py` + `seed_lab.json` so results still appear on the HUD.

---

## 2027-01 — Dredd0x six hard rules + Hyperliquid + Whale Watch

**Decision:** Encode six rules in risk (no add-to-loser, no stop moved against, one position per market, 60m watch before trade, finder ≠ approver, cooldown / no revenge size). HL public data + optional HL **testnet** venue only. Whale Watch read-only (no copy-trade).

**Why:** Owner @Dredd0x request; mainnet HL forbidden same as CEX mainnet.

---

## 2027-01 — Publish-repo name `grok-trading-system`

**Decision:** Attempted `cursor-cloud-publish-repo` with name `grok-trading-system`. Repo was already published as **`trading-system`**; tool does not rename. Continue using:

`https://origin.cursor.com/git/ramy-code/trading-system.git`

**Why:** Owner confirmation to publish private; rename is an optional Origin settings step for the owner, not available via the publish tool once named.

---

## 2027-01 — Telegram removed

**Decision:** Delete Telegram notify hook and never ask for a bot token.

**Why:** Owner: “Owner doesn't want Telegram.”

---

## 2027-01 — Claude via mwapi, not xAI

**Decision:** Provider-agnostic LLM client: `LLM_BASE_URL` (default `https://api.mwapi.dev/v1`), `LLM_API_KEY`, `LLM_MODEL` / `LLM_FAST_MODEL` (defaults `claude-opus-5` / `claude-sonnet-5`). OpenAI-compatible `/chat/completions` with Anthropic-style `/messages` fallback; `/models` probe at startup. Rule-based fallback without key. Dashboard shows LLM status. Never send keys or balances to the model. Deprecate reliance on `XAI_API_KEY`.

**Why:** Owner wants Claude through third-party compatible endpoint; “Claude 5.6/5.5” not listed by provider → use listed opus/sonnet-5 names.

---

## 2027-01 — Binance testnet geo-block on Cloud Agent VM

**Decision:** Local/cloud-agent verification runs in **paper** with public Vision/Binance market data when testnet endpoints are geo-blocked; testnet balance check deferred to a region that can reach Binance testnet or to post-publish env with working egress.

**Why:** Observed connectivity failure from this VM to Binance testnet; paper path still validates engine/HUD/risk.

---

## 2027-01 — Handoff documentation first

**Decision:** Before further product work, write complete `docs/` handoff set (HANDOFF, ARCHITECTURE, DESIGN, STRATEGIES_AND_RISK, PROMPTS, DECISIONS), link from README, commit and push.

**Why:** Owner: “do this NOW before anything else” so another developer or AI can continue without the current agent.

---

## 2027-01 — GitHub mirror `ramyradad1/grok-trading-system`

**Decision:** Push full current branch history to GitHub as `main` (and keep `cursor/grok-trading-system-0853`). Keep pushing to Origin **and** GitHub thereafter.

**Why:** Owner asked for code+docs on GitHub specifically under that name. Repo already existed (older public tree); force-updated `main` to this project tip. Attempt to set `private=true` via GitHub API failed — Cursor integration token lacks admin/visibility permission — owner must set Private in GitHub UI.

---

## 2027-01 — Research lab seed rehydrate + DESK panel

**Decision:** On boot, if DuckDB `experiments` is empty, insert rows from `seed_lab.json`; show RESEARCH LAB panel + heavy-lib status on DESK.

**Why:** Dashboard must show the growing experiment library and four-lib results without requiring a prior worker run on every host.
