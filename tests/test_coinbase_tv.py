"""Tests unitarios para CoinbaseConnector, comparador de tarifas e integración TradingView."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx

from micro_terminal.connectors.coinbase import (
    CoinbaseConnector,
    compare_coinbase_execution,
)
from micro_terminal.integrations.tradingview import (
    TradingViewAlert,
    TradingViewWebhookStore,
    build_default_tv_signals,
    build_tv_technical_summary,
    compute_bollinger_zscore,
    compute_ema,
    compute_rsi,
)


def test_compare_coinbase_execution_25_eur() -> None:
    cmp = compare_coinbase_execution(25.0)
    assert cmp.order_eur == 25.0
    assert cmp.simple_fee_eur == 1.99
    assert cmp.advanced_limit_fee_eur == 0.10
    assert cmp.annual_savings_eur > 90.0
    assert cmp.annual_savings_eur == 98.28
    assert "Advanced" in cmp.recommendation


def test_coinbase_connector_offline_fallback() -> None:
    connector = CoinbaseConnector()
    tickers = asyncio.run(connector.fetch_tickers(live=False))
    assert len(tickers) == 3
    assert [t.product_id for t in tickers] == ["BTC-EUR", "ETH-EUR", "SOL-EUR"]
    assert all(not t.is_live for t in tickers)
    assert all(t.source == "coinbase-exchange-fallback" for t in tickers)
    assert all(t.spread_bps > 0 for t in tickers)

    report = asyncio.run(connector.fetch_spread_report(live=False, order_eur=25.0))
    assert len(report.tickers) == 3
    assert report.comparison.annual_savings_eur > 90.0


def test_coinbase_connector_live_with_mock_transport() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/BTC-EUR/ticker"):
            payload = {
                "price": "90000.00",
                "bid": "89991.00",
                "ask": "90009.00",
                "volume": "2150.5",
            }
            return httpx.Response(200, text=json.dumps(payload))
        return httpx.Response(503, text="unavailable")

    transport = httpx.MockTransport(handler)
    connector = CoinbaseConnector(transport=transport)
    tickers = asyncio.run(
        connector.fetch_tickers(live=True, products=("BTC-EUR", "ETH-EUR"))
    )

    assert len(tickers) == 2
    btc, eth = tickers[0], tickers[1]
    assert btc.product_id == "BTC-EUR"
    assert btc.is_live is True
    assert btc.source == "coinbase-exchange-live"
    assert btc.spread_bps == 2.0  # ((90009 - 89991) / 90000) * 10000

    assert eth.product_id == "ETH-EUR"
    assert eth.is_live is False
    assert eth.source == "coinbase-exchange-fallback"


def test_compute_ema() -> None:
    constant = [100.0] * 30
    assert compute_ema(constant, period=12) == 100.0

    uptrend = [float(10 + i) for i in range(30)]
    ema12 = compute_ema(uptrend, period=12)
    ema26 = compute_ema(uptrend, period=26)
    assert ema12 > ema26
    assert 10.0 < ema12 < 39.0


def test_compute_rsi_overbought_and_oversold() -> None:
    rising = [100.0 + i * 1.5 for i in range(30)]
    falling = [150.0 - i * 1.5 for i in range(30)]
    flat = [50.0] * 20

    rsi_up = compute_rsi(rising, period=14)
    rsi_down = compute_rsi(falling, period=14)
    rsi_flat = compute_rsi(flat, period=14)

    assert 70.0 <= rsi_up <= 100.0
    assert 0.0 <= rsi_down <= 30.0
    assert rsi_flat == 50.0


def test_compute_bollinger_zscore() -> None:
    flat = [10.0] * 25
    assert compute_bollinger_zscore(flat, period=20) == 0.0

    spike_up = [10.0] * 19 + [15.0]
    spike_down = [10.0] * 19 + [5.0]
    assert compute_bollinger_zscore(spike_up, period=20) > 2.0
    assert compute_bollinger_zscore(spike_down, period=20) < -2.0


def test_build_tv_technical_summary_and_urls() -> None:
    rising = [100.0 + i * 2.0 for i in range(30)]
    summary_btc = build_tv_technical_summary("BTC/EUR", rising)
    assert summary_btc.tradingview_url == "https://www.tradingview.com/chart/?symbol=COINBASE:BTCEUR"
    assert summary_btc.ema_trend == "ALCISTA"
    assert summary_btc.signal == "SOBRECOMPRA"

    summary_vwce = build_tv_technical_summary("VWCE.DE", rising)
    assert summary_vwce.tradingview_url == "https://www.tradingview.com/chart/?symbol=XETR:VWCE"

    summary_mrl = build_tv_technical_summary("MRL.MC", [12.0 - i * 0.1 for i in range(30)])
    assert summary_mrl.tradingview_url == "https://www.tradingview.com/chart/?symbol=BME:MRL"
    assert summary_mrl.signal == "COMPRA_DCA"

    summary_fx = build_tv_technical_summary("EUR/USD", [1.08 + i * 0.0001 for i in range(30)])
    assert summary_fx.tradingview_url == "https://www.tradingview.com/chart/?symbol=FX:EURUSD"

    defaults = build_default_tv_signals()
    assert len(defaults) == 5
    assert [s.symbol for s in defaults] == ["BTC/EUR", "VWCE.DE", "MRL.MC", "EUR/USD", "XEON.DE"]


def test_tradingview_webhook_store(tmp_path: Path) -> None:
    db_file = tmp_path / "tv_alerts.db"
    store = TradingViewWebhookStore(db_file)

    first = store.save_alert(
        TradingViewAlert(
            symbol="BTC/EUR",
            action="BUY",
            price=88100.0,
            strategy_name="dca-pullback",
            timeframe="1D",
            note="RSI bajo 40",
        )
    )
    second = store.save_alert(
        TradingViewAlert(
            symbol="VWCE.DE",
            action="ALERT",
            price=134.2,
            note="Cierre diario",
        )
    )

    assert first.id == 1
    assert second.id == 2
    assert first.received_at != ""

    recent = store.list_recent(limit=10)
    assert len(recent) == 2
    assert recent[0].symbol == "VWCE.DE"
    assert recent[1].symbol == "BTC/EUR"

    limited = store.list_recent(limit=1)
    assert len(limited) == 1
    assert limited[0].id == 2
