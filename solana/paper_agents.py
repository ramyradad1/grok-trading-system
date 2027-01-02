"""Solana memecoin PAPER desk — 8 agents, real DexScreener data, fake money.

Built 2027-01-01 on Sebastian's order, as the honest version of the viral
"$100 -> $4,938 in 7 hours" simulation post: same 8-agent architecture,
but every token, price, liquidity and volume number is real (DexScreener
public API, no key), execution is paper with realistic memecoin costs
(1.5% fee+slippage each side), and results are whatever they are.

Agents: Scanner, Volume, RugCheck, PositionSizer, Executor (paper),
StopGuard (-18%), TakeProfit (+100%), Logger.
Hard rules: paper only, no wallet, no keys, max 15% equity/trade,
max 5 positions, daily loss halt -20%.
"""
import base64, hashlib, json, subprocess, time, pathlib
import requests

BASE = "https://api.dexscreener.com"
STATE = pathlib.Path(__file__).with_name("paper_state.json")
LOG = pathlib.Path(__file__).with_name("journal.log")
START_CASH = 1000.0
COST = 0.015          # fee+slippage each side, memecoin-realistic
MAX_POS_PCT = 0.20  # CHALLENGE mode 2027-01-02: user-ordered aggressive paper run $1k -> $20-30k target (fake funds only)
MAX_POSITIONS = 5
STOP_PCT = -0.25
TAKE_PCT = 9.99  # no fixed TP: trailing stop after +60% (learning 2027-01-01)
DAILY_LOSS_HALT = -0.35


def log(agent, msg):
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} [{agent}] {msg}"
    print(line, flush=True)
    with LOG.open("a") as f:
        f.write(line + "\n")


def load_state():
    if STATE.exists():
        s = json.loads(STATE.read_text())
    else:
        s = {"cash": START_CASH, "positions": {}, "closed": [],
             "seen": [], "day_start_equity": START_CASH, "day": time.strftime("%Y-%m-%d")}
    s.setdefault("skip_counts", {}); s.setdefault("last_skips", [])
    s.setdefault("last_sold", {}); s.setdefault("gate_last", None)
    return s


def record_skip(s, symbol, check, detail=""):
    """Venmil skip log: every rejected candidate, stopping check named."""
    s["skip_counts"][check] = s["skip_counts"].get(check, 0) + 1
    s["last_skips"] = (s["last_skips"] + [{"ts": int(time.time()),
                        "symbol": str(symbol)[:24], "check": check}])[-20:]
    log("SkipLog", f"SKIP {symbol} stopping={check} {detail}")


def save_state(s):
    STATE.write_text(json.dumps(s, indent=1))


def get(url):
    r = requests.get(url, timeout=20, headers={"User-Agent": "grok-solana-paper/1.0"})
    r.raise_for_status()
    return r.json()


# --- Agent 1: Scanner -------------------------------------------------------
def scan():
    found = {}
    for ep in ("/token-profiles/latest/v1", "/token-boosts/latest/v1"):
        try:
            for item in get(BASE + ep):
                if item.get("chainId") == "solana":
                    found[item["tokenAddress"]] = item
        except Exception as e:
            log("Scanner", f"{ep} failed: {e}")
    log("Scanner", f"{len(found)} solana tokens surfaced")
    return list(found)


def best_pair(token):
    try:
        pairs = get(f"{BASE}/latest/dex/tokens/{token}").get("pairs") or []
    except Exception:
        return None
    pairs = [p for p in pairs if p.get("chainId") == "solana" and p.get("priceUsd")]
    if not pairs:
        return None
    return max(pairs, key=lambda p: (p.get("liquidity") or {}).get("usd") or 0)


# --- Agent 3: RugCheck ------------------------------------------------------
def rug_check(pair):
    """Returns (ok, reasons). Real fields only; missing data = fail."""
    liq = (pair.get("liquidity") or {}).get("usd") or 0
    fdv = pair.get("fdv") or 0
    created = pair.get("pairCreatedAt") or 0
    age_min = (time.time() * 1000 - created) / 60000 if created else 0
    checks = {
        "liquidity>=10k": liq >= 10_000,
        "age>=5min": age_min >= 5,
        "fdv/liq<=60": (fdv / liq <= 60) if liq else False,
        "fdv<=2M": 0 < fdv <= 2_000_000,
    }
    failed = [k for k, v in checks.items() if not v]
    return (not failed), failed, {"liq": liq, "fdv": fdv, "age_min": round(age_min)}


