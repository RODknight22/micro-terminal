"""Conector gratuito de acciones y ETFs UCITS normalizados en EUR."""

from __future__ import annotations

import asyncio
import math

from micro_terminal.connectors.base import AssetQuote, SQLiteQuoteCache

try:
    import httpx
except ImportError:  # pragma: no cover
    httpx = None  # type: ignore[assignment]

CACHE_KEY = "equities:quotes:v1"
YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?interval=1d&range=2d"


def _fallback_quotes() -> list[AssetQuote]:
    return [
        AssetQuote(
            symbol="VWCE.DE",
            name="Vanguard FTSE All-World UCITS ETF",
            asset_class="equities",
            price_eur=131.40,
            change_24h_pct=0.48,
            yield_pct=1.75,
            min_order_eur=1.0,
            fee_hint="0% plan ahorro ETF / 0.22% TER",
            source="equities-fallback",
            is_live=False,
        ),
        AssetQuote(
            symbol="CSPX.L",
            name="iShares Core S&P 500 UCITS ETF (EUR eq.)",
            asset_class="equities",
            price_eur=558.20,
            change_24h_pct=0.62,
            yield_pct=1.25,
            min_order_eur=1.0,
            fee_hint="0% fraccionado / 0.07% TER",
            source="equities-fallback",
            is_live=False,
        ),
        AssetQuote(
            symbol="MEUD.PA",
            name="Amundi Stoxx Europe 600 UCITS ETF",
            asset_class="equities",
            price_eur=238.90,
            change_24h_pct=0.29,
            yield_pct=3.10,
            min_order_eur=1.0,
            fee_hint="0% plan ahorro ETF / 0.07% TER",
            source="equities-fallback",
            is_live=False,
        ),
        AssetQuote(
            symbol="ASML.AS",
            name="ASML Holding N.V.",
            asset_class="equities",
            price_eur=684.50,
            change_24h_pct=1.15,
            yield_pct=0.92,
            min_order_eur=1.0,
            fee_hint="0% fraccionado desde 1 EUR",
            source="equities-fallback",
            is_live=False,
        ),
        AssetQuote(
            symbol="MSFT",
            name="Microsoft Corp. (EUR eq.)",
            asset_class="equities",
            price_eur=394.80,
            change_24h_pct=0.74,
            yield_pct=0.75,
            min_order_eur=1.0,
            fee_hint="0% fraccionado desde 1 EUR",
            source="equities-fallback",
            is_live=False,
        ),
    ]


_FALLBACK_FX_RATES: dict[str, float] = {
    "USD": 1.0845,
    "GBP": 0.8542,
}


def _convert_to_eur(price: float, raw_currency: str, fx_rates: dict[str, float]) -> float | None:
    """Convierte precios desde EUR, USD, GBP o peniques LSE (GBp/GBX) a EUR."""
    if not math.isfinite(price) or price <= 0:
        return None
    if raw_currency in {"GBp", "GBX"}:
        gbp_per_eur = fx_rates.get("GBP", _FALLBACK_FX_RATES["GBP"])
        return (price / 100.0) / gbp_per_eur if gbp_per_eur > 0 else None
    ccy = raw_currency.upper()
    if ccy == "EUR":
        return price
    if ccy == "USD":
        usd_per_eur = fx_rates.get("USD", _FALLBACK_FX_RATES["USD"])
        return price / usd_per_eur if usd_per_eur > 0 else None
    if ccy == "GBP":
        gbp_per_eur = fx_rates.get("GBP", _FALLBACK_FX_RATES["GBP"])
        return price / gbp_per_eur if gbp_per_eur > 0 else None
    return None


class EquitiesConnector:
    """Conector de renta variable global y europea en EUR."""

    def __init__(self, cache: SQLiteQuoteCache | None = None) -> None:
        self.cache = cache

    async def _fetch_single_yahoo(
        self,
        client: httpx.AsyncClient,
        fallback: AssetQuote,
        fx_rates: dict[str, float],
    ) -> AssetQuote:
        try:
            url = YAHOO_CHART_URL.format(symbol=fallback.symbol)
            resp = await client.get(url, headers={"User-Agent": "micro-terminal/0.4"})
            resp.raise_for_status()
            data = resp.json()
            result = data["chart"]["result"][0]
            meta = result["meta"]
            price = float(meta["regularMarketPrice"])
            raw_prev = meta.get("previousClose") or meta.get("chartPreviousClose") or price
            prev_close = float(raw_prev)
            raw_currency = str(meta.get("currency", "EUR"))

            if not math.isfinite(price) or price <= 0:
                return fallback
            if not math.isfinite(prev_close) or prev_close <= 0:
                prev_close = price

            price_eur = _convert_to_eur(price, raw_currency, fx_rates)
            if price_eur is None or not math.isfinite(price_eur) or price_eur <= 0:
                return fallback

            change_pct = ((price - prev_close) / prev_close * 100.0) if prev_close else 0.0
            return fallback.model_copy(
                update={
                    "price_eur": round(price_eur, 2),
                    "change_24h_pct": round(change_pct, 2),
                    "source": "yahoo-chart-live",
                    "is_live": True,
                }
            )
        except Exception:
            return fallback

    async def fetch_quotes(
        self,
        live: bool = False,
        force_refresh: bool = False,
        fx_rates: dict[str, float] | None = None,
    ) -> list[AssetQuote]:
        """Obtiene VWCE.DE, CSPX.L, MEUD.PA, ASML.AS y MSFT normalizados en EUR."""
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

        rates = {**_FALLBACK_FX_RATES, **(fx_rates or {})}
        try:
            async with httpx.AsyncClient(timeout=2.5) as client:
                quotes = await asyncio.gather(
                    *(self._fetch_single_yahoo(client, fb, rates) for fb in fallbacks)
                )
            result = list(quotes)
            if all(q.is_live for q in result) and self.cache is not None:
                self.cache.set(CACHE_KEY, [q.model_dump() for q in result])
            return result
        except Exception:
            return fallbacks
