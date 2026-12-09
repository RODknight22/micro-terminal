"""Motor de alertas automáticas de precio, caída 24h y spread REIT/10Y en SQLite."""

from __future__ import annotations

import math
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

AlertCondition = Literal["price_below", "price_above", "drop_24h_below", "reit_spread_above"]
_SQLITE_MAX_INT64 = 9_223_372_036_854_775_807


class AlertRuleCreate(BaseModel):
    """Parámetros para crear una regla de alerta automática."""

    symbol: str = Field(min_length=1, max_length=32)
    condition: AlertCondition = "price_below"
    threshold: float = Field(ge=-1_000_000.0, le=1_000_000_000.0, allow_inf_nan=False)
    note: str = Field(default="", max_length=240)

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
    def _validate_threshold_by_condition(self) -> AlertRuleCreate:
        if self.condition in {"price_below", "price_above"} and self.threshold <= 0.0:
            raise ValueError("threshold debe ser mayor que 0 para alertas de precio.")
        if self.condition == "drop_24h_below" and not (-100.0 <= self.threshold <= 100.0):
            raise ValueError("threshold debe estar entre -100 y 100 para variación 24h.")
        return self


class AlertRule(AlertRuleCreate):
    """Regla persistida en SQLite junto a su último estado de disparo."""

    id: int
    triggered: bool = False
    last_value: float | None = None
    triggered_at: str = ""
    created_at: str = ""


class AlertEvaluationReport(BaseModel):
    """Resultado de evaluar todas las reglas contra el snapshot actual."""

    evaluated_at: str
    total_rules: int
    triggered_count: int
    rules: list[AlertRule]