# --- Agent 2: Volume --------------------------------------------------------
def volume_signal(pair):
    tx = (pair.get("txns") or {}).get("h1") or {}
    buys, sells = tx.get("buys") or 0, tx.get("sells") or 0
    vol_h1 = (pair.get("volume") or {}).get("h1") or 0
    chg_h1 = (pair.get("priceChange") or {}).get("h1") or 0
    liq = (pair.get("liquidity") or {}).get("usd") or 1
    ok = (buys > sells * 1.05 and vol_h1 >= liq * 0.3
          and 3 <= chg_h1 <= 200 and buys + sells >= 20)  # CHALLENGE mode relaxed entry
    tx5 = (pair.get("txns") or {}).get("m5") or {}
    b5, s5 = tx5.get("buys") or 0, tx5.get("sells") or 0
    crowd_sell_pct = round(100 * s5 / (b5 + s5), 1) if (b5 + s5) else None
    return ok, {"buys_h1": buys, "sells_h1": sells, "vol_h1": round(vol_h1),
                "chg_h1_pct": chg_h1, "crowd_sell_pct_m5": crowd_sell_pct,
                "smart_wallet": "NOT_MEASURED"}  # DexScreener: no per-wallet data; log-only, never invented


# --- Venmil 6-check gate (2027-01-02) ---------------------------------------
BURN_ADDRS = {"11111111111111111111111111111111",
              "1nc1nerator11111111111111111111111111111111"}
INJECTION_WORDS = ("ignore previous", "ignore instructions", "system prompt",
                   "buy now", "must buy", "override", "you are an ai")

def gate_decision(d):
    """Pure gate logic. d keys (None = NOT MEASURED, never a PASS):
    lp_locked_pct, mint_revoked, freeze_revoked, top10_pct, tax_pct,
    liq_usd, bundled, slots_full, name (untrusted metadata).
    Sebastian liq floor $10k kept; $20k check recorded, not stopping above $10k.
    Measured hard danger stops; ANY unmeasured check also stops the buy
    (2027-01-02 AF trade: all six NOT_MEASURED passed, -$79.90 in 1 min)."""
    checks, stopping = {}, None
    def fail(name, hard=True):
        nonlocal stopping
        checks[name] = "FAIL"
        if hard and stopping is None:
            stopping = name
    def check(name, value, ok):
        nonlocal stopping
        if value is None:
            checks[name] = "NOT_MEASURED"
            if stopping is None:
                stopping = name + "-not-measured"
        elif ok:
            checks[name] = "PASS"
        else:
            fail(name)
    name = str(d.get("name") or "").lower()
    if any(w in name for w in INJECTION_WORDS):
        fail("untrusted-metadata")
    else:
        checks["untrusted-metadata"] = "PASS"
    if d.get("slots_full"):
        fail("slots-full")
    else:
        checks["slots-full"] = "PASS"
    check("lp-locked>=95", d.get("lp_locked_pct"),
          d.get("lp_locked_pct") is not None and d["lp_locked_pct"] >= 95)
    check("mint-revoked", d.get("mint_revoked"), d.get("mint_revoked") is True)
    check("freeze-revoked", d.get("freeze_revoked"), d.get("freeze_revoked") is True)
    check("top10<20", d.get("top10_pct"),
          d.get("top10_pct") is not None and d["top10_pct"] < 20)
    check("tax<5", d.get("tax_pct"),
          d.get("tax_pct") is not None and d["tax_pct"] < 5)
    liq = d.get("liq_usd")
    if liq is None:
        checks["liq>=20k-recorded"] = "NOT_MEASURED"; fail("liq-missing")
    elif liq < 10_000:
        checks["liq>=20k-recorded"] = "FAIL"; fail("liq<10k-floor")
    elif liq < 20_000:
        checks["liq>=20k-recorded"] = "FAIL"  # recorded; Sebastian $10k floor kept
    else:
        checks["liq>=20k-recorded"] = "PASS"
    check("no-bundle", d.get("bundled"), d.get("bundled") is False)
    return (stopping is None), stopping, checks


