"""Conector gratuito de acciones y ETFs UCITS normalizados en EUR."""

from __future__ import annotations

import asyncio
import math
from urllib.parse import quote

from micro_terminal.connectors.base import AssetQuote, SQLiteQuoteCache

try:
    import httpx
except ImportError:  # pragma: no cover
    httpx = None  # type: ignore[assignment]

CACHE_KEY = "equities:quotes:v2"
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
        AssetQuote(
            symbol="SPY",
            name="SPDR S&P 500 ETF Trust — S&P 500 (EUR eq.)",
            asset_class="equities",
            price_eur=552.40,
            change_24h_pct=0.58,
            yield_pct=1.22,
            min_order_eur=1.0,
            fee_hint="0% fraccionado / 0.09% TER",
            source="equities-fallback",
            is_live=False,
        ),
        AssetQuote(
            symbol="VUAA.DE",
            name="Vanguard S&P 500 UCITS ETF (EUR)",
            asset_class="equities",
            price_eur=108.65,
            change_24h_pct=0.61,
            yield_pct=1.24,
            min_order_eur=1.0,
            fee_hint="0% plan ahorro ETF / 0.07% TER",
            source="equities-fallback",
            is_live=False,
        ),
        AssetQuote(
            symbol="PLTR",
            name="Palantir Technologies Inc. (EUR eq.)",
            asset_class="equities",
            price_eur=76.40,
            change_24h_pct=2.35,
            yield_pct=0.0,
            min_order_eur=1.0,
            fee_hint="0% fraccionado desde 1 EUR",
            source="equities-fallback",
            is_live=False,
        ),
        AssetQuote(
            symbol="IONQ",
            name="IonQ Inc. — Quantum Computing (EUR eq.)",
            asset_class="equities",
            price_eur=34.80,
            change_24h_pct=3.10,
            yield_pct=0.0,
            min_order_eur=1.0,
            fee_hint="0% fraccionado desde 1 EUR",
            source="equities-fallback",
            is_live=False,
        ),
        AssetQuote(
            symbol="NVDA",
            name="NVIDIA Corp. (EUR eq.)",
            asset_class="equities",
            price_eur=126.90,
            change_24h_pct=1.84,
            yield_pct=0.03,
            min_order_eur=1.0,
            fee_hint="0% fraccionado desde 1 EUR",
            source="equities-fallback",
            is_live=False,
        ),
        AssetQuote(
            symbol="QCOM",
            name="QUALCOMM Inc. (EUR eq.)",
            asset_class="equities",
            price_eur=149.30,
            change_24h_pct=0.92,
            yield_pct=2.12,
            min_order_eur=1.0,
            fee_hint="0% fraccionado desde 1 EUR",
            source="equities-fallback",
            is_live=False,
        ),
        AssetQuote(
            symbol="MP",
            name="MP Materials Corp. — Rare Earths (EUR eq.)",
            asset_class="equities",
            price_eur=21.45,
            change_24h_pct=1.28,
            yield_pct=0.0,
            min_order_eur=1.0,
            fee_hint="0% fraccionado desde 1 EUR",
            source="equities-fallback",
            is_live=False,
        ),
        AssetQuote(
            symbol="AMD",
            name="Advanced Micro Devices Inc. (EUR eq.)",
            asset_class="equities",
            price_eur=112.60,
            change_24h_pct=1.40,
            yield_pct=0.0,
            min_order_eur=1.0,
            fee_hint="0% fraccionado desde 1 EUR",
            source="equities-fallback",
            is_live=False,
        ),
        AssetQuote(
            symbol="AVGO",
            name="Broadcom Inc. (EUR eq.)",
            asset_class="equities",
            price_eur=204.50,
            change_24h_pct=1.18,
            yield_pct=1.15,
            min_order_eur=1.0,
            fee_hint="0% fraccionado desde 1 EUR",
            source="equities-fallback",
            is_live=False,
        ),
        AssetQuote(
            symbol="TSM",
            name="TSMC ADR — Taiwan Semiconductor (EUR eq.)",
            asset_class="equities",
            price_eur=182.30,
            change_24h_pct=1.05,
            yield_pct=1.45,
            min_order_eur=1.0,
            fee_hint="0% fraccionado desde 1 EUR",
            source="equities-fallback",
            is_live=False,
        ),
        AssetQuote(
            symbol="RGTI",
            name="Rigetti Computing Inc. — Quantum (EUR eq.)",
            asset_class="equities",
            price_eur=9.85,
            change_24h_pct=2.75,
            yield_pct=0.0,
            min_order_eur=1.0,
            fee_hint="0% fraccionado desde 1 EUR",
            source="equities-fallback",
            is_live=False,
        ),
        AssetQuote(
            symbol="QBTS",
            name="D-Wave Quantum Inc. (EUR eq.)",
            asset_class="equities",
            price_eur=6.40,
            change_24h_pct=1.90,
            yield_pct=0.0,
            min_order_eur=1.0,
            fee_hint="0% fraccionado desde 1 EUR",
            source="equities-fallback",
            is_live=False,
        ),
        AssetQuote(
            symbol="AAPL",
            name="Apple Inc. (EUR eq.)",
            asset_class="equities",
            price_eur=218.50,
            change_24h_pct=0.65,
            yield_pct=0.45,
            min_order_eur=1.0,
            fee_hint="0% fraccionado desde 1 EUR",
            source="equities-fallback",
            is_live=False,
        ),
        AssetQuote(
            symbol="GOOGL",
            name="Alphabet Inc. Class A (EUR eq.)",
            asset_class="equities",
            price_eur=176.20,
            change_24h_pct=0.88,
            yield_pct=0.42,
            min_order_eur=1.0,
            fee_hint="0% fraccionado desde 1 EUR",
            source="equities-fallback",
            is_live=False,
        ),
        AssetQuote(
            symbol="AMZN",
            name="Amazon.com Inc. (EUR eq.)",
            asset_class="equities",
            price_eur=206.80,
            change_24h_pct=1.12,
            yield_pct=0.0,
            min_order_eur=1.0,
            fee_hint="0% fraccionado desde 1 EUR",
            source="equities-fallback",
            is_live=False,
        ),
        AssetQuote(
            symbol="META",
            name="Meta Platforms Inc. (EUR eq.)",
            asset_class="equities",
            price_eur=594.00,
            change_24h_pct=0.94,
            yield_pct=0.35,
            min_order_eur=1.0,
            fee_hint="0% fraccionado desde 1 EUR",
            source="equities-fallback",
            is_live=False,
        ),
        AssetQuote(
            symbol="TSLA",
            name="Tesla Inc. (EUR eq.)",
            asset_class="equities",
            price_eur=352.40,
            change_24h_pct=-0.72,
            yield_pct=0.0,
            min_order_eur=1.0,
            fee_hint="0% fraccionado desde 1 EUR",
            source="equities-fallback",
            is_live=False,
        ),
        AssetQuote(
            symbol="EQQQ.DE",
            name="Invesco EQQQ Nasdaq-100 UCITS ETF (EUR)",
            asset_class="equities",
            price_eur=472.30,
            change_24h_pct=0.82,
            yield_pct=0.55,
            min_order_eur=1.0,
            fee_hint="0% plan ahorro ETF / 0.30% TER",
            source="equities-fallback",
            is_live=False,
        ),
        AssetQuote(
            symbol="SAP.DE",
            name="SAP SE (XETRA)",
            asset_class="equities",
            price_eur=248.60,
            change_24h_pct=0.68,
            yield_pct=0.95,
            min_order_eur=1.0,
            fee_hint="0% fraccionado desde 1 EUR",
            source="equities-fallback",
            is_live=False,
        ),
        AssetQuote(
            symbol="SAN.MC",
            name="Banco Santander S.A. (BME)",
            asset_class="equities",
            price_eur=5.18,
            change_24h_pct=0.45,
            yield_pct=3.95,
            min_order_eur=1.0,
            fee_hint="0% fraccionado desde 1 EUR",
            source="equities-fallback",
            is_live=False,
        ),
        AssetQuote(
            symbol="IBE.MC",
            name="Iberdrola S.A. (BME)",
            asset_class="equities",
            price_eur=13.62,
            change_24h_pct=0.32,
            yield_pct=4.35,
            min_order_eur=1.0,
            fee_hint="0% fraccionado desde 1 EUR",
            source="equities-fallback",
            is_live=False,
        ),
        AssetQuote(
            symbol="ITX.MC",
            name="Industria de Diseño Textil — Inditex (BME)",
            asset_class="equities",
            price_eur=51.40,
            change_24h_pct=0.54,
            yield_pct=3.05,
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
            url = YAHOO_CHART_URL.format(symbol=quote(fallback.symbol, safe="=-."))
            resp = await client.get(url, headers={"User-Agent": "micro-terminal/0.5"})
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
            rounded_price = round(price_eur, 4 if price_eur < 10 else 2)
            return fallback.model_copy(
                update={
                    "price_eur": rounded_price,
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
        """Obtiene el catálogo ampliado de ETFs y acciones globales/UE en EUR."""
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
            limits = httpx.Limits(max_connections=30, max_keepalive_connections=15)
            async with httpx.AsyncClient(timeout=2.5, limits=limits) as client:
                quotes = await asyncio.gather(
                    *(self._fetch_single_yahoo(client, fb, rates) for fb in fallbacks)
                )
            result = list(quotes)
            if any(q.is_live for q in result) and self.cache is not None:
                self.cache.set(CACHE_KEY, [q.model_dump() for q in result])
            return result
        except Exception:
            return fallbacks
