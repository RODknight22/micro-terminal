"""Conector gratuito de divisas (FX) base EUR vía Frankfurter / BCE."""

from __future__ import annotations

from micro_terminal.connectors.base import AssetQuote, SQLiteQuoteCache

try:
    import httpx
except ImportError:  # pragma: no cover
    httpx = None  # type: ignore[assignment]

FRANKFURTER_URL = "https://api.frankfurter.app/latest?from=EUR&to=USD,GBP,CHF,JPY,MXN"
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


class ForexConnector:
    """Conector de pares EUR/XXX con respaldo offline."""

    def __init__(self, cache: SQLiteQuoteCache | None = None) -> None:
        self.cache = cache

    async def fetch_quotes(self, live: bool = False, force_refresh: bool = False) -> list[AssetQuote]:
        """Obtiene EUR/USD, EUR/GBP, EUR/CHF, EUR/JPY y EUR/MXN."""
        if not live:
            return _fallback_quotes()

        if self.cache is not None and not force_refresh:
            cached = self.cache.get(CACHE_KEY)
            if isinstance(cached, list) and cached:
                try:
                    return [AssetQuote.model_validate(item) for item in cached]
                except Exception:
                    pass

        if httpx is None:
            return _fallback_quotes()

        try:
            async with httpx.AsyncClient(timeout=2.5) as client:
                response = await client.get(FRANKFURTER_URL)
                response.raise_for_status()
                payload = response.json()

            rates = payload.get("rates")
            if not isinstance(rates, dict):
                return _fallback_quotes()

            quotes: list[AssetQuote] = []
            for ccy, (symbol, name, _, fallback_chg) in _PAIR_META.items():
                if ccy not in rates:
                    continue
                rate = round(float(rates[ccy]), 4)
                quotes.append(
                    AssetQuote(
                        symbol=symbol,
                        name=name,
                        asset_class="forex",
                        price_eur=rate,
                        change_24h_pct=fallback_chg,
                        yield_pct=None,
                        min_order_eur=1.0,
                        fee_hint="0% referencia BCE / FX spot",
                        source="frankfurter-bce-live",
                        is_live=True,
                    )
                )

            if len(quotes) == len(_PAIR_META):
                if self.cache is not None:
                    self.cache.set(CACHE_KEY, [q.model_dump() for q in quotes])
                return quotes
        except Exception:
            pass

        return _fallback_quotes()