class PriceAlertStore:
    """Almacén SQLite ligero para reglas de alerta automática de micro-terminal."""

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

    def _init_db(self) -> None:
        conn = self._connect()
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS alert_rules (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT NOT NULL,
                    condition TEXT NOT NULL,
                    threshold REAL NOT NULL,
                    note TEXT NOT NULL,
                    triggered INTEGER NOT NULL DEFAULT 0,
                    last_value REAL,
                    triggered_at TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def _row_to_rule(row: sqlite3.Row) -> AlertRule:
        raw_last = row["last_value"]
        last_value: float | None = None
        if raw_last is not None:
            cand = float(raw_last)
            if math.isfinite(cand):
                last_value = cand
        return AlertRule(
            id=int(row["id"]),
            symbol=str(row["symbol"]),
            condition=row["condition"],
            threshold=float(row["threshold"]),
            note=str(row["note"]),
            triggered=bool(row["triggered"]),
            last_value=last_value,
            triggered_at=str(row["triggered_at"] or ""),
            created_at=str(row["created_at"] or ""),
        )

    def create_rule(self, payload: AlertRuleCreate) -> AlertRule:
        """Persiste una nueva regla de alerta automática."""
        symbol = payload.symbol.strip().upper()
        if not symbol:
            raise ValueError("symbol no puede estar vacío.")
        created_at = datetime.now(UTC).isoformat()
        conn = self._connect()
        try:
            cursor = conn.execute(
                """
                INSERT INTO alert_rules (symbol, condition, threshold, note, triggered, last_value, triggered_at, created_at)
                VALUES (?, ?, ?, ?, 0, NULL, '', ?)
                """,
                (symbol, payload.condition, float(payload.threshold), payload.note.strip(), created_at),
            )
            conn.commit()
            rule_id = int(cursor.lastrowid)
        finally:
            conn.close()

        return AlertRule(
            id=rule_id,
            symbol=symbol,
            condition=payload.condition,
            threshold=float(payload.threshold),
            note=payload.note.strip(),
            triggered=False,
            last_value=None,
            triggered_at="",
            created_at=created_at,
        )

    def list_rules(self, limit: int = 500) -> list[AlertRule]:
        """Devuelve las reglas configuradas ordenadas por id descendente."""
        safe_limit = min(1000, max(1, int(limit)))
        conn = self._connect()
        try:
            rows = conn.execute(
                """
                SELECT id, symbol, condition, threshold, note, triggered, last_value, triggered_at, created_at
                FROM alert_rules
                ORDER BY id DESC
                LIMIT ?
                """,
                (safe_limit,),
            ).fetchall()
        finally:
            conn.close()
        return [self._row_to_rule(row) for row in rows]

    def delete_rule(self, rule_id: int) -> bool:
        """Elimina una regla por id. Devuelve True si existía."""
        numeric_id = int(rule_id)
        if not (1 <= numeric_id <= _SQLITE_MAX_INT64):
            return False
        conn = self._connect()
        try:
            cursor = conn.execute("DELETE FROM alert_rules WHERE id = ?", (numeric_id,))
            conn.commit()
            return cursor.rowcount > 0
        finally:
            conn.close()

    def evaluate_snapshot(self, snapshot: Any) -> AlertEvaluationReport:
        """Evalúa todas las reglas activas frente a un MarketSnapshot en transacción atómica."""
        now_iso = datetime.now(UTC).isoformat()
        quotes = getattr(snapshot, "quotes", []) or []
        by_symbol = {str(getattr(q, "symbol", "")).upper(): q for q in quotes}
        raw_spread = getattr(snapshot, "reit_vs_bond10y_spread_pct", 0.0)
        reit_spread = float(raw_spread) if raw_spread is not None else 0.0

        updated_rules: list[AlertRule] = []
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                """
                SELECT id, symbol, condition, threshold, note, triggered, last_value, triggered_at, created_at
                FROM alert_rules
                ORDER BY id DESC
                LIMIT 500
                """
            ).fetchall()
            rules = [self._row_to_rule(row) for row in rows]

            for rule in rules:
                quote = by_symbol.get(rule.symbol.upper())
                current_val: float | None = None
                is_triggered = False

                if rule.condition == "reit_spread_above":
                    if math.isfinite(reit_spread):
                        current_val = round(reit_spread, 4)
                        is_triggered = current_val >= rule.threshold
                elif quote is not None:
                    if rule.condition == "price_below":
                        raw_val = getattr(quote, "price_eur", None)
                        if raw_val is not None and math.isfinite(float(raw_val)):
                            current_val = float(raw_val)
                            is_triggered = current_val <= rule.threshold
                    elif rule.condition == "price_above":
                        raw_val = getattr(quote, "price_eur", None)
                        if raw_val is not None and math.isfinite(float(raw_val)):
                            current_val = float(raw_val)
                            is_triggered = current_val >= rule.threshold
                    elif rule.condition == "drop_24h_below":
                        raw_chg = getattr(quote, "change_24h_pct", None)
                        if raw_chg is not None and math.isfinite(float(raw_chg)):
                            current_val = float(raw_chg)
                            is_triggered = current_val <= rule.threshold

                if is_triggered:
                    triggered_at = (
                        rule.triggered_at
                        if (rule.triggered and rule.triggered_at)
                        else now_iso
                    )
                else:
                    triggered_at = ""

                conn.execute(
                    """
                    UPDATE alert_rules
                    SET triggered = ?, last_value = ?, triggered_at = ?
                    WHERE id = ?
                    """,
                    (1 if is_triggered else 0, current_val, triggered_at, rule.id),
                )
                updated_rules.append(
                    rule.model_copy(
                        update={
                            "triggered": is_triggered,
                            "last_value": current_val,
                            "triggered_at": triggered_at,
                        }
                    )
                )
            conn.commit()
        finally:
            conn.close()

        triggered_count = sum(1 for r in updated_rules if r.triggered)
        return AlertEvaluationReport(
            evaluated_at=now_iso,
            total_rules=len(updated_rules),
            triggered_count=triggered_count,
            rules=updated_rules,
        )
