"""GROK // TRADING SYSTEM v2.0 — paper and testnet only."""
from __future__ import annotations

import os
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from groktrade import config, engine, llm, session_auth, settings_store

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
_hits: dict[str, deque] = defaultdict(deque)
# Failed password-login lockout (public site). Keyed by client IP.
_admin_fails: dict[str, deque] = defaultdict(deque)
_admin_lock_until: dict[str, float] = {}
ADMIN_FAIL_WINDOW_SEC = 15 * 60
ADMIN_FAIL_LIMIT = 5
ADMIN_LOCKOUT_SEC = 15 * 60


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Boot the trading engine off the request path so cold starts can answer / immediately.
    import threading

    def _boot() -> None:
        try:
            engine.start()
        except Exception as exc:
            print(f"engine.start deferred/failed: {type(exc).__name__}: {exc}")

    threading.Thread(target=_boot, name="engine-boot", daemon=True).start()
    yield
    try:
        engine.stop()
    except Exception:
        pass


app = FastAPI(title=config.APP_NAME, lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")


def _client(request: Request) -> str:
    """Rate-limit / lockout key. On published apps, use the connection peer only (no client XFF)."""
    if config.published():
        return request.client.host if request.client else "unknown"
    fwd = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
    if fwd:
        return fwd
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


def _admin_locked(request: Request) -> tuple[bool, int]:
    ip = _client(request)
    now = time.time()
    until = float(_admin_lock_until.get(ip) or 0)
    if until > now:
        return True, max(1, int(until - now))
    if until and until <= now:
        _admin_lock_until.pop(ip, None)
        _admin_fails.pop(ip, None)
    return False, 0


def _register_admin_failure(request: Request) -> int:
    ip = _client(request)
    now = time.time()
    bucket = _admin_fails[ip]
    while bucket and now - bucket[0] > ADMIN_FAIL_WINDOW_SEC:
        bucket.popleft()
    bucket.append(now)
    if len(bucket) >= ADMIN_FAIL_LIMIT:
        _admin_lock_until[ip] = now + ADMIN_LOCKOUT_SEC
        bucket.clear()
        return ADMIN_LOCKOUT_SEC
    return 0


def _clear_admin_failures(request: Request) -> None:
    ip = _client(request)
    _admin_fails.pop(ip, None)
    _admin_lock_until.pop(ip, None)


def _require_admin(request: Request) -> JSONResponse | None:
    """Require TRADING_ADMIN_PASSWORD on the host, then a valid HttpOnly session cookie."""
    if not session_auth.password_configured():
        return JSONResponse(
            {
                "ok": False,
                "error": "admin password not configured — set TRADING_ADMIN_PASSWORD in App Secrets",
                "logged_in": False,
            },
            status_code=503,
            headers={"Cache-Control": "no-store"},
        )
    if session_auth.session_valid(request):
        return None
    return JSONResponse(
        {"ok": False, "error": "login required", "logged_in": False},
        status_code=401,
        headers={"Cache-Control": "no-store"},
    )


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/og.jpg")
def og_image():
    return FileResponse(STATIC / "og.jpg", media_type="image/jpeg")


@app.get("/settings")
def settings_page():
    return FileResponse(STATIC / "settings.html")


@app.get("/login")
def login_page():
    return FileResponse(STATIC / "login.html")


@app.get("/api/health")
def health():
    return {"ok": True, "mode": engine.STATE["mode"], "mainnet": False, "started": engine.STATE["started"]}


@app.get("/api/auth/status")
def auth_status(request: Request):
    return JSONResponse(session_auth.public_auth_status(request), headers={"Cache-Control": "no-store"})


@app.post("/api/login")
async def login(request: Request):
    if not _rate_ok(request, 20):
        return JSONResponse({"ok": False, "error": "rate limited"}, status_code=429)
    locked, retry = _admin_locked(request)
    if locked:
        return JSONResponse(
            {"ok": False, "error": "too many failed logins — locked out", "retry_after": retry},
            status_code=429,
            headers={"Cache-Control": "no-store", "Retry-After": str(retry)},
        )
    if not session_auth.password_configured():
        return JSONResponse(
            {"ok": False, "error": "admin password not configured — set TRADING_ADMIN_PASSWORD in App Secrets"},
            status_code=503,
            headers={"Cache-Control": "no-store"},
        )
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    # Exact password string from JSON — never trim / case-fold.
    password = body.get("password")
    if not isinstance(password, str):
        password = "" if password is None else str(password)
    if password == "":
        return JSONResponse({"ok": False, "error": "password required"}, status_code=400)
    if not session_auth.password_matches(password):
        retry = _register_admin_failure(request)
        if retry:
            return JSONResponse(
                {"ok": False, "error": "too many failed logins — locked out", "retry_after": retry},
                status_code=429,
                headers={"Cache-Control": "no-store", "Retry-After": str(retry)},
            )
        return JSONResponse({"ok": False, "error": "wrong password"}, status_code=401, headers={"Cache-Control": "no-store"})
    _clear_admin_failures(request)
    resp = JSONResponse({"ok": True, "logged_in": True}, headers={"Cache-Control": "no-store"})
    session_auth.set_session_cookie(resp, request)
    return resp


@app.post("/api/logout")
async def logout(request: Request):
    resp = JSONResponse({"ok": True, "logged_in": False}, headers={"Cache-Control": "no-store"})
    session_auth.clear_session_cookie(resp, request)
    return resp


@app.get("/api/state")
def state():
    # Public dashboard snapshot — never includes secrets.
    return JSONResponse(engine.snapshot(), headers={"Cache-Control": "no-store"})


@app.get("/api/candles")
def candles(symbol: str = "BTC/USDT"):
    allowed = set(config.SYMBOLS) | set(config.EQUITY_SYMBOLS)
    if symbol not in allowed:
        return JSONResponse({"error": "unknown symbol"}, status_code=400)
    return JSONResponse(engine.candles_for(symbol), headers={"Cache-Control": "no-store"})


@app.post("/api/control")
async def control(request: Request):
    """Admin-only via session cookie. Public callers get 401."""
    if not _rate_ok(request, 12):
        return JSONResponse({"ok": False, "error": "rate limited"}, status_code=429)
    denied = _require_admin(request)
    if denied is not None:
        return denied
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        return JSONResponse({"ok": False, "error": "bad request"}, status_code=400)
    action = str(body.get("action") or "")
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
    denied = _require_admin(request)
    if denied is not None:
        return denied
    view = settings_store.public_view()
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
    denied = _require_admin(request)
    if denied is not None:
        return denied
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        return JSONResponse({"ok": False, "error": "bad request"}, status_code=400)
    raw_key = body.get("api_key")
    keep = bool(body.get("keep_existing_key", True))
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
    except config.LlmBaseUrlRefused as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    except Exception as exc:
        return JSONResponse({"ok": False, "error": f"save failed: {type(exc).__name__}"}, status_code=500)
    return JSONResponse(
        {"ok": True, "settings": settings_store.public_view()},
        headers={"Cache-Control": "no-store"},
    )


@app.post("/api/settings/llm/test")
async def settings_llm_test(request: Request):
    if not _rate_ok(request, 8):
        return JSONResponse({"ok": False, "error": "rate limited"}, status_code=429)
    denied = _require_admin(request)
    if denied is not None:
        return denied
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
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
        except config.LlmBaseUrlRefused as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": f"save failed: {type(exc).__name__}"}, status_code=500)
    result = llm.test_connection()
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
