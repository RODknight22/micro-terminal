"""Tests de integración v0.4.0 (Macro BCE, Fear & Greed, Velas SQLite, Swarm y UI)."""

from __future__ import annotations

import asyncio
import math
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from micro_terminal.agents.swarm import FixedIncomeAgent, _clamp_score, _to_float
from micro_terminal.api import create_app
from micro_terminal.config import Settings
from micro_terminal.quant.backtest import run_dca_backtest


def _client(tmp_path: Path, **overrides: object) -> TestClient:
    cfg = Settings(
        cache_db_path=tmp_path / "cache.db",
        webhooks_db_path=tmp_path / "webhooks.db",
        portfolio_db_path=tmp_path / "portfolio.db",
        alerts_db_path=tmp_path / "alerts.db",
        candles_db_path=tmp_path / "candles.db",
        **overrides,  # type: ignore[arg-type]
    )
    return TestClient(create_app(settings=cfg))


def test_macro_and_markets_integration_endpoints(tmp_path: Path) -> None:
    client = _client(tmp_path)

    macro_resp = client.get("/api/macro?live=false")
    assert macro_resp.status_code == 200
    macro_data = macro_resp.json()
    assert macro_data["macro"]["hicp_yoy_pct"] == 2.2
    assert macro_data["macro"]["ecb_deposit_rate_pct"] == 3.0
    assert macro_data["macro"]["euribor_12m_pct"] == 2.55
    assert macro_data["macro"]["real_deposit_rate_pct"] == 0.8
    assert macro_data["fear_greed"]["value"] == 48
    assert macro_data["fear_greed"]["dca_multiplier"] == 1.0

    mkt_resp = client.get("/api/markets?live=false")
    assert mkt_resp.status_code == 200
    mkt_data = mkt_resp.json()
    assert mkt_data["fear_greed"]["value"] == 48
    assert mkt_data["macro"]["hicp_yoy_pct"] == 2.2
    assert mkt_data["feed_status"]["sentiment"] == "fallback"
    assert mkt_data["feed_status"]["macro"] == "fallback"


def test_history_and_live_flag_backtest_endpoints(tmp_path: Path) -> None:
    client = _client(tmp_path)

    hist_resp = client.get("/api/history/BTC/EUR?interval=1wk&limit=30&live=false")
    assert hist_resp.status_code == 200
    hist_data = hist_resp.json()
    assert hist_data["symbol"] == "BTC/EUR"
    assert hist_data["interval"] == "1wk"
    assert hist_data["is_live"] is False
    assert len(hist_data["candles"]) == 30
    assert all(c["close_eur"] > 0 for c in hist_data["candles"])

    bad_hist = client.get("/api/history/%20%20%20")
    assert bad_hist.status_code == 400

    bt_resp = client.post(
        "/api/quant/backtest",
        json={"asset": "BTC/EUR", "weekly_eur": 25.0, "weeks": 52, "live": False},
    )
    assert bt_resp.status_code == 200
    bt_data = bt_resp.json()
    assert bt_data["price_source"] == "synthetic-gbm"
    assert bt_data["is_live_history"] is False

    with pytest.raises(ValueError):
        run_dca_backtest(prices=[100.0, float("nan"), 102.0], weeks=3)

    assert math.isfinite(bt_data["quant_zscore"]["sharpe_ratio"])


def test_fixed_income_agent_zero_yield_fix_and_macro_context() -> None:
    agent = FixedIncomeAgent()

    # Bug previo: yield_pct=0.0 hacía fallback a price_eur=100.0 ("0.0 or 100.0")
    snap_zero = SimpleNamespace(
        quotes=[
            SimpleNamespace(symbol="DE2Y", asset_class="bonds", price_eur=100.0, yield_pct=0.0),
            SimpleNamespace(symbol="DE10Y", asset_class="bonds", price_eur=100.0, yield_pct=0.0),
            SimpleNamespace(symbol="XEON.DE", asset_class="bonds", price_eur=144.0, yield_pct=2.0),
        ],
        macro=SimpleNamespace(hicp_yoy_pct=2.2, real_deposit_rate_pct=0.8),
    )
    y2, y10, slope, _ = agent._extract_curve_metrics(snap_zero, snap_zero.quotes)
    assert y2 == 0.0
    assert y10 == 0.0
    assert slope == 0.0

    prompt = agent.build_user_prompt(snap_zero)
    assert "HICP=2.20%" in prompt
    assert "TipoReal=+0.80%" in prompt
    assert len(prompt) < 600

    fb = agent.build_fallback(snap_zero)
    assert "HICP 2.20%" in fb["rationale"]

    # _clamp_score y _to_float toleran 'inf'/'nan' sin OverflowError
    assert _clamp_score("inf", 15) == 15
    assert _clamp_score(float("nan"), -5) == -5
    assert _to_float("inf") is None
    assert _to_float("nan") is None


def test_ui_v04_controls_present_in_html(tmp_path: Path) -> None:
    client = _client(tmp_path)
    html = client.get("/").text
    assert 'id="apiTokenBtn"' in html
    assert 'id="tokenModalBackdrop"' in html
    assert 'id="tokenModalInput"' in html
    assert 'id="executiveRibbon"' in html
    assert 'data-cmd="MACRO"' in html
    assert 'id="macroSentimentStrip"' in html
    assert 'id="btSourceBadge"' in html
    assert "X-API-Token" in html
    assert "safeExternalUrl" in html
