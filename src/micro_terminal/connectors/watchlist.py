"""Watchlist manual persistente en SQLite con resolución en vivo a EUR."""

from __future__ import annotations

import asyncio
import math
import re
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

from pydantic import BaseModel, Field, field_validator

from micro_terminal.connectors.base import AssetQuote
from micro_terminal.integrations.tradingview import (
    resolve_market_info_url,
    resolve_tradingview_url,
)

try:
    import httpx
except ImportError:  # pragma: no cover
    httpx = None  # type: ignore[assignment]

AssetClass = Literal["crypto", "equities", "forex", "bonds", "real_estate"]
AssetClassInput = Literal["auto", "crypto", "equities", "forex", "bonds", "real_estate"]

_SYMBOL_RE = re.compile(r"^[A-Z0-9.\-^/=]+$")
COINBASE_STATS_URL = "https://api.exchange.coinbase.com/products/{product_id}/stats"
YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?interval=1d&range=5d"

_FALLBACK_FX_RATES: dict[str, float] = {
    "USD": 1.0845,
    "GBP": 0.8542,
    "CHF": 0.9468,
    "JPY": 162.45,
    "MXN": 21.38,
    "CAD": 1.4920,
    "AUD": 1.6640,
}


def _round_price_eur(price: float, asset_class: str) -> float:
    if asset_class == "forex":
        return round(price, 4)
    return round(price, 4 if price < 10.0 else 2)


def _convert_to_eur(price: float, raw_currency: str, fx_rates: dict[str, float]) -> float | None:
    if not math.isfinite(price) or price <= 0.0:
        return None
    if raw_currency in {"GBp", "GBX", "GBx"}:
        gbp_per_eur = fx_rates.get("GBP", _FALLBACK_FX_RATES["GBP"])
        return (price / 100.0) / gbp_per_eur if gbp_per_eur > 0 else None
    ccy = raw_currency.strip().upper()
    if ccy == "EUR":
        return price
    rate = fx_rates.get(ccy)
    if rate is not None and rate > 0.0:
        return price / rate
    return None


class CustomTickerCreate(BaseModel):
    """Petición validada para añadir o actualizar un activo manual en la watchlist."""

    symbol: str = Field(min_length=1, max_length=32)
    name: str = Field(default="", max_length=80)
    asset_class: AssetClassInput = "auto"
    fallback_price_eur: float | None = Field(
        default=None,
        gt=0.0,
        le=10_000_000.0,
        allow_inf_nan=False,
    )

    @field_validator("symbol")
    @classmethod
    def _validate_symbol(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if not cleaned:
            raise ValueError("symbol no puede estar vacío.")
        if any(ord(ch) < 32 for ch in cleaned):
            raise ValueError("symbol contiene caracteres de control no permitidos.")
        if ".." in cleaned or cleaned.startswith("/") or cleaned.endswith("/"):
            raise ValueError("symbol contiene una ruta inválida.")
        if not _SYMBOL_RE.match(cleaned):
            raise ValueError(
                "symbol solo admite letras, números y '.', '-', '^', '/', '='."
            )
        return cleaned

    @field_validator("name")
    @classmethod
    def _clean_name(cls, value: str) -> str:
        cleaned = (value or "").strip()
        if any(ord(ch) < 32 for ch in cleaned):
            raise ValueError("name contiene caracteres de control no permitidos.")
        return cleaned


class CustomTickerItem(BaseModel):
    """Registro persistido de un ticker manual en SQLite."""

    symbol: str
    name: str
    asset_class: AssetClass
    fallback_price_eur: float = Field(gt=0.0, allow_inf_nan=False)
    last_change_24h_pct: float = Field(default=0.0, allow_inf_nan=False)
    yield_pct: float | None = Field(default=None, allow_inf_nan=False)
    created_at: str = ""


def normalize_custom_symbol_and_class(
    symbol: str,
    asset_class: AssetClassInput = "auto",
) -> tuple[str, AssetClass]:
    """Normaliza símbolo y deduce clase si `asset_class == 'auto'`."""
    clean = symbol.strip().upper()
    if asset_class == "crypto":
        if "/" not in clean and "-" not in clean:
            clean = f"{clean}/EUR"
        elif clean.endswith("-EUR") and not clean.startswith("EUR"):
            clean = f"{clean[:-4]}/EUR"
        return clean, "crypto"

    if asset_class == "auto":
        if (clean.endswith("/EUR") or clean.endswith("-EUR")) and not clean.startswith("EUR"):
            if clean.endswith("-EUR"):
                clean = f"{clean[:-4]}/EUR"
            return clean, "crypto"
        if clean.endswith("=X") or "/" in clean:
            return clean, "forex"
        return clean, "equities"

    return clean, asset_class


class CustomWatchlistStore:
    """Almacén SQLite persistente para los tickers añadidos manualmente."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout = 5000")
            conn.execute("PRAGMA journal_mode = WAL")
        except sqlite3.Error:
            pass
        return conn

    def _create_schema(self, conn: sqlite3.Connection) -> None:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS custom_watchlist (
                symbol TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                asset_class TEXT NOT NULL,
                fallback_price_eur REAL NOT NULL,
                last_change_24h_pct REAL NOT NULL DEFAULT 0.0,
                yield_pct REAL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.commit()

    def _reset_corrupt_db(self) -> None:
        try:
            if self.db_path.exists():
                self.db_path.unlink(missing_ok=True)
            conn = self._connect()
            try:
                self._create_schema(conn)
            finally:
                conn.close()
        except Exception:
            return

    def _init_db(self) -> None:
        try:
            conn = self._connect()
            try:
                self._create_schema(conn)
            finally:
                conn.close()
        except sqlite3.DatabaseError:
            self._reset_corrupt_db()

    @staticmethod
    def _row_to_item(row: sqlite3.Row) -> CustomTickerItem:
        raw_price = float(row["fallback_price_eur"])
        safe_price = raw_price if math.isfinite(raw_price) and raw_price > 0 else 100.0
        raw_chg = float(row["last_change_24h_pct"] or 0.0)
        safe_chg = raw_chg if math.isfinite(raw_chg) else 0.0
        raw_yld = row["yield_pct"]
        safe_yld = None
        if raw_yld is not None:
            cand = float(raw_yld)
            if math.isfinite(cand):
                safe_yld = cand
        cls_raw = str(row["asset_class"]).strip().lower()
        cls_val: AssetClass = (
            cls_raw
            if cls_raw in {"crypto", "equities", "forex", "bonds", "real_estate"}
            else "equities"
        )  # type: ignore[assignment]
        return CustomTickerItem(
            symbol=str(row["symbol"]),
            name=str(row["name"]),
            asset_class=cls_val,
            fallback_price_eur=safe_price,
            last_change_24h_pct=safe_chg,
            yield_pct=safe_yld,
            created_at=str(row["created_at"] or ""),
        )

    def list_items(self) -> list[CustomTickerItem]:
        """Lista hasta 200 tickers manuales ordenados por inserción más reciente."""
        try:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT symbol, name, asset_class, fallback_price_eur,
                           last_change_24h_pct, yield_pct, created_at
                    FROM custom_watchlist
                    ORDER BY created_at DESC, symbol ASC
                    LIMIT 200
                    """
                ).fetchall()
            finally:
                conn.close()
            return [self._row_to_item(r) for r in rows]
        except sqlite3.DatabaseError:
            self._reset_corrupt_db()
            return []

    def get(self, symbol: str) -> CustomTickerItem | None:
        """Obtiene un ticker manual concreto si existe."""
        clean = symbol.strip().upper()
        if not clean:
            return None
        try:
            conn = self._connect()
            try:
                row = conn.execute(
                    """
                    SELECT symbol, name, asset_class, fallback_price_eur,
                           last_change_24h_pct, yield_pct, created_at
                    FROM custom_watchlist
                    WHERE symbol = ?
                    """,
                    (clean,),
                ).fetchone()
            finally:
                conn.close()
            return self._row_to_item(row) if row is not None else None
        except sqlite3.DatabaseError:
            self._reset_corrupt_db()
            return None

    def upsert(self, item: CustomTickerItem) -> CustomTickerItem:
        """Inserta o actualiza un ticker personalizado en SQLite."""
        created = item.created_at or datetime.now(UTC).isoformat()
        stored = item.model_copy(update={"created_at": created})
        conn = self._connect()
        try:
            self._create_schema(conn)
            conn.execute(
                """
                INSERT INTO custom_watchlist (
                    symbol, name, asset_class, fallback_price_eur,
                    last_change_24h_pct, yield_pct, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(symbol) DO UPDATE SET
                    name = excluded.name,
                    asset_class = excluded.asset_class,
                    fallback_price_eur = excluded.fallback_price_eur,
                    last_change_24h_pct = excluded.last_change_24h_pct,
                    yield_pct = excluded.yield_pct
                """,
                (
                    stored.symbol,
                    stored.name,
                    stored.asset_class,
                    float(stored.fallback_price_eur),
                    float(stored.last_change_24h_pct),
                    float(stored.yield_pct) if stored.yield_pct is not None else None,
                    stored.created_at,
                ),
            )
            conn.commit()
        finally:
            conn.close()
        return stored

    def delete(self, symbol: str) -> bool:
        """Elimina un ticker manual por símbolo (insensible a mayúsculas)."""
        clean = symbol.strip().upper()
        if not clean:
            return False
        conn = self._connect()
        try:
            self._create_schema(conn)
            cur = conn.execute(
                "DELETE FROM custom_watchlist WHERE symbol = ?",
                (clean,),
            )
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()


