"""Tests de seguridad CIA, validación estricta y correcciones de resiliencia."""

from __future__ import annotations

import asyncio
import csv
import io
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from micro_terminal.agents import MicroModelProvider
from micro_terminal.api import create_app
from micro_terminal.config import Settings
from micro_terminal.connectors.base import AssetQuote, SQLiteQuoteCache
from micro_terminal.connectors.coinbase import CoinbaseConnector
from micro_terminal.connectors.forex import ForexConnector
from micro_terminal.integrations.alerts import AlertRuleCreate, PriceAlertStore
from micro_terminal.integrations.tradingview import resolve_tradingview_url
from micro_terminal.portfolio import PortfolioLedger, TradeCreate
from micro_terminal.quant import solve_qubo_portfolio


def _make_settings(tmp_path: Path, **overrides: object) -> Settings:
    base = dict(
        cache_db_path=tmp_path / "cache.db",
        webhooks_db_path=tmp_path / "webhooks.db",
        portfolio_db_path=tmp_path / "portfolio.db",
        alerts_db_path=tmp_path / "alerts.db",
        candles_db_path=tmp_path / "candles.db",
    )
    base.update(overrides)
    return Settings(**base)  # type: ignore[arg-type]


def test_security_headers_and_secrets_never_exposed(tmp_path: Path) -> None:
    cfg = _make_settings(
        tmp_path,
        gemini_api_key="super-secret-gemini-999",
        api_token="super-secret-token-777",
        fred_api_key="super-secret-fred-888",
    )
    rep = repr(cfg)
    assert "super-secret-gemini-999" not in rep
    assert "super-secret-token-777" not in rep
    assert "super-secret-fred-888" not in rep

    client = TestClient(create_app(settings=cfg))
    for path in ("/", "/api/health", "/api/portfolio/export.csv"):
        resp = client.get(path)
        assert resp.status_code == 200
        assert resp.headers.get("X-Content-Type-Options") == "nosniff"
        assert resp.headers.get("X-Frame-Options") == "DENY"
        assert resp.headers.get("Referrer-Policy") == "no-referrer"
        assert "Permissions-Policy" in resp.headers
        assert "Content-Security-Policy" in resp.headers

    health = client.get("/api/health").json()
    health_dump = json.dumps(health)
    assert health["auth_required"] is True
    assert "super-secret" not in health_dump

    pf_resp = client.get("/api/portfolio")
    assert pf_resp.status_code == 200
    assert pf_resp.headers.get("Cache-Control") == "no-store"


def test_api_token_enforced_on_mutating_endpoints(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path, api_token="tok-12345")
    client = TestClient(create_app(settings=cfg))

    # Lecturas públicas siguen accesibles
    assert client.get("/api/alerts").status_code == 200
    assert client.get("/api/portfolio").status_code == 200

    # Mutadores sin token o con token incorrecto -> 401
    bad_headers = {"X-API-Token": "wrong"}
    assert (
        client.post(
            "/api/alerts",
            json={"symbol": "BTC/EUR", "condition": "price_below", "threshold": 80000.0},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/alerts",
            headers=bad_headers,
            json={"symbol": "BTC/EUR", "condition": "price_below", "threshold": 80000.0},
        ).status_code
        == 401
    )
    assert client.post("/api/alerts/evaluate").status_code == 401
    assert client.delete("/api/alerts/1").status_code == 401
    assert (
        client.post(
            "/api/portfolio/trades",
            json={"symbol": "VWCE.DE", "asset_class": "equities", "amount_eur": 25.0, "price_eur": 130.0},
        ).status_code
        == 401
    )
    assert client.delete("/api/portfolio/trades/1").status_code == 401
    assert (
        client.post(
            "/api/webhooks/tradingview",
            json={"symbol": "BTC/EUR", "action": "BUY", "price": 85000.0},
        ).status_code
        == 401
    )

    # Con X-API-Token válido -> 200
    ok_headers = {"X-API-Token": "tok-12345"}
    alert_resp = client.post(
        "/api/alerts",
        headers=ok_headers,
        json={"symbol": "BTC/EUR", "condition": "price_below", "threshold": 80000.0},
    )
    assert alert_resp.status_code == 200
    alert_id = alert_resp.json()["id"]
    assert client.post("/api/alerts/evaluate", headers=ok_headers).status_code == 200
    assert client.delete(f"/api/alerts/{alert_id}", headers=ok_headers).status_code == 200

    # Webhook TradingView acepta tanto X-API-Token como ?token=
    tv_resp = client.post(
        "/api/webhooks/tradingview?token=tok-12345",
        json={"symbol": "BTC/EUR", "action": "BUY", "price": 85000.0},
    )
    assert tv_resp.status_code == 200


