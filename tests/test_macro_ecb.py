"""Tests unitarios para MacroConnector (BCE SDMX JSON + FRED opcional + caché SQLite)."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path
from typing import Any

import httpx
import pytest

from micro_terminal.connectors.base import SQLiteQuoteCache
from micro_terminal.connectors.macro import (
    ECB_DFR_URL,
    ECB_EURIBOR_12M_URL,
    ECB_HICP_URL,
    FALLBACK_SOURCE,
    FRED_OBS_URL,
    MacroConnector,
    MacroSnapshot,
)


def _sdmx_payload(observations: dict[str, list[float | None]], periods: list[str] | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "dataSets": [
            {
                "series": {
                    "0:0:0:0:0:0": {
                        "observations": observations,
                    }
                }
            }
        ]
    }
    if periods is not None:
        payload["structure"] = {
            "dimensions": {
                "observation": [
                    {
                        "id": "TIME_PERIOD",
                        "values": [{"id": p, "name": p} for p in periods],
                    }
                ]
            }
        }
    return payload


def test_macro_offline_fallback_deterministic() -> None:
    connector = MacroConnector(fred_api_key="IGNORED_WHEN_OFFLINE")
    snap_a = asyncio.run(connector.fetch_macro(live=False))
    snap_b = asyncio.run(connector.fetch_macro(live=False))

    assert isinstance(snap_a, MacroSnapshot)
    assert snap_a == snap_b
    assert snap_a.hicp_yoy_pct == 2.20
    assert snap_a.ecb_deposit_rate_pct == 3.00
    assert snap_a.euribor_12m_pct == 2.55
    assert snap_a.real_deposit_rate_pct == 0.80
    assert snap_a.fed_funds_pct is None
    assert snap_a.is_live is False
    assert snap_a.fetched_at != ""
    assert "positivo" in snap_a.regime_es.lower()

    by_code = {ind.code: ind for ind in snap_a.indicators}
    assert {"HICP_YOY", "ECB_DFR", "EURIBOR_12M", "REAL_DEPOSIT_RATE"}.issubset(by_code.keys())
    assert "FED_FUNDS" not in by_code
    assert all(ind.source == FALLBACK_SOURCE for ind in snap_a.indicators)
    assert all(ind.is_live is False for ind in snap_a.indicators)
    assert all(ind.unit == "%" for ind in snap_a.indicators)


def test_macro_ecb_sdmx_live_parsing_regimes_and_sqlite_cache(tmp_path: Path) -> None:
    calls: list[str] = []
    accept_headers: list[str] = []
    scenario = {"hicp": 2.15, "dfr": 2.90, "euribor": 2.42}

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        calls.append(url)
        accept_headers.append(request.headers.get("accept", ""))

        if url == ECB_HICP_URL:
            # Multi-observación con clave > "9" y último nulo para validar orden cronológico robusto
            obs = {str(i): [1.80 + i * 0.02] for i in range(10)}
            obs["10"] = [scenario["hicp"]]
            obs["11"] = [None]
            periods = [f"2024-{i + 1:02d}" for i in range(12)]
            return httpx.Response(200, json=_sdmx_payload(obs, periods=periods))

        if url == ECB_DFR_URL:
            return httpx.Response(200, json=_sdmx_payload({"0": [3.50], "1": [scenario["dfr"]]}))

        if url == ECB_EURIBOR_12M_URL:
            return httpx.Response(200, json=_sdmx_payload({"0": [scenario["euribor"]]}))

        return httpx.Response(404, text="not found")

    cache = SQLiteQuoteCache(tmp_path / "macro_cache.db", ttl_sec=300)
    connector = MacroConnector(cache=cache, transport=httpx.MockTransport(handler))

    # 1. Primera llamada live=True: pega a las 3 URLs del BCE con cabecera SDMX JSON
    snap1 = asyncio.run(connector.fetch_macro(live=True))
    assert len(calls) == 3
    assert all(h == "application/vnd.sdmx.data+json;version=1.0.0-wd" for h in accept_headers)
    assert snap1.is_live is True
    assert snap1.hicp_yoy_pct == 2.15
    assert snap1.ecb_deposit_rate_pct == 2.90
    assert snap1.euribor_12m_pct == 2.42
    assert snap1.real_deposit_rate_pct == 0.75
    assert snap1.fed_funds_pct is None
    assert "positivo" in snap1.regime_es.lower()

    # 2. Segunda llamada live=True: debe servir desde caché SQLite sin llamar a red
    snap2 = asyncio.run(connector.fetch_macro(live=True))
    assert len(calls) == 3
    assert snap2 == snap1

    # 3. force_refresh=True debe ignorar caché y probar régimen neutral (-0.2 .. 0.5)
    scenario.update({"hicp": 2.40, "dfr": 2.50, "euribor": 2.30})
    snap3 = asyncio.run(connector.fetch_macro(live=True, force_refresh=True))
    assert len(calls) == 6
    assert snap3.real_deposit_rate_pct == 0.10
    assert "neutral" in snap3.regime_es.lower()

    # 4. force_refresh=True con tipo real negativo (< -0.2)
    scenario.update({"hicp": 3.10, "dfr": 2.25, "euribor": 2.15})
    snap4 = asyncio.run(connector.fetch_macro(live=True, force_refresh=True))
    assert len(calls) == 9
    assert snap4.real_deposit_rate_pct == -0.85
    assert "negativo" in snap4.regime_es.lower()


def test_macro_monkeypatch_async_client_without_fred_key() -> None:
    requested_urls: list[str] = []

    class FakeResponse:
        def __init__(self, payload: dict[str, Any]) -> None:
            self._payload = payload

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return self._payload

    class FakeAsyncClient:
        def __init__(self, timeout: float = 2.5) -> None:
            assert timeout == 2.5

        async def __aenter__(self) -> FakeAsyncClient:
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def get(self, url: str, **kwargs: Any) -> FakeResponse:
            requested_urls.append(url)
            if url == ECB_HICP_URL:
                return FakeResponse(_sdmx_payload({"0": [2.05]}))
            if url == ECB_DFR_URL:
                return FakeResponse(_sdmx_payload({"0": [2.75]}))
            if url == ECB_EURIBOR_12M_URL:
                return FakeResponse(_sdmx_payload({"0": [2.48]}))
            raise AssertionError(f"URL inesperada: {url}")

    mp = pytest.MonkeyPatch()
    mp.setattr("micro_terminal.connectors.macro.httpx.AsyncClient", FakeAsyncClient)
    try:
        connector = MacroConnector(fred_api_key="   ")
        snap = asyncio.run(connector.fetch_macro(live=True))
    finally:
        mp.undo()

    assert set(requested_urls) == {ECB_HICP_URL, ECB_DFR_URL, ECB_EURIBOR_12M_URL}
    assert snap.is_live is True
    assert snap.fed_funds_pct is None
    assert snap.real_deposit_rate_pct == 0.70


def test_macro_fred_optional_and_no_secret_leak(tmp_path: Path) -> None:
    secret_key = "SUPER_SECRET_FRED_KEY_12345"
    seen_fred_params: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url_no_query = f"{request.url.scheme}://{request.url.host}{request.url.path}"
        if str(request.url) == ECB_HICP_URL:
            return httpx.Response(200, json=_sdmx_payload({"0": [2.10]}))
        if str(request.url) == ECB_DFR_URL:
            return httpx.Response(200, json=_sdmx_payload({"0": [2.75]}))
        if str(request.url) == ECB_EURIBOR_12M_URL:
            return httpx.Response(200, json=_sdmx_payload({"0": [2.40]}))
        if url_no_query == FRED_OBS_URL:
            seen_fred_params.append(dict(request.url.params))
            return httpx.Response(
                200,
                json={
                    "observations": [
                        {"date": "2025-02-01", "value": "."},
                        {"date": "2025-01-01", "value": "4.33"},
                        {"date": "2024-12-01", "value": "4.48"},
                    ]
                },
            )
        return httpx.Response(404, text="not found")

    db_path = tmp_path / "macro_fred_cache.db"
    cache = SQLiteQuoteCache(db_path, ttl_sec=300)
    transport = httpx.MockTransport(handler)

    # Primero sin clave FRED: cachea snapshot sin Fed Funds
    no_key_conn = MacroConnector(cache=cache, fred_api_key=None, transport=transport)
    snap_no_fred = asyncio.run(no_key_conn.fetch_macro(live=True))
    assert snap_no_fred.fed_funds_pct is None
    assert len(seen_fred_params) == 0

    # Luego con clave FRED usando la MISMA caché: la clave de caché diferenciada debe consultar FRED
    with_key_conn = MacroConnector(cache=cache, fred_api_key=secret_key, transport=transport)
    snap_with_fred = asyncio.run(with_key_conn.fetch_macro(live=True))

    assert len(seen_fred_params) == 1
    assert seen_fred_params[0] == {
        "series_id": "FEDFUNDS",
        "api_key": secret_key,
        "file_type": "json",
        "sort_order": "desc",
        "limit": "1",
    }
    assert snap_with_fred.is_live is True
    assert snap_with_fred.fed_funds_pct == 4.33

    by_code = {ind.code: ind for ind in snap_with_fred.indicators}
    assert "FED_FUNDS" in by_code
    assert by_code["FED_FUNDS"].value_pct == 4.33
    assert by_code["FED_FUNDS"].source == "fred-api-live"
    assert by_code["FED_FUNDS"].is_live is True

    # Seguridad: ni el JSON retornado ni la base de datos SQLite deben contener la clave ni 'api_key'
    serialized = snap_with_fred.model_dump_json()
    assert secret_key not in serialized
    assert "api_key" not in serialized

    conn = sqlite3.connect(str(db_path))
    try:
        rows = conn.execute("SELECT key, payload FROM quote_cache").fetchall()
    finally:
        conn.close()
    assert len(rows) == 2
    for key, payload in rows:
        assert secret_key not in key
        assert secret_key not in payload
        assert "api_key" not in payload


def test_macro_graceful_degradation_on_partial_and_total_errors(tmp_path: Path) -> None:
    secret_key = "FRED_SECRET_DO_NOT_LEAK"

    # Caso 1: FRED falla con timeout/HTTP 500 y 1 serie BCE falla, pero 2 series BCE responden
    def partial_handler(request: httpx.Request) -> httpx.Response:
        url_no_query = f"{request.url.scheme}://{request.url.host}{request.url.path}"
        if str(request.url) == ECB_HICP_URL:
            return httpx.Response(200, json=_sdmx_payload({"0": [2.30]}))
        if str(request.url) == ECB_DFR_URL:
            return httpx.Response(503, text="ecb down")
        if str(request.url) == ECB_EURIBOR_12M_URL:
            return httpx.Response(200, json=_sdmx_payload({"0": [2.60]}))
        if url_no_query == FRED_OBS_URL:
            raise httpx.ReadTimeout("fred timeout", request=request)
        return httpx.Response(500, text="error")

    partial_conn = MacroConnector(
        fred_api_key=secret_key,
        transport=httpx.MockTransport(partial_handler),
    )
    partial_snap = asyncio.run(partial_conn.fetch_macro(live=True))
    assert partial_snap.is_live is True
    assert partial_snap.hicp_yoy_pct == 2.30
    assert partial_snap.ecb_deposit_rate_pct == 3.00  # fallback
    assert partial_snap.euribor_12m_pct == 2.60
    assert partial_snap.real_deposit_rate_pct == 0.70
    assert partial_snap.fed_funds_pct is None
    assert secret_key not in partial_snap.model_dump_json()

    # Caso 2: Error total de red/timeout en todos los endpoints -> degrada a fallback sin caché ni excepción
    def total_fail_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("network unreachable", request=request)

    cache = SQLiteQuoteCache(tmp_path / "fail_cache.db", ttl_sec=300)
    fail_conn = MacroConnector(
        cache=cache,
        fred_api_key=secret_key,
        transport=httpx.MockTransport(total_fail_handler),
    )
    fallback_snap = asyncio.run(fail_conn.fetch_macro(live=True))
    assert fallback_snap.is_live is False
    assert fallback_snap.hicp_yoy_pct == 2.20
    assert fallback_snap.ecb_deposit_rate_pct == 3.00
    assert fallback_snap.euribor_12m_pct == 2.55
    assert fallback_snap.real_deposit_rate_pct == 0.80
    assert fallback_snap.fed_funds_pct is None
    assert all(ind.source == FALLBACK_SOURCE and not ind.is_live for ind in fallback_snap.indicators)
    assert secret_key not in fallback_snap.model_dump_json()
    assert cache.get(fail_conn._cache_key()) is None
