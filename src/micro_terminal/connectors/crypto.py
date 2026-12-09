"""Conector gratuito de criptomonedas en EUR vía CoinGecko con respaldo offline."""

from __future__ import annotations

from micro_terminal.connectors.base import AssetQuote, SQLiteQuoteCache

try:
    import httpx
except ImportError:  # pragma: no cover
    httpx = None  # type: ignore[assignment]

COINGECKO_URL = (
    "https://api.coingecko.com/api/v3/simple/price"
    "?ids=bitcoin,ethereum,solana&vs_currencies=eur&include_24hr_change=true"
)
CACHE_KEY = "crypto:quotes:v1"

_ASSET_META: dict[str, tuple[str, str]] = {
    "bitcoin": ("BTC/EUR", "Bitcoin"),
    "ethereum": ("ETH/EUR", "Ethereum"),
    "solana": ("SOL/EUR", "Solana"),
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
    """Conector de criptoactivos normalizados en EUR."""

    def __init__(self, cache: SQLiteQuoteCache | None = None) -> None:
        self.cache = cache

    async def fetch_quotes(self, live: bool = False) -> list[AssetQuote]:
        """Obtiene BTC/EUR, ETH/EUR y SOL/EUR con timeout corto y respaldo seguro."""
        if not live:
            return _fallback_quotes()

        if self.cache is not None:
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
                response = await client.get(COINGECKO_URL)
                response.raise_for_status()
                payload = response.json()

            quotes: list[AssetQuote] = []
            fallback_by_symbol = {q.symbol: q for q in _fallback_quotes()}
            for coin_id, (symbol, name) in _ASSET_META.items():
                coin_data = payload.get(coin_id)
                if not isinstance(coin_data, dict) or "eur" not in coin_data:
                    continue
                price_eur = round(float(coin_data["eur"]), 2)
                change_24h = round(float(coin_data.get("eur_24h_change", 0.0)), 2)
                fb = fallback_by_symbol[symbol]
                quotes.append(
                    AssetQuote(
                        symbol=symbol,
                        name=name,
                        asset_class="crypto",
                        price_eur=price_eur,
                        change_24h_pct=change_24h,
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

        return _fallback_quotes()
