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

from groktrade import config, engine, llm, settings_store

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


def _admin_ok(request: Request, body_token: str = "") -> bool:
    expected = config.admin_token()
    if not expected:
        return False
    got = request.headers.get("x-admin-token") or body_token or ""
    if not got or len(got) != len(expected):
        return False
    return hmac.compare_digest(got, expected)


def _admin_denied() -> JSONResponse:
    return JSONResponse({"ok": False, "error": "admin token required"}, status_code=401, headers={"Cache-Control": "no-store"})


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/settings")
def settings_page():
    return FileResponse(STATIC / "settings.html")


@app.get("/api/health")
def health():
    return {"ok": True, "mode": engine.STATE["mode"], "mainnet": False, "started": engine.STATE["started"]}


@app.get("/api/state")
def state():
    # Public dashboard snapshot — engine.snapshot / llm.status never include secrets.
    return JSONResponse(engine.snapshot(), headers={"Cache-Control": "no-store"})


@app.get("/api/candles")
def candles(symbol: str = "BTC/USDT"):
    allowed = set(config.SYMBOLS) | set(config.EQUITY_SYMBOLS)
    if symbol not in allowed:
        return JSONResponse({"error": "unknown symbol"}, status_code=400)
    return JSONResponse(engine.candles_for(symbol), headers={"Cache-Control": "no-store"})


@app.post("/api/control")
async def control(request: Request):
    """Admin-only: pause/resume/kill/reset/mode switches. Public callers get 401."""
    if not _rate_ok(request, 12):
        return JSONResponse({"ok": False, "error": "rate limited"}, status_code=429)
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        return JSONResponse({"ok": False, "error": "bad request"}, status_code=400)
    if not _admin_ok(request, str(body.get("token") or "")):
        return _admin_denied()
    action = str(body.get("action") or "")
    # Never accept free-form payloads that could place arbitrary orders.
    allowed = {"pause", "resume", "kill", "reset", "mode_paper", "mode_testnet", "mode_hl_testnet"}
    if action not in allowed:
        return JSONResponse({"ok": False, "error": "unknown action"}, status_code=400)
    result = engine.control(action)
    status = 200 if result.get("ok") else 409
    return JSONResponse(result, status_code=status, headers={"Cache-Control": "no-store"})


@app.get("/api/settings/llm")
async def settings_llm_get(request: Request):
    if not _rate_ok(request, 30):
        return JSONResponse({"ok": False, "error": "rate limited"}, status_code=429)
    token = request.headers.get("x-admin-token") or request.query_params.get("token") or ""
    if not _admin_ok(request, token):
        return _admin_denied()
    view = settings_store.public_view()
    # Refresh model list when a key exists (settings or secret); never return the key.
    try:
        st = llm.refresh_models()
        view["available_models"] = st.get("available_models") or []
        view["llm_status"] = {
            "mode": st.get("mode"),
            "ok": st.get("ok"),
            "error": st.get("error"),
            "selected_model": st.get("selected_model"),
            "protocol": st.get("protocol"),
        }
    except Exception as exc:
        view["available_models"] = []
        view["llm_status"] = {"mode": "rules", "ok": False, "error": type(exc).__name__}
    return JSONResponse({"ok": True, "settings": view}, headers={"Cache-Control": "no-store"})


@app.post("/api/settings/llm")
async def settings_llm_save(request: Request):
    if not _rate_ok(request, 12):
        return JSONResponse({"ok": False, "error": "rate limited"}, status_code=429)
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        return JSONResponse({"ok": False, "error": "bad request"}, status_code=400)
    if not _admin_ok(request, str(body.get("token") or "")):
        return _admin_denied()
    raw_key = body.get("api_key")
    keep = bool(body.get("keep_existing_key", True))
    # Ignore placeholder / masked submissions so we never overwrite with "sk-…abcd".
    if isinstance(raw_key, str) and ("…" in raw_key or "•" in raw_key or raw_key.strip() == ""):
        raw_key = None
        keep = True
    try:
        settings_store.save(
            api_key=raw_key if isinstance(raw_key, str) else None,
            base_url=str(body.get("base_url") or config.LLM_BASE_URL_DEFAULT),
            model=str(body.get("model") or config.LLM_MODEL_DEFAULT),
            fast_model=str(body.get("fast_model") or config.LLM_FAST_MODEL_DEFAULT),
            keep_existing_key=keep,
        )
        llm.refresh_models()
    except Exception as exc:
        # Never include exception details that might echo secrets.
        return JSONResponse({"ok": False, "error": f"save failed: {type(exc).__name__}"}, status_code=500)
    return JSONResponse(
        {"ok": True, "settings": settings_store.public_view()},
        headers={"Cache-Control": "no-store"},
    )


@app.post("/api/settings/llm/test")
async def settings_llm_test(request: Request):
    if not _rate_ok(request, 8):
        return JSONResponse({"ok": False, "error": "rate limited"}, status_code=429)
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    if not _admin_ok(request, str(body.get("token") or "")):
        return _admin_denied()
    # Optional: save first if fields provided (key only if non-masked).
    if any(k in body for k in ("base_url", "model", "fast_model", "api_key")):
        raw_key = body.get("api_key")
        keep = bool(body.get("keep_existing_key", True))
        if isinstance(raw_key, str) and ("…" in raw_key or "•" in raw_key or raw_key.strip() == ""):
            raw_key = None
            keep = True
        try:
            settings_store.save(
                api_key=raw_key if isinstance(raw_key, str) else None,
                base_url=str(body.get("base_url") or settings_store.public_view()["base_url"]),
                model=str(body.get("model") or settings_store.public_view()["model"]),
                fast_model=str(body.get("fast_model") or settings_store.public_view()["fast_model"]),
                keep_existing_key=keep,
            )
        except Exception as exc:
            return JSONResponse({"ok": False, "error": f"save failed: {type(exc).__name__}"}, status_code=500)
    result = llm.test_connection()
    # Strip nested status to public fields only (already safe).
    return JSONResponse(
        {
            "ok": bool(result.get("ok")),
            "error": result.get("error") or "",
            "quota": result.get("quota") or "",
            "model": result.get("model") or "",
            "protocol": result.get("protocol") or "",
            "mode": result.get("mode") or "",
            "settings": settings_store.public_view(),
            "llm_status": result.get("status") or llm.status(),
        },
        headers={"Cache-Control": "no-store"},
    )


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=int(os.environ.get("PORT") or 8765), reload=False)
