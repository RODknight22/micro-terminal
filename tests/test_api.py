"""Tests de integración para la API FastAPI y la terminal web de micro-terminal."""

from __future__ import annotations

from fastapi.testclient import TestClient

from micro_terminal.api import create_app


def _client() -> TestClient:
    return TestClient(create_app())


def test_health_endpoint() -> None:
    client = _client()
    response = client.get("/api/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["default_weekly_eur"] == 25.0
    assert "provider_mode" in payload
    assert "version" in payload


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
