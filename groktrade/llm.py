"""Provider-agnostic LLM client (OpenAI-compatible + Anthropic /messages fallback).

Never send API keys or account balances to the model. The AI cannot change risk
limits or place orders — callers must not expose those controls in prompts.
"""
from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.request
from typing import Any

from groktrade import config, llm_url

_lock = threading.RLock()
_STATE: dict[str, Any] = {
    "configured": False,
    "has_key": False,
    "base_url": "",
    "model": "",
    "fast_model": "",
    "available_models": [],
    "selected_model": "",
    "selected_fast_model": "",
    "protocol": "",  # openai | anthropic | ""
    "ok": False,
    "mode": "rules",  # rules | llm
    "error": "",
    "quota": "",
    "last_call_ts": 0,
    "calls": 0,
    "fallbacks": 0,
}


def _headers(api_key: str, anthropic: bool = False) -> dict[str, str]:
    h = {"Content-Type": "application/json", "User-Agent": "grok-trading-system/2.0"}
    if anthropic:
        h["x-api-key"] = api_key
        h["anthropic-version"] = "2023-06-01"
    else:
        h["Authorization"] = f"Bearer {api_key}"
    return h


def _http_json(method: str, url: str, headers: dict, body: dict | None = None, timeout: float = 30) -> tuple[int, dict | list | str]:
    llm_url.assert_outbound_llm_url(url)
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            code = getattr(resp, "status", 200) or 200
            try:
                return code, json.loads(raw)
            except Exception:
                return code, raw
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw)
        except Exception:
            payload = raw
        return int(exc.code), payload
    except Exception as exc:
        return 0, {"error": f"{type(exc).__name__}: {exc}"}


def _quota_note(payload: object, headers_hint: str = "") -> str:
    text = json.dumps(payload) if not isinstance(payload, str) else payload
    low = text.lower()
    if any(k in low for k in ("quota", "rate limit", "rate_limit", "insufficient", "billing", "credit", "429")):
        # Prefer a short human line; never include keys.
        msg = ""
        if isinstance(payload, dict):
            err = payload.get("error") or payload
            if isinstance(err, dict):
                msg = str(err.get("message") or err.get("type") or "")[:200]
            else:
                msg = str(err)[:200]
        else:
            msg = text[:200]
        return msg or "rate limited / quota"
    return ""


def _claude_rank(name: str) -> tuple[int, str]:
    n = name.lower()
    # Prefer newer opus, then sonnet, then haiku; prefer "5" over "4".
    family = 0
    if "opus" in n:
        family = 300
    elif "sonnet" in n:
        family = 200
    elif "haiku" in n:
        family = 100
    ver = 0
    m = re.search(r"claude-(?:opus|sonnet|haiku)-(\d+)", n)
    if m:
        ver = int(m.group(1)) * 10
    if "4-8" in n or "4.8" in n:
        ver = max(ver, 48)
    if "4-7" in n or "4.7" in n:
        ver = max(ver, 47)
    if "4-6" in n or "4.6" in n:
        ver = max(ver, 46)
    if "5.6" in n or "5-6" in n:
        ver = max(ver, 56)
    if "5.5" in n or "5-5" in n:
        ver = max(ver, 55)
    return (family + ver, n)


def _pick_claude(available: list[str], preferred: str, fast: bool = False) -> str:
    if preferred and preferred in available:
        return preferred
    claudes = [m for m in available if "claude" in m.lower()]
    if not claudes:
        return preferred or (available[0] if available else "")
    ranked = sorted(claudes, key=_claude_rank, reverse=True)
    if fast:
        sonnets = [m for m in ranked if "sonnet" in m.lower()]
        if sonnets:
            return sonnets[0]
        haikus = [m for m in ranked if "haiku" in m.lower()]
        if haikus:
            return haikus[0]
    return ranked[0]


