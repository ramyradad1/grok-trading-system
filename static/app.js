const REDUCED = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
const state = { data: null, candles: null, symbol: "BTC/USDT" };
const series = { greek: [], algo: [], equity: [], bench: [], tape: [], nodes: [] };
const odo = {};
let lastUpdates = 0;
let lastUpdateTs = performance.now();
let ups = 0;
let flashUntil = 0;

function $(id) { return document.getElementById(id); }

function fmt(n, d = 2) {
  const x = Number(n);
  if (!Number.isFinite(x)) return "0";
  return x.toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
}

function esc(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function setOdo(key, value, digits) {
  const el = document.querySelector(`[data-odo="${key}"]`);
  if (!el) return;
  const text = fmt(value, digits);
  if (!odo[key]) odo[key] = { shown: text, el };
  odo[key].target = text;
  odo[key].digits = digits;
  if (REDUCED) el.textContent = text;
}

function tickOdo() {
  if (REDUCED) return;
  for (const key of Object.keys(odo)) {
    const slot = odo[key];
    if (!slot.target || slot.shown === slot.target) {
      slot.el.textContent = slot.target || slot.shown;
      continue;
    }
    const a = slot.shown.padStart(slot.target.length, "0");
    let out = "";
    for (let i = 0; i < slot.target.length; i++) {
      const want = slot.target[i];
      const have = a[i] || "0";
      if (want === have || want === "." || want === "," || want === "-") out += want;
      else if (/\d/.test(want) && /\d/.test(have)) {
        const n = (Number(have) + 1) % 10;
        out += String(n);
      } else out += want;
    }
    slot.shown = out;
    slot.el.textContent = out;
  }
}

function push(buf, value, max = 160) {
  buf.push(value);
  if (buf.length > max) buf.shift();
}

function fit(canvas) {
  const rect = canvas.getBoundingClientRect();
  const w = Math.max(40, Math.floor(rect.width));
  const h = Math.max(40, Math.floor(rect.height || canvas.height));
  if (canvas.width !== w || canvas.height !== h) {
    canvas.width = w;
    canvas.height = h;
  }
  return canvas.getContext("2d");
}

function glowLine(ctx, color) {
  ctx.strokeStyle = color;
  ctx.shadowColor = color;
  ctx.shadowBlur = REDUCED ? 0 : 12;
  ctx.lineWidth = 1.6;
}

function drawScroll(canvas, values, color, fill) {
  const ctx = fit(canvas);
  const w = canvas.width, h = canvas.height;
  ctx.clearRect(0, 0, w, h);
  if (values.length < 2) return;
  const min = Math.min(...values), max = Math.max(...values);
  const span = max - min || 1;
  const step = w / Math.max(values.length - 1, 1);
  ctx.beginPath();
  values.forEach((v, i) => {
    const x = i * step;
    const y = h - 6 - ((v - min) / span) * (h - 12);
    if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
  });
  if (fill) {
    ctx.lineTo(w, h); ctx.lineTo(0, h); ctx.closePath();
    ctx.fillStyle = fill;
    ctx.shadowBlur = 0;
    ctx.fill();
    ctx.beginPath();
    values.forEach((v, i) => {
      const x = i * step;
      const y = h - 6 - ((v - min) / span) * (h - 12);
      if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    });
  }
  glowLine(ctx, color);
  ctx.stroke();
  ctx.shadowBlur = 0;
}

function drawAlgo(values) {
  const canvas = $("algo");
  const ctx = fit(canvas);
  const w = canvas.width, h = canvas.height;
  ctx.clearRect(0, 0, w, h);
  const n = Math.max(values.length, 1);
  const bw = w / n;
  const max = Math.max(...values, 1);
  values.forEach((v, i) => {
    const bh = (v / max) * (h - 8);
    ctx.fillStyle = i % 2 ? "#FF3B3B" : "#FFB300";
    ctx.shadowColor = ctx.fillStyle;
    ctx.shadowBlur = REDUCED ? 0 : 8;
    ctx.fillRect(i * bw + 1, h - bh, Math.max(1, bw - 2), bh);
  });
  ctx.shadowBlur = 0;
}

function drawMulti() {
  const canvas = $("multi");
  const ctx = fit(canvas);
  const w = canvas.width, h = canvas.height;
  ctx.clearRect(0, 0, w, h);
  const packs = [
    [series.equity, "#FF00AA"],
    [series.bench, "#00FFFF"],
    [series.greek, "#9D00FF"],
  ];
  for (const [vals, color] of packs) {
    if (vals.length < 2) continue;
    const min = Math.min(...vals), max = Math.max(...vals);
    const span = max - min || 1;
    ctx.beginPath();
    vals.forEach((v, i) => {
      const x = (i / (vals.length - 1)) * w;
      const y = h - 4 - ((v - min) / span) * (h - 8);
      if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    });
    glowLine(ctx, color);
    ctx.stroke();
  }
  ctx.shadowBlur = 0;
}

function drawTape(trades) {
  const canvas = $("tape");
  const ctx = fit(canvas);
  const w = canvas.width, h = canvas.height;
  ctx.clearRect(0, 0, w, h);
  const prices = series.tape;
  if (prices.length > 1) {
    const min = Math.min(...prices), max = Math.max(...prices);
    const span = max - min || 1;
    ctx.beginPath();
    prices.forEach((v, i) => {
      const x = (i / (prices.length - 1)) * w;
      const y = 8 + (1 - (v - min) / span) * (h * 0.62);
      if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    });
    glowLine(ctx, "#FFB300");
    ctx.stroke();
  }
  const vols = (trades || []).slice(0, 48).reverse();
  const maxA = Math.max(...vols.map((t) => Number(t.amount) || 0), 0.0001);
  vols.forEach((t, i) => {
    const bh = Math.max(2, ((Number(t.amount) || 0) / maxA) * (h * 0.32));
    ctx.fillStyle = t.side === "buy" ? "#39FF88" : "#FF3B5C";
    ctx.fillRect((i / Math.max(vols.length, 1)) * w, h - bh, Math.max(2, w / Math.max(vols.length, 1) - 1), bh);
  });
  ctx.shadowBlur = 0;
}

const radarDots = [];
function drawRadar(votes) {
  const canvas = $("radar");
  const ctx = fit(canvas);
  const w = canvas.width, h = canvas.height;
  ctx.clearRect(0, 0, w, h);
  const cx = w / 2, cy = h / 2 + 6, R = Math.min(w, h) * 0.38;
  ctx.strokeStyle = "rgba(0,255,255,0.35)";
  ctx.shadowBlur = 0;
  for (let i = 1; i <= 3; i++) {
    ctx.beginPath(); ctx.arc(cx, cy, (R * i) / 3, 0, Math.PI * 2); ctx.stroke();
  }
  const symbols = Object.keys(votes || {});
  const t = performance.now() / 1000;
  symbols.forEach((sym, i) => {
    const agentVotes = votes[sym] || {};
    let strength = 0, n = 0;
    for (const v of Object.values(agentVotes)) {
      strength += v.side === "buy" ? v.strength : v.side === "sell" ? -v.strength : 0;
      n++;
    }
    const mag = n ? strength / n : 0;
    const ang = (i / Math.max(symbols.length, 1)) * Math.PI * 2 + (REDUCED ? 0 : t * 0.15);
    const rad = R * (0.35 + Math.min(0.6, Math.abs(mag)));
    const x = cx + Math.cos(ang) * rad;
    const y = cy + Math.sin(ang) * rad;
    if (!radarDots[i]) radarDots[i] = { x, y };
    radarDots[i].x += (x - radarDots[i].x) * 0.08;
    radarDots[i].y += (y - radarDots[i].y) * 0.08;
    radarDots[i].sym = sym;
    radarDots[i].mag = mag;
  });
  ctx.beginPath();
  radarDots.forEach((d, i) => { if (!d) return; if (i === 0) ctx.moveTo(d.x, d.y); else ctx.lineTo(d.x, d.y); });
  if (radarDots[0]) ctx.lineTo(radarDots[0].x, radarDots[0].y);
  glowLine(ctx, "#9D00FF");
  ctx.stroke();
  radarDots.forEach((d) => {
    if (!d) return;
    ctx.fillStyle = d.mag >= 0 ? "#00FFFF" : "#FF00AA";
    ctx.shadowColor = ctx.fillStyle;
    ctx.shadowBlur = REDUCED ? 0 : 10;
    ctx.beginPath(); ctx.arc(d.x, d.y, 4, 0, Math.PI * 2); ctx.fill();
    ctx.fillStyle = "#D7F7FF";
    ctx.shadowBlur = 0;
    ctx.font = "12px VT323";
    ctx.fillText((d.sym || "").replace("/USDT", ""), d.x + 6, d.y - 4);
  });
}

let renderer, scene, camera, points, torusPulse = 0.2;
function initTorus() {
  const canvas = $("torus");
  renderer = new THREE.WebGLRenderer({ canvas, alpha: true, antialias: true });
  scene = new THREE.Scene();
  camera = new THREE.PerspectiveCamera(50, 1, 0.1, 100);
  camera.position.z = 4.2;
  const geo = new THREE.TorusGeometry(1.35, 0.42, 28, 80);
  const mat = new THREE.PointsMaterial({ color: 0xcc88ff, size: 0.035, transparent: true, opacity: 0.9 });
  points = new THREE.Points(geo, mat);
  scene.add(points);
}

function resizeTorus() {
  if (!renderer) return;
  const canvas = $("torus");
  const w = canvas.clientWidth || 300, h = canvas.clientHeight || 220;
  renderer.setSize(w, h, false);
  camera.aspect = w / h;
  camera.updateProjectionMatrix();
}

function frame(now) {
  const data = state.data;
  if (!REDUCED) {
    tickOdo();
  }
  if (data) {
    drawRadar(data.votes);
    drawScroll($("greek"), series.greek, "#3D7BFF", "rgba(40,90,255,0.28)");
    drawAlgo(series.algo);
    drawScroll($("nodes"), series.nodes, "#9D00FF", null);
    drawMulti();
    drawTape(data.trades || []);
  }
  if (points) {
    const vol = torusPulse;
    if (!REDUCED) {
      points.rotation.x += 0.004 + vol * 0.01;
      points.rotation.y += 0.008 + vol * 0.012;
      const pulse = 1 + Math.sin(now / 180) * (0.04 + vol * 0.12);
      points.scale.setScalar(pulse);
      points.material.opacity = 0.55 + vol * 0.4;
      points.material.size = 0.028 + vol * 0.03;
    }
    resizeTorus();
    renderer.render(scene, camera);
  }
  requestAnimationFrame(frame);
}

function hashOf(text) {
  let h = 2166136261;
  for (let i = 0; i < text.length; i++) h = Math.imul(h ^ text.charCodeAt(i), 16777619);
  return (h >>> 0).toString(16).padStart(8, "0");
}

function renderMarquee(id, lines) {
  const el = $(id);
  const body = lines.concat(lines).map((l) => `<div>${esc(l)}</div>`).join("");
  el.innerHTML = `<div class="track">${body}</div>`;
}

function renderHud(data) {
  const m = data.metrics || {};
  setOdo("volume", data.volume || 0, 0);
  setOdo("ups", ups, 2);
  setOdo("trades", m.trades || 0, 0);
  setOdo("bal", m.equity || 0, 2);
  setOdo("pl", m.pnl || 0, 2);
  setOdo("conf", data.confidence || 0, 1);
  setOdo("spread", data.spread || 0, 2);
  const btc = (data.indicators || {})["BTC/USDT"] || {};
  const vol = btc.atr && data.prices["BTC/USDT"] ? btc.atr / data.prices["BTC/USDT"] : 0;
  torusPulse = Math.min(1, vol * 40);
  setOdo("vol", vol * 100, 3);

  $("modeLine").textContent = `${(data.mode || "paper").toUpperCase()} · ${data.paused ? "PAUSED" : "LIVE"} · ${data.killed ? "KILL" : "ARMED"} · MAINNET LOCKED`;
  $("feedPill").textContent = `FEED ${(data.feed && (data.feed.cryptofeed || data.feed.source)) || "—"}`;

  const grid = $("walletGrid");
  const fills = data.fills || [];
  grid.innerHTML = "";
  for (let i = 0; i < 32; i++) {
    const f = fills[i];
    const sq = document.createElement("div");
    sq.className = "sq";
    if (f) sq.classList.add(f.side === "buy" ? "open" : (f.pnl || 0) >= 0 ? "win" : "loss");
    if (f && f.ts > flashUntil) sq.classList.add("flash");
    grid.appendChild(sq);
  }
  if (fills[0]) flashUntil = fills[0].ts;

  const agents = $("agentGrid");
  agents.innerHTML = "";
  const deskAgents = ((data.desk || {}).agents) || [];
  const fallback = [
    { code: "00", status: data.killed ? "sell" : "buy" },
    { code: "01", status: "flat" }, { code: "02", status: "flat" }, { code: "03", status: "flat" },
    { code: "04", status: "flat" }, { code: "05", status: (data.risk && data.risk.daily_loss_limit === 0.02) ? "buy" : "flat" },
    { code: "06", status: (data.confidence || 0) > 20 ? "buy" : "flat" },
  ];
  (deskAgents.length ? deskAgents : fallback).forEach((a) => {
    const sq = document.createElement("div");
    const st = a.status || "flat";
    sq.className = "sq agent " + (st === "buy" ? "buy" : st === "sell" ? "sell" : "");
    sq.title = (a.label || a.code) + " — " + (a.detail || a.role || "");
    sq.textContent = a.code || "00";
    agents.appendChild(sq);
  });
  if ($("agentLegend")) {
    $("agentLegend").textContent = deskAgents.map((a) => a.label || a.code).join(" · ") || "00–06 DESK";
  }

  const hashes = (data.fills || []).slice(0, 12).map((f) => hashOf(`${f.id}${f.symbol}${f.price}`) + " " + f.symbol);
  if (!hashes.length) hashes.push(hashOf(String(data.utc)) + " IDLE");
  renderMarquee("hexMarquee", hashes);
  renderMarquee("hashMarquee", hashes.map((h) => "0x" + h));

  const ladder = $("ladder");
  const rows = Object.keys(data.prices || {}).map((sym) => {
    const votes = (data.votes || {})[sym] || {};
    let score = 0, n = 0;
    Object.values(votes).forEach((v) => { score += v.side === "buy" ? v.strength : 0; n++; });
    const pct = n ? (score / n) * 100 : 0;
    return { sym, pct, px: data.prices[sym] };
  }).sort((a, b) => b.pct - a.pct);
  ladder.innerHTML = rows.map((r, i) => `
    <div class="row">
      <span class="blk">${String(i + 1).padStart(2, "0")}</span>
      <div><div>${esc(r.sym.replace("/USDT", ""))} ${fmt(r.px, 2)}</div><div class="gauge"><i style="width:${Math.max(4, r.pct)}%"></i></div></div>
      <span>${r.pct.toFixed(0)}% SIG</span>
    </div>`).join("");

  const feed = $("tickFeed");
  feed.innerHTML = (data.trades || []).slice(0, 18).map((t) =>
    `<div class="${t.side === "buy" ? "up" : "dn"}"><span>${esc((t.symbol || "").replace("/USDT", ""))}</span><span>${fmt(t.price, 2)}</span></div>`
  ).join("");

  const rsi = btc.rsi || 50;
  push(series.greek, rsi);
  const vols = Object.values(data.tickers || {}).map((t) => t.quoteVolume || 0);
  series.algo = vols.length ? vols : series.algo;
  const eq = (data.equity || []).map((p) => p.equity);
  if (eq.length) series.equity = eq;
  const btcPx = data.prices["BTC/USDT"];
  if (btcPx) push(series.bench, btcPx);
  if (btcPx) push(series.tape, btcPx);
  push(series.nodes, (data.feed && data.feed.updates) || 0);

  if (!$("desk").classList.contains("hidden") || !$("meme").classList.contains("hidden")) renderDesk(data);
}

function renderDesk(data) {
  const pos = $("posTable");
  pos.innerHTML = (data.positions || []).map((p) =>
    `<div><span>${esc(p.symbol)} ${esc(p.side || "buy")}</span><span>${fmt(p.qty, 5)}</span><span>${fmt(p.entry, 2)}</span><span class="${p.upnl >= 0 ? "up" : "dn"}">${fmt(p.upnl, 2)}</span></div>`
  ).join("") || "<div>NO OPEN POSITIONS</div>";
  $("fillTable").innerHTML = (data.fills || []).map((f) =>
    `<div><span>${esc(f.symbol)}</span><span>${esc(f.side)}</span><span>${fmt(f.price, 2)}</span><span>${fmt(f.qty, 5)}</span></div>`
  ).join("") || "<div>NO FILLS YET</div>";
  $("journalTable").innerHTML = (data.journal || []).map((j) => {
    const debate = j.payload && j.payload.transcript ? String(j.payload.transcript).slice(0, 80) : j.reason;
    return `<div><span>${esc(j.symbol)}</span><span>${esc(j.action)}</span><span>${esc(debate)}</span><span>${new Date(j.ts).toISOString().slice(11, 19)}</span></div>`;
  }).join("") || "<div>JOURNAL EMPTY</div>";
  const briefs = data.briefs || [];
  $("briefTable").innerHTML = briefs.slice(0, 12).map((b) =>
    `<div><span>${esc(b.kind || "")}</span><span>${esc(b.role || "")}</span><span>${esc((b.text || "").slice(0, 90))}</span><span>${b.ts ? new Date(b.ts).toISOString().slice(11, 19) : ""}</span></div>`
  ).join("") || "<div>NO BRIEFS YET</div>";
  $("morningBox").textContent = ((data.morning_report || {}).lines || []).join(" · ") || "";
  const validator = ((data.backtest || {}).validator) || {};
  const reports = ((data.backtest || {}).reports || []);
  $("btTable").innerHTML = Object.keys(validator).length
    ? Object.entries(validator).map(([name, v]) =>
      `<div><span>${esc(name)}</span><span>${v.validated ? "PASS" : "REJECT"}</span><span>OOS ${esc(v.avg_oos_sharpe ?? "—")}</span><span>stress ${esc(v.avg_stress_sharpe ?? "—")}</span></div>`
    ).join("")
    : (reports.map((r) => {
        const b15 = (((r.agents || {}).breakout15 || {}).out_of_sample) || (((r.agents || {}).trend || {}).out_of_sample) || {});
        return `<div><span>${esc(r.symbol || "")}</span><span>OOS SH ${esc(b15.sharpe ?? "—")}</span><span>PNL ${esc(b15.total_pnl ?? "—")}</span><span>DD ${esc(b15.max_drawdown ?? "—")}</span></div>`;
      }).join("") || "<div>BACKTEST RUNNING</div>");
  const stages = ((data.stages || {}).stages) || {};
  $("stageTable").innerHTML = Object.keys(stages).length
    ? Object.entries(stages).map(([name, s]) =>
      `<div><span>${esc(name)}</span><span>${esc(s.stage || "research")}</span><span>${esc(s.reason || "")}</span><span></span></div>`
    ).join("")
    : "<div>STAGES PENDING</div>";
  const libs = data.libs || ((data.backtest || {}).heavy_libs) || {};
  if ($("libsHint")) {
    const names = ["freqtrade", "vectorbt", "quantstats", "skfolio"]
      .map((k) => `${k.toUpperCase()}:${libs[k] ? "ON" : "SEED"}`)
      .join(" · ");
    $("libsHint").textContent = `LIBS ${names}${libs.note ? " · " + libs.note : " · RESULTS ON THIS DASHBOARD"}`;
  }
  const lab = data.research_lab || {};
  const labSum = lab.summary || {};
  if ($("labSummary")) {
    $("labSummary").textContent = [
      `EXPERIMENTS ${labSum.n_experiments ?? (lab.recent || []).length ?? 0}`,
      `INTERESTING ${labSum.interesting ?? "—"}`,
      `FAILED ${labSum.failed ?? "—"}`,
      `LIBRARY ${labSum.library_size ?? "—"}`,
    ].join(" · ");
  }
  const recent = lab.recent || lab.experiments || [];
  if ($("labTable")) {
    $("labTable").innerHTML = recent.length
      ? recent.slice(0, 15).map((e) =>
        `<div><span>${esc((e.kind || "").slice(0, 18))}</span><span>${esc((e.verdict || "").slice(0, 18))}</span><span>${esc((e.hypothesis || "").slice(0, 70))}</span><span>${e.ts ? new Date(e.ts).toISOString().slice(11, 19) : ""}</span></div>`
      ).join("")
      : "<div>LAB EMPTY — SEED OR NIGHTLY RUN PENDING</div>";
  }
  const whales = ((data.whales || {}).wallets) || [];
  $("whaleTable").innerHTML = whales.length
    ? whales.map((w) => {
        const fill = (w.fills || [])[0];
        return `<div><span>${esc((w.address || "").slice(0, 10))}…</span><span>AV ${esc(w.account_value ?? "—")}</span><span>${fill ? esc(fill.coin + " " + fill.side) : "no fills"}</span><span>${fill && fill.closedPnl != null ? esc(fill.closedPnl) : ""}</span></div>`;
      }).join("")
    : `<div>${esc((data.whales || {}).error || "WHALE WATCH LOADING / UNREACHABLE")}</div>`;
  const m = data.metrics || {};
  $("metricsBox").innerHTML = [
    ["EQUITY", fmt(m.equity, 2)], ["PNL", fmt(m.pnl, 2)], ["WIN RATE", fmt((m.win_rate || 0) * 100, 1) + "%"],
    ["SHARPE", fmt(m.sharpe, 3)], ["MAX DD", fmt((m.max_drawdown || 0) * 100, 2) + "%"],
    ["VOL", fmt(m.volatility, 3)], ["TRADES", m.trades || 0], ["TRUSTED", m.trusted ? "YES" : "NO (<30)"],
  ].map(([k, v]) => `<div>${k} <b>${v}</b></div>`).join("");
  $("commentBox").textContent = (data.commentary && data.commentary.text) || "";
  const tn = data.testnet || {};
  const hl = ((data.hyperliquid || {}).testnet) || {};
  $("controlHint").textContent = `BINANCE TN ${tn.binance_reachable ? "OK" : (tn.binance_error || "—")} · KEYS ${tn.binance_keys ? "YES" : "NO"} · HL TN ${hl.ready ? "OK" : (hl.error || "NO KEY")} · MAINNET REFUSED`;
  const llm = data.llm || {};
  if ($("llmHint")) {
    const bits = [
      `LLM ${llm.mode || "rules"}`,
      llm.selected_model || llm.model || "",
      llm.has_key ? "KEY SET" : "NO KEY",
      llm.protocol || "",
    ];
    if (llm.quota) bits.push(`QUOTA ${llm.quota}`);
    else if (llm.error) bits.push(String(llm.error).slice(0, 100));
    $("llmHint").textContent = bits.filter(Boolean).join(" · ");
  }
  renderMeme(data);
}

