"""Shared Telegram network configuration for Bot API and Telethon clients."""

from __future__ import annotations

from typing import Any
from urllib.parse import unquote, urlsplit

from telegram.request import HTTPXRequest


def telethon_proxy_config(proxy_url: str | None) -> dict[str, Any] | None:
    """Convert a standard proxy URL into Telethon's proxy configuration."""
    if not proxy_url:
        return None
    parsed = urlsplit(proxy_url)
    scheme = parsed.scheme.lower()
    if scheme not in {"socks5", "socks5h", "socks4", "http"}:
        raise ValueError(
            "Telethon supports socks5://, socks5h://, socks4://, and http:// proxy URLs"
        )
    if parsed.hostname is None or parsed.port is None:
        raise ValueError("PROXY_URL must include a hostname and port")
    if parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
        raise ValueError("PROXY_URL must not include a path, query, or fragment")
    proxy_type = "socks5" if scheme == "socks5h" else scheme
    return {
        "proxy_type": proxy_type,
        "addr": parsed.hostname,
        "port": parsed.port,
        "rdns": True,
        "username": unquote(parsed.username) if parsed.username else None,
        "password": unquote(parsed.password) if parsed.password else None,
    }


def telegram_http_request(proxy_url: str | None) -> HTTPXRequest:
    """Create a Bot API HTTP request using the shared optional proxy."""
    normalized_proxy = proxy_url.replace("socks5h://", "socks5://", 1) if proxy_url else None
    return HTTPXRequest(proxy=normalized_proxy)
