"""Libro mayor SQLite de operaciones DCA, cálculo de P&L y exportación CSV."""

from __future__ import annotations

import csv
import io
import math
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

_PORTFOLIO_CLASSES: tuple[str, ...] = (
    "equities",
    "bonds",
    "real_estate",
    "crypto",
    "forex_cash",
)
_SQLITE_MAX_INT64 = 9_223_372_036_854_775_807
_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _sanitize_csv_cell(value: object) -> object:
    """Neutraliza prefijos de fórmulas Excel/Sheets para evitar CSV Injection."""
    if not isinstance(value, str):
        return value
    cleaned = value.replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
    if cleaned.startswith(_CSV_FORMULA_PREFIXES) or cleaned.lstrip().startswith(("=", "+", "-", "@")):
        return f"'{cleaned}"
    return cleaned


class TradeCreate(BaseModel):
    """Datos de entrada para registrar una operación de compra en el ledger."""

    symbol: str = Field(min_length=1, max_length=32)
    asset_class: Literal["crypto", "equities", "forex", "bonds", "real_estate"]
    amount_eur: float = Field(gt=0, le=1_000_000_000.0, allow_inf_nan=False)
    price_eur: float = Field(gt=0, le=1_000_000_000.0, allow_inf_nan=False)
    fee_eur: float = Field(default=0.0, ge=0.0, le=1_000_000_000.0, allow_inf_nan=False)
    broker: str = Field(default="manual", max_length=60)
    notes: str = Field(default="", max_length=300)

    @field_validator("symbol")
    @classmethod
    def _clean_symbol(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if not cleaned:
            raise ValueError("symbol no puede estar vacío.")
        if any(ord(ch) < 32 for ch in cleaned):
            raise ValueError("symbol contiene caracteres de control no permitidos.")
        return cleaned

    @model_validator(mode="after")
    def _validate_fee_vs_amount(self) -> TradeCreate:
        if self.fee_eur >= self.amount_eur:
            raise ValueError("fee_eur debe ser estrictamente menor que amount_eur.")
        return self


class TradeRecord(TradeCreate):
    """Operación persistida en el ledger con unidades netas y metadatos."""

    id: int
    units: float
    effective_fee_pct: float
    created_at: str


class HoldingPosition(BaseModel):
    """Posición agregada por símbolo y clase de activo."""

    symbol: str
    asset_class: str
    total_units: float
    invested_eur: float
    current_price_eur: float
    market_value_eur: float
    pnl_eur: float
    pnl_pct: float
    weight_pct: float


class PortfolioSummary(BaseModel):
    """Resumen consolidado de cartera, P&L, impacto de comisiones y tenencias por clase."""

    total_invested_eur: float
    total_market_value_eur: float
    total_pnl_eur: float
    total_pnl_pct: float
    total_fees_eur: float
    fee_drag_pct: float
    trades_count: int
    positions: list[HoldingPosition]
    recent_trades: list[TradeRecord]
    holdings_by_class: dict[str, float]


class PortfolioLedger:
    """Persistencia SQLite de operaciones DCA y valoración de cartera."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout = 5000")
            conn.execute("PRAGMA journal_mode = WAL")
        except sqlite3.Error:
            pass
        return conn

    def _init_db(self) -> None:
        conn = self._connect()
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS trades (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    asset_class TEXT NOT NULL,
                    amount_eur REAL NOT NULL,
                    price_eur REAL NOT NULL,
                    fee_eur REAL NOT NULL,
                    units REAL NOT NULL,
                    effective_fee_pct REAL NOT NULL,
                    broker TEXT NOT NULL,
                    notes TEXT NOT NULL
                )
                """
            )
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def _row_to_trade(row: sqlite3.Row) -> TradeRecord:
        return TradeRecord(
            id=int(row["id"]),
            created_at=str(row["created_at"]),
            symbol=str(row["symbol"]),
            asset_class=row["asset_class"],
            amount_eur=float(row["amount_eur"]),
            price_eur=float(row["price_eur"]),
            fee_eur=float(row["fee_eur"]),
            units=float(row["units"]),
            effective_fee_pct=float(row["effective_fee_pct"]),
            broker=str(row["broker"]),
            notes=str(row["notes"]),
        )

    def record_trade(self, trade: TradeCreate) -> TradeRecord:
        """Valida, calcula unidades netas y persiste una nueva operación en SQLite."""
        symbol = trade.symbol.strip().upper()
        if not symbol:
            raise ValueError("symbol no puede estar vacío.")
        if trade.fee_eur >= trade.amount_eur:
            raise ValueError("fee_eur debe ser estrictamente menor que amount_eur.")

        net_invested = trade.amount_eur - trade.fee_eur
        units = round(net_invested / trade.price_eur, 8)
        if units <= 0.0:
            raise ValueError("El importe neto dividido por el precio produce 0 unidades.")
        effective_fee_pct = round((trade.fee_eur / trade.amount_eur) * 100.0, 2)
        created_at = datetime.now(timezone.utc).isoformat()
        broker = trade.broker.strip() or "manual"
        notes = trade.notes.strip()

        conn = self._connect()
        try:
            cursor = conn.execute(
                """
                INSERT INTO trades (
                    created_at,
                    symbol,
                    asset_class,
                    amount_eur,
                    price_eur,
                    fee_eur,
                    units,
                    effective_fee_pct,
                    broker,
                    notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    created_at,
                    symbol,
                    trade.asset_class,
                    float(trade.amount_eur),
                    float(trade.price_eur),
                    float(trade.fee_eur),
                    units,
                    effective_fee_pct,
                    broker,
                    notes,
                ),
            )
            conn.commit()
            trade_id = int(cursor.lastrowid)
        finally:
            conn.close()

        return TradeRecord(
            id=trade_id,
            created_at=created_at,
            symbol=symbol,
            asset_class=trade.asset_class,
            amount_eur=float(trade.amount_eur),
            price_eur=float(trade.price_eur),
            fee_eur=float(trade.fee_eur),
            units=units,
            effective_fee_pct=effective_fee_pct,
            broker=broker,
            notes=notes,
        )

    def list_trades(self, limit: int = 50) -> list[TradeRecord]:
        """Devuelve las operaciones registradas ordenadas por id descendente."""
        safe_limit = min(1000, max(0, int(limit)))
        conn = self._connect()
        try:
            rows = conn.execute(
                """
                SELECT
                    id,
                    created_at,
                    symbol,
                    asset_class,
                    amount_eur,
                    price_eur,
                    fee_eur,
                    units,
                    effective_fee_pct,
                    broker,
                    notes
                FROM trades
                ORDER BY id DESC
                LIMIT ?
                """,
                (safe_limit,),
            ).fetchall()
        finally:
            conn.close()
        return [self._row_to_trade(row) for row in rows]

    def delete_trade(self, trade_id: int) -> bool:
        """Elimina una operación por su id. Devuelve True si existía."""
        numeric_id = int(trade_id)
        if not (1 <= numeric_id <= _SQLITE_MAX_INT64):
            return False
        conn = self._connect()
        try:
            cursor = conn.execute("DELETE FROM trades WHERE id = ?", (numeric_id,))
            conn.commit()
            return cursor.rowcount > 0
        finally:
            conn.close()

    def summarize(self, price_map: dict[str, float] | None = None) -> PortfolioSummary:
        """Agrupa posiciones, valora a precios actuales y calcula P&L y tenencias por clase."""
        normalized_prices: dict[str, float] = {}
        if price_map:
            for key, value in price_map.items():
                normalized_key = str(key).strip().upper()
                if not normalized_key or value is None:
                    continue
                try:
                    numeric = float(value)
                except (TypeError, ValueError):
                    continue
                if math.isfinite(numeric) and numeric > 0.0:
                    normalized_prices[normalized_key] = numeric

        conn = self._connect()
        try:
            rows = conn.execute(
                """
                SELECT
                    id,
                    created_at,
                    symbol,
                    asset_class,
                    amount_eur,
                    price_eur,
                    fee_eur,
                    units,
                    effective_fee_pct,
                    broker,
                    notes
                FROM trades
                ORDER BY id ASC
                """
            ).fetchall()
        finally:
            conn.close()

        grouped: dict[tuple[str, str], dict[str, float]] = {}
        total_fees_raw = 0.0
        trades_count = len(rows)

        for row in rows:
            symbol = str(row["symbol"]).strip().upper()
            asset_class = str(row["asset_class"])
            amount_eur = float(row["amount_eur"])
            fee_eur = float(row["fee_eur"])
            units = float(row["units"])

            total_fees_raw += fee_eur
            key = (symbol, asset_class)
            bucket = grouped.setdefault(
                key,
                {"total_units": 0.0, "invested_eur": 0.0, "net_cost_eur": 0.0},
            )
            bucket["total_units"] += units
            bucket["invested_eur"] += amount_eur
            bucket["net_cost_eur"] += amount_eur - fee_eur

        raw_positions: list[dict[str, float | str]] = []
        total_market_value_raw = 0.0
        total_invested_raw = 0.0

        for (symbol, asset_class), bucket in grouped.items():
            total_units = round(bucket["total_units"], 8)
            invested_eur = round(bucket["invested_eur"], 2)
            net_cost_eur = bucket["net_cost_eur"]

            if symbol in normalized_prices:
                current_price_eur = normalized_prices[symbol]
            elif total_units > 0:
                current_price_eur = round(net_cost_eur / total_units, 6)
            else:
                current_price_eur = 0.0

            market_value_eur = round(total_units * current_price_eur, 2)
            pnl_eur = round(market_value_eur - invested_eur, 2)
            pnl_pct = round((pnl_eur / invested_eur) * 100.0, 2) if invested_eur > 0 else 0.0

            total_market_value_raw += market_value_eur
            total_invested_raw += invested_eur

            raw_positions.append(
                {
                    "symbol": symbol,
                    "asset_class": asset_class,
                    "total_units": total_units,
                    "invested_eur": invested_eur,
                    "current_price_eur": current_price_eur,
                    "market_value_eur": market_value_eur,
                    "pnl_eur": pnl_eur,
                    "pnl_pct": pnl_pct,
                }
            )

        total_invested_eur = round(total_invested_raw, 2)
        total_market_value_eur = round(total_market_value_raw, 2)
        total_pnl_eur = round(total_market_value_eur - total_invested_eur, 2)
        total_pnl_pct = (
            round((total_pnl_eur / total_invested_eur) * 100.0, 2)
            if total_invested_eur > 0
            else 0.0
        )
        total_fees_eur = round(total_fees_raw, 2)
        fee_drag_pct = (
            round((total_fees_eur / total_invested_eur) * 100.0, 2)
            if total_invested_eur > 0
            else 0.0
        )

        positions: list[HoldingPosition] = []
        holdings_by_class: dict[str, float] = {cls: 0.0 for cls in _PORTFOLIO_CLASSES}

        for item in raw_positions:
            market_value_eur = float(item["market_value_eur"])
            weight_pct = (
                round((market_value_eur / total_market_value_eur) * 100.0, 2)
                if total_market_value_eur > 0
                else 0.0
            )
            pos = HoldingPosition(
                symbol=str(item["symbol"]),
                asset_class=str(item["asset_class"]),
                total_units=float(item["total_units"]),
                invested_eur=float(item["invested_eur"]),
                current_price_eur=float(item["current_price_eur"]),
                market_value_eur=market_value_eur,
                pnl_eur=float(item["pnl_eur"]),
                pnl_pct=float(item["pnl_pct"]),
                weight_pct=weight_pct,
            )
            positions.append(pos)

            mapped_class = "forex_cash" if pos.asset_class == "forex" else pos.asset_class
            holdings_by_class[mapped_class] = round(
                holdings_by_class.get(mapped_class, 0.0) + pos.market_value_eur,
                2,
            )

        positions.sort(key=lambda p: (-p.market_value_eur, p.symbol, p.asset_class))
        recent_trades = [self._row_to_trade(row) for row in reversed(rows[-20:])]

        return PortfolioSummary(
            total_invested_eur=total_invested_eur,
            total_market_value_eur=total_market_value_eur,
            total_pnl_eur=total_pnl_eur,
            total_pnl_pct=total_pnl_pct,
            total_fees_eur=total_fees_eur,
            fee_drag_pct=fee_drag_pct,
            trades_count=trades_count,
            positions=positions,
            recent_trades=recent_trades,
            holdings_by_class=holdings_by_class,
        )

    def export_csv(self) -> str:
        """Exporta todas las operaciones del libro mayor en formato CSV seguro anti-fórmulas."""
        conn = self._connect()
        try:
            rows = conn.execute(
                """
                SELECT
                    id,
                    created_at,
                    symbol,
                    asset_class,
                    amount_eur,
                    fee_eur,
                    price_eur,
                    units,
                    broker,
                    notes
                FROM trades
                ORDER BY id ASC
                """
            ).fetchall()
        finally:
            conn.close()

        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\n")
        writer.writerow(
            [
                "id",
                "created_at",
                "symbol",
                "asset_class",
                "amount_eur",
                "fee_eur",
                "price_eur",
                "units",
                "broker",
                "notes",
            ]
        )
        for row in rows:
            writer.writerow(
                [
                    row["id"],
                    _sanitize_csv_cell(row["created_at"]),
                    _sanitize_csv_cell(row["symbol"]),
                    _sanitize_csv_cell(row["asset_class"]),
                    row["amount_eur"],
                    row["fee_eur"],
                    row["price_eur"],
                    row["units"],
                    _sanitize_csv_cell(row["broker"]),
                    _sanitize_csv_cell(row["notes"]),
                ]
            )
        return buffer.getvalue()