function renderMeme(data) {
  const meme = data.meme || {};
  if ($("memeStatus")) {
    $("memeStatus").textContent = meme.reachable === false
      ? (`Public data unreachable — scanner skipped. ${meme.error || ""}`)
      : (meme.ok ? `Paper only · min liquidity $${(meme.min_liquidity_usd || 50000).toLocaleString()} · fully at risk`
        : (meme.error || "Scanner idle"));
  }
  if ($("memeOk")) {
    $("memeOk").innerHTML = (meme.candidates || []).map((c) =>
      `<div><span>${esc(c.name)}</span><span>$${fmt(c.liquidity_usd || 0, 0)}</span><span>${esc((c.mint || "").slice(0, 8))}…</span><span>OK</span></div>`
    ).join("") || "<div>NO PASSING CANDIDATES</div>";
  }
  if ($("memeBad")) {
    $("memeBad").innerHTML = (meme.rejected || []).slice(0, 20).map((c) =>
      `<div><span>${esc(c.name)}</span><span>$${esc((c.liquidity_usd || 0).toFixed?.(0) || c.liquidity_usd)}</span><span>${esc((c.reasons || []).join("; ").slice(0, 60))}</span><span>REJECT</span></div>`
    ).join("") || "<div>NO REJECTS YET</div>";
  }
}