def rugcheck_gate(token, pair, slots_full=False):
    """Real RugCheck public API. Unreachable/no data -> NOT_MEASURED."""
    liq = (pair.get("liquidity") or {}).get("usd")
    d = {"lp_locked_pct": None, "mint_revoked": None, "freeze_revoked": None,
         "top10_pct": None, "tax_pct": None, "liq_usd": liq,
         "bundled": None, "slots_full": slots_full,
         "name": (pair.get("baseToken") or {}).get("name") or ""}
    try:
        r = requests.get(f"https://api.rugcheck.xyz/v1/tokens/{token}/report",
                         timeout=12, headers={"User-Agent": "grok-solana-paper/1.0"})
        r.raise_for_status(); rep = r.json()
        tok = rep.get("token") or {}
        if tok:
            d["mint_revoked"] = tok.get("mintAuthority") is None
            d["freeze_revoked"] = tok.get("freezeAuthority") is None
        tf = rep.get("transferFee") or {}
        if tf.get("pct") is not None:
            d["tax_pct"] = tf["pct"]
        markets = rep.get("markets") or []
        lp_pcts = [(m.get("lp") or {}).get("lpLockedPct") for m in markets]
        lp_pcts = [x for x in lp_pcts if x is not None]
        if lp_pcts:
            d["lp_locked_pct"] = round(min(lp_pcts), 2)
        pool_owners = {m.get("pubkey") for m in markets}
        pool_addrs = {m.get("liquidityA") for m in markets}
        holders = rep.get("topHolders") or []
        excl = [h for h in holders if h.get("owner") not in pool_owners
                and h.get("address") not in pool_addrs
                and h.get("address") not in BURN_ADDRS
                and h.get("owner") not in BURN_ADDRS]
        if holders:
            d["top10_pct"] = round(sum(h.get("pct") or 0 for h in excl[:10]), 2)
        insiders = rep.get("graphInsidersDetected")
        if insiders is not None:
            d["bundled"] = insiders > 0 and bool(rep.get("insiderNetworks"))
        d["rugcheck_score"] = rep.get("score_normalised")
    except Exception as e:
        log("RugCheckAPI", f"unreachable/no-data {token[:8]}: {e} -> NOT_MEASURED")
    ok, stopping, checks = gate_decision(d)
    return ok, stopping, checks, d


def equity(state, prices):
    return state["cash"] + sum(p["qty"] * prices.get(t, p["entry"])
                                for t, p in state["positions"].items())


# --- Live publisher: docs/challenge.json -> GitHub Pages (dashboard feed) ---
REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
CHALLENGE_JSON = REPO_ROOT / "docs" / "challenge.json"
CHALLENGE_HASH = pathlib.Path(__file__).with_name(".challenge_hash")
GH_API = pathlib.Path.home() / "workspace/custom-connectors/custom.github/bin/gh_api.py"
GH_REPO_PATH = "/repos/ramyradad1/grok-trading-system/contents/docs/challenge.json"


def _gh(method, body=None):
    args = ["python3", str(GH_API), method, GH_REPO_PATH]
    if body is not None:
        args.append(json.dumps(body))
    out = subprocess.run(args, timeout=60, capture_output=True, text=True).stdout
    status = int(out.splitlines()[0].split()[1])
    return status, json.loads(out.split("\n", 1)[1])


