"""Pruebas unitarias para velas históricas SQLite, backtest con historia real y señales TV."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from micro_terminal.connectors.history import (
    HistoricalCandle,
    HistoricalCandlesConnector,
    HistoricalSeries,
    SQLiteCandleStore,
)
from micro_terminal.integrations.tradingview import (
    build_default_tv_signals,
    default_demo_series,
)
from micro_terminal.quant.backtest import (
    generate_weekly_price_series,
    run_dca_backtest,
    run_dca_backtest_with_history,
)


def _make_weekly_timestamps(count: int, start: date = date(2025, 1, 3)) -> list[int]:
    return [
        int(datetime.combine(start + timedelta(weeks=i), datetime.min.time(), tzinfo=UTC).timestamp())
        for i in range(count)
    ]


def _make_daily_timestamps(count: int, start: date = date(2025, 11, 1)) -> list[int]:
    return [
        int(datetime.combine(start + timedelta(days=i), datetime.min.time(), tzinfo=UTC).timestamp())
        for i in range(count)
    ]


def test_offline_deterministic_1d_and_1wk() -> None:
    connector = HistoricalCandlesConnector()

    # 1d para símbolo núcleo: coincide con default_demo_series y termina en 2026-01-30
    daily_btc = asyncio.run(connector.fetch_series("BTC/EUR", interval="1d", limit=30, live=False))
    assert isinstance(daily_btc, HistoricalSeries)
    assert daily_btc.is_live is False
    assert daily_btc.source == "deterministic-fallback"
    assert daily_btc.interval == "1d"
    assert len(daily_btc.candles) == 30
    assert daily_btc.candles[-1].date == "2026-01-30"
    assert daily_btc.closes() == default_demo_series()["BTC/EUR"]

    # Respeta limit menor y mayor que 30
    daily_btc_10 = asyncio.run(connector.fetch_series("btc/eur", interval="1d", limit=10, live=False))
    assert daily_btc_10.symbol == "BTC/EUR"
    assert len(daily_btc_10.candles) == 10
    assert daily_btc_10.closes() == default_demo_series()["BTC/EUR"][-10:]
    assert daily_btc_10.candles[-1].date == "2026-01-30"

    daily_btc_45 = asyncio.run(connector.fetch_series("BTC/EUR", interval="1d", limit=45, live=False))
    assert len(daily_btc_45.candles) == 45
    assert daily_btc_45.closes()[-30:] == default_demo_series()["BTC/EUR"]
    assert [c.date for c in daily_btc_45.candles] == sorted(c.date for c in daily_btc_45.candles)

    # 1d para símbolo fuera de los 5 núcleo: determinista y > 0
    daily_o_a = asyncio.run(connector.fetch_series("O", interval="1d", limit=25, live=False))
    daily_o_b = asyncio.run(connector.fetch_series("O", interval="1d", limit=25, live=False))
    assert daily_o_a == daily_o_b
    assert len(daily_o_a.candles) == 25
    assert daily_o_a.candles[-1].date == "2026-01-30"
    assert all(p > 0.0 for p in daily_o_a.closes())

    # 1wk: usa generate_weekly_price_series(seed=42) y fechas semanales terminando en 2026-01-30
    weekly_vwce = asyncio.run(connector.fetch_series("VWCE.DE", interval="1wk", limit=52, live=False))
    assert weekly_vwce.is_live is False
    assert weekly_vwce.source == "deterministic-fallback"
    assert weekly_vwce.interval == "1wk"
    assert len(weekly_vwce.candles) == 52
    assert weekly_vwce.candles[-1].date == "2026-01-30"
    assert weekly_vwce.candles[-2].date == "2026-01-23"
    assert weekly_vwce.closes() == generate_weekly_price_series(asset="VWCE.DE", weeks=52, seed=42)


def test_sqlite_candle_store_ttl_and_stale_fallback(tmp_path: Path) -> None:
    db_path = tmp_path / "candles.db"
    store = SQLiteCandleStore(db_path, ttl_sec=3600)

    candles = [
        HistoricalCandle(date=(date(2025, 6, 1) + timedelta(weeks=i)).isoformat(), close_eur=100.0 + i)
        for i in range(30)
    ]
    # Guardar desordenado debe devolverse ordenado cronológicamente
    store.save_series("vwce.de", "1wk", list(reversed(candles)), source="yahoo-chart-live")

    # min_points demasiado alto -> None
    assert store.get_series("VWCE.DE", "1wk", min_points=35) is None

    fresh = store.get_series("VWCE.DE", "1wk", min_points=24)
    assert fresh is not None
    assert fresh.symbol == "VWCE.DE"
    assert fresh.is_live is True
    assert fresh.source == "yahoo-chart-live"
    assert len(fresh.candles) == 30
    assert fresh.closes() == [100.0 + i for i in range(30)]

    # Hit de caché fresca en conector: no debe tocar la red
    called = False

    def fail_if_called(request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(500, text="error")

    connector = HistoricalCandlesConnector(store=store, transport=httpx.MockTransport(fail_if_called))
    cached_res = asyncio.run(connector.fetch_series("VWCE.DE", interval="1wk", limit=26, live=True))
    assert called is False
    assert cached_res.is_live is True
    assert cached_res.source == "yahoo-chart-live"
    assert len(cached_res.candles) == 26
    assert cached_res.closes() == [104.0 + i for i in range(26)]

    # Expirar manualmente en SQLite
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("UPDATE historical_candles SET updated_at = updated_at - 10000")
        conn.commit()
    finally:
        conn.close()

    assert store.get_series("VWCE.DE", "1wk", min_points=24, ignore_ttl=False) is None
    stale_direct = store.get_series("VWCE.DE", "1wk", min_points=24, ignore_ttl=True)
    assert stale_direct is not None
    assert stale_direct.is_live is False

    # Ante fallo de red con caché expirada -> recupera sqlite-stale-cache con is_live=False
    stale_res = asyncio.run(connector.fetch_series("VWCE.DE", interval="1wk", limit=25, live=True))
    assert called is True
    assert stale_res.is_live is False
    assert stale_res.source == "sqlite-stale-cache"
    assert len(stale_res.candles) == 25
    assert stale_res.closes() == [105.0 + i for i in range(25)]

    # Si tampoco hay suficientes puntos en stale -> fallback determinista
    fallback_res = asyncio.run(connector.fetch_series("ASML.AS", interval="1wk", limit=25, live=True))
    assert fallback_res.is_live is False
    assert fallback_res.source == "deterministic-fallback"
    assert len(fallback_res.candles) == 25


def test_coinbase_candles_parsing_and_weekly_aggregation(tmp_path: Path) -> None:
    daily_ts = _make_daily_timestamps(42, start=date(2025, 11, 3))  # 6 semanas exactas (lunes..domingo)
    # Coinbase devuelve [time, low, high, open, close, volume] en orden descendente
    descending_payload = [
        [ts, 80000.0 + idx, 82000.0 + idx, 80500.0 + idx, 81000.0 + idx * 10.0, 120.5]
        for idx, ts in reversed(list(enumerate(daily_ts)))
    ]
    # Insertar fila corrupta para validar tolerancia
    descending_payload.append(["bad-ts", 0, 0, 0, -5])

    def handler(request: httpx.Request) -> httpx.Response:
        if "api.exchange.coinbase.com/products/BTC-EUR/candles" in str(request.url):
            return httpx.Response(200, text=json.dumps(descending_payload))
        return httpx.Response(503, text="yahoo unavailable")

    store = SQLiteCandleStore(tmp_path / "cb.db")
    connector = HistoricalCandlesConnector(store=store, transport=httpx.MockTransport(handler))

    # 1d debe venir ordenado ascendentemente
    daily = asyncio.run(connector.fetch_series("BTC/EUR", interval="1d", limit=30, live=True))
    assert daily.is_live is True
    assert daily.source == "coinbase-candles"
    assert len(daily.candles) == 30
    assert [c.date for c in daily.candles] == sorted(c.date for c in daily.candles)
    assert daily.closes()[0] == pytest.approx(81000.0 + 12 * 10.0)
    assert daily.closes()[-1] == pytest.approx(81000.0 + 41 * 10.0)

    # 1wk corto (<= 40 semanas): agrega velas diarias de Coinbase por semana
    weekly_short = asyncio.run(
        connector.fetch_series("BTC/EUR", interval="1wk", limit=10, live=True, force_refresh=True)
    )
    assert weekly_short.is_live is True
    assert weekly_short.source == "coinbase-candles-weekly"
    assert len(weekly_short.candles) == 6
    assert weekly_short.closes()[-1] == pytest.approx(81000.0 + 41 * 10.0)

    # 1wk largo (> 40 semanas): intenta Yahoo primero y ante fallo cae a agregación semanal Coinbase
    weekly_long = asyncio.run(
        connector.fetch_series("BTC/EUR", interval="1wk", limit=60, live=True, force_refresh=True)
    )
    assert weekly_long.is_live is True
    assert weekly_long.source == "coinbase-candles-weekly"
    assert len(weekly_long.candles) == 6


def test_yahoo_chart_currency_conversions_and_fx(tmp_path: Path) -> None:
    weekly_ts = _make_weekly_timestamps(5)

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/chart/O?" in url:
            payload = {
                "chart": {
                    "result": [
                        {
                            "meta": {"currency": "USD", "symbol": "O"},
                            "timestamp": weekly_ts,
                            "indicators": {"quote": [{"close": [55.0, None, 60.5, 66.0, 71.5]}]},
                        }
                    ]
                }
            }
            return httpx.Response(200, text=json.dumps(payload))
        if "/chart/IWDP.L?" in url:
            payload = {
                "chart": {
                    "result": [
                        {
                            "meta": {"currency": "GBp", "symbol": "IWDP.L"},
                            "timestamp": weekly_ts,
                            "indicators": {"quote": [{"close": [2125.0, 2210.0, 2295.0, 2380.0, 2550.0]}]},
                        }
                    ]
                }
            }
            return httpx.Response(200, text=json.dumps(payload))
        if "/chart/EURUSD=X?" in url:
            payload = {
                "chart": {
                    "result": [
                        {
                            "meta": {"currency": "USD", "symbol": "EURUSD=X"},
                            "timestamp": weekly_ts,
                            "indicators": {"quote": [{"close": [1.08, 1.085, 1.09, 1.095, 1.10]}]},
                        }
                    ]
                }
            }
            return httpx.Response(200, text=json.dumps(payload))
        return httpx.Response(404, text="not found")

    rates = {"USD": 1.10, "GBP": 0.85}
    connector = HistoricalCandlesConnector(
        store=SQLiteCandleStore(tmp_path / "yh.db"),
        transport=httpx.MockTransport(handler),
    )

    # USD -> EUR (71.5 / 1.10 = 65.0), saltando None
    o_series = asyncio.run(connector.fetch_series("O", interval="1wk", limit=10, live=True, fx_rates=rates))
    assert o_series.is_live is True
    assert o_series.source == "yahoo-chart-live"
    assert len(o_series.candles) == 4
    assert o_series.closes()[0] == pytest.approx(50.0)
    assert o_series.closes()[-1] == pytest.approx(65.0)

    # GBp -> GBP -> EUR ((2550 / 100) / 0.85 = 30.0)
    iwdp_series = asyncio.run(
        connector.fetch_series("IWDP.L", interval="1wk", limit=10, live=True, fx_rates=rates)
    )
    assert iwdp_series.is_live is True
    assert iwdp_series.closes()[0] == pytest.approx(25.0)
    assert iwdp_series.closes()[-1] == pytest.approx(30.0)

    # FX (EUR/USD) NO se reconvierte a EUR
    fx_series = asyncio.run(
        connector.fetch_series("EUR/USD", interval="1wk", limit=10, live=True, fx_rates=rates)
    )
    assert fx_series.is_live is True
    assert fx_series.closes() == pytest.approx([1.08, 1.085, 1.09, 1.095, 1.10])


def test_stooq_csv_fallback_when_yahoo_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "query1.finance.yahoo.com" in url:
            return httpx.Response(502, text="bad gateway")
        if "stooq.com/q/d/l/?s=msft.us&i=w" in url:
            csv_body = (
                "Date,Open,High,Low,Close,Volume\n"
                "2026-01-09,430.0,445.0,425.0,440.0,1000\n"
                "2026-01-16,440.0,450.0,435.0,445.5,1200\n"
                "2026-01-23,445.5,455.0,442.0,451.0,1100\n"
            )
            return httpx.Response(200, text=csv_body)
        if "stooq.com/q/d/l/?s=eurusd&i=d" in url:
            csv_body = (
                "Date,Open,High,Low,Close\n"
                "2026-01-29,1.0840,1.0880,1.0830,1.0860\n"
                "2026-01-30,1.0860,1.0900,1.0850,1.0890\n"
            )
            return httpx.Response(200, text=csv_body)
        return httpx.Response(200, text="No data")

    # Probamos también monkeypatch sobre httpx.AsyncClient sin pasar transport al constructor
    real_async_client = httpx.AsyncClient
    mock_transport = httpx.MockTransport(handler)
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda *args, **kwargs: real_async_client(*args, transport=mock_transport, **kwargs),
    )

    connector = HistoricalCandlesConnector(store=SQLiteCandleStore(tmp_path / "stooq.db"))
    msft = asyncio.run(
        connector.fetch_series("MSFT", interval="1wk", limit=10, live=True, fx_rates={"USD": 1.10})
    )
    assert msft.is_live is True
    assert msft.source == "stooq-csv"
    assert msft.closes() == pytest.approx([400.0, 405.0, 410.0])

    eurusd = asyncio.run(
        connector.fetch_series("EUR/USD", interval="1d", limit=10, live=True, fx_rates={"USD": 1.10})
    )
    assert eurusd.is_live is True
    assert eurusd.source == "stooq-csv"
    assert eurusd.closes() == pytest.approx([1.086, 1.089])


def test_run_dca_backtest_with_history(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # 1. live=False -> sintético GBM
    offline = asyncio.run(run_dca_backtest_with_history(asset="BTC/EUR", weeks=52, live=False))
    expected_sync = run_dca_backtest(asset="BTC/EUR", weeks=52)
    assert offline == expected_sync
    assert offline.price_source == "synthetic-gbm"
    assert offline.is_live_history is False

    # 2. live=True con >= 24 velas reales desde caché/Yahoo
    db_enough = tmp_path / "enough.db"
    weekly_ts = _make_weekly_timestamps(30)
    prices_30 = [100.0 + (i % 7) * 4.0 for i in range(30)]

    def handler_enough(request: httpx.Request) -> httpx.Response:
        if "/chart/VWCE.DE?" in str(request.url):
            payload = {
                "chart": {
                    "result": [
                        {
                            "meta": {"currency": "EUR", "symbol": "VWCE.DE"},
                            "timestamp": weekly_ts,
                            "indicators": {"quote": [{"close": prices_30}]},
                        }
                    ]
                }
            }
            return httpx.Response(200, text=json.dumps(payload))
        return httpx.Response(404, text="not found")

    real_async_client = httpx.AsyncClient
    transport_enough = httpx.MockTransport(handler_enough)
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda *args, **kwargs: real_async_client(*args, transport=transport_enough, **kwargs),
    )

    res_live = asyncio.run(
        run_dca_backtest_with_history(
            asset="VWCE.DE",
            weekly_eur=25.0,
            weeks=104,
            live=True,
            candles_db_path=db_enough,
        )
    )
    assert res_live.price_source == "yahoo-chart-live"
    assert res_live.is_live_history is True
    assert res_live.weeks == 30
    assert res_live.standard.total_contributed_eur == pytest.approx(25.0 * 30)
    assert res_live.quant_zscore.total_contributed_eur == pytest.approx(25.0 * 30)
    assert res_live.equity_curve[-1].asset_price_eur == pytest.approx(prices_30[-1])

    # 3. live=True con < 24 velas reales -> delega al motor sintético GBM
    db_short = tmp_path / "short.db"
    short_ts = _make_weekly_timestamps(12)
    short_prices = [110.0 + i for i in range(12)]

    def handler_short(request: httpx.Request) -> httpx.Response:
        if "/chart/O?" in str(request.url):
            payload = {
                "chart": {
                    "result": [
                        {
                            "meta": {"currency": "EUR", "symbol": "O"},
                            "timestamp": short_ts,
                            "indicators": {"quote": [{"close": short_prices}]},
                        }
                    ]
                }
            }
            return httpx.Response(200, text=json.dumps(payload))
        return httpx.Response(404, text="not found")

    transport_short = httpx.MockTransport(handler_short)
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda *args, **kwargs: real_async_client(*args, transport=transport_short, **kwargs),
    )

    res_short = asyncio.run(
        run_dca_backtest_with_history(
            asset="O",
            weekly_eur=25.0,
            weeks=52,
            live=True,
            candles_db_path=db_short,
        )
    )
    assert res_short.price_source == "synthetic-gbm"
    assert res_short.is_live_history is False
    assert res_short.weeks == 52


def test_build_default_tv_signals_with_series_overrides() -> None:
    # Serie fuertemente bajista para BTC/EUR (>= 15 puntos, clave en minúsculas)
    btc_dip = [90000.0 - i * 800.0 for i in range(25)]
    # Serie fuertemente alcista para MRL.MC (>= 15 puntos)
    mrl_rally = [10.0 + i * 0.4 for i in range(25)]
    # Serie insuficiente (< 15 puntos) para VWCE.DE -> debe ignorarse y usar demo
    vwce_short = [200.0] * 10

    signals = build_default_tv_signals(
        price_overrides={"XEON.DE": 144.2},
        series_overrides={
            "btc/eur": btc_dip,
            "MRL.MC": mrl_rally,
            "VWCE.DE": vwce_short,
        },
    )
    by_sym = {s.symbol: s for s in signals}

    assert by_sym["BTC/EUR"].last_price == pytest.approx(btc_dip[-1])
    assert by_sym["BTC/EUR"].ema_trend == "BAJISTA"
    assert by_sym["BTC/EUR"].signal == "COMPRA_DCA"

    assert by_sym["MRL.MC"].last_price == pytest.approx(mrl_rally[-1])
    assert by_sym["MRL.MC"].ema_trend == "ALCISTA"
    assert by_sym["MRL.MC"].signal == "SOBRECOMPRA"

    # < 15 puntos ignorado -> conserva serie demo
    assert by_sym["VWCE.DE"].last_price == pytest.approx(default_demo_series()["VWCE.DE"][-1])

    # price_overrides sigue funcionando
    assert by_sym["XEON.DE"].last_price == pytest.approx(144.2)


def test_yahoo_default_fx_rates_gbx_gbp_and_stale_backtest(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    weekly_ts = _make_weekly_timestamps(3)

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/chart/CSPX.L?" in url:
            payload = {
                "chart": {
                    "result": [
                        {
                            "meta": {"currency": "GBX", "symbol": "CSPX.L"},
                            "timestamp": weekly_ts,
                            "indicators": {"quote": [{"close": [8550.0, 8550.0, 8550.0]}]},
                        }
                    ]
                }
            }
            return httpx.Response(200, text=json.dumps(payload))
        if "/chart/MSFT?" in url:
            payload = {
                "chart": {
                    "result": [
                        {
                            "meta": {"currency": "USD", "symbol": "MSFT"},
                            "timestamp": weekly_ts,
                            "indicators": {"quote": [{"close": [108.5, 217.0, 325.5]}]},
                        }
                    ]
                }
            }
            return httpx.Response(200, text=json.dumps(payload))
        return httpx.Response(503, text="down")

    db_path = tmp_path / "defaults_and_stale.db"
    connector = HistoricalCandlesConnector(
        store=SQLiteCandleStore(db_path),
        transport=httpx.MockTransport(handler),
    )

    # Defaults seguros: USD=1.085, GBP=0.855 -> 8550 GBX = 85.5 GBP = 100.0 EUR
    cspx = asyncio.run(connector.fetch_series("CSPX.L", interval="1wk", limit=5, live=True))
    assert cspx.is_live is True
    assert cspx.closes() == pytest.approx([100.0, 100.0, 100.0])

    msft = asyncio.run(connector.fetch_series("MSFT", interval="1wk", limit=5, live=True))
    assert msft.is_live is True
    assert msft.closes() == pytest.approx([100.0, 200.0, 300.0])

    # Verificar tabla SQLite historical_candles y usarla como sqlite-stale-cache en backtest
    stale_store = SQLiteCandleStore(db_path, ttl_sec=3600)
    stale_prices = [50.0 + (i % 6) * 2.5 for i in range(28)]
    stale_candles = [
        HistoricalCandle(date=(date(2025, 4, 4) + timedelta(weeks=i)).isoformat(), close_eur=p)
        for i, p in enumerate(stale_prices)
    ]
    stale_store.save_series("ASML.AS", "1wk", stale_candles, source="yahoo-chart-live")

    conn = sqlite3.connect(str(db_path))
    try:
        cols = [row[1] for row in conn.execute("PRAGMA table_info(historical_candles)").fetchall()]
        assert cols == ["symbol", "interval", "ts_date", "close_eur", "source", "updated_at"]
        conn.execute("UPDATE historical_candles SET updated_at = updated_at - 99999 WHERE symbol = 'ASML.AS'")
        conn.commit()
    finally:
        conn.close()

    real_async_client = httpx.AsyncClient
    fail_transport = httpx.MockTransport(lambda req: httpx.Response(503, text="offline"))
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda *args, **kwargs: real_async_client(*args, transport=fail_transport, **kwargs),
    )

    res_stale = asyncio.run(
        run_dca_backtest_with_history(
            asset="ASML.AS",
            weekly_eur=25.0,
            weeks=52,
            live=True,
            candles_db_path=db_path,
        )
    )
    assert res_stale.price_source == "sqlite-stale-cache"
    assert res_stale.is_live_history is False
    assert res_stale.weeks == 28
    assert res_stale.equity_curve[-1].asset_price_eur == pytest.approx(stale_prices[-1])
