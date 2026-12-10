"""Conectores multi-activo en EUR y agregador paralelo MarketSnapshot."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, Field

from micro_terminal.connectors.base import AssetQuote, MarketConnector, SQLiteQuoteCache
from micro_terminal.connectors.bonds import BondsConnector, YieldCurvePoint
from micro_terminal.connectors.crypto import CryptoConnector
from micro_terminal.connectors.equities import EquitiesConnector
from micro_terminal.connectors.forex import ForexConnector
from micro_terminal.connectors.history import (
    ChartInterval,
    ChartRange,
    HistoricalCandle,
    HistoricalCandlesConnector,
    HistoricalSeries,
    OhlcvCandle,
    OhlcvChartSeries,
    SQLiteCandleStore,
)
from micro_terminal.connectors.macro import MacroConnector, MacroIndicator, MacroSnapshot
from micro_terminal.connectors.real_estate import RealEstateConnector
from micro_terminal.connectors.sentiment import FearGreedReading, SentimentConnector
from micro_terminal.connectors.watchlist import (
    CustomTickerCreate,
    CustomTickerItem,
    CustomWatchlistConnector,
    CustomWatchlistStore,
)
from micro_terminal.integrations.tradingview import (
    resolve_market_info_url,
    resolve_tradingview_url,
)


class MarketSnapshot(BaseModel):
    """Instantánea agregada de los 5 mercados en EUR más métricas macro, sentimiento y estado de feeds."""

    quotes: list[AssetQuote]
    yield_curve: list[YieldCurvePoint]
    reit_avg_yield_pct: float
    bond_10y_yield_pct: float
    reit_vs_bond10y_spread_pct: float
    live_requested: bool
    fetched_at: str = ""
    live_count: int = 0
    total_count: int = 0
    feed_status: dict[str, str] = Field(default_factory=dict)
    fear_greed: FearGreedReading | None = None
    macro: MacroSnapshot | None = None


def _attach_urls(quotes: list[AssetQuote]) -> list[AssetQuote]:
    enriched: list[AssetQuote] = []
    for q in quotes:
        tv_url = q.tradingview_url or resolve_tradingview_url(q.symbol)
        info_url = q.info_url or resolve_market_info_url(q.symbol, q.asset_class)
        enriched.append(q.model_copy(update={"tradingview_url": tv_url, "info_url": info_url}))
    return enriched


def _class_feed_status(quotes: list[AssetQuote]) -> str:
    if not quotes:
        return "fallback"
    live_n = sum(1 for q in quotes if q.is_live)
    if live_n == len(quotes):
        return "live"
    if live_n > 0:
        return "partial"
    return "fallback"


async def fetch_market_snapshot(
    live: bool = False,
    cache_db_path: Path | None = None,
    ttl_sec: int = 300,
    force_refresh: bool = False,
    fred_api_key: str | None = None,
    watchlist_db_path: Path | None = None,
) -> MarketSnapshot:
    """Ejecuta los conectores multi-activo, watchlist manual, macro BCE y sentimiento en paralelo."""
    cache = SQLiteQuoteCache(db_path=cache_db_path, ttl_sec=ttl_sec) if cache_db_path else None

    crypto = CryptoConnector(cache=cache)
    equities = EquitiesConnector(cache=cache)
    forex = ForexConnector(cache=cache)
    bonds = BondsConnector(cache=cache)
    real_estate = RealEstateConnector(cache=cache)
    sentiment = SentimentConnector(cache=cache)
    macro_conn = MacroConnector(cache=cache, fred_api_key=fred_api_key)

    # Primero obtenemos FX, crypto, bonos, sentimiento Fear & Greed y macro BCE en paralelo.
    forex_quotes, crypto_quotes, bonds_quotes, yield_curve, fear_greed, macro = (
        await asyncio.gather(
            forex.fetch_quotes(live=live, force_refresh=force_refresh),
            crypto.fetch_quotes(live=live, force_refresh=force_refresh),
            bonds.fetch_quotes(live=live, force_refresh=force_refresh),
            bonds.fetch_yield_curve(live=live, force_refresh=force_refresh),
            sentiment.fetch_fear_greed(live=live, force_refresh=force_refresh),
            macro_conn.fetch_macro(live=live, force_refresh=force_refresh),
        )
    )

    fx_rates: dict[str, float] = {}
    for fq in forex_quotes:
        if fq.symbol == "EUR/USD" and fq.price_eur > 0:
            fx_rates["USD"] = fq.price_eur
        elif fq.symbol == "EUR/GBP" and fq.price_eur > 0:
            fx_rates["GBP"] = fq.price_eur
        elif fq.symbol == "EUR/CHF" and fq.price_eur > 0:
            fx_rates["CHF"] = fq.price_eur
        elif fq.symbol == "EUR/JPY" and fq.price_eur > 0:
            fx_rates["JPY"] = fq.price_eur
        elif fq.symbol == "EUR/MXN" and fq.price_eur > 0:
            fx_rates["MXN"] = fq.price_eur

    equities_quotes, reit_quotes = await asyncio.gather(
        equities.fetch_quotes(live=live, force_refresh=force_refresh, fx_rates=fx_rates),
        real_estate.fetch_quotes(live=live, force_refresh=force_refresh, fx_rates=fx_rates),
    )

    builtin_quotes = [
        *crypto_quotes,
        *equities_quotes,
        *forex_quotes,
        *bonds_quotes,
        *reit_quotes,
    ]
    custom_quotes: list[AssetQuote] = []
    if watchlist_db_path is not None:
        try:
            builtin_syms = {q.symbol.upper() for q in builtin_quotes}
            wl_conn = CustomWatchlistConnector(CustomWatchlistStore(watchlist_db_path))
            custom_quotes = await wl_conn.fetch_quotes(
                live=live,
                fx_rates=fx_rates,
                exclude_symbols=builtin_syms,
            )
        except Exception:
            custom_quotes = []

    all_quotes = _attach_urls([*builtin_quotes, *custom_quotes])

    reit_yields = [q.yield_pct for q in reit_quotes if q.yield_pct is not None]
    reit_avg_yield_pct = round(sum(reit_yields) / len(reit_yields), 2) if reit_yields else 0.0

    bond_10y_yield_pct = next(
        (pt.yield_pct for pt in yield_curve if pt.maturity == "10Y"),
        None,
    )
    if bond_10y_yield_pct is None:
        bond_10y_yield_pct = next(
            (q.yield_pct for q in bonds_quotes if q.symbol == "DE10Y" and q.yield_pct is not None),
            0.0,
        )
    bond_10y_yield_pct = round(float(bond_10y_yield_pct), 2)

    reit_vs_bond10y_spread_pct = round(reit_avg_yield_pct - bond_10y_yield_pct, 2)
    live_count = sum(1 for q in all_quotes if q.is_live)
    feed_status = {
        "crypto": _class_feed_status(crypto_quotes),
        "equities": _class_feed_status(equities_quotes),
        "forex": _class_feed_status(forex_quotes),
        "bonds": _class_feed_status(bonds_quotes),
        "real_estate": _class_feed_status(reit_quotes),
        "sentiment": "live" if fear_greed.is_live else "fallback",
        "macro": "live" if macro.is_live else "fallback",
    }

    return MarketSnapshot(
        quotes=all_quotes,
        yield_curve=yield_curve,
        reit_avg_yield_pct=reit_avg_yield_pct,
        bond_10y_yield_pct=bond_10y_yield_pct,
        reit_vs_bond10y_spread_pct=reit_vs_bond10y_spread_pct,
        live_requested=live,
        fetched_at=datetime.now(UTC).isoformat(),
        live_count=live_count,
        total_count=len(all_quotes),
        feed_status=feed_status,
        fear_greed=fear_greed,
        macro=macro,
    )


__all__ = [
    "AssetQuote",
    "BondsConnector",
    "ChartInterval",
    "ChartRange",
    "CryptoConnector",
    "CustomTickerCreate",
    "CustomTickerItem",
    "CustomWatchlistConnector",
    "CustomWatchlistStore",
    "EquitiesConnector",
    "FearGreedReading",
    "ForexConnector",
    "HistoricalCandle",
    "HistoricalCandlesConnector",
    "HistoricalSeries",
    "MacroConnector",
    "MacroIndicator",
    "MacroSnapshot",
    "MarketConnector",
    "MarketSnapshot",
    "OhlcvCandle",
    "OhlcvChartSeries",
    "RealEstateConnector",
    "SQLiteCandleStore",
    "SQLiteQuoteCache",
    "SentimentConnector",
    "YieldCurvePoint",
    "fetch_market_snapshot",
]