def test_remote_host_blocked_without_api_token(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path, api_token=None)
    remote_client = TestClient(create_app(settings=cfg), client=("203.0.113.50", 54321))
    assert (
        remote_client.post(
            "/api/alerts",
            json={"symbol": "BTC/EUR", "condition": "price_below", "threshold": 80000.0},
        ).status_code
        == 403
    )
    assert (
        remote_client.post(
            "/api/webhooks/tradingview",
            json={"symbol": "BTC/EUR", "action": "BUY", "price": 85000.0},
        ).status_code
        == 403
    )


def test_csv_formula_injection_sanitized(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    client = TestClient(create_app(settings=cfg))
    for sym, broker, note in [
        ("EQ1", "=CMD|'/C calc'!A0", "+1+1"),
        ("EQ2", "  -2+3", "@SUM(1,2)"),
    ]:
        resp = client.post(
            "/api/portfolio/trades",
            json={
                "symbol": sym,
                "asset_class": "equities",
                "amount_eur": 25.0,
                "price_eur": 100.0,
                "broker": broker,
                "notes": note,
            },
        )
        assert resp.status_code == 200

    csv_text = client.get("/api/portfolio/export.csv").text
    rows = list(csv.reader(io.StringIO(csv_text)))
    assert rows[1][8].startswith("'")
    assert rows[1][9].startswith("'")
    assert rows[2][8].startswith("'")
    assert rows[2][9].startswith("'")


def test_pydantic_rejects_nan_infinity_and_oversized_int_ids(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    client = TestClient(create_app(settings=cfg))

    nan_resp = client.post(
        "/api/alerts",
        content=b'{"symbol": "BTC/EUR", "condition": "price_below", "threshold": NaN}',
        headers={"Content-Type": "application/json"},
    )
    assert nan_resp.status_code == 422

    blank_resp = client.post(
        "/api/alerts",
        json={"symbol": "   ", "condition": "price_below", "threshold": 10.0},
    )
    assert blank_resp.status_code == 422

    assert client.delete("/api/portfolio/trades/999999999999999999999").status_code == 422
    assert client.delete("/api/alerts/999999999999999999999").status_code == 422


def test_gemini_header_auth_and_non_dict_fallback() -> None:
    seen_requests: list[httpx.Request] = []

    def handler_bad_shape(request: httpx.Request) -> httpx.Response:
        seen_requests.append(request)
        # Devuelve una lista en lugar de un dict (caso límite que antes lanzaba AttributeError)
        return httpx.Response(200, json=["unexpected"])

    settings = Settings(provider="gemini", gemini_api_key="key-header-only")

    async def _run() -> object:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler_bad_shape)) as client:
            provider = MicroModelProvider(settings=settings, http_client=client)
            return await provider.generate_json(
                "sys",
                "usr",
                {"stance": "NEUTRAL", "score": 0, "headline": "OK", "rationale": "Fallback", "top_pick": "VWCE.DE"},
            )

    res = asyncio.run(_run())
    assert len(seen_requests) == 1
    assert "key=" not in str(seen_requests[0].url)
    assert seen_requests[0].headers.get("x-goog-api-key") == "key-header-only"
    assert res.used_fallback is True
    assert res.model_used == "quant-fallback"


