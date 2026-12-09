"""Conectores multi-activo en EUR y agregador paralelo MarketSnapshot."""

from __future__ import annotations

import asyncio
from pathlib import Path

from pydantic import BaseModel

from micro_terminal.connectors.base import AssetQuote, MarketConnector, SQLiteQuoteCache
from micro_terminal.connectors.bonds import BondsConnector, YieldCurvePoint
from micro_terminal.connectors.crypto import CryptoConnector
from micro_terminal.connectors.equities import EquitiesConnector
from micro_terminal.connectors.forex import ForexConnector
from micro_terminal.connectors.real_estate import RealEstateConnector


class MarketSnapshot(BaseModel):
    """Instantánea agregada de los 5 mercados en EUR más métricas de spread."""

    quotes: list[AssetQuote]
    yield_curve: list[YieldCurvePoint]
    reit_avg_yield_pct: float
    bond_10y_yield_pct: float
    reit_vs_bond10y_spread_pct: float
    live_requested: bool


async def fetch_market_snapshot(
    live: bool = False,
    cache_db_path: Path | None = None,
    ttl_sec: int = 300,
) -> MarketSnapshot:
    """Ejecuta los 5 conectores en paralelo y calcula el spread REIT vs Bono 10Y."""
    cache = SQLiteQuoteCache(db_path=cache_db_path, ttl_sec=ttl_sec) if cache_db_path else None

    crypto = CryptoConnector(cache=cache)
    equities = EquitiesConnector(cache=cache)
    forex = ForexConnector(cache=cache)
    bonds = BondsConnector(cache=cache)
    real_estate = RealEstateConnector(cache=cache)

    (
        crypto_quotes,
        equities_quotes,
        forex_quotes,
        bonds_quotes,
        reit_quotes,
        yield_curve,
    ) = await asyncio.gather(
        crypto.fetch_quotes(live=live),
        equities.fetch_quotes(live=live),
        forex.fetch_quotes(live=live),
        bonds.fetch_quotes(live=live),
        real_estate.fetch_quotes(live=live),
        bonds.fetch_yield_curve(live=live),
    )

    all_quotes = [
        *crypto_quotes,
        *equities_quotes,
        *forex_quotes,
        *bonds_quotes,
        *reit_quotes,
    ]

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

    return MarketSnapshot(
        quotes=all_quotes,
        yield_curve=yield_curve,
        reit_avg_yield_pct=reit_avg_yield_pct,
        bond_10y_yield_pct=bond_10y_yield_pct,
        reit_vs_bond10y_spread_pct=reit_vs_bond10y_spread_pct,
        live_requested=live,
    )


__all__ = [
    "AssetQuote",
    "BondsConnector",
    "CryptoConnector",
    "EquitiesConnector",
    "ForexConnector",
    "MarketConnector",
    "MarketSnapshot",
    "RealEstateConnector",
    "SQLiteQuoteCache",
    "YieldCurvePoint",
    "fetch_market_snapshot",
]