class CustomWatchlistConnector:
    """Conector de activos personalizados con resolución live a EUR en Yahoo / Coinbase."""

    def __init__(
        self,
        store: CustomWatchlistStore,
        timeout: float = 2.5,
        transport: Any | None = None,
    ) -> None:
        self.store = store
        self.timeout = min(2.5, max(0.1, float(timeout)))
        self.transport = transport

    @staticmethod
    def _yahoo_symbol_for(symbol: str, asset_class: AssetClass) -> str:
        clean = symbol.strip().upper()
        if asset_class == "crypto":
            return clean.replace("/", "-")
        if asset_class == "forex" and "/" in clean and not clean.endswith("=X"):
            return f"{clean.replace('/', '')}=X"
        return clean

    @staticmethod
    def _item_to_quote(
        item: CustomTickerItem,
        source: str,
        is_live: bool,
    ) -> AssetQuote:
        fee_hint = (
            "0.1% - 0.5% cripto / desde 1 EUR"
            if item.asset_class == "crypto"
            else "0% fraccionado / Ticker manual"
        )
        return AssetQuote(
            symbol=item.symbol,
            name=item.name or item.symbol,
            asset_class=item.asset_class,
            price_eur=_round_price_eur(item.fallback_price_eur, item.asset_class),
            change_24h_pct=round(item.last_change_24h_pct, 2),
            yield_pct=item.yield_pct,
            min_order_eur=1.0,
            fee_hint=fee_hint,
            source=source,
            is_live=is_live,
            is_custom=True,
            tradingview_url=resolve_tradingview_url(item.symbol),
            info_url=resolve_market_info_url(item.symbol, item.asset_class),
        )

    async def _resolve_coinbase_crypto(
        self,
        client: httpx.AsyncClient,
        symbol: str,
    ) -> tuple[float, float, str | None, str] | None:
        product_id = symbol.replace("/", "-")
        url = COINBASE_STATS_URL.format(product_id=quote(product_id, safe="-"))
        try:
            resp = await client.get(url, headers={"User-Agent": "micro-terminal/0.5"})
            resp.raise_for_status()
            data = resp.json()
            if not isinstance(data, dict):
                return None
            last_price = float(data["last"])
            if not math.isfinite(last_price) or last_price <= 0:
                return None
            open_raw = data.get("open")
            open_price = float(open_raw) if open_raw is not None else last_price
            if not math.isfinite(open_price) or open_price <= 0:
                open_price = last_price
            chg = ((last_price - open_price) / open_price * 100.0) if open_price > 0 else 0.0
            base_name = symbol.split("/")[0].title()
            return _round_price_eur(last_price, "crypto"), round(chg, 2), base_name, "coinbase-live"
        except Exception:
            return None

    async def _resolve_yahoo(
        self,
        client: httpx.AsyncClient,
        symbol: str,
        asset_class: AssetClass,
        fx_rates: dict[str, float],
    ) -> tuple[float, float, str | None, str] | None:
        yahoo_sym = self._yahoo_symbol_for(symbol, asset_class)
        url = YAHOO_CHART_URL.format(symbol=quote(yahoo_sym, safe="=-."))
        try:
            resp = await client.get(url, headers={"User-Agent": "micro-terminal/0.5"})
            resp.raise_for_status()
            payload = resp.json()
            result = payload["chart"]["result"][0]
            meta = result["meta"]
            price = float(meta["regularMarketPrice"])
            raw_prev = meta.get("previousClose") or meta.get("chartPreviousClose") or price
            prev_close = float(raw_prev)
            raw_currency = str(meta.get("currency", "EUR"))
            if not math.isfinite(price) or price <= 0:
                return None
            if not math.isfinite(prev_close) or prev_close <= 0:
                prev_close = price

            if asset_class == "forex" or yahoo_sym.endswith("=X"):
                price_eur = price
            else:
                converted = _convert_to_eur(price, raw_currency, fx_rates)
                if converted is None or not math.isfinite(converted) or converted <= 0:
                    return None
                price_eur = converted

            chg = ((price - prev_close) / prev_close * 100.0) if prev_close > 0 else 0.0
            resolved_name = (
                str(meta.get("shortName") or meta.get("longName") or "").strip()[:80] or None
            )
            return (
                _round_price_eur(price_eur, asset_class),
                round(chg, 2),
                resolved_name,
                "yahoo-chart-live",
            )
        except Exception:
            return None

    async def _resolve_live_metadata(
        self,
        client: httpx.AsyncClient,
        symbol: str,
        asset_class: AssetClass,
        fx_rates: dict[str, float],
    ) -> tuple[float, float, str | None, str] | None:
        if asset_class == "crypto":
            cb = await self._resolve_coinbase_crypto(client, symbol)
            if cb is not None:
                return cb
        return await self._resolve_yahoo(client, symbol, asset_class, fx_rates)

    async def add_ticker(
        self,
        payload: CustomTickerCreate,
        live: bool = True,
        fx_rates: dict[str, float] | None = None,
        existing_builtin_quotes: list[AssetQuote] | None = None,
    ) -> AssetQuote:
        """Añade o actualiza un ticker manual y resuelve su precio en EUR si `live=True`."""
        norm_symbol, norm_class = normalize_custom_symbol_and_class(
            payload.symbol, payload.asset_class
        )
        if existing_builtin_quotes:
            for q in existing_builtin_quotes:
                if q.symbol.upper() == norm_symbol:
                    return q.model_copy(
                        update={
                            "tradingview_url": q.tradingview_url
                            or resolve_tradingview_url(q.symbol),
                            "info_url": q.info_url
                            or resolve_market_info_url(q.symbol, q.asset_class),
                        }
                    )

        prev = self.store.get(norm_symbol)
        base_price = (
            payload.fallback_price_eur
            if payload.fallback_price_eur is not None
            else (prev.fallback_price_eur if prev is not None else 100.0)
        )
        resolved_name = (
            payload.name.strip()
            or (prev.name if prev is not None and prev.name else norm_symbol)
        )
        change_pct = prev.last_change_24h_pct if prev is not None else 0.0
        source = "custom-watchlist"
        is_live = False

        if live and httpx is not None:
            rates = {**_FALLBACK_FX_RATES, **(fx_rates or {})}
            client_kwargs: dict[str, Any] = {"timeout": self.timeout}
            if self.transport is not None:
                client_kwargs["transport"] = self.transport
            try:
                async with httpx.AsyncClient(**client_kwargs) as client:
                    live_res = await self._resolve_live_metadata(
                        client, norm_symbol, norm_class, rates
                    )
                if live_res is not None:
                    live_price, live_chg, live_name, live_src = live_res
                    base_price = live_price
                    change_pct = live_chg
                    if not payload.name.strip() and live_name:
                        resolved_name = live_name
                    source = live_src
                    is_live = True
            except Exception:
                pass

        item = CustomTickerItem(
            symbol=norm_symbol,
            name=resolved_name,
            asset_class=norm_class,
            fallback_price_eur=base_price,
            last_change_24h_pct=change_pct,
            yield_pct=prev.yield_pct if prev is not None else None,
        )
        stored = self.store.upsert(item)
        return self._item_to_quote(stored, source=source, is_live=is_live)

    async def fetch_quotes(
        self,
        live: bool = False,
        fx_rates: dict[str, float] | None = None,
        exclude_symbols: set[str] | None = None,
    ) -> list[AssetQuote]:
        """Devuelve todos los tickers manuales persistidos, actualizados si `live=True`."""
        items = self.store.list_items()
        if exclude_symbols:
            items = [it for it in items if it.symbol.upper() not in exclude_symbols]
        if not items:
            return []

        if not live or httpx is None:
            return [
                self._item_to_quote(it, source="custom-watchlist", is_live=False)
                for it in items
            ]

        rates = {**_FALLBACK_FX_RATES, **(fx_rates or {})}
        client_kwargs: dict[str, Any] = {
            "timeout": self.timeout,
            "limits": httpx.Limits(max_connections=20, max_keepalive_connections=10),
        }
        if self.transport is not None:
            client_kwargs["transport"] = self.transport

        async def _update_one(client: httpx.AsyncClient, item: CustomTickerItem) -> AssetQuote:
            live_res = await self._resolve_live_metadata(
                client, item.symbol, item.asset_class, rates
            )
            if live_res is None:
                return self._item_to_quote(item, source="custom-watchlist", is_live=False)
            live_price, live_chg, live_name, live_src = live_res
            next_name = (
                live_name
                if (item.name == item.symbol and live_name)
                else item.name
            )
            updated_item = item.model_copy(
                update={
                    "name": next_name,
                    "fallback_price_eur": live_price,
                    "last_change_24h_pct": live_chg,
                }
            )
            try:
                self.store.upsert(updated_item)
            except sqlite3.Error:
                pass
            return self._item_to_quote(updated_item, source=live_src, is_live=True)

        try:
            async with httpx.AsyncClient(**client_kwargs) as client:
                quotes = await asyncio.gather(*(_update_one(client, it) for it in items))
            return list(quotes)
        except Exception:
            return [
                self._item_to_quote(it, source="custom-watchlist", is_live=False)
                for it in items
            ]


__all__ = [
    "CustomTickerCreate",
    "CustomTickerItem",
    "CustomWatchlistConnector",
    "CustomWatchlistStore",
    "normalize_custom_symbol_and_class",
]
