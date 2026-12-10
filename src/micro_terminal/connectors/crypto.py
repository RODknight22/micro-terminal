"""Conector gratuito de criptomonedas en EUR vía CoinGecko con respaldo offline."""

from __future__ import annotations

import asyncio
import math

from micro_terminal.connectors.base import AssetQuote, SQLiteQuoteCache

try:
    import httpx
except ImportError:  # pragma: no cover
    httpx = None  # type: ignore[assignment]

_ASSET_META: dict[str, tuple[str, str, str]] = {
    "bitcoin": ("BTC/EUR", "Bitcoin", "BTC-EUR"),
    "ethereum": ("ETH/EUR", "Ethereum", "ETH-EUR"),
    "solana": ("SOL/EUR", "Solana", "SOL-EUR"),
    "ripple": ("XRP/EUR", "XRP", "XRP-EUR"),
    "cardano": ("ADA/EUR", "Cardano", "ADA-EUR"),
    "avalanche-2": ("AVAX/EUR", "Avalanche", "AVAX-EUR"),
    "chainlink": ("LINK/EUR", "Chainlink", "LINK-EUR"),
    "polkadot": ("DOT/EUR", "Polkadot", "DOT-EUR"),
    "dogecoin": ("DOGE/EUR", "Dogecoin", "DOGE-EUR"),
    "sui": ("SUI/EUR", "Sui", "SUI-EUR"),
    "render-token": ("RENDER/EUR", "Render", "RENDER-EUR"),
    "near": ("NEAR/EUR", "NEAR Protocol", "NEAR-EUR"),
}

COINGECKO_URL = (
    "https://api.coingecko.com/api/v3/simple/price"
    f"?ids={','.join(_ASSET_META.keys())}&vs_currencies=eur&include_24hr_change=true"
)
COINBASE_STATS_URL = "https://api.exchange.coinbase.com/products/{product_id}/stats"
CACHE_KEY = "crypto:quotes:v2"


