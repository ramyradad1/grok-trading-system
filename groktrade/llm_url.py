"""Validate LLM API base URLs before save or outbound HTTP (SSRF guard)."""
from __future__ import annotations

import ipaddress
from urllib.parse import urlparse

from groktrade import config

# Host suffixes permitted for OpenAI-compatible / Anthropic LLM gateways.
_ALLOWED_HOST_SUFFIXES: tuple[str, ...] = (
    "mwapi.dev",
    "openai.com",
    "anthropic.com",
    "x.ai",
    "groq.com",
    "together.ai",
    "mistral.ai",
    "deepseek.com",
    "azure.com",
    "openrouter.ai",
    "fireworks.ai",
)

_BLOCKED_HOSTS: frozenset[str] = frozenset(
    {
        "localhost",
        "metadata.google.internal",
        "metadata.goog",
    }
)


def _host_from_env_allowlist() -> set[str]:
    out: set[str] = set()
    for raw in (config.env("LLM_BASE_URL"), config.LLM_BASE_URL_DEFAULT):
        if not raw:
            continue
        try:
            h = urlparse(raw.strip()).hostname
            if h:
                out.add(h.lower())
        except Exception:
            continue
    return out


def _host_allowed(hostname: str) -> bool:
    host = hostname.lower().rstrip(".")
    if host in _BLOCKED_HOSTS:
        return False
    extra = _host_from_env_allowlist()
    if host in extra:
        return True
    for suffix in _ALLOWED_HOST_SUFFIXES:
        if host == suffix or host.endswith("." + suffix):
            return True
    return False


def _reject_ip(hostname: str) -> None:
    try:
        ip = ipaddress.ip_address(hostname)
    except ValueError:
        return
    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or str(ip) == "169.254.169.254"
    ):
        raise ValueError("LLM base URL must not target private or metadata addresses")


def validate_llm_base_url(raw: str) -> str:
    """Return normalized https base URL or raise ValueError."""
    text = (raw or "").strip()
    if not text:
        raise ValueError("LLM base URL required")
    parsed = urlparse(text)
    if parsed.scheme != "https":
        raise ValueError("LLM base URL must use https")
    if parsed.username or parsed.password:
        raise ValueError("LLM base URL must not include credentials")
    host = parsed.hostname
    if not host:
        raise ValueError("LLM base URL has no host")
    host = host.lower()
    _reject_ip(host)
    if not _host_allowed(host):
        raise ValueError("LLM host is not on the approved provider list")
    port = parsed.port
    port_s = f":{port}" if port and port != 443 else ""
    path = (parsed.path or "").rstrip("/")
    return f"https://{host}{port_s}{path}"


def assert_outbound_llm_url(url: str) -> str:
    """Parse full request URL and ensure its origin is an approved LLM base."""
    parsed = urlparse(url)
    if parsed.scheme != "https":
        raise ValueError("blocked LLM request scheme")
    host = parsed.hostname
    if not host:
        raise ValueError("blocked LLM request host")
    _reject_ip(host.lower())
    if not _host_allowed(host):
        raise ValueError("blocked LLM request host")
    return url