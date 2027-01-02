"""GROK // TRADING SYSTEM v2.0 — paper and testnet only."""
from __future__ import annotations

import hmac
import os
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from groktrade import config, engine

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
_hits: dict[str, deque] = defaultdict(deque)


@asynccontextmanager
async def lifespan(app: FastAPI):
    engine.start()
    yield
    engine.stop()


app = FastAPI(title=config.APP_NAME, lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


def _client(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _rate_ok(request: Request, limit: int = 30) -> bool:
    now = time.time()
    bucket = _hits[_client(request)]
    while bucket and now - bucket[0] > 60:
        bucket.popleft()
    if len(bucket) >= limit:
        return False
    bucket.append(now)
    return True


def _admin_ok(request: Request, body_token: str) -> bool:
    expected = config.admin_token()
    if not expected:
        return False
    got = request.headers.get("x-admin-token") or body_token or ""
    if len(got) != len(expected):
        return False
    return hmac.compare_digest(got, expected)


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/health")
def health():
    return {"ok": True, "mode": engine.STATE["mode"], "mainnet": False, "started": engine.STATE["started"]}


@app.get("/api/state")
def state():
    return JSONResponse(engine.snapshot(), headers={"Cache-Control": "no-store"})


@app.get("/api/candles")
def candles(symbol: str = "BTC/USDT"):
    allowed = set(config.SYMBOLS) | set(config.EQUITY_SYMBOLS)
    if symbol not in allowed:
        return JSONResponse({"error": "unknown symbol"}, status_code=400)
    return JSONResponse(engine.candles_for(symbol), headers={"Cache-Control": "no-store"})


@app.post("/api/control")
async def control(request: Request):
    if not _rate_ok(request, 12):
        return JSONResponse({"ok": False, "error": "rate limited"}, status_code=429)
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        return JSONResponse({"ok": False, "error": "bad request"}, status_code=400)
    if not _admin_ok(request, str(body.get("token") or "")):
        return JSONResponse({"ok": False, "error": "admin token required"}, status_code=401)
    action = str(body.get("action") or "")
    result = engine.control(action)
    status = 200 if result.get("ok") else 409
    return JSONResponse(result, status_code=status, headers={"Cache-Control": "no-store"})


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=int(os.environ.get("PORT") or 8765), reload=False)
