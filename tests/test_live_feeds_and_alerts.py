"""Tests de regresión para enlaces verificados, feeds en vivo, backtest alias y alertas SQLite."""

from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi.testclient import TestClient

from micro_terminal.api import create_app
from micro_terminal.config import Settings
from micro_terminal.connectors import fetch_market_snapshot
from micro_terminal.connectors.equities import _convert_to_eur as eq_convert_to_eur
from micro_terminal.connectors.real_estate import _convert_to_eur as reit_convert_to_eur
from micro_terminal.integrations import (
    AlertRuleCreate,
    PriceAlertStore,
    build_default_tv_signals,
    resolve_market_info_url,
    resolve_tradingview_url,
)


def _client(tmp_path: Path) -> TestClient:
    settings = Settings(
        cache_db_path=tmp_path / "cache.db",
        webhooks_db_path=tmp_path / "webhooks.db",
        portfolio_db_path=tmp_path / "portfolio.db",
        alerts_db_path=tmp_path / "alerts.db",
    )
    return TestClient(create_app(settings=settings))


def test_all_snapshot_symbols_have_valid_tradingview_and_info_urls() -> None:
    """Todos los activos del snapshot deben tener URLs válidas sin sufijos rotos."""
    snapshot = asyncio.run(fetch_market_snapshot(live=False))
    assert snapshot.total_count == len(snapshot.quotes)
    assert snapshot.live_count == 0
    assert snapshot.fetched_at != ""
    assert set(snapshot.feed_status.keys()) == {
        "crypto",
        "equities",
        "forex",
        "bonds",
        "real_estate",
        "sentiment",
        "macro",
    }
    assert snapshot.fear_greed is not None
    assert snapshot.macro is not None

    expected_tv = {
        "BTC/EUR": "https://www.tradingview.com/chart/?symbol=COINBASE:BTCEUR",
        "ETH/EUR": "https://www.tradingview.com/chart/?symbol=COINBASE:ETHEUR",
        "SOL/EUR": "https://www.tradingview.com/chart/?symbol=COINBASE:SOLEUR",
        "VWCE.DE": "https://www.tradingview.com/chart/?symbol=XETR:VWCE",
        "CSPX.L": "https://www.tradingview.com/chart/?symbol=LSE:CSPX",
        "MEUD.PA": "https://www.tradingview.com/chart/?symbol=EURONEXT:MEUD",
        "ASML.AS": "https://www.tradingview.com/chart/?symbol=EURONEXT:ASML",
        "MSFT": "https://www.tradingview.com/chart/?symbol=NASDAQ:MSFT",
        "EUR/USD": "https://www.tradingview.com/chart/?symbol=FX:EURUSD",
        "XEON.DE": "https://www.tradingview.com/chart/?symbol=XETR:XEON",
        "EUNH.DE": "https://www.tradingview.com/chart/?symbol=XETR:EUNH",
        "DE10Y": "https://www.tradingview.com/chart/?symbol=TVC:DE10Y",
        "IWDP.L": "https://www.tradingview.com/chart/?symbol=LSE:IWDP",
        "MRL.MC": "https://www.tradingview.com/chart/?symbol=BME:MRL",
        "COL.MC": "https://www.tradingview.com/chart/?symbol=BME:COL",
        "O": "https://www.tradingview.com/chart/?symbol=NYSE:O",
    }

    by_symbol = {q.symbol: q for q in snapshot.quotes}
    for sym, expected_url in expected_tv.items():
        assert sym in by_symbol
        assert by_symbol[sym].tradingview_url == expected_url
        assert resolve_tradingview_url(sym) == expected_url
        assert by_symbol[sym].info_url.startswith("https://")
        assert resolve_market_info_url(sym, by_symbol[sym].asset_class) == by_symbol[sym].info_url


def test_fx_currency_conversion_including_lse_pence() -> None:
    """Equities y RealEstate deben convertir EUR, USD, GBP y peniques GBp/GBX a EUR."""
    rates = {"USD": 1.10, "GBP": 0.85}
    assert eq_convert_to_eur(100.0, "EUR", rates) == 100.0
    assert round(eq_convert_to_eur(110.0, "USD", rates) or 0.0, 2) == 100.0
    assert round(eq_convert_to_eur(85.0, "GBP", rates) or 0.0, 2) == 100.0
    assert round(eq_convert_to_eur(8500.0, "GBp", rates) or 0.0, 2) == 100.0
    assert round(reit_convert_to_eur(2550.0, "GBX", rates) or 0.0, 2) == 30.0


def test_tv_signals_accept_live_price_overrides() -> None:
    """build_default_tv_signals debe reflejar el precio live en el último cierre."""
    signals = build_default_tv_signals(price_overrides={"BTC/EUR": 91234.5, "VWCE.DE": 135.5})
    by_sym = {s.symbol: s for s in signals}
    assert by_sym["BTC/EUR"].last_price == 91234.5
    assert by_sym["VWCE.DE"].last_price == 135.5


def test_price_alert_store_and_api_lifecycle(tmp_path: Path) -> None:
    """El motor de alertas debe persistir reglas, evaluarlas contra snapshot y borrarlas."""
    store = PriceAlertStore(tmp_path / "unit_alerts.db")
    r1 = store.create_rule(
        AlertRuleCreate(symbol="BTC/EUR", condition="price_below", threshold=90000.0, note="Compra")
    )
    r2 = store.create_rule(
        AlertRuleCreate(symbol="REIT", condition="reit_spread_above", threshold=1.5, note="Spread")
    )
    r3 = store.create_rule(
        AlertRuleCreate(symbol="VWCE.DE", condition="price_above", threshold=500.0, note="Alto")
    )
    assert [r.id for r in store.list_rules()] == [r3.id, r2.id, r1.id]

    snapshot = asyncio.run(fetch_market_snapshot(live=False))
    report = store.evaluate_snapshot(snapshot)
    assert report.total_rules == 3
    assert report.triggered_count == 2  # BTC/EUR (88450 <= 90000) y spread REIT (~2.3 >= 1.5)

    # Prueba end-to-end vía API FastAPI
    client = _client(tmp_path)
    create_resp = client.post(
        "/api/alerts",
        json={"symbol": "VWCE.DE", "condition": "price_below", "threshold": 150.0, "note": "DCA"},
    )
    assert create_resp.status_code == 200
    created_id = create_resp.json()["id"]

    eval_resp = client.post("/api/alerts/evaluate?live=false")
    assert eval_resp.status_code == 200
    eval_data = eval_resp.json()
    assert eval_data["total_rules"] == 1
    assert eval_data["triggered_count"] == 1
    assert eval_data["rules"][0]["triggered"] is True

    del_resp = client.delete(f"/api/alerts/{created_id}")
    assert del_resp.status_code == 200
    assert del_resp.json()["deleted"] is True
    assert client.get("/api/alerts").json() == []


def test_backtest_accepts_symbol_alias_and_asset(tmp_path: Path) -> None:
    """/api/quant/backtest debe respetar tanto 'asset' como 'symbol' (regresión UI)."""
    client = _client(tmp_path)
    resp_vwce = client.post(
        "/api/quant/backtest",
        json={"symbol": "VWCE.DE", "weekly_eur": 25.0, "weeks": 104},
    )
    assert resp_vwce.status_code == 200
    assert resp_vwce.json()["asset"] == "VWCE.DE"

    resp_o = client.post(
        "/api/quant/backtest",
        json={"asset": "O", "weekly_eur": 25.0, "weeks": 104},
    )
    assert resp_o.status_code == 200
    assert resp_o.json()["asset"] == "O"