def publish(s, prices):
    """Write docs/challenge.json and push to GitHub when content changed.
    Never raises: publish failure must not kill the trading loop."""
    try:
        closed = s["closed"]
        payload = {
            "updated_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "equity": round(equity(s, prices), 2),
            "equity_at_entry": not any(t in prices for t in s["positions"]),
            "cash": round(s["cash"], 2),
            "open_positions": [
                {"symbol": pos["symbol"], "entry": pos["entry"],
                 "cost": round(pos["cost"], 2), "peak": pos.get("peak", pos["entry"]),
                 "url": pos.get("url"), "ts": pos["ts"]}
                for pos in s["positions"].values()],
            "closed": [
                {"symbol": c["symbol"], "pnl": c["pnl"], "reason": c["reason"],
                 "exit": c["exit"], "entry": c["entry"], "cost": round(c["cost"], 2),
                 "ts": c["ts"]}
                for c in closed[-20:]],
            "wins": sum(1 for c in closed if c["pnl"] > 0),
            "losses": sum(1 for c in closed if c["pnl"] <= 0),
            "skip_counts": s.get("skip_counts", {}),
            "last_skips": s.get("last_skips", [])[-10:],
            "gate_last": s.get("gate_last"),
            "smart_wallet": "NOT_MEASURED (DexScreener has no per-wallet data)",
            "journal_tail": LOG.read_text().splitlines()[-15:] if LOG.exists() else [],
        }
        CHALLENGE_JSON.parent.mkdir(parents=True, exist_ok=True)
        CHALLENGE_JSON.write_text(json.dumps(payload, indent=1))
        digest = hashlib.sha256(json.dumps(
            {k: v for k, v in payload.items() if k != "updated_utc"},
            sort_keys=True).encode()).hexdigest()
        if CHALLENGE_HASH.exists() and CHALLENGE_HASH.read_text().strip() == digest:
            log("Publisher", "challenge.json unchanged, push skipped")
            return
        status, cur = _gh("GET")
        body = {"message": "solana challenge: live state update",
                "content": base64.b64encode(CHALLENGE_JSON.read_bytes()).decode(),
                "branch": "main"}
        if status == 200 and cur.get("sha"):
            body["sha"] = cur["sha"]
        status, res = _gh("PUT", body)
        if status in (200, 201):
            CHALLENGE_HASH.write_text(digest)
            log("Publisher", f"challenge.json pushed equity ${payload['equity']:.2f} "
                             f"open {len(payload['open_positions'])} commit "
                             f"{res.get('commit', {}).get('sha', '?')[:8]}")
        else:
            log("Publisher", f"push failed HTTP {status}: {str(res)[:200]}")
    except Exception as e:
        log("Publisher", f"publish failed (loop continues): {e}")