let chart, candleSeries, emaFast, emaSlow;
function ensureChart() {
  if (chart) return;
  chart = LightweightCharts.createChart($("tvChart"), {
    layout: { background: { color: "#05050A" }, textColor: "#D7F7FF" },
    grid: { vertLines: { color: "#14204a" }, horzLines: { color: "#14204a" } },
    timeScale: { timeVisible: true },
  });
  candleSeries = chart.addCandlestickSeries({
    upColor: "#39FF88", downColor: "#FF3B5C", borderVisible: false, wickUpColor: "#39FF88", wickDownColor: "#FF3B5C",
  });
  emaFast = chart.addLineSeries({ color: "#00FFFF", lineWidth: 1 });
  emaSlow = chart.addLineSeries({ color: "#FF00AA", lineWidth: 1 });
}

async function loadCandles() {
  const res = await fetch("/api/candles?symbol=" + encodeURIComponent(state.symbol));
  state.candles = await res.json();
  if ($("desk").classList.contains("hidden")) return;
  ensureChart();
  const rows = state.candles.candles || [];
  candleSeries.setData(rows.map((r) => ({ time: Math.floor(r[0] / 1000), open: r[1], high: r[2], low: r[3], close: r[4] })));
  const ind = state.candles.indicators || [];
  emaFast.setData(ind.filter((r) => r.ema12).map((r) => ({ time: Math.floor(r.ts / 1000), value: r.ema12 })));
  emaSlow.setData(ind.filter((r) => r.ema26).map((r) => ({ time: Math.floor(r.ts / 1000), value: r.ema26 })));
  const marks = (state.candles.fills || []).map((f) => ({
    time: Math.floor(f.ts / 1000),
    position: f.side === "buy" ? "belowBar" : "aboveBar",
    color: f.side === "buy" ? "#39FF88" : "#FF3B5C",
    shape: f.side === "buy" ? "arrowUp" : "arrowDown",
    text: f.side.toUpperCase(),
  }));
  candleSeries.setMarkers(marks);
}

