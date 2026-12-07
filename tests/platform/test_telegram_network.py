"""Tests for the shared Telegram proxy configuration."""

import pytest

from chatbrief.platforms.telegram.network import (
    telegram_http_request,
    telethon_proxy_config,
)


def test_telethon_proxy_config_socks5():
    assert telethon_proxy_config("socks5://127.0.0.1:10808") == {
        "proxy_type": "socks5",
        "addr": "127.0.0.1",
        "port": 10808,
        "rdns": True,
        "username": None,
        "password": None,
    }


def test_telethon_proxy_config_credentials():
    result = telethon_proxy_config("socks5://user:pass@proxy.example:1080")
    assert result is not None
    assert result["username"] == "user"
    assert result["password"] == "pass"


def test_telethon_proxy_config_disabled():
    assert telethon_proxy_config(None) is None
    assert telethon_proxy_config("") is None


@pytest.mark.parametrize(
    "proxy_url",
    [
        "socks5://proxy.example",
        "socks5://proxy.example:1080/path",
        "ftp://proxy.example:21",
        "https://proxy.example:443",
    ],
)
def test_telethon_proxy_config_rejects_invalid_urls(proxy_url):
    with pytest.raises(ValueError):
        telethon_proxy_config(proxy_url)


def test_telegram_http_request_uses_shared_proxy():
    request = telegram_http_request("socks5://127.0.0.1:10808")
    assert request._client_kwargs["proxy"] == "socks5://127.0.0.1:10808"


def test_telegram_http_request_normalizes_socks5h():
    request = telegram_http_request("socks5h://127.0.0.1:10808")
    assert request._client_kwargs["proxy"] == "socks5://127.0.0.1:10808"


def test_telegram_http_request_without_proxy():
    request = telegram_http_request(None)
    assert request._client_kwargs["proxy"] is None


def test_telethon_proxy_config_socks5h_uses_remote_dns():
    result = telethon_proxy_config("socks5h://user%40name:p%40ss@localhost:1080")
    assert result == {
        "proxy_type": "socks5",
        "addr": "localhost",
        "port": 1080,
        "rdns": True,
        "username": "user@name",
        "password": "p@ss",
    }
