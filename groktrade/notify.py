"""Optional Telegram notifications. Disabled unless TELEGRAM_BOT_TOKEN is set."""
from __future__ import annotations

import json
import urllib.error
import urllib.request

from groktrade import config

_LAST_ERROR = ""


def enabled() -> bool:
    return bool(config.telegram_bot_token() and config.telegram_chat_id())


def status() -> dict:
    return {
        "enabled": enabled(),
        "has_token": bool(config.telegram_bot_token()),
        "has_chat_id": bool(config.telegram_chat_id()),
        "last_error": _LAST_ERROR,
    }


def send(text: str) -> dict:
    global _LAST_ERROR
    if not enabled():
        return {"ok": False, "skipped": True, "reason": "telegram disabled (no bot token/chat id)"}
    token = config.telegram_bot_token()
    chat_id = config.telegram_chat_id()
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    body = json.dumps({"chat_id": chat_id, "text": text[:3500], "disable_web_page_preview": True}).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        _LAST_ERROR = ""
        return {"ok": bool(data.get("ok")), "result": data}
    except Exception as exc:
        _LAST_ERROR = f"{type(exc).__name__}: {exc}"
        return {"ok": False, "error": _LAST_ERROR}