async function poll() {
  try {
    const res = await fetch("/api/state");
    const data = await res.json();
    state.data = data;
    const updates = (data.feed && data.feed.updates) || 0;
    const now = performance.now();
    const dt = (now - lastUpdateTs) / 1000;
    if (dt > 0) ups = Math.max(0, (updates - lastUpdates) / dt);
    lastUpdates = updates;
    lastUpdateTs = now;
    renderHud(data);
  } catch (err) {
    $("modeLine").textContent = "FEED ERROR";
  }
}

async function refreshAuth() {
  try {
    const res = await fetch("/api/auth/status", { credentials: "same-origin" });
    const data = await res.json();
    const on = !!data.logged_in;
    if ($("loginLink")) $("loginLink").classList.toggle("hidden", on);
    if ($("logoutBtn")) $("logoutBtn").classList.toggle("hidden", !on);
    if (!on && $("controlHint") && (!$("controlHint").textContent || $("controlHint").textContent.startsWith("OK"))) {
      $("controlHint").textContent = "LOG IN TO USE CONTROLS. MAINNET REFUSED.";
    }
    return on;
  } catch (_) {
    return false;
  }
}

async function sendControl(action) {
  const res = await fetch("/api/control", {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ action }),
  });
  const body = await res.json().catch(() => ({}));
  if (res.status === 401) {
    $("controlHint").textContent = "LOGIN REQUIRED";
    location.href = "/login?next=/";
    return;
  }
  $("controlHint").textContent = body.ok ? `OK ${action}` : (body.error || "CONTROL FAILED");
}

