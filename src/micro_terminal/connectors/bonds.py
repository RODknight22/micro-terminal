"""Conector de bonos, ETFs monetarios en EUR y curva soberana Eurozona (BCE)."""

from __future__ import annotations

from pydantic import BaseModel

from micro_terminal.connectors.base import AssetQuote, SQLiteQuoteCache

try:
    import httpx
except ImportError:  # pragma: no cover
    httpx = None  # type: ignore[assignment]

ECB_10Y_URL = (
    "https://data-api.ecb.europa.eu/service/data/YC/"
    "B.U2.EUR.4F.G_N_A.SV_C_YM.SR_10Y?lastNObservations=1&format=jsondata"
)
QUOTES_CACHE_KEY = "bonds:quotes:v1"
CURVE_CACHE_KEY = "bonds:curve:v1"

_MATURITIES = ["3M", "1Y", "2Y", "5Y", "10Y", "30Y"]


class YieldCurvePoint(BaseModel):
    """Punto de la curva soberana de tipos de la Eurozona."""

    maturity: str
    yield_pct: float


def _fallback_curve() -> list[YieldCurvePoint]:
    defaults = {
        "3M": 3.10,
        "1Y": 2.85,
        "2Y": 2.55,
        "5Y": 2.38,
        "10Y": 2.45,
        "30Y": 2.72,
    }
    return [YieldCurvePoint(maturity=m, yield_pct=defaults[m]) for m in _MATURITIES]


def _fallback_quotes(ten_year_yield: float = 2.45) -> list[AssetQuote]:
    return [
        AssetQuote(
            symbol="XEON.DE",
            name="Xtrackers II EUR Overnight Rate Swap ETF",
            asset_class="bonds",
            price_eur=144.85,
            change_24h_pct=0.01,
            yield_pct=3.15,
            min_order_eur=1.0,
            fee_hint="0% plan ahorro ETF / 0.10% TER",
            source="ecb-sdmx-fallback",
            is_live=False,
        ),
        AssetQuote(
            symbol="EUNH.DE",
            name="iShares Core Euro Govt Bond UCITS ETF",
            asset_class="bonds",
            price_eur=112.40,
            change_24h_pct=0.14,
            yield_pct=2.75,
            min_order_eur=1.0,
            fee_hint="0% plan ahorro ETF / 0.07% TER",
            source="ecb-sdmx-fallback",
            is_live=False,
        ),
        AssetQuote(
            symbol="DE10Y",
            name="Bono Soberano Eurozona / Bund 10Y (Ref.)",
            asset_class="bonds",
            price_eur=100.0,
            change_24h_pct=-0.04,
            yield_pct=round(ten_year_yield, 2),
            min_order_eur=25.0,
            fee_hint="Referencia macro BCE / vía ETF EUNH.DE",
            source="ecb-sdmx-fallback",
            is_live=False,
        ),
    ]


def _extract_ecb_obs(payload: dict) -> float | None:
    """Extrae el último valor numérico de una respuesta SDMX JSON del BCE."""
    datasets = payload.get("dataSets")
    if not isinstance(datasets, list) or not datasets:
        return None
    series = datasets[0].get("series")
    if not isinstance(series, dict) or not series:
        return None
    first_series = next(iter(series.values()))
    observations = first_series.get("observations") if isinstance(first_series, dict) else None
    if not isinstance(observations, dict) or not observations:
        return None
    first_obs = next(iter(observations.values()))
    if isinstance(first_obs, list) and first_obs:
        return round(float(first_obs[0]), 2)
    return None


class BondsConnector:
    """Conector de renta fija accesible desde 25 EUR y curva soberana."""

    def __init__(self, cache: SQLiteQuoteCache | None = None) -> None:
        self.cache = cache

    async def _fetch_live_10y_yield(self) -> float | None:
        if httpx is None:
            return None
        try:
            async with httpx.AsyncClient(timeout=2.5) as client:
                response = await client.get(
                    ECB_10Y_URL,
                    headers={"Accept": "application/vnd.sdmx.data+json;version=1.0.0-wd"},
                )
                response.raise_for_status()
                payload = response.json()
            return _extract_ecb_obs(payload)
        except Exception:
            return None

    async def fetch_quotes(self, live: bool = False) -> list[AssetQuote]:
        """Obtiene XEON.DE, EUNH.DE y referencia DE10Y en EUR."""
        if not live:
            return _fallback_quotes()

        if self.cache is not None:
            cached = self.cache.get(QUOTES_CACHE_KEY)
            if isinstance(cached, list) and cached:
                try:
                    return [AssetQuote.model_validate(item) for item in cached]
                except Exception:
                    pass

        live_10y = await self._fetch_live_10y_yield()
        if live_10y is not None:
            quotes = _fallback_quotes(ten_year_yield=live_10y)
            updated = [
                q.model_copy(update={"source": "ecb-sdmx-live", "is_live": True})
                if q.symbol == "DE10Y"
                else q
                for q in quotes
            ]
            if self.cache is not None:
                self.cache.set(QUOTES_CACHE_KEY, [q.model_dump() for q in updated])
            return updated

        return _fallback_quotes()

    async def fetch_yield_curve(self, live: bool = False) -> list[YieldCurvePoint]:
        """Devuelve puntos de la curva soberana Eurozona para 3M, 1Y, 2Y, 5Y, 10Y y 30Y."""
        if not live:
            return _fallback_curve()

        if self.cache is not None:
            cached = self.cache.get(CURVE_CACHE_KEY)
            if isinstance(cached, list) and cached:
                try:
                    return [YieldCurvePoint.model_validate(item) for item in cached]
                except Exception:
                    pass

        live_10y = await self._fetch_live_10y_yield()
        curve = _fallback_curve()
        if live_10y is not None:
            curve = [
                YieldCurvePoint(maturity="10Y", yield_pct=live_10y)
                if pt.maturity == "10Y"
                else pt
                for pt in curve
            ]
            if self.cache is not None:
                self.cache.set(CURVE_CACHE_KEY, [pt.model_dump() for pt in curve])
        return curve
