"""Conector macroeconómico Eurozona (BCE SDMX JSON) + Fed Funds opcional (FRED)."""

from __future__ import annotations

import asyncio
import hashlib
import math
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel

from micro_terminal.connectors.base import SQLiteQuoteCache

try:
    import httpx
except ImportError:  # pragma: no cover
    httpx = None  # type: ignore[assignment]

ECB_HICP_URL = (
    "https://data-api.ecb.europa.eu/service/data/ICP/"
    "M.U2.N.000000.4.ANR?lastNObservations=1&format=jsondata"
)
ECB_DFR_URL = (
    "https://data-api.ecb.europa.eu/service/data/FM/"
    "B.U2.EUR.4F.KR.DFR.LEV?lastNObservations=1&format=jsondata"
)
ECB_EURIBOR_12M_URL = (
    "https://data-api.ecb.europa.eu/service/data/FM/"
    "M.U2.EUR.RT.MM.EURIBOR1YD_.HSTA?lastNObservations=1&format=jsondata"
)
ECB_SDMX_HEADERS = {"Accept": "application/vnd.sdmx.data+json;version=1.0.0-wd"}

FRED_OBS_URL = "https://api.stlouisfed.org/fred/series/observations"

CACHE_KEY_ECB = "macro:snapshot:v1:ecb"
CACHE_KEY_FRED_PREFIX = "macro:snapshot:v1:ecb+fred"

FALLBACK_SOURCE = "ecb-macro-fallback"
ECB_LIVE_SOURCE = "ecb-sdmx-live"
FRED_LIVE_SOURCE = "fred-api-live"

FALLBACK_HICP_YOY_PCT = 2.20
FALLBACK_ECB_DEPOSIT_RATE_PCT = 3.00
FALLBACK_EURIBOR_12M_PCT = 2.55
FALLBACK_FETCHED_AT = "2025-02-01T00:00:00+00:00"


class MacroIndicator(BaseModel):
    """Indicador macroeconómico individual normalizado en porcentaje."""

    code: str
    name: str
    value_pct: float
    unit: str = "%"
    source: str
    is_live: bool


class MacroSnapshot(BaseModel):
    """Instantánea macro de la Eurozona (BCE) y referencia opcional de la Fed (FRED)."""

    hicp_yoy_pct: float
    ecb_deposit_rate_pct: float
    euribor_12m_pct: float
    real_deposit_rate_pct: float
    fed_funds_pct: float | None = None
    regime_es: str
    indicators: list[MacroIndicator]
    fetched_at: str
    is_live: bool


def _to_finite_float(raw: Any) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value):
        return None
    return value


def _classify_macro_regime(real_deposit_rate_pct: float) -> str:
    """Clasifica el régimen monetario según el tipo real de depósito (DFR - HICP)."""
    if real_deposit_rate_pct >= 0.5:
        return "Tipo real positivo holgado (monetarios/bonos cubren inflación)"
    if real_deposit_rate_pct >= -0.2:
        return "Tipo real neutral (equilibrio entre liquidez y renta variable)"
    return "Tipo real negativo (inflación erosiona liquidez; prima activos reales)"


def _extract_time_period_values(payload: dict[str, Any]) -> list[dict[str, Any]]:
    structure = payload.get("structure")
    if not isinstance(structure, dict):
        return []
    dimensions = structure.get("dimensions")
    if not isinstance(dimensions, dict):
        return []
    obs_dims = dimensions.get("observation")
    if not isinstance(obs_dims, list) or not obs_dims:
        return []

    target_dim = next(
        (
            dim
            for dim in obs_dims
            if isinstance(dim, dict) and str(dim.get("id", "")).upper() == "TIME_PERIOD"
        ),
        obs_dims[0] if isinstance(obs_dims[0], dict) else None,
    )
    if not isinstance(target_dim, dict):
        return []
    values = target_dim.get("values")
    return values if isinstance(values, list) else []


def _extract_latest_from_observations(
    observations: Any,
    time_values: list[dict[str, Any]],
) -> float | None:
    if not isinstance(observations, dict) or not observations:
        return None

    def _sort_key(obs_key: str) -> tuple[int, str, int, str]:
        try:
            idx = int(obs_key)
        except (TypeError, ValueError):
            return (0, "", 0, str(obs_key))

        if 0 <= idx < len(time_values) and isinstance(time_values[idx], dict):
            period_id = time_values[idx].get("id")
            if period_id is not None:
                return (2, str(period_id), idx, str(obs_key))
        return (1, "", idx, str(obs_key))

    for obs_key in sorted(observations.keys(), key=_sort_key, reverse=True):
        obs_entry = observations.get(obs_key)
        raw_val = obs_entry[0] if isinstance(obs_entry, (list, tuple)) and obs_entry else obs_entry
        if isinstance(obs_entry, (list, tuple)) and not obs_entry:
            continue
        parsed = _to_finite_float(raw_val)
        if parsed is not None:
            return round(parsed, 2)
    return None