function clock() {
  const d = new Date();
  $("clock").textContent = d.toISOString().slice(11, 19) + " UTC";
}

function showTab(name) {
  ["hud", "desk", "meme"].forEach((id) => $(id) && $(id).classList.add("hidden"));
  ["tabHud", "tabDesk", "tabMeme"].forEach((id) => $(id) && $(id).classList.remove("on"));
  if (name === "desk") { $("desk").classList.remove("hidden"); $("tabDesk").classList.add("on"); loadCandles(); }
  else if (name === "meme") { $("meme").classList.remove("hidden"); $("tabMeme").classList.add("on"); }
  else { $("hud").classList.remove("hidden"); $("tabHud").classList.add("on"); }
}

function boot() {
  const pick = $("symbolPick");
  ["BTC/USDT","ETH/USDT","SOL/USDT","BNB/USDT","XRP/USDT","ADA/USDT","DOGE/USDT","AVAX/USDT","LINK/USDT","XLM/USDT","UNI/USDT","HBAR/USDT","SPY","QQQ","NVDA"].forEach((s) => {
    const o = document.createElement("option");
    o.value = s; o.textContent = s; pick.appendChild(o);
  });
  pick.onchange = () => { state.symbol = pick.value; loadCandles(); };
  $("tabHud").onclick = () => showTab("hud");
  $("tabDesk").onclick = () => showTab("desk");
  if ($("tabMeme")) $("tabMeme").onclick = () => showTab("meme");
  document.querySelectorAll("[data-act]").forEach((btn) => btn.onclick = () => sendControl(btn.dataset.act));
  if ($("logoutBtn")) {
    $("logoutBtn").onclick = async () => {
      await fetch("/api/logout", { method: "POST", credentials: "same-origin" });
      refreshAuth();
      $("controlHint").textContent = "LOGGED OUT";
    };
  }
  refreshAuth();
  initTorus();
  clock();
  setInterval(clock, 250);
  setInterval(poll, 1000);
  setInterval(() => { if (!$("desk").classList.contains("hidden")) loadCandles(); }, 8000);
  if (!REDUCED) setInterval(tickOdo, 80);
  const view = new URLSearchParams(location.search).get("view");
  if (view === "desk") showTab("desk");
  if (view === "meme") showTab("meme");
  seedCharts();
  poll();
  requestAnimationFrame(frame);
}

async function seedCharts() {
  try {
    const res = await fetch("/api/candles?symbol=BTC/USDT");
    const data = await res.json();
    const ind = data.indicators || [];
    const candles = data.candles || [];
    series.greek = ind.slice(-120).map((r) => r.rsi).filter((v) => Number.isFinite(v));
    series.bench = candles.slice(-120).map((r) => r[4]);
    series.tape = candles.slice(-80).map((r) => r[4]);
    series.nodes = candles.slice(-80).map((r) => r[5]);
  } catch (err) {
    console.warn("chart seed failed");
  }
}

boot();
