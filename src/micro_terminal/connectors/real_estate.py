"""Conector de bienes raíces cotizados (REITs y SOCIMIs) en EUR."""

from __future__ import annotations

import asyncio

from micro_terminal.connectors.base import AssetQuote, SQLiteQuoteCache

try:
    import httpx
except ImportError:  # pragma: no cover
    httpx = None  # type: ignore[assignment]

CACHE_KEY = "real_estate:quotes:v1"
YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?interval=1d&range=2d"

_FALLBACK_EUR_PER_USD = 1.0 / 1.0845


def _fallback_quotes() -> list[AssetQuote]:
    return [
        AssetQuote(
            symbol="IWDP.L",
            name="iShares Developed Markets Property Yield ETF",
            asset_class="real_estate",
            price_eur=23.60,
            change_24h_pct=0.22,
            yield_pct=4.15,
            min_order_eur=1.0,
            fee_hint="0% fraccionado / 0.59% TER",
            source="reits-fallback",
            is_live=False,
        ),
        AssetQuote(
            symbol="MRL.MC",
            name="Merlin Properties SOCIMI S.A.",
            asset_class="real_estate",
            price_eur=10.35,
            change_24h_pct=0.38,
            yield_pct=4.45,
            min_order_eur=1.0,
            fee_hint="0% fraccionado / dividendo SOCIMI",
            source="reits-fallback",
            is_live=False,
        ),
        AssetQuote(
            symbol="COL.MC",
            name="Inmobiliaria Colonial SOCIMI S.A.",
            asset_class="real_estate",
            price_eur=5.82,
            change_24h_pct=-0.15,
            yield_pct=4.85,
            min_order_eur=1.0,
            fee_hint="0% fraccionado / dividendo SOCIMI",
            source="reits-fallback",
            is_live=False,
        ),
        AssetQuote(
            symbol="O",
            name="Realty Income Corp. (EUR eq.)",
            asset_class="real_estate",
            price_eur=52.10,
            change_24h_pct=0.19,
            yield_pct=5.55,
            min_order_eur=1.0,
            fee_hint="0% fraccionado / dividendo mensual",
            source="reits-fallback",
            is_live=False,
        ),
    ]


class RealEstateConnector:
    """Conector de REITs y SOCIMIs con rentabilidad por dividendo comparable al Bono 10Y."""

    def __init__(self, cache: SQLiteQuoteCache | None = None) -> None:
        self.cache = cache

    async def _fetch_single_yahoo(
        self, client: httpx.AsyncClient, fallback: AssetQuote
    ) -> AssetQuote:
        try:
            url = YAHOO_CHART_URL.format(symbol=fallback.symbol)
            resp = await client.get(url, headers={"User-Agent": "micro-terminal/0.1"})
            resp.raise_for_status()
            data = resp.json()
            result = data["chart"]["result"][0]
            meta = result["meta"]
            price = float(meta["regularMarketPrice"])
            prev_close = float(meta.get("chartPreviousClose") or price)
            currency = str(meta.get("currency", "EUR")).upper()

            if currency == "USD":
                price_eur = price * _FALLBACK_EUR_PER_USD
            elif currency == "EUR":
                price_eur = price
            else:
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

    async def fetch_quotes(self, live: bool = False) -> list[AssetQuote]:
        """Obtiene IWDP.L, MRL.MC, COL.MC y O en EUR con yield entre 4.0% y 5.8%."""
        fallbacks = _fallback_quotes()
        if not live:
            return fallbacks

        if self.cache is not None:
            cached = self.cache.get(CACHE_KEY)
            if isinstance(cached, list) and cached:
                try:
                    return [AssetQuote.model_validate(item) for item in cached]
                except Exception:
                    pass

        if httpx is None:
            return fallbacks

        try:
            async with httpx.AsyncClient(timeout=2.5) as client:
                quotes = await asyncio.gather(
                    *(self._fetch_single_yahoo(client, fb) for fb in fallbacks)
                )
            result = list(quotes)
            if any(q.is_live for q in result) and self.cache is not None:
                self.cache.set(CACHE_KEY, [q.model_dump() for q in result])
            return result
        except Exception:
            return fallbacks