def refresh_models() -> dict:
    """List /models at startup (or on demand) and resolve configured Claude ids."""
    with _lock:
        base = config.llm_base_url()
        key = config.llm_api_key()
        preferred = config.llm_model()
        preferred_fast = config.llm_fast_model()
        _STATE.update({
            "configured": True,
            "has_key": bool(key),
            "base_url": base,
            "model": preferred,
            "fast_model": preferred_fast,
            "error": "",
            "quota": "",
        })
        if not key:
            _STATE.update({
                "ok": False,
                "mode": "rules",
                "error": "LLM_API_KEY missing — rule-based commentary/debate",
                "available_models": [],
                "selected_model": preferred,
                "selected_fast_model": preferred_fast,
                "protocol": "",
            })
            return status()

        code, payload = _http_json("GET", f"{base.rstrip('/')}/models", _headers(key), timeout=20)
        names: list[str] = []
        if code == 200:
            if isinstance(payload, dict) and isinstance(payload.get("data"), list):
                for row in payload["data"]:
                    if isinstance(row, dict) and row.get("id"):
                        names.append(str(row["id"]))
                    elif isinstance(row, str):
                        names.append(row)
            elif isinstance(payload, list):
                for row in payload:
                    if isinstance(row, dict) and row.get("id"):
                        names.append(str(row["id"]))
                    elif isinstance(row, str):
                        names.append(row)
            _STATE["ok"] = True
            _STATE["mode"] = "llm"
        else:
            note = _quota_note(payload)
            _STATE["ok"] = False
            _STATE["mode"] = "rules"
            _STATE["error"] = note or f"/models HTTP {code}"
            _STATE["quota"] = note
            # Still keep preferred names so a later chat call can succeed.
            names = []

        selected = _pick_claude(names, preferred, fast=False) if names else preferred
        selected_fast = _pick_claude(names, preferred_fast, fast=True) if names else preferred_fast
        _STATE["available_models"] = names[:80]
        _STATE["selected_model"] = selected
        _STATE["selected_fast_model"] = selected_fast
        if names and preferred not in names:
            _STATE["error"] = ( _STATE.get("error") or "") + (f" configured {preferred} missing; using {selected}" if selected else "")
        return status()


def status() -> dict:
    """Public-safe LLM status — never includes API keys or secrets."""
    with _lock:
        out = {
            "configured": bool(_STATE.get("configured")),
            "has_key": bool(_STATE.get("has_key")),
            "base_url": str(_STATE.get("base_url") or ""),
            "model": str(_STATE.get("model") or ""),
            "fast_model": str(_STATE.get("fast_model") or ""),
            "available_models": list(_STATE.get("available_models") or [])[:40],
            "selected_model": str(_STATE.get("selected_model") or ""),
            "selected_fast_model": str(_STATE.get("selected_fast_model") or ""),
            "protocol": str(_STATE.get("protocol") or ""),
            "ok": bool(_STATE.get("ok")),
            "mode": str(_STATE.get("mode") or "rules"),
            "error": str(_STATE.get("error") or "")[:300],
            "quota": str(_STATE.get("quota") or "")[:200],
            "last_call_ts": int(_STATE.get("last_call_ts") or 0),
            "calls": int(_STATE.get("calls") or 0),
            "fallbacks": int(_STATE.get("fallbacks") or 0),
        }
        return out


def test_connection() -> dict:
    """Admin-only: refresh models + one tiny chat. Never returns the key."""
    st = refresh_models()
    if not st.get("has_key"):
        return {"ok": False, "error": "no API key configured", "status": st}
    result = chat(
        [
            {"role": "system", "content": "Reply with exactly: OK"},
            {"role": "user", "content": "ping"},
        ],
        fast=True,
        max_tokens=16,
        purpose="settings_test",
    )
    return {
        "ok": bool(result.get("ok")),
        "error": result.get("error") or "",
        "quota": result.get("quota") or "",
        "model": result.get("model") or "",
        "protocol": result.get("protocol") or "",
        "mode": result.get("mode") or "",
        "status": status(),
    }


def _sanitize_user_content(text: str) -> str:
    """Strip anything that looks like secrets or balances before send."""
    cleaned = text
    cleaned = re.sub(r"sk-[A-Za-z0-9_\-]{8,}", "[REDACTED_KEY]", cleaned)
    cleaned = re.sub(r"(?i)(api[_-]?key|private[_-]?key|secret)\s*[:=]\s*\S+", r"\1=[REDACTED]", cleaned)
    cleaned = re.sub(r"(?i)(balance|cash|equity|account_value|withdrawable)\s*[:=]\s*\$?[\d,\.]+", r"\1=[REDACTED]", cleaned)
    return cleaned


def _extract_openai_text(payload: object) -> str:
    if not isinstance(payload, dict):
        return ""
    choices = payload.get("choices") or []
    if choices and isinstance(choices[0], dict):
        msg = choices[0].get("message") or {}
        if isinstance(msg, dict):
            return str(msg.get("content") or "").strip()
        return str(choices[0].get("text") or "").strip()
    return str(payload.get("content") or "").strip()


def _extract_anthropic_text(payload: object) -> str:
    if not isinstance(payload, dict):
        return ""
    content = payload.get("content")
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text") or ""))
            elif isinstance(block, str):
                parts.append(block)
        return "\n".join(parts).strip()
    if isinstance(content, str):
        return content.strip()
    return ""