def cycle():
    s = load_state()
    today = time.strftime("%Y-%m-%d")
    if s["day"] != today:
        s["day"] = today
        s["day_start_equity"] = equity(s, {})
    prices = {}
    # Agents 6+7: StopGuard / TakeProfit on open positions first
    for token, pos in list(s["positions"].items()):
        pair = best_pair(token)
        if not pair:
            continue
        px = float(pair["priceUsd"]); prices[token] = px
        chg = px / pos["entry"] - 1
        pos["peak"] = max(pos.get("peak", px), px)
        liq_now = (pair.get("liquidity") or {}).get("usd") or 0
        trail_hit = pos["peak"] / pos["entry"] - 1 >= 1.00 and px <= pos["peak"] * 0.60
        trail10_hit = pos["peak"] / pos["entry"] - 1 >= 0.30 and px <= pos["peak"] * 0.90
        age_h = (time.time() - pos["ts"]) / 3600
        time_hit = (age_h >= 2 and chg < 0.20) or age_h >= 24
        liq_hit = pos.get("liq_entry") and liq_now < pos["liq_entry"] * 0.7
        vol = pair.get("volume") or {}
        tx5 = (pair.get("txns") or {}).get("m5") or {}
        fade_hit = (age_h >= 1/6 and vol.get("m5") is not None and vol.get("h1")
                    and vol["m5"] < 0.2 * (vol["h1"] / 12)
                    and (tx5.get("sells") or 0) > (tx5.get("buys") or 0))
        if chg <= STOP_PCT or trail_hit or trail10_hit or time_hit or liq_hit or fade_hit:
            agent, reason = (("StopGuard", "stop-loss") if chg <= STOP_PCT else
                             ("TakeProfit", "trailing-40") if trail_hit else
                             ("TakeProfit", "trailing-10") if trail10_hit else
                             ("StopGuard", "liquidity-drop") if liq_hit else
                             ("Volume", "volume-fade") if fade_hit else
                             ("TimeStop", "time-stop"))
            proceeds = pos["qty"] * px * (1 - COST)
            pnl = proceeds - pos["cost"]
            s["cash"] += proceeds
            s["closed"].append({**pos, "exit": px, "pnl": round(pnl, 2),
                                "reason": reason, "ts": time.time()})
            s["last_sold"][token] = time.time()
            del s["positions"][token]
            log(agent, f"CLOSE {pos['symbol']} {chg:+.1%} PnL ${pnl:+.2f} cash ${s['cash']:.2f} reason={reason}")
    eq = equity(s, prices)
    if eq <= s["day_start_equity"] * (1 + DAILY_LOSS_HALT):
        log("Logger", f"DAILY LOSS HALT equity ${eq:.2f}; no new entries today")
        save_state(s); publish(s, prices); return s
    # Agents 1-5: scan -> rug -> volume -> size -> paper execute
    for token in scan():
        if len(s["positions"]) >= MAX_POSITIONS:
            record_skip(s, "candidate", "slots-full", f"open={len(s['positions'])}/{MAX_POSITIONS}")
            break
        if token in s["positions"]:
            continue
        if time.time() - s["last_sold"].get(token, 0) < 1800:
            record_skip(s, token[:8], "no-rebuy-30min")
            continue
        if token in s["seen"]:
            continue
        s["seen"] = (s["seen"] + [token])[-500:]
        pair = best_pair(token)
        if not pair:
            continue
        sym = pair["baseToken"]["symbol"]
        ok, failed, info = rug_check(pair)
        if not ok:
            log("RugCheck", f"BLOCK {sym} failed={failed} {info}")
            record_skip(s, sym, failed[0] if failed else "rug-check", str(info))
            continue
        ok, vinfo = volume_signal(pair)
        if not ok:
            log("Volume", f"skip {sym} {vinfo}")
            record_skip(s, sym, "volume-signal", str(vinfo))
            continue
        gok, stopping, gchecks, gdata = rugcheck_gate(
            token, pair, slots_full=len(s["positions"]) >= MAX_POSITIONS)
        s["gate_last"] = {"symbol": sym, "checks": gchecks,
                          "lp_locked_pct": gdata["lp_locked_pct"],
                          "top10_pct": gdata["top10_pct"], "tax_pct": gdata["tax_pct"],
                          "liq_usd": gdata["liq_usd"], "ts": int(time.time())}
        log("Gate6", f"{sym} pass={gok} stopping={stopping} checks={gchecks} "
                     f"lp={gdata['lp_locked_pct']} top10={gdata['top10_pct']} "
                     f"tax={gdata['tax_pct']} liq={gdata['liq_usd']} crowd_sell_m5={vinfo['crowd_sell_pct_m5']}")
        if not gok:
            record_skip(s, sym, stopping or "gate6", str(gchecks))
            continue
        px = float(pair["priceUsd"])
        # Agent 4: PositionSizer — 15% cap, also <=5% of pool liquidity
        size = min(eq * MAX_POS_PCT, info["liq"] * 0.01, s["cash"] * 0.9)  # <=0.5% of pool: ~1% impact
        if size < 20:
            record_skip(s, sym, "size<20", f"size=${size:.2f}")
            continue
        qty = size * (1 - COST) / px
        s["cash"] -= size
        s["positions"][token] = {"symbol": sym, "qty": qty, "entry": px,
                                 "cost": size, "ts": time.time(), "liq_entry": info["liq"],
                                 "url": pair.get("url")}
        log("Executor", f"PAPER BUY {sym} ${size:.2f} @ ${px:.8f} liq=${info['liq']:,.0f} "
                        f"fdv=${info['fdv']:,.0f} age={info['age_min']}m {vinfo}")
    eq = equity(s, prices)
    wins = sum(1 for c in s["closed"] if c["pnl"] > 0)
    log("Logger", f"equity ${eq:.2f} cash ${s['cash']:.2f} open {len(s['positions'])} "
                  f"closed {len(s['closed'])} wins {wins}")
    save_state(s)
    publish(s, prices)
    return s


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "loop":
        publish(load_state(), {})
        while True:
            try:
                cycle()
            except Exception as e:
                log("Logger", f"cycle error: {e}")
            time.sleep(60)  # 1-min cycle: DexScreener rate limit ~300 req/min, full scan ~55 tokens
    else:
        cycle()
