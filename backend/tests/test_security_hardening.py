"""Regression tests for security hardening fixes (CWE-1236, CWE-611, Host/Token guard, Webhook allowlist)."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app import main
from app.adapters.india_feeds import fetch_sebi_rss_notices
from app.alerts.dispatcher import _validate_discord_webhook
from app.core.config import get_settings
from app.screener.engine import export_screener_csv


def test_csv_formula_injection_neutralized():
    rows = [
        {"symbol": "=CMD|' /C calc'!A0", "name": "+SUM(1,2)", "perf_1d_pct": -2.4, "sector": "@EVIL", "conviction": 65},
    ]
    csv_text = export_screener_csv(rows)
    assert "'=CMD" in csv_text
    assert "'+SUM(1,2)" in csv_text
    assert "'@EVIL" in csv_text
    # Real negative numeric values remain numeric (not quoted)
    assert ",-2.4," in csv_text


def test_discord_webhook_allowlist():
    ok = _validate_discord_webhook("https://discord.com/api/webhooks/123456/abcdef")
    assert ok.startswith("https://discord.com/api/webhooks/")
    for bad in (
        "http://discord.com/api/webhooks/123/abc",
        "https://evil.example.org/api/webhooks/123/abc",
        "https://discord.com/other/path",
        "https://127.0.0.1/api/webhooks/123/abc",
    ):
        with pytest.raises(ValueError):
            _validate_discord_webhook(bad)


async def test_sebi_rss_rejects_dtd_entity_declaration(monkeypatch):
    from app.adapters import india_feeds

    india_feeds._SEBI_CACHE = None
    malicious_xml = b'<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe "boom">]><rss><channel/></rss>'
    monkeypatch.setattr(india_feeds, "safe_fetch_bytes", AsyncMock(return_value=(malicious_xml, "https://www.sebi.gov.in/sebirss.xml")))
    assert await fetch_sebi_rss_notices() == []


def test_host_header_token_guard_and_security_headers(monkeypatch):
    client = TestClient(main.app)

    # DNS-rebinding Host header blocked
    r_bad_host = client.get("/api/health", headers={"Host": "evil.attacker.com"})
    assert r_bad_host.status_code == 403

    # Security headers attached
    r_ok = client.get("/api/health")
    assert r_ok.status_code == 200
    assert r_ok.headers["x-content-type-options"] == "nosniff"
    assert r_ok.headers["x-frame-options"] == "DENY"
    assert r_ok.headers["referrer-policy"] == "strict-origin-when-cross-origin"

    # Optional API token enforced on mutations when configured
    cfg = get_settings()
    monkeypatch.setattr(cfg, "bloomlite_api_token", "test-secret-token-123")
    monkeypatch.setattr(main, "settings", cfg)
    assert client.post("/api/watchlist/NVDA").status_code == 401
    assert client.post("/api/watchlist/NVDA", headers={"X-BloomLite-Token": "wrong"}).status_code == 401
    assert client.post("/api/watchlist/NVDA", headers={"X-BloomLite-Token": "test-secret-token-123"}).status_code == 200
    client.delete("/api/watchlist/NVDA", headers={"X-BloomLite-Token": "test-secret-token-123"})
