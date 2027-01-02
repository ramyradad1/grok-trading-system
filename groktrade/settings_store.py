"""Encrypted-at-rest LLM settings. Overrides env secrets when set.

Never log or return the raw API key. Mask for admin UI only.
"""
from __future__ import annotations

import base64
import hashlib
import json
import threading
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from groktrade import config, llm_url, store

_META_KEY = "llm_settings_enc"
_lock = threading.RLock()
_cache: dict[str, Any] | None = None


def _encryption_material() -> str:
    host_key = config.env("SETTINGS_ENCRYPTION_KEY")
    if host_key:
        return host_key
    if config.published():
        raise RuntimeError("SETTINGS_ENCRYPTION_KEY must be set for published apps")
    # Local dev only — never used on the public host.
    return config.admin_token() or config.env("CURSOR_APP_ID") or "grok-trading-local-dev-only"


def _fernet() -> Fernet:
    material = _encryption_material()
    digest = hashlib.sha256(material.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def mask_key(key: str) -> str:
    key = (key or "").strip()
    if not key:
        return ""
    if len(key) <= 8:
        return "••••"
    return f"{key[:3]}…{key[-4:]}"


def _blank() -> dict[str, Any]:
    return {
        "api_key": "",
        "base_url": config.LLM_BASE_URL_DEFAULT,
        "model": config.LLM_MODEL_DEFAULT,
        "fast_model": config.LLM_FAST_MODEL_DEFAULT,
    }


def load() -> dict[str, Any]:
    global _cache
    with _lock:
        if _cache is not None:
            return dict(_cache)
        raw = store.meta_get(_META_KEY, "")
        if not raw:
            _cache = _blank()
            return dict(_cache)
        try:
            plain = _fernet().decrypt(raw.encode("utf-8")).decode("utf-8")
            data = json.loads(plain)
            if not isinstance(data, dict):
                raise ValueError("bad settings payload")
            out = _blank()
            out["api_key"] = str(data.get("api_key") or "")
            out["base_url"] = str(data.get("base_url") or out["base_url"]).rstrip("/")
            out["model"] = str(data.get("model") or out["model"])
            out["fast_model"] = str(data.get("fast_model") or out["fast_model"])
            _cache = out
            return dict(out)
        except (InvalidToken, ValueError, json.JSONDecodeError):
            _cache = _blank()
            return dict(_cache)


def save(*, api_key: str | None, base_url: str, model: str, fast_model: str, keep_existing_key: bool) -> dict[str, Any]:
    """Persist settings encrypted. api_key=None + keep_existing_key keeps previous key."""
    global _cache
    with _lock:
        current = load()
        key = current.get("api_key") or ""
        if api_key is not None and str(api_key).strip():
            key = str(api_key).strip()
        elif not keep_existing_key and api_key is not None and str(api_key).strip() == "":
            # Explicit clear only when client sends empty and keep_existing_key is False.
            key = ""
        normalized_base = llm_url.validate_llm_base_url(
            base_url or config.LLM_BASE_URL_DEFAULT
        )
        payload = {
            "api_key": key,
            "base_url": normalized_base,
            "model": (model or config.LLM_MODEL_DEFAULT).strip() or config.LLM_MODEL_DEFAULT,
            "fast_model": (fast_model or config.LLM_FAST_MODEL_DEFAULT).strip() or config.LLM_FAST_MODEL_DEFAULT,
        }
        token = _fernet().encrypt(json.dumps(payload).encode("utf-8")).decode("utf-8")
        store.meta_set(_META_KEY, token)
        _cache = payload
        return dict(payload)


def clear_cache() -> None:
    global _cache
    with _lock:
        _cache = None


def public_view() -> dict[str, Any]:
    """Safe for admin JSON responses — never includes the full key."""
    data = load()
    key = data.get("api_key") or ""
    env_key = bool(config.env("LLM_API_KEY") or config.env("ANTHROPIC_API_KEY") or config.env("OPENAI_API_KEY") or config.env("XAI_API_KEY"))
    return {
        "has_key": bool(key) or env_key,
        "key_source": "settings" if key else ("secret" if env_key else "none"),
        "key_masked": mask_key(key) if key else ("••••bound" if env_key else ""),
        "base_url": data.get("base_url") or config.LLM_BASE_URL_DEFAULT,
        "model": data.get("model") or config.LLM_MODEL_DEFAULT,
        "fast_model": data.get("fast_model") or config.LLM_FAST_MODEL_DEFAULT,
        "defaults": {
            "base_url": config.LLM_BASE_URL_DEFAULT,
            "model": config.LLM_MODEL_DEFAULT,
            "fast_model": config.LLM_FAST_MODEL_DEFAULT,
        },
    }


def effective_api_key() -> str:
    """Settings override env secrets."""
    data = load()
    if data.get("api_key"):
        return str(data["api_key"])
    return config.env("LLM_API_KEY") or config.env("ANTHROPIC_API_KEY") or config.env("OPENAI_API_KEY") or config.env("XAI_API_KEY")


def effective_base_url() -> str:
    data = load()
    raw = str(data.get("base_url") or config.env("LLM_BASE_URL") or config.LLM_BASE_URL_DEFAULT)
    try:
        return llm_url.validate_llm_base_url(raw)
    except ValueError:
        return llm_url.validate_llm_base_url(config.LLM_BASE_URL_DEFAULT)


def effective_model() -> str:
    data = load()
    return str(data.get("model") or config.env("LLM_MODEL") or config.LLM_MODEL_DEFAULT)


def effective_fast_model() -> str:
    data = load()
    return str(data.get("fast_model") or config.env("LLM_FAST_MODEL") or config.LLM_FAST_MODEL_DEFAULT)
