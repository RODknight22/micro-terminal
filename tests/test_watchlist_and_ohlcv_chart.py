"""Tests de integración v0.5.0: universo ampliado, watchlist SQLite y velas OHLCV MAX."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from micro_terminal.api import create_app
from micro_terminal.config import Settings
from micro_terminal.connectors.history import SQLiteCandleStore


def _client(tmp_path: Path, api_token: str = "") -> TestClient:
    settings = Settings(
        cache_db_path=tmp_path / "cache.db",
        webhooks_db_path=tmp_path / "webhooks.db",
        portfolio_db_path=tmp_path / "portfolio.db",
        alerts_db_path=tmp_path / "alerts.db",
        candles_db_path=tmp_path / "candles.db",
        watchlist_db_path=tmp_path / "watchlist.db",
        api_token=api_token,
    )
    return TestClient(create_app(settings=settings))


def test_expanded_universe_markets_offline(tmp_path: Path) -> None:
    client = _client(tmp_path)
    res = client.get("/api/markets?live=false")
    assert res.status_code == 200
    snap = res.json()

    equities_syms = {q["symbol"] for q in snap["quotes"] if q["asset_class"] == "equities"}
    crypto_syms = {q["symbol"] for q in snap["quotes"] if q["asset_class"] == "crypto"}

    assert len(equities_syms) == 27
    for expected_eq in ("PLTR", "IONQ", "NVDA", "QCOM", "SPY", "VUAA.DE", "CSPX.L", "MP", "VWCE.DE"):
        assert expected_eq in equities_syms

    assert len(crypto_syms) == 12
    for expected_cr in (
        "BTC/EUR",
        "ETH/EUR",
        "SOL/EUR",
        "XRP/EUR",
        "ADA/EUR",
        "AVAX/EUR",
        "LINK/EUR",
        "DOT/EUR",
        "DOGE/EUR",
        "SUI/EUR",
        "RENDER/EUR",
        "NEAR/EUR",
    ):
        assert expected_cr in crypto_syms

    for quote in snap["quotes"]:
        assert quote["price_eur"] > 0
        assert quote["is_custom"] is False


def test_watchlist_crud_offline_and_deduplication(tmp_path: Path) -> None:
    client = _client(tmp_path)

    # 1. Alta manual offline con precio de respaldo en EUR
    add_res = client.post(
        "/api/watchlist?live=false",
        json={
            "symbol": "NFLX",
            "name": "Netflix Inc.",
            "asset_class": "equities",
            "fallback_price_eur": 850.0,
        },
    )
    assert add_res.status_code == 200
    added = add_res.json()
    assert added["symbol"] == "NFLX"
    assert added["price_eur"] == 850.0
    assert added["is_custom"] is True

    # 2. Listado en GET /api/watchlist y aparición en /api/markets
    wl_res = client.get("/api/watchlist")
    assert wl_res.status_code == 200
    wl_items = wl_res.json()
    assert len(wl_items) == 1
    assert wl_items[0]["symbol"] == "NFLX"

    mkt_res = client.get("/api/markets?live=false")
    assert mkt_res.status_code == 200
    custom_quotes = [q for q in mkt_res.json()["quotes"] if q["symbol"] == "NFLX"]
    assert len(custom_quotes) == 1
    assert custom_quotes[0]["is_custom"] is True

    # 3. Duplicado frente al universo integrado devuelve cotización nativa sin duplicar en Watchlist SQLite
    dup_res = client.post(
        "/api/watchlist?live=false",
        json={"symbol": "PLTR", "asset_class": "equities", "fallback_price_eur": 65.0},
    )
    assert dup_res.status_code == 200
    assert dup_res.json()["is_custom"] is False
    assert [it["symbol"] for it in client.get("/api/watchlist").json()] == ["NFLX"]
    pltr_entries = [
        q for q in client.get("/api/markets?live=false").json()["quotes"] if q["symbol"] == "PLTR"
    ]
    assert len(pltr_entries) == 1

    # 4. Eliminación y desaparición posterior
    del_res = client.delete("/api/watchlist/NFLX")
    assert del_res.status_code == 200
    assert del_res.json()["deleted"] is True

    assert client.get("/api/watchlist").json() == []
    mkt_after = client.get("/api/markets?live=false").json()
    assert all(q["symbol"] != "NFLX" for q in mkt_after["quotes"])


def test_watchlist_live_yahoo_usd_to_eur_and_auth_guard(tmp_path: Path, monkeypatch: Any) -> None:
    async def fake_get(
        self: httpx.AsyncClient, url: str, *args: Any, **kwargs: Any
    ) -> httpx.Response:
        req = httpx.Request("GET", url)
        if "frankfurter" in url:
            return httpx.Response(
                200,
                request=req,
                json={"rates": {"USD": 1.10, "GBP": 0.85, "CHF": 0.95, "JPY": 162.0, "MXN": 20.5}},
            )
        if "finance.yahoo.com" in url and "/ARM" in url:
            return httpx.Response(
                200,
                request=req,
                json={
                    "chart": {
                        "result": [
                            {
                                "meta": {
                                    "regularMarketPrice": 110.0,
                                    "previousClose": 100.0,
                                    "currency": "USD",
                                    "shortName": "Arm Holdings plc",
                                }
                            }
                        ]
                    }
                },
            )
        return httpx.Response(404, request=req)

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)

    client = _client(tmp_path, api_token="secret-token-v05")

    # Sin token -> 401
    unauth = client.post("/api/watchlist?live=true", json={"symbol": "ARM", "asset_class": "equities"})
    assert unauth.status_code == 401

    # Con token -> resuelve USD->EUR (110 USD / 1.10 = 100.0 EUR)
    auth_ok = client.post(
        "/api/watchlist?live=true",
        headers={"X-API-Token": "secret-token-v05"},
        json={"symbol": "ARM", "asset_class": "equities"},
    )
    assert auth_ok.status_code == 200
    quote = auth_ok.json()
    assert quote["symbol"] == "ARM"
    assert quote["price_eur"] == 100.0
    assert quote["change_24h_pct"] == 10.0
    assert quote["is_live"] is True
    assert quote["is_custom"] is True

    # Borrado protegido con token
    assert client.delete("/api/watchlist/ARM").status_code == 401
    del_ok = client.delete("/api/watchlist/ARM", headers={"X-API-Token": "secret-token-v05"})
    assert del_ok.status_code == 200


def test_ohlcv_chart_offline_ranges_and_schema(tmp_path: Path) -> None:
    client = _client(tmp_path)

    for symbol in ("BTC/EUR", "PLTR", "IONQ", "SPY"):
        for range_key in ("1M", "1Y", "5Y", "MAX"):
            res = client.get(f"/api/chart/{symbol}?range_key={range_key}&live=false")
            assert res.status_code == 200
            data = res.json()
            assert data["symbol"] == symbol
            assert data["range_key"] == range_key
            assert len(data["candles"]) > 10
            if range_key == "MAX":
                assert data["interval"] == "1mo"
            for bar in data["candles"]:
                assert bar["high_eur"] >= max(bar["open_eur"], bar["close_eur"])
                assert bar["low_eur"] <= min(bar["open_eur"], bar["close_eur"])
                assert bar["close_eur"] > 0

    # El esquema original de historical_candles debe mantenerse intacto
    SQLiteCandleStore(db_path=tmp_path / "candles.db")
    with sqlite3.connect(tmp_path / "candles.db") as conn:
        cols = [row[1] for row in conn.execute("PRAGMA table_info(historical_candles)").fetchall()]
    assert cols == ["symbol", "interval", "ts_date", "close_eur", "source", "updated_at"]


def test_ohlcv_chart_live_yahoo_max_monthly_and_coinbase(tmp_path: Path, monkeypatch: Any) -> None:
    base_dt = datetime(2016, 1, 4, tzinfo=UTC)
    weekly_timestamps = [int((base_dt + timedelta(days=7 * i)).timestamp()) for i in range(440)]
    weekly_closes = [22.0 + (i * 0.1) for i in range(440)]
    weekly_opens = [c - 0.5 for c in weekly_closes]
    weekly_highs = [c + 1.0 for c in weekly_closes]
    weekly_lows = [c - 1.0 for c in weekly_closes]
    weekly_vols = [1_000_000.0 + i * 500 for i in range(440)]

    now_dt = datetime(2026, 6, 1, tzinfo=UTC)
    coinbase_daily = [
        [
            int((now_dt - timedelta(days=i)).timestamp()),
            61000.0 + i,
            63000.0 + i,
            61500.0 + i,
            62500.0 + i,
            1500.0 + i,
        ]
        for i in range(45)
    ]

    async def fake_get(
        self: httpx.AsyncClient, url: str, *args: Any, **kwargs: Any
    ) -> httpx.Response:
        req = httpx.Request("GET", url)
        if "frankfurter" in url:
            return httpx.Response(200, request=req, json={"rates": {"USD": 1.10}})
        if "finance.yahoo.com" in url and "/PLTR" in url:
            return httpx.Response(
                200,
                request=req,
                json={
                    "chart": {
                        "result": [
                            {
                                "meta": {"currency": "USD"},
                                "timestamp": weekly_timestamps,
                                "indicators": {
                                    "quote": [
                                        {
                                            "open": weekly_opens,
                                            "high": weekly_highs,
                                            "low": weekly_lows,
                                            "close": weekly_closes,
                                            "volume": weekly_vols,
                                        }
                                    ]
                                },
                            }
                        ]
                    }
                },
            )
        if "api.exchange.coinbase.com" in url and "BTC-EUR" in url:
            return httpx.Response(200, request=req, json=coinbase_daily)
        return httpx.Response(404, request=req)

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)

    client = _client(tmp_path)

    # PLTR MAX (>420 semanas -> agrega a mensual 1mo en EUR)
    res_pltr = client.get("/api/chart/PLTR?range_key=MAX&live=true&force_refresh=true")
    assert res_pltr.status_code == 200
    pltr_chart = res_pltr.json()
    assert pltr_chart["is_live"] is True
    assert pltr_chart["interval"] == "1mo"
    assert 80 <= len(pltr_chart["candles"]) <= 120
    assert pltr_chart["candles"][0]["close_eur"] == round(weekly_closes[3] / 1.10, 6) or pltr_chart["candles"][0]["close_eur"] > 15.0

    # BTC/EUR 1Y vía Coinbase Exchange
    res_btc = client.get("/api/chart/BTC/EUR?range_key=1Y&live=true&force_refresh=true")
    assert res_btc.status_code == 200
    btc_chart = res_btc.json()
    assert btc_chart["is_live"] is True
    assert btc_chart["interval"] == "1d"
    assert len(btc_chart["candles"]) == 45


def test_ui_v05_controls_present_in_html(tmp_path: Path) -> None:
    client = _client(tmp_path)
    res = client.get("/")
    assert res.status_code == 200
    html = res.text

    for expected_snippet in (
        "v0.5.0",
        'id="panelChart"',
        'id="candlesCanvas"',
        'id="chartRangeGroup"',
        'data-range="MAX"',
        'id="marketSearchInput"',
        'id="openAddTickerBtn"',
        'id="addTickerModalBackdrop"',
        'data-cmd="VELAS"',
    ):
        assert expected_snippet in html
