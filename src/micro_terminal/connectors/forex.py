"""Conector gratuito de divisas (FX) base EUR vía Frankfurter / BCE."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from typing import Any

from micro_terminal.connectors.base import AssetQuote, SQLiteQuoteCache

try:
    import httpx
except ImportError:  # pragma: no cover
    httpx = None  # type: ignore[assignment]

FRANKFURTER_URL = "https://api.frankfurter.app/latest?from=EUR&to=USD,GBP,CHF,JPY,MXN"
FRANKFURTER_RANGE_URL = (
    "https://api.frankfurter.app/{start_date}..{end_date}?from=EUR&to=USD,GBP,CHF,JPY,MXN"
)
CACHE_KEY = "forex:quotes:v1"

_PAIR_META: dict[str, tuple[str, str, float, float]] = {
    "USD": ("EUR/USD", "Euro / Dólar estadounidense", 1.0845, 0.12),
    "GBP": ("EUR/GBP", "Euro / Libra esterlina", 0.8542, -0.05),
    "CHF": ("EUR/CHF", "Euro / Franco suizo", 0.9468, 0.04),
    "JPY": ("EUR/JPY", "Euro / Yen japonés", 162.45, 0.31),
    "MXN": ("EUR/MXN", "Euro / Peso mexicano", 21.38, -0.18),
}


def _fallback_quotes() -> list[AssetQuote]:
    return [
        AssetQuote(
            symbol=symbol,
            name=name,
            asset_class="forex",
            price_eur=rate,
            change_24h_pct=chg,
            yield_pct=None,
            min_order_eur=1.0,
            fee_hint="0% referencia BCE / FX spot",
            source="frankfurter-bce-fallback",
            is_live=False,
        )
        for symbol, name, rate, chg in _PAIR_META.values()
    ]


def _extract_latest_and_prev_rates(
    payload: Any,
) -> tuple[dict[str, float], dict[str, float]] | None:
    """Soporta respuesta Frankfurter timeseries (rango de fechas) y /latest."""
    if not isinstance(payload, dict):
        return None
    rates = payload.get("rates")
    if not isinstance(rates, dict) or not rates:
        return None

    first_val = next(iter(rates.values()))
    if isinstance(first_val, dict):
        # Formato timeseries: {"YYYY-MM-DD": {"USD": 1.08, ...}, ...}
        sorted_dates = sorted(str(d) for d in rates.keys())
        latest_raw = rates[sorted_dates[-1]]
        prev_raw = rates[sorted_dates[-2]] if len(sorted_dates) >= 2 else {}
        if not isinstance(latest_raw, dict):
            return None
        latest_map = {
            k: float(v)
            for k, v in latest_raw.items()
            if isinstance(v, (int, float)) and math.isfinite(float(v)) and float(v) > 0.0
        }
        prev_map = (
            {
                k: float(v)
                for k, v in prev_raw.items()
                if isinstance(v, (int, float)) and math.isfinite(float(v)) and float(v) > 0.0
            }
            if isinstance(prev_raw, dict)
            else {}
        )
        return latest_map, prev_map

    # Formato /latest: {"rates": {"USD": 1.08, ...}}
    latest_map = {
        k: float(v)
        for k, v in rates.items()
        if isinstance(v, (int, float)) and math.isfinite(float(v)) and float(v) > 0.0
    }
    return latest_map, {}


class ForexConnector:
    """Conector de pares EUR/XXX con respaldo offline."""

    def __init__(self, cache: SQLiteQuoteCache | None = None, transport: Any | None = None) -> None:
        self.cache = cache
        self.transport = transport

    async def fetch_quotes(self, live: bool = False, force_refresh: bool = False) -> list[AssetQuote]:
        """Obtiene EUR/USD, EUR/GBP, EUR/CHF, EUR/JPY y EUR/MXN con variación real 24h."""
        fallbacks = _fallback_quotes()
        if not live:
            return fallbacks

        if self.cache is not None and not force_refresh:
            cached = self.cache.get(CACHE_KEY)
            if isinstance(cached, list) and cached:
                try:
                    return [AssetQuote.model_validate(item) for item in cached]
                except Exception:
                    pass

        if httpx is None:
            return fallbacks

        today = datetime.now(UTC).date()
        start_date = (today - timedelta(days=7)).isoformat()
        range_url = FRANKFURTER_RANGE_URL.format(start_date=start_date, end_date=today.isoformat())

        client_kwargs: dict[str, Any] = {"timeout": 2.5}
        if self.transport is not None:
            client_kwargs["transport"] = self.transport

        try:
            async with httpx.AsyncClient(**client_kwargs) as client:
                response = await client.get(range_url)
                if response.status_code >= 400:
                    response = await client.get(FRANKFURTER_URL)
                response.raise_for_status()
                extracted = _extract_latest_and_prev_rates(response.json())

            if extracted is None:
                return fallbacks

            latest_rates, prev_rates = extracted
            fallback_by_symbol = {q.symbol: q for q in fallbacks}
            quotes: list[AssetQuote] = []

            for ccy, (symbol, name, _, _) in _PAIR_META.items():
                raw_rate = latest_rates.get(ccy)
                if raw_rate is None or not math.isfinite(raw_rate) or raw_rate <= 0.0:
                    quotes.append(fallback_by_symbol[symbol])
                    continue

                rate = round(raw_rate, 4)
                prev = prev_rates.get(ccy)
                if prev is not None and math.isfinite(prev) and prev > 0.0:
                    chg_pct = round(((raw_rate - prev) / prev) * 100.0, 2)
                else:
                    chg_pct = 0.0

                quotes.append(
                    AssetQuote(
                        symbol=symbol,
                        name=name,
                        asset_class="forex",
                        price_eur=rate,
                        change_24h_pct=chg_pct,
                        yield_pct=None,
                        min_order_eur=1.0,
                        fee_hint="0% referencia BCE / FX spot",
                        source="frankfurter-bce-live",
                        is_live=True,
                    )
                )

            if any(q.is_live for q in quotes):
                if all(q.is_live for q in quotes) and self.cache is not None:
                    self.cache.set(CACHE_KEY, [q.model_dump() for q in quotes])
                return quotes
        except Exception:
            pass

        return fallbacks
