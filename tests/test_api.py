"""Tests de integración para la API FastAPI y la terminal web de micro-terminal."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from micro_terminal.api import create_app
from micro_terminal.config import Settings


def _client(tmp_path: Path | None = None) -> TestClient:
    if tmp_path is not None:
        settings = Settings(
            cache_db_path=tmp_path / "cache.db",
            webhooks_db_path=tmp_path / "webhooks.db",
            portfolio_db_path=tmp_path / "portfolio.db",
        )
        return TestClient(create_app(settings=settings))
    return TestClient(create_app())


def test_health_endpoint() -> None:
    client = _client()
    response = client.get("/api/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["version"] == "0.3.0"
    assert payload["default_weekly_eur"] == 25.0
    assert "provider_mode" in payload


def test_markets_offline_snapshot() -> None:
    client = _client()
    response = client.get("/api/markets?live=false")
    assert response.status_code == 200
    payload = response.json()
    assert "yield_curve" in payload
    assert len(payload["yield_curve"]) >= 4

    items = payload.get("quotes") or payload.get("assets") or payload.get("instruments") or payload.get("items") or []
    assert len(items) >= 5
    asset_classes = {item["asset_class"] for item in items}
    assert len(asset_classes) == 5


def test_dca_plan_fee_shield_triggered() -> None:
    client = _client()
    response = client.post(
        "/api/dca/plan",
        json={
            "weekly_eur": 25.0,
            "profile": "equilibrado",
            "mode": "rotation",
            "fixed_fee_eur": 1.0,
            "pct_fee": 0.002,
        },
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["fee_shield_triggered"] is True


def test_agents_briefing_returns_five_signals_and_action() -> None:
    client = _client()
    response = client.post(
        "/api/agents/briefing",
        json={
            "weekly_eur": 25.0,
            "profile": "equilibrado",
            "mode": "rotation",
            "fixed_fee_eur": 0.0,
            "pct_fee": 0.002,
            "live": False,
        },
    )
    assert response.status_code == 200
    payload = response.json()
    signals = payload.get("signals") or payload.get("specialist_signals") or []
    assert len(signals) == 5
    assert isinstance(payload.get("recommended_action"), str)
    assert payload["recommended_action"].strip() != ""


def test_terminal_ui_root_html() -> None:
    client = _client()
    response = client.get("/")
    assert response.status_code == 200
    assert "text/html" in response.headers.get("content-type", "")
    assert "MICRO-TERMINAL" in response.text


def test_coinbase_spread_endpoint() -> None:
    client = _client()
    response = client.get("/api/coinbase/spread?live=false&order_eur=25.0")
    assert response.status_code == 200
    payload = response.json()
    assert len(payload["tickers"]) == 3
    assert payload["comparison"]["order_eur"] == 25.0
    assert payload["comparison"]["annual_savings_eur"] > 90.0


def test_tradingview_signals_and_webhooks_endpoints(tmp_path: Path) -> None:
    client = _client(tmp_path)

    post_resp = client.post(
        "/api/webhooks/tradingview",
        json={
            "symbol": "BTC/EUR",
            "action": "BUY",
            "price": 88450.0,
            "strategy_name": "zscore-dca",
            "timeframe": "1D",
            "note": "Z-Score <= -1.35",
        },
    )
    assert post_resp.status_code == 200
    saved = post_resp.json()
    assert saved["symbol"] == "BTC/EUR"
    assert saved["id"] == 1

    list_resp = client.get("/api/webhooks/tradingview")
    assert list_resp.status_code == 200
    assert len(list_resp.json()) == 1

    sig_resp = client.get("/api/tradingview/signals")
    assert sig_resp.status_code == 200
    sig_data = sig_resp.json()
    assert len(sig_data["summaries"]) >= 5
    assert len(sig_data["recent_alerts"]) == 1


def test_quant_lab_endpoint() -> None:
    client = _client()
    response = client.post(
        "/api/quant/lab",
        json={
            "weekly_eur": 25.0,
            "years": 25,
            "annual_step_up_pct": 15.0,
            "risk_aversion": 0.5,
            "k_assets": 3,
        },
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["monte_carlo"]["p90_eur"] > payload["monte_carlo"]["p50_eur"]
    assert payload["kelly_barbell"]["core_eur"] + payload["kelly_barbell"]["satellite_eur"] == 25.0
    assert payload["qubo_portfolio"]["matched_exact_optimum"] is True
    assert len(payload["qubo_portfolio"]["selected_classes"]) == 3


def test_academy_lessons_endpoint() -> None:
    client = _client()
    response = client.get("/api/academy/lessons")
    assert response.status_code == 200
    payload = response.json()
    assert len(payload["lessons"]) == 4
    assert len(payload["real_estate_glossary"]) >= 5


def test_portfolio_crud_csv_and_dca_integration(tmp_path: Path) -> None:
    client = _client(tmp_path)

    # Registrar 100 EUR en equities (VWCE.DE) para forzar rotación hacia otro bloque
    post_resp = client.post(
        "/api/portfolio/trades",
        json={
            "symbol": "VWCE.DE",
            "asset_class": "equities",
            "amount_eur": 100.0,
            "price_eur": 125.0,
            "fee_eur": 0.2,
            "broker": "Trade Republic",
            "notes": "Compra inicial",
        },
    )
    assert post_resp.status_code == 200
    trade = post_resp.json()
    assert trade["id"] == 1
    assert trade["units"] > 0

    summary_resp = client.get("/api/portfolio")
    assert summary_resp.status_code == 200
    summary = summary_resp.json()
    assert summary["trades_count"] == 1
    assert summary["holdings_by_class"]["equities"] > 0

    # El plan DCA leyendo la cartera real NO debe elegir equities (ya está al 100%)
    dca_resp = client.post(
        "/api/dca/plan",
        json={
            "weekly_eur": 25.0,
            "profile": "equilibrado",
            "mode": "rotation",
            "use_portfolio_holdings": True,
        },
    )
    assert dca_resp.status_code == 200
    assert dca_resp.json()["allocations"][0]["asset_class"] != "equities"

    csv_resp = client.get("/api/portfolio/export.csv")
    assert csv_resp.status_code == 200
    assert "VWCE.DE" in csv_resp.text

    del_resp = client.delete(f"/api/portfolio/trades/{trade['id']}")
    assert del_resp.status_code == 200
    assert del_resp.json()["deleted"] is True


def test_quant_backtest_endpoint() -> None:
    client = _client()
    response = client.post(
        "/api/quant/backtest",
        json={
            "asset": "BTC/EUR",
            "weekly_eur": 25.0,
            "weeks": 156,
            "fixed_fee_eur": 0.0,
            "pct_fee": 0.002,
        },
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["asset"] == "BTC/EUR"
    assert payload["standard"]["total_contributed_eur"] == 3900.0
    assert payload["quant_zscore"]["total_contributed_eur"] == 3900.0
    assert len(payload["equity_curve"]) == 156
