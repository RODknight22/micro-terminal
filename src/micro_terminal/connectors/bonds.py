"""Conector de bonos, ETFs monetarios en EUR y curva soberana Eurozona (BCE)."""

from __future__ import annotations

import asyncio
import math

from pydantic import BaseModel

from micro_terminal.connectors.base import AssetQuote, SQLiteQuoteCache

try:
    import httpx
except ImportError:  # pragma: no cover
    httpx = None  # type: ignore[assignment]

ECB_TENOR_URL = (
    "https://data-api.ecb.europa.eu/service/data/YC/"
    "B.U2.EUR.4F.G_N_A.SV_C_YM.SR_{maturity}?lastNObservations=1&format=jsondata"
)
ECB_10Y_URL = ECB_TENOR_URL.format(maturity="10Y")
YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?interval=1d&range=2d"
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
    """Extrae el último valor numérico finito de una respuesta SDMX JSON del BCE."""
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
    last_key = sorted(observations.keys(), key=lambda k: int(k) if str(k).isdigit() else 0)[-1]
    obs_val = observations[last_key]
    if isinstance(obs_val, list) and obs_val and obs_val[0] is not None:
        numeric = float(obs_val[0])
        if math.isfinite(numeric):
            return round(numeric, 2)
    return None


class BondsConnector:
    """Conector de renta fija accesible desde 25 EUR y curva soberana."""

    def __init__(self, cache: SQLiteQuoteCache | None = None) -> None:
        self.cache = cache

    async def _fetch_ecb_tenor(self, client: httpx.AsyncClient, maturity: str) -> float | None:
        try:
            response = await client.get(
                ECB_TENOR_URL.format(maturity=maturity),
                headers={"Accept": "application/vnd.sdmx.data+json;version=1.0.0-wd"},
            )
            response.raise_for_status()
            return _extract_ecb_obs(response.json())
        except Exception:
            return None

    async def _fetch_live_10y_yield(self) -> float | None:
        if httpx is None:
            return None
        try:
            async with httpx.AsyncClient(timeout=2.5) as client:
                return await self._fetch_ecb_tenor(client, "10Y")
        except Exception:
            return None

    async def _fetch_etf_yahoo(self, client: httpx.AsyncClient, fallback: AssetQuote) -> AssetQuote:
        try:
            resp = await client.get(
                YAHOO_CHART_URL.format(symbol=fallback.symbol),
                headers={"User-Agent": "micro-terminal/0.4"},
            )
            resp.raise_for_status()
            meta = resp.json()["chart"]["result"][0]["meta"]
            price = float(meta["regularMarketPrice"])
            raw_prev = meta.get("previousClose") or meta.get("chartPreviousClose") or price
            prev_close = float(raw_prev)
            if str(meta.get("currency", "EUR")).upper() != "EUR":
                return fallback
            if not math.isfinite(price) or price <= 0:
                return fallback
            if not math.isfinite(prev_close) or prev_close <= 0:
                prev_close = price
            change_pct = ((price - prev_close) / prev_close * 100.0) if prev_close else 0.0
            return fallback.model_copy(
                update={
                    "price_eur": round(price, 2),
                    "change_24h_pct": round(change_pct, 2),
                    "source": "yahoo-chart-live",
                    "is_live": True,
                }
            )
        except Exception:
            return fallback

    async def fetch_quotes(self, live: bool = False, force_refresh: bool = False) -> list[AssetQuote]:
        """Obtiene XEON.DE, EUNH.DE y referencia DE10Y en EUR."""
        if not live:
            return _fallback_quotes()

        if self.cache is not None and not force_refresh:
            cached = self.cache.get(QUOTES_CACHE_KEY)
            if isinstance(cached, list) and cached:
                try:
                    return [AssetQuote.model_validate(item) for item in cached]
                except Exception:
                    pass

        if httpx is None:
            return _fallback_quotes()

        fallbacks = _fallback_quotes()
        try:
            async with httpx.AsyncClient(timeout=2.5) as client:
                xeon, eunh, live_10y = await asyncio.gather(
                    self._fetch_etf_yahoo(client, fallbacks[0]),
                    self._fetch_etf_yahoo(client, fallbacks[1]),
                    self._fetch_ecb_tenor(client, "10Y"),
                )
            de10y = fallbacks[2]
            if live_10y is not None:
                de10y = de10y.model_copy(
                    update={"yield_pct": round(live_10y, 2), "source": "ecb-sdmx-live", "is_live": True}
                )
            updated = [xeon, eunh, de10y]
            if any(q.is_live for q in updated) and self.cache is not None:
                self.cache.set(QUOTES_CACHE_KEY, [q.model_dump() for q in updated])
            return updated
        except Exception:
            return fallbacks

    async def fetch_yield_curve(
        self, live: bool = False, force_refresh: bool = False
    ) -> list[YieldCurvePoint]:
        """Devuelve puntos de la curva soberana Eurozona para 3M, 1Y, 2Y, 5Y, 10Y y 30Y."""
        if not live:
            return _fallback_curve()

        if self.cache is not None and not force_refresh:
            cached = self.cache.get(CURVE_CACHE_KEY)
            if isinstance(cached, list) and cached:
                try:
                    return [YieldCurvePoint.model_validate(item) for item in cached]
                except Exception:
                    pass

        curve = _fallback_curve()
        if httpx is None:
            return curve

        try:
            async with httpx.AsyncClient(timeout=2.5) as client:
                live_values = await asyncio.gather(
                    *(self._fetch_ecb_tenor(client, pt.maturity) for pt in curve)
                )
            any_live = False
            updated_curve: list[YieldCurvePoint] = []
            for pt, live_val in zip(curve, live_values):
                if live_val is not None:
                    any_live = True
                    updated_curve.append(YieldCurvePoint(maturity=pt.maturity, yield_pct=live_val))
                else:
                    updated_curve.append(pt)
            if any_live and self.cache is not None:
                self.cache.set(CURVE_CACHE_KEY, [pt.model_dump() for pt in updated_curve])
            return updated_curve
        except Exception:
            return curve
