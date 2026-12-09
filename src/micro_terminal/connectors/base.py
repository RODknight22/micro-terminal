"""Contratos base, modelos normalizados en EUR y caché SQLite con TTL."""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any, Literal, Protocol

from pydantic import BaseModel


class AssetQuote(BaseModel):
    """Cotización normalizada en EUR para cualquiera de las 5 clases de activos."""

    symbol: str
    name: str
    asset_class: Literal["crypto", "equities", "forex", "bonds", "real_estate"]
    price_eur: float
    change_24h_pct: float
    yield_pct: float | None = None
    min_order_eur: float = 1.0
    fee_hint: str = "0% fraccionado / ETF"
    source: str
    is_live: bool = False
    tradingview_url: str = ""
    info_url: str = ""


class SQLiteQuoteCache:
    """Caché ligera en SQLite con expiración TTL y tolerancia total a fallos de disco."""

    def __init__(self, db_path: Path, ttl_sec: int = 300) -> None:
        self.db_path = Path(db_path)
        self.ttl_sec = max(0, int(ttl_sec))
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        return sqlite3.connect(str(self.db_path), timeout=2.0)

    def _init_db(self) -> None:
        try:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS quote_cache (
                        key TEXT PRIMARY KEY,
                        payload TEXT NOT NULL,
                        updated_at REAL NOT NULL
                    )
                    """
                )
                conn.commit()
            finally:
                conn.close()
        except Exception:
            return

    def get(self, key: str) -> Any | None:
        """Recupera un valor JSON desde caché si existe y no ha expirado."""
        if self.ttl_sec <= 0:
            return None
        try:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT payload, updated_at FROM quote_cache WHERE key = ?",
                    (key,),
                ).fetchone()
            finally:
                conn.close()

            if row is None:
                return None

            payload_str, updated_at = row
            if (time.time() - float(updated_at)) > self.ttl_sec:
                return None

            return json.loads(payload_str)
        except Exception:
            return None

    def set(self, key: str, value: Any) -> None:
        """Persiste un valor serializable en JSON ignorando cualquier error de disco."""
        try:
            serialized = json.dumps(value, ensure_ascii=False)
            now = time.time()
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO quote_cache (key, payload, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET
                        payload = excluded.payload,
                        updated_at = excluded.updated_at
                    """,
                    (key, serialized, now),
                )
                conn.commit()
            finally:
                conn.close()
        except Exception:
            return


class MarketConnector(Protocol):
    """Interfaz asíncrona común para todos los conectores de mercado."""

    async def fetch_quotes(self, live: bool = False) -> list[AssetQuote]:
        """Obtiene cotizaciones en EUR o degrada suavemente al respaldo offline."""
        ...