def _extract_ecb_obs(payload: Any) -> float | None:
    """Extrae la observación numérica más reciente de una respuesta SDMX JSON del BCE."""
    if not isinstance(payload, dict):
        return None
    datasets = payload.get("dataSets")
    if not isinstance(datasets, list) or not datasets:
        return None

    first_dataset = datasets[0]
    if not isinstance(first_dataset, dict):
        return None

    time_values = _extract_time_period_values(payload)

    series = first_dataset.get("series")
    if isinstance(series, dict) and series:
        for series_item in series.values():
            if not isinstance(series_item, dict):
                continue
            val = _extract_latest_from_observations(series_item.get("observations"), time_values)
            if val is not None:
                return val

    return _extract_latest_from_observations(first_dataset.get("observations"), time_values)


def _extract_fred_obs(payload: Any) -> float | None:
    """Extrae la observación válida más reciente de la respuesta JSON de FRED."""
    if not isinstance(payload, dict):
        return None
    observations = payload.get("observations")
    if not isinstance(observations, list) or not observations:
        return None

    dict_items = [item for item in observations if isinstance(item, dict)]
    ordered = sorted(dict_items, key=lambda item: str(item.get("date", "")), reverse=True)
    for item in ordered:
        parsed = _to_finite_float(item.get("value"))
        if parsed is not None:
            return round(parsed, 2)
    return None


def _build_snapshot(
    *,
    hicp_yoy_pct: float,
    ecb_deposit_rate_pct: float,
    euribor_12m_pct: float,
    fed_funds_pct: float | None,
    hicp_live: bool,
    dfr_live: bool,
    euribor_live: bool,
    fed_live: bool,
    fetched_at: str,
) -> MacroSnapshot:
    real_deposit_rate_pct = round(ecb_deposit_rate_pct - hicp_yoy_pct, 2)
    regime_es = _classify_macro_regime(real_deposit_rate_pct)
    real_live = hicp_live and dfr_live

    indicators = [
        MacroIndicator(
            code="HICP_YOY",
            name="Inflación Eurozona (HICP YoY)",
            value_pct=round(hicp_yoy_pct, 2),
            unit="%",
            source=ECB_LIVE_SOURCE if hicp_live else FALLBACK_SOURCE,
            is_live=hicp_live,
        ),
        MacroIndicator(
            code="ECB_DFR",
            name="Facilidad de Depósito BCE (DFR)",
            value_pct=round(ecb_deposit_rate_pct, 2),
            unit="%",
            source=ECB_LIVE_SOURCE if dfr_live else FALLBACK_SOURCE,
            is_live=dfr_live,
        ),
        MacroIndicator(
            code="EURIBOR_12M",
            name="Euríbor 12 meses",
            value_pct=round(euribor_12m_pct, 2),
            unit="%",
            source=ECB_LIVE_SOURCE if euribor_live else FALLBACK_SOURCE,
            is_live=euribor_live,
        ),
        MacroIndicator(
            code="REAL_DEPOSIT_RATE",
            name="Tipo Real de Depósito BCE (DFR - HICP)",
            value_pct=real_deposit_rate_pct,
            unit="%",
            source=ECB_LIVE_SOURCE if real_live else FALLBACK_SOURCE,
            is_live=real_live,
        ),
    ]

    if fed_funds_pct is not None:
        indicators.append(
            MacroIndicator(
                code="FED_FUNDS",
                name="Tipo Efectivo Fed Funds (EE.UU.)",
                value_pct=round(fed_funds_pct, 2),
                unit="%",
                source=FRED_LIVE_SOURCE if fed_live else FALLBACK_SOURCE,
                is_live=fed_live,
            )
        )

    any_live = hicp_live or dfr_live or euribor_live or fed_live
    return MacroSnapshot(
        hicp_yoy_pct=round(hicp_yoy_pct, 2),
        ecb_deposit_rate_pct=round(ecb_deposit_rate_pct, 2),
        euribor_12m_pct=round(euribor_12m_pct, 2),
        real_deposit_rate_pct=real_deposit_rate_pct,
        fed_funds_pct=round(fed_funds_pct, 2) if fed_funds_pct is not None else None,
        regime_es=regime_es,
        indicators=indicators,
        fetched_at=fetched_at,
        is_live=any_live,
    )


