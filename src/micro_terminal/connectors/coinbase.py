"""Conector Coinbase Exchange (EUR) y comparador Coinbase Simple vs Advanced Trade."""

from __future__ import annotations

import asyncio
import math
from typing import Any

from pydantic import BaseModel

try:
    import httpx
except ImportError:  # pragma: no cover
    httpx = None  # type: ignore[assignment]

COINBASE_EXCHANGE_TICKER_URL = "https://api.exchange.coinbase.com/products/{product_id}/ticker"
DEFAULT_PRODUCTS: tuple[str, ...] = ("BTC-EUR", "ETH-EUR", "SOL-EUR")


class CoinbaseTicker(BaseModel):
    """Cotización de libro de órdenes en EUR de Coinbase Exchange."""

    product_id: str
    price_eur: float
    bid_eur: float
    ask_eur: float
    spread_bps: float
    volume_24h: float
    is_live: bool = False
    source: str = "coinbase-exchange-fallback"


class CoinbaseFeeComparison(BaseModel):
    """Comparativa de comisiones entre Coinbase Simple y Coinbase Advanced Limit Post-Only."""

    order_eur: float
    simple_fee_eur: float
    simple_effective_pct: float
    advanced_limit_fee_eur: float
    advanced_effective_pct: float
    annual_savings_eur: float
    recommendation: str


class CoinbaseSpreadReport(BaseModel):
    """Informe agregado de spreads de mercado y ahorro por ejecución avanzada."""

    tickers: list[CoinbaseTicker]
    comparison: CoinbaseFeeComparison


_FALLBACK_SPECS: dict[str, tuple[float, float, float, float]] = {
    "BTC-EUR": (88450.0, 88435.0, 88465.0, 1850.4),
    "ETH-EUR": (3125.0, 3124.2, 3125.8, 14200.0),
    "SOL-EUR": (184.5, 184.42, 184.58, 85400.0),
}


def _compute_spread_bps(bid: float, ask: float, price: float) -> float:
    if price <= 0:
        return 0.0
    return round(((ask - bid) / price) * 10000.0, 2)


def _fallback_ticker(product_id: str) -> CoinbaseTicker:
    price, bid, ask, vol = _FALLBACK_SPECS.get(product_id, (100.0, 99.95, 100.05, 1000.0))
    return CoinbaseTicker(
        product_id=product_id,
        price_eur=price,
        bid_eur=bid,
        ask_eur=ask,
        spread_bps=_compute_spread_bps(bid, ask, price),
        volume_24h=vol,
        is_live=False,
        source="coinbase-exchange-fallback",
    )


def compare_coinbase_execution(order_eur: float = 25.0) -> CoinbaseFeeComparison:
    """Compara Coinbase Simple frente a Coinbase Advanced Limit Post-Only (0.40% maker)."""
    raw_order = float(order_eur)
    amount = round(max(0.0, raw_order), 2) if math.isfinite(raw_order) else 0.0
    if amount <= 0.0:
        return CoinbaseFeeComparison(
            order_eur=0.0,
            simple_fee_eur=0.0,
            simple_effective_pct=0.0,
            advanced_limit_fee_eur=0.0,
            advanced_effective_pct=0.0,
            annual_savings_eur=0.0,
            recommendation="Introduce un importe semanal positivo para calcular el ahorro.",
        )

    if amount <= 10.0:
        simple_fee_eur = 0.99
    elif amount <= 25.0:
        simple_fee_eur = 1.99
    elif amount <= 50.0:
        simple_fee_eur = 2.99
    else:
        simple_fee_eur = round(max(2.99, amount * 0.0299), 2)

    advanced_limit_fee_eur = max(0.01, round(amount * 0.004, 2))
    simple_effective_pct = round((simple_fee_eur / amount) * 100.0, 2)
    advanced_effective_pct = round((advanced_limit_fee_eur / amount) * 100.0, 2)
    annual_savings_eur = round((simple_fee_eur - advanced_limit_fee_eur) * 52.0, 2)

    recommendation = (
        f"Usa Coinbase Advanced con orden Limit Post-Only (0,40% maker = {advanced_limit_fee_eur:.2f} EUR) "
        f"en lugar de Coinbase Simple ({simple_fee_eur:.2f} EUR, {simple_effective_pct:.2f}% efectivo). "
        f"En DCA semanal de {amount:.2f} EUR ahorras {annual_savings_eur:.2f} EUR al año (52 semanas)."
    )

    return CoinbaseFeeComparison(
        order_eur=amount,
        simple_fee_eur=simple_fee_eur,
        simple_effective_pct=simple_effective_pct,
        advanced_limit_fee_eur=advanced_limit_fee_eur,
        advanced_effective_pct=advanced_effective_pct,
        annual_savings_eur=annual_savings_eur,
        recommendation=recommendation,
    )


class CoinbaseConnector:
    """Conector asíncrono de tickers EUR para Coinbase Exchange con respaldo offline."""

    def __init__(
        self,
        timeout: float = 2.5,
        transport: Any | None = None,
    ) -> None:
        self.timeout = min(2.5, max(0.1, float(timeout)))
        self.transport = transport

    async def _fetch_one(self, client: httpx.AsyncClient, product_id: str) -> CoinbaseTicker:
        try:
            url = COINBASE_EXCHANGE_TICKER_URL.format(product_id=product_id)
            response = await client.get(url)
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict):
                return _fallback_ticker(product_id)

            price = float(payload["price"])
            bid = float(payload["bid"])
            ask = float(payload["ask"])
            volume = float(payload.get("volume", 0.0) or 0.0)
            if (
                not all(math.isfinite(v) for v in (price, bid, ask, volume))
                or price <= 0.0
                or bid <= 0.0
                or ask <= 0.0
                or bid > ask
                or volume < 0.0
            ):
                return _fallback_ticker(product_id)

            return CoinbaseTicker(
                product_id=product_id,
                price_eur=round(price, 4),
                bid_eur=round(bid, 4),
                ask_eur=round(ask, 4),
                spread_bps=_compute_spread_bps(bid, ask, price),
                volume_24h=round(volume, 4),
                is_live=True,
                source="coinbase-exchange-live",
            )
        except Exception:
            return _fallback_ticker(product_id)

    async def fetch_tickers(
        self,
        live: bool = False,
        products: tuple[str, ...] = DEFAULT_PRODUCTS,
    ) -> list[CoinbaseTicker]:
        """Obtiene tickers en EUR en paralelo desde Coinbase Exchange o cae a respaldo."""
        if not live or httpx is None:
            return [_fallback_ticker(product_id) for product_id in products]

        client_kwargs: dict[str, Any] = {"timeout": self.timeout}
        if self.transport is not None:
            client_kwargs["transport"] = self.transport

        try:
            async with httpx.AsyncClient(**client_kwargs) as client:
                tickers = await asyncio.gather(
                    *(self._fetch_one(client, product_id) for product_id in products)
                )
            return list(tickers)
        except Exception:
            return [_fallback_ticker(product_id) for product_id in products]

    async def fetch_spread_report(
        self,
        live: bool = False,
        order_eur: float = 25.0,
    ) -> CoinbaseSpreadReport:
        """Devuelve los spreads actuales junto a la comparativa de comisiones Coinbase."""
        tickers = await self.fetch_tickers(live=live)
        comparison = compare_coinbase_execution(order_eur=order_eur)
        return CoinbaseSpreadReport(tickers=tickers, comparison=comparison)
