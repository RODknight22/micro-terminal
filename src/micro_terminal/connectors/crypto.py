"""Conector gratuito de criptomonedas en EUR vía CoinGecko con respaldo offline."""

from __future__ import annotations

import asyncio
import math

from micro_terminal.connectors.base import AssetQuote, SQLiteQuoteCache

try:
    import httpx
except ImportError:  # pragma: no cover
    httpx = None  # type: ignore[assignment]

COINGECKO_URL = (
    "https://api.coingecko.com/api/v3/simple/price"
    "?ids=bitcoin,ethereum,solana&vs_currencies=eur&include_24hr_change=true"
)
COINBASE_STATS_URL = "https://api.exchange.coinbase.com/products/{product_id}/stats"
CACHE_KEY = "crypto:quotes:v1"

_ASSET_META: dict[str, tuple[str, str, str]] = {
    "bitcoin": ("BTC/EUR", "Bitcoin", "BTC-EUR"),
    "ethereum": ("ETH/EUR", "Ethereum", "ETH-EUR"),
    "solana": ("SOL/EUR", "Solana", "SOL-EUR"),
}


def _fallback_quotes() -> list[AssetQuote]:
    return [
        AssetQuote(
            symbol="BTC/EUR",
            name="Bitcoin",
            asset_class="crypto",
            price_eur=88450.0,
            change_24h_pct=1.42,
            yield_pct=None,
            min_order_eur=1.0,
            fee_hint="0.1% - 0.5% cripto / desde 1 EUR",
            source="coingecko-fallback",
            is_live=False,
        ),
        AssetQuote(
            symbol="ETH/EUR",
            name="Ethereum",
            asset_class="crypto",
            price_eur=3125.0,
            change_24h_pct=0.85,
            yield_pct=2.9,
            min_order_eur=1.0,
            fee_hint="0.1% - 0.5% cripto / desde 1 EUR",
            source="coingecko-fallback",
            is_live=False,
        ),
        AssetQuote(
            symbol="SOL/EUR",
            name="Solana",
            asset_class="crypto",
            price_eur=184.5,
            change_24h_pct=-0.64,
            yield_pct=5.2,
            min_order_eur=1.0,
            fee_hint="0.1% - 0.5% cripto / desde 1 EUR",
            source="coingecko-fallback",
            is_live=False,
        ),
    ]


class CryptoConnector:
    """Conector de criptoactivos normalizados en EUR (CoinGecko + respaldo vivo Coinbase)."""

    def __init__(self, cache: SQLiteQuoteCache | None = None) -> None:
        self.cache = cache

    async def _fetch_coinbase_live(self, client: httpx.AsyncClient) -> list[AssetQuote]:
        fallback_by_symbol = {q.symbol: q for q in _fallback_quotes()}

        async def _one(symbol: str, name: str, product_id: str) -> AssetQuote | None:
            try:
                resp = await client.get(COINBASE_STATS_URL.format(product_id=product_id))
                resp.raise_for_status()
                data = resp.json()
                if not isinstance(data, dict):
                    return None
                last_price = float(data["last"])
                open_raw = data.get("open")
                open_price = float(open_raw) if open_raw is not None else last_price
                if not math.isfinite(last_price) or last_price <= 0:
                    return None
                if not math.isfinite(open_price) or open_price <= 0:
                    open_price = last_price
                chg = ((last_price - open_price) / open_price * 100.0) if open_price > 0 else 0.0
                fb = fallback_by_symbol[symbol]
                return AssetQuote(
                    symbol=symbol,
                    name=name,
                    asset_class="crypto",
                    price_eur=round(last_price, 2),
                    change_24h_pct=round(chg, 2),
                    yield_pct=fb.yield_pct,
                    min_order_eur=1.0,
                    fee_hint=fb.fee_hint,
                    source="coinbase-live",
                    is_live=True,
                )
            except Exception:
                return None

        results = await asyncio.gather(
            *(_one(symbol, name, product_id) for symbol, name, product_id in _ASSET_META.values())
        )
        return [q for q in results if q is not None]

    async def fetch_quotes(self, live: bool = False, force_refresh: bool = False) -> list[AssetQuote]:
        """Obtiene BTC/EUR, ETH/EUR y SOL/EUR con timeout corto y doble respaldo."""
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
                try:
                    response = await client.get(COINGECKO_URL, timeout=1.5)
                    response.raise_for_status()
                    payload = response.json()
                    if isinstance(payload, dict):
                        quotes: list[AssetQuote] = []
                        fallback_by_symbol = {q.symbol: q for q in _fallback_quotes()}
                        for coin_id, (symbol, name, _) in _ASSET_META.items():
                            coin_data = payload.get(coin_id)
                            if not isinstance(coin_data, dict) or coin_data.get("eur") is None:
                                continue
                            raw_price = float(coin_data["eur"])
                            if not math.isfinite(raw_price) or raw_price <= 0:
                                continue
                            raw_chg = coin_data.get("eur_24h_change")
                            chg_val = float(raw_chg) if raw_chg is not None else 0.0
                            if not math.isfinite(chg_val):
                                chg_val = 0.0
                            fb = fallback_by_symbol[symbol]
                            quotes.append(
                                AssetQuote(
                                    symbol=symbol,
                                    name=name,
                                    asset_class="crypto",
                                    price_eur=round(raw_price, 2),
                                    change_24h_pct=round(chg_val, 2),
                                    yield_pct=fb.yield_pct,
                                    min_order_eur=1.0,
                                    fee_hint=fb.fee_hint,
                                    source="coingecko-live",
                                    is_live=True,
                                )
                            )

                        if len(quotes) == len(_ASSET_META):
                            if self.cache is not None:
                                self.cache.set(CACHE_KEY, [q.model_dump() for q in quotes])
                            return quotes
                except Exception:
                    pass

                # Respaldo vivo automático en Coinbase Exchange (sin API key ni 429 frecuente)
                cb_quotes = await self._fetch_coinbase_live(client)
                if len(cb_quotes) == len(_ASSET_META):
                    if self.cache is not None:
                        self.cache.set(CACHE_KEY, [q.model_dump() for q in cb_quotes])
                    return cb_quotes
        except Exception:
            pass

        return _fallback_quotes()