def _fallback_snapshot(fetched_at: str = FALLBACK_FETCHED_AT) -> MacroSnapshot:
    return _build_snapshot(
        hicp_yoy_pct=FALLBACK_HICP_YOY_PCT,
        ecb_deposit_rate_pct=FALLBACK_ECB_DEPOSIT_RATE_PCT,
        euribor_12m_pct=FALLBACK_EURIBOR_12M_PCT,
        fed_funds_pct=None,
        hicp_live=False,
        dfr_live=False,
        euribor_live=False,
        fed_live=False,
        fetched_at=fetched_at,
    )


class MacroConnector:
    """Conector asíncrono de indicadores macro BCE (SDMX JSON) y FRED opcional."""

    def __init__(
        self,
        cache: SQLiteQuoteCache | None = None,
        fred_api_key: str | None = None,
        timeout: float = 2.5,
        transport: Any | None = None,
    ) -> None:
        self.cache = cache
        self.fred_api_key = fred_api_key
        self.timeout = timeout
        self.transport = transport

    def _clean_fred_key(self) -> str:
        return (self.fred_api_key or "").strip()

    def _cache_key(self) -> str:
        fred_key = self._clean_fred_key()
        if not fred_key:
            return CACHE_KEY_ECB
        digest = hashlib.sha256(fred_key.encode("utf-8")).hexdigest()[:12]
        return f"{CACHE_KEY_FRED_PREFIX}:{digest}"

    async def _fetch_ecb_series(self, client: httpx.AsyncClient, url: str) -> float | None:
        try:
            response = await client.get(url, headers=ECB_SDMX_HEADERS)
            response.raise_for_status()
            return _extract_ecb_obs(response.json())
        except Exception:
            return None

    async def _fetch_fred_fedfunds(
        self, client: httpx.AsyncClient, api_key: str
    ) -> float | None:
        try:
            response = await client.get(
                FRED_OBS_URL,
                params={
                    "series_id": "FEDFUNDS",
                    "api_key": api_key,
                    "file_type": "json",
                    "sort_order": "desc",
                    "limit": 1,
                },
            )
            response.raise_for_status()
            return _extract_fred_obs(response.json())
        except Exception:
            # No exponer ni registrar nunca api_key ni la URL con parámetros.
            return None

    async def fetch_macro(
        self, live: bool = False, force_refresh: bool = False
    ) -> MacroSnapshot:
        """Obtiene inflación HICP, facilidad de depósito BCE, Euríbor 12M y Fed Funds opcional."""
        if not live:
            return _fallback_snapshot()

        cache_key = self._cache_key()
        if self.cache is not None and not force_refresh:
            cached = self.cache.get(cache_key)
            if isinstance(cached, dict) and cached:
                try:
                    return MacroSnapshot.model_validate(cached)
                except Exception:
                    pass

        if httpx is None:
            return _fallback_snapshot()

        fred_key = self._clean_fred_key()
        client_kwargs: dict[str, Any] = {"timeout": self.timeout}
        if self.transport is not None:
            client_kwargs["transport"] = self.transport

        try:
            async with httpx.AsyncClient(**client_kwargs) as client:
                tasks: list[Any] = [
                    self._fetch_ecb_series(client, ECB_HICP_URL),
                    self._fetch_ecb_series(client, ECB_DFR_URL),
                    self._fetch_ecb_series(client, ECB_EURIBOR_12M_URL),
                ]
                if fred_key:
                    tasks.append(self._fetch_fred_fedfunds(client, fred_key))

                results = await asyncio.gather(*tasks)

            hicp_live_val: float | None = results[0]
            dfr_live_val: float | None = results[1]
            euribor_live_val: float | None = results[2]
            fed_live_val: float | None = results[3] if fred_key else None
        except Exception:
            return _fallback_snapshot()

        any_live = any(
            val is not None
            for val in (hicp_live_val, dfr_live_val, euribor_live_val, fed_live_val)
        )
        if not any_live:
            return _fallback_snapshot()

        snapshot = _build_snapshot(
            hicp_yoy_pct=(
                hicp_live_val if hicp_live_val is not None else FALLBACK_HICP_YOY_PCT
            ),
            ecb_deposit_rate_pct=(
                dfr_live_val if dfr_live_val is not None else FALLBACK_ECB_DEPOSIT_RATE_PCT
            ),
            euribor_12m_pct=(
                euribor_live_val
                if euribor_live_val is not None
                else FALLBACK_EURIBOR_12M_PCT
            ),
            fed_funds_pct=fed_live_val,
            hicp_live=hicp_live_val is not None,
            dfr_live=dfr_live_val is not None,
            euribor_live=euribor_live_val is not None,
            fed_live=fed_live_val is not None,
            fetched_at=datetime.now(UTC).isoformat(),
        )

        if snapshot.is_live and self.cache is not None:
            self.cache.set(cache_key, snapshot.model_dump())

        return snapshot


__all__ = [
    "MacroConnector",
    "MacroIndicator",
    "MacroSnapshot",
]