def chat(
    messages: list[dict[str, str]],
    *,
    fast: bool = False,
    temperature: float = 0.2,
    max_tokens: int = 400,
    purpose: str = "general",
) -> dict:
    """Chat completion. Returns {ok, text, model, protocol, error, quota, mode}."""
    with _lock:
        if not _STATE.get("configured"):
            refresh_models()
        key = config.llm_api_key()
        base = config.llm_base_url().rstrip("/")
        model = _STATE.get("selected_fast_model") if fast else _STATE.get("selected_model")
        model = model or (config.llm_fast_model() if fast else config.llm_model())

    if not key:
        with _lock:
            _STATE["fallbacks"] += 1
            _STATE["mode"] = "rules"
            _STATE["error"] = "LLM_API_KEY missing — rule-based fallback"
        return {"ok": False, "text": "", "model": model, "protocol": "", "error": "no key", "quota": "", "mode": "rules"}

    safe_messages = []
    for m in messages:
        safe_messages.append({
            "role": m.get("role") or "user",
            "content": _sanitize_user_content(str(m.get("content") or "")),
        })

    # 1) OpenAI-compatible
    code, payload = _http_json(
        "POST",
        f"{base}/chat/completions",
        _headers(key, anthropic=False),
        {
            "model": model,
            "messages": safe_messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        },
        timeout=35,
    )
    if 200 <= code < 300:
        text = _extract_openai_text(payload)
        with _lock:
            _STATE["ok"] = True
            _STATE["mode"] = "llm"
            _STATE["protocol"] = "openai"
            _STATE["calls"] += 1
            _STATE["last_call_ts"] = int(time.time() * 1000)
            _STATE["error"] = ""
            _STATE["quota"] = ""
        return {"ok": True, "text": text, "model": model, "protocol": "openai", "error": "", "quota": "", "mode": "llm", "purpose": purpose}

    quota = _quota_note(payload)
    openai_err = quota or f"chat/completions HTTP {code}"

    # 2) Anthropic-style /messages
    system = ""
    anth_msgs = []
    for m in safe_messages:
        if m["role"] == "system":
            system = (system + "\n" + m["content"]).strip()
        else:
            role = "assistant" if m["role"] == "assistant" else "user"
            anth_msgs.append({"role": role, "content": m["content"]})
    if not anth_msgs:
        anth_msgs = [{"role": "user", "content": "Respond briefly."}]
    body = {
        "model": model,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "messages": anth_msgs,
    }
    if system:
        body["system"] = system
    code2, payload2 = _http_json(
        "POST",
        f"{base}/messages",
        _headers(key, anthropic=True),
        body,
        timeout=35,
    )
    if 200 <= code2 < 300:
        text = _extract_anthropic_text(payload2)
        with _lock:
            _STATE["ok"] = True
            _STATE["mode"] = "llm"
            _STATE["protocol"] = "anthropic"
            _STATE["calls"] += 1
            _STATE["last_call_ts"] = int(time.time() * 1000)
            _STATE["error"] = ""
            _STATE["quota"] = ""
        return {"ok": True, "text": text, "model": model, "protocol": "anthropic", "error": "", "quota": "", "mode": "llm", "purpose": purpose}

    quota2 = _quota_note(payload2) or quota
    err = quota2 or f"messages HTTP {code2}; {openai_err}"
    with _lock:
        _STATE["ok"] = False
        _STATE["mode"] = "rules"
        _STATE["fallbacks"] += 1
        _STATE["error"] = err[:300]
        _STATE["quota"] = quota2
        _STATE["last_call_ts"] = int(time.time() * 1000)
    return {"ok": False, "text": "", "model": model, "protocol": "", "error": err[:300], "quota": quota2, "mode": "rules", "purpose": purpose}


def plan_research_hypotheses(context: dict) -> list[str]:
    """Optional research-lab planning. Returns hypothesis strings; engine still computes all numbers."""
    # Never include balances/keys.
    safe = {
        "symbols": context.get("symbols") or [],
        "regimes": context.get("regimes") or {},
        "funding_extremes": context.get("funding_extremes") or [],
        "note": "Propose 3 event-study hypotheses only. No orders. No risk-limit changes.",
    }
    result = chat(
        [
            {"role": "system", "content": "You plan trading research hypotheses only. Never suggest changing risk limits or placing orders. Reply as a JSON list of 3 short strings."},
            {"role": "user", "content": json.dumps(safe)},
        ],
        fast=False,
        max_tokens=300,
        purpose="research_plan",
    )
    if not result.get("ok"):
        return []
    text = result.get("text") or ""
    start, end = text.find("["), text.rfind("]")
    if start >= 0 and end > start:
        try:
            arr = json.loads(text[start : end + 1])
            return [str(x) for x in arr if str(x).strip()][:5]
        except Exception:
            pass
    return [line.strip("-• ").strip() for line in text.splitlines() if line.strip()][:3]