def test_url_safety_and_corrupt_sqlite_cache_recovery(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        AssetQuote(
            symbol="BTC/EUR",
            name="Bitcoin",
            asset_class="crypto",
            price_eur=88000.0,
            change_24h_pct=0.5,
            source="test",
            tradingview_url="javascript:alert(1)",
        )

    encoded_url = resolve_tradingview_url("BTC&evil=1")
    assert "&evil=" not in encoded_url
    assert "%26" in encoded_url

    db_path = tmp_path / "corrupt_cache.db"
    db_path.write_bytes(b"NOT_A_VALID_SQLITE_DATABASE_HEADER")
    cache = SQLiteQuoteCache(db_path=db_path, ttl_sec=300)
    assert cache.get("missing") is None
    cache.set("ok", {"price_eur": 12.34})
    assert cache.get("ok") == {"price_eur": 12.34}


def test_functional_hardening_forex_coinbase_alerts_ledger_and_qubo(tmp_path: Path) -> None:
    # 1. ForexConnector calcula change_24h_pct real desde timeseries
    def fx_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "base": "EUR",
                "rates": {
                    "2026-01-29": {"USD": 1.0000, "GBP": 0.8000, "CHF": 0.9000, "JPY": 160.0, "MXN": 20.0},
                    "2026-01-30": {"USD": 1.0200, "GBP": 0.8000, "CHF": 0.9000, "JPY": 160.0, "MXN": 20.0},
                },
            },
        )

    fx_quotes = asyncio.run(
        ForexConnector(transport=httpx.MockTransport(fx_handler)).fetch_quotes(live=True)
    )
    eur_usd = next(q for q in fx_quotes if q.symbol == "EUR/USD")
    assert eur_usd.is_live is True
    assert eur_usd.change_24h_pct == 2.0

    # 2. CoinbaseConnector rechaza bid > ask cayendo a fallback
    def cb_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"price": "90000", "bid": "90500", "ask": "90000", "volume": "100"},
        )

    tickers = asyncio.run(
        CoinbaseConnector(transport=httpx.MockTransport(cb_handler)).fetch_tickers(
            live=True, products=("BTC-EUR",)
        )
    )
    assert tickers[0].is_live is False

    # 3. PriceAlertStore preserva triggered_at y tolera change_24h_pct=None
    store = PriceAlertStore(tmp_path / "alerts.db")
    r_price = store.create_rule(AlertRuleCreate(symbol="BTC/EUR", condition="price_below", threshold=90000.0))
    r_drop = store.create_rule(AlertRuleCreate(symbol="BTC/EUR", condition="drop_24h_below", threshold=-2.0))
    snap1 = SimpleNamespace(
        quotes=[SimpleNamespace(symbol="BTC/EUR", price_eur=85000.0, change_24h_pct=None)],
        reit_vs_bond10y_spread_pct=1.0,
    )
    rep1 = store.evaluate_snapshot(snap1)
    by_id1 = {r.id: r for r in rep1.rules}
    assert by_id1[r_price.id].triggered is True
    first_ts = by_id1[r_price.id].triggered_at
    assert first_ts != ""
    assert by_id1[r_drop.id].triggered is False
    assert by_id1[r_drop.id].last_value is None

    rep2 = store.evaluate_snapshot(snap1)
    by_id2 = {r.id: r for r in rep2.rules}
    assert by_id2[r_price.id].triggered_at == first_ts

    # 4. PortfolioLedger.summarize ignora precios <= 0 / NaN
    ledger = PortfolioLedger(tmp_path / "pf.db")
    ledger.record_trade(
        TradeCreate(symbol="VWCE.DE", asset_class="equities", amount_eur=25.0, price_eur=100.0)
    )
    summary = ledger.summarize(price_map={"VWCE.DE": -5.0})
    assert summary.total_market_value_eur == 25.0

    # 5. QUBO respeta cardinalidad con risk_aversion alta
    qubo = solve_qubo_portfolio(risk_aversion=10.0, k_assets=5, weekly_eur=25.0)
    assert len(qubo.selected_classes) == 5
    assert round(sum(qubo.allocation_per_selected_eur.values()), 2) == 25.0
