# DESIGN — HUD / DESK / MEME

Product title: **GROK // TRADING SYSTEM v2.0**  
Aesthetic: CRT sci-fi trading HUD (dense, monospace, neon on near-black).

## Color tokens (`static/hud.css` `:root`)

| Token | Hex | Use |
|-------|-----|-----|
| `--bg` | `#05050A` | Page background |
| `--cyan` | `#00FFFF` | Primary chrome, titles, buttons, clock |
| `--gold` | `#FFB300` | Odometers, mode subtitle, ladder blocks |
| `--mag` | `#FF00AA` | Magenta accents, sell/agent sell, pills |
| `--pur` | `#9D00FF` | Marquees / purple glow text |
| `--green` | `#39FF88` | Wins, up ticks, buy candles |
| `--red` | `#FF3B5C` | Losses, down ticks, sell candles |
| `--text` | `#D7F7FF` | Body text |

Grid overlay: `rgba(20, 40, 90, 0.28)` lines, 28×28px.  
CRT scanlines: black multiply stripes + `flicker` animation (~4.5s).

## Typography

- **VT323** (Google Fonts) primary display
- **Share Tech Mono** fallback
- Global `text-transform: uppercase`, letter-spacing `0.04em`

## Layout — HUD (first view)

CSS grid: `210px | 1fr | 280px | 118px` columns; bottom row 132px.

### Header
- Brand + three glow bars (cyan/mag/gold)
- Counters: TOTAL VOLUME, UPDATES/SEC, TRADES (odo → `/api/state` volume, feed delta, metrics.trades)
- Tabs: HUD | DESK | MEME
- Clock UTC

### Left column
| Panel | Data |
|-------|------|
| WALLET | `metrics.equity`/`cash`-style bal + pnl odos; fill squares from `fills` |
| AI / AGENTS | Confidence odo; **7 squares 00–06** from `desk.agents` (buy/sell/flat lights); legend labels |
| ENCRYPTION | Marquee of fill/hash strings |

### Center
| Panel | Data |
|-------|------|
| DECENTRALIZED SWAP | Canvas radar (synthetic motion from feed) |
| VOL PULSE / torus | Three.js torus; pulse from BTC ATR% |

### Right
| Panel | Data |
|-------|------|
| GREEK OSCILLATOR | RSI series canvas |
| ALGO ENGINE | Quote volume bars |
| SCORE LADDER | Per-symbol vote strength gauges from `votes` |
| EQUITY // BENCH // AGENTS | Multi-series equity / BTC / nodes |

### Far right
| TICK FEED | `trades` from Cryptofeed/REST |

### Bottom
| NETWORK NODES | Feed update series |
| BATCH HASH | Hash marquee |
| TRADE TAPE | Price tape canvas |

### Footer pills
GROK BOT · SEVEN AGENTS · SPREAD · FEED · RISK 1%/TRADE · HALT 2%

## Animations / motion
1. CRT flicker
2. Odometer digit roll (`tickOdo`, 80ms) unless `prefers-reduced-motion`
3. Cell flash on new fills
4. Marquee vertical scroll
5. Torus rotation / vol pulse
6. Gauge width transitions (0.45s)
7. Agent square glow when buy/sell

## Mobile (`max-width: 980px`)
Stacks header/HUD/desk to column; auto height; overflow scroll.

## DESK view (`#desk`)

Two-column scrollable panels:

| Panel | Feed |
|-------|------|
| CANDLES | Lightweight Charts; `/api/candles?symbol=`; EMA overlays; fill markers |
| OPEN POSITIONS | `positions` |
| TRADE HISTORY | `fills` |
| TRADE JOURNAL // JUDGE | `journal` (shows debate transcript snippets) |
| BRIEFS // MORNING REPORT | `briefs` + `morning_report.lines` |
| BACKTEST // VALIDATOR // STAGES | `backtest.validator`, `stages.stages` |
| WHALE WATCH | `whales.wallets` (read-only; no copy-trade) |
| METRICS // CONTROLS | `metrics`; admin token + pause/resume/kill/reset/paper/testnet/HL testnet; `llmHint` |

## MEME view
Solana paper scanner: DexScreener + Rugcheck; reject low liquidity / mint authority / unlocked LP / concentrated holders / abnormal buy-sell; status if APIs unreachable.

## Design constraints (from owner frontend rules)
Avoid generic purple-on-white AI look; brand-forward sci-fi; this product is a **dashboard HUD** by intent. Prefer existing neon CRT system when extending UI.