def _round_crypto_eur(price: float) -> float:
    return round(price, 4 if price < 10.0 else 2)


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
        AssetQuote(
            symbol="XRP/EUR",
            name="XRP",
            asset_class="crypto",
            price_eur=2.34,
            change_24h_pct=1.15,
            yield_pct=None,
            min_order_eur=1.0,
            fee_hint="0.1% - 0.5% cripto / desde 1 EUR",
            source="coingecko-fallback",
            is_live=False,
        ),
        AssetQuote(
            symbol="ADA/EUR",
            name="Cardano",
            asset_class="crypto",
            price_eur=0.892,
            change_24h_pct=0.72,
            yield_pct=3.1,
            min_order_eur=1.0,
            fee_hint="0.1% - 0.5% cripto / desde 1 EUR",
            source="coingecko-fallback",
            is_live=False,
        ),
        AssetQuote(
            symbol="AVAX/EUR",
            name="Avalanche",
            asset_class="crypto",
            price_eur=34.20,
            change_24h_pct=0.95,
            yield_pct=4.8,
            min_order_eur=1.0,
            fee_hint="0.1% - 0.5% cripto / desde 1 EUR",
            source="coingecko-fallback",
            is_live=False,
        ),
        AssetQuote(
            symbol="LINK/EUR",
            name="Chainlink",
            asset_class="crypto",
            price_eur=21.60,
            change_24h_pct=1.65,
            yield_pct=None,
            min_order_eur=1.0,
            fee_hint="0.1% - 0.5% cripto / desde 1 EUR",
            source="coingecko-fallback",
            is_live=False,
        ),
        AssetQuote(
            symbol="DOT/EUR",
            name="Polkadot",
            asset_class="crypto",
            price_eur=6.45,
            change_24h_pct=-0.38,
            yield_pct=7.5,
            min_order_eur=1.0,
            fee_hint="0.1% - 0.5% cripto / desde 1 EUR",
            source="coingecko-fallback",
            is_live=False,
        ),
        AssetQuote(
            symbol="DOGE/EUR",
            name="Dogecoin",
            asset_class="crypto",
            price_eur=0.314,
            change_24h_pct=0.54,
            yield_pct=None,
            min_order_eur=1.0,
            fee_hint="0.1% - 0.5% cripto / desde 1 EUR",
            source="coingecko-fallback",
            is_live=False,
        ),
        AssetQuote(
            symbol="SUI/EUR",
            name="Sui",
            asset_class="crypto",
            price_eur=3.85,
            change_24h_pct=2.10,
            yield_pct=2.8,
            min_order_eur=1.0,
            fee_hint="0.1% - 0.5% cripto / desde 1 EUR",
            source="coingecko-fallback",
            is_live=False,
        ),
        AssetQuote(
            symbol="RENDER/EUR",
            name="Render",
            asset_class="crypto",
            price_eur=6.90,
            change_24h_pct=1.80,
            yield_pct=None,
            min_order_eur=1.0,
            fee_hint="0.1% - 0.5% cripto / desde 1 EUR",
            source="coingecko-fallback",
            is_live=False,
        ),
        AssetQuote(
            symbol="NEAR/EUR",
            name="NEAR Protocol",
            asset_class="crypto",
            price_eur=5.15,
            change_24h_pct=0.92,
            yield_pct=6.2,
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

    async def _fetch_coinbase_live(
        self,
        client: httpx.AsyncClient,
        target_symbols: set[str] | None = None,
    ) -> dict[str, AssetQuote]:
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
                    price_eur=_round_crypto_eur(last_price),
                    change_24h_pct=round(chg, 2),
                    yield_pct=fb.yield_pct,
                    min_order_eur=1.0,
                    fee_hint=fb.fee_hint,
                    source="coinbase-live",
                    is_live=True,
                )
            except Exception:
                return None

        items = [
            (symbol, name, product_id)
            for symbol, name, product_id in _ASSET_META.values()
            if target_symbols is None or symbol in target_symbols
        ]
        if not items:
            return {}
        results = await asyncio.gather(
            *(_one(symbol, name, product_id) for symbol, name, product_id in items)
        )
        return {q.symbol: q for q in results if q is not None}

    async def fetch_quotes(self, live: bool = False, force_refresh: bool = False) -> list[AssetQuote]:
        """Obtiene el catálogo ampliado de 12 tokens en EUR con doble respaldo."""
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

        fallback_by_symbol = {q.symbol: q for q in fallbacks}
        resolved_by_symbol: dict[str, AssetQuote] = {}

        try:
            limits = httpx.Limits(max_connections=20, max_keepalive_connections=12)
            async with httpx.AsyncClient(timeout=2.5, limits=limits) as client:
                try:
                    response = await client.get(COINGECKO_URL, timeout=1.6)
                    response.raise_for_status()
                    payload = response.json()
                    if isinstance(payload, dict):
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
                            resolved_by_symbol[symbol] = AssetQuote(
                                symbol=symbol,
                                name=name,
                                asset_class="crypto",
                                price_eur=_round_crypto_eur(raw_price),
                                change_24h_pct=round(chg_val, 2),
                                yield_pct=fb.yield_pct,
                                min_order_eur=1.0,
                                fee_hint=fb.fee_hint,
                                source="coingecko-live",
                                is_live=True,
                            )
                except Exception:
                    pass

                missing = {
                    symbol
                    for symbol, _, _ in _ASSET_META.values()
                    if symbol not in resolved_by_symbol
                }
                if missing:
                    cb_map = await self._fetch_coinbase_live(client, target_symbols=missing)
                    resolved_by_symbol.update(cb_map)
        except Exception:
            pass

        final_quotes = [
            resolved_by_symbol.get(fb.symbol, fb)
            for fb in fallbacks
        ]
        if any(q.is_live for q in final_quotes) and self.cache is not None:
            self.cache.set(CACHE_KEY, [q.model_dump() for q in final_quotes])
        return final_quotes
