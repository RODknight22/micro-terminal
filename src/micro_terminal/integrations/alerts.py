"""Motor de alertas automáticas de precio, caída 24h y spread REIT/10Y en SQLite."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

AlertCondition = Literal["price_below", "price_above", "drop_24h_below", "reit_spread_above"]


class AlertRuleCreate(BaseModel):
    """Parámetros para crear una regla de alerta automática."""

    symbol: str = Field(min_length=1, max_length=32)
    condition: AlertCondition = "price_below"
    threshold: float
    note: str = Field(default="", max_length=240)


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
        conn = sqlite3.connect(str(self.db_path), timeout=2.0)
        conn.row_factory = sqlite3.Row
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
        return AlertRule(
            id=int(row["id"]),
            symbol=str(row["symbol"]),
            condition=row["condition"],
            threshold=float(row["threshold"]),
            note=str(row["note"]),
            triggered=bool(row["triggered"]),
            last_value=float(row["last_value"]) if row["last_value"] is not None else None,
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

    def list_rules(self) -> list[AlertRule]:
        """Devuelve todas las reglas configuradas ordenadas por id descendente."""
        conn = self._connect()
        try:
            rows = conn.execute(
                """
                SELECT id, symbol, condition, threshold, note, triggered, last_value, triggered_at, created_at
                FROM alert_rules
                ORDER BY id DESC
                """
            ).fetchall()
        finally:
            conn.close()
        return [self._row_to_rule(row) for row in rows]

    def delete_rule(self, rule_id: int) -> bool:
        """Elimina una regla por id. Devuelve True si existía."""
        conn = self._connect()
        try:
            cursor = conn.execute("DELETE FROM alert_rules WHERE id = ?", (int(rule_id),))
            conn.commit()
            return cursor.rowcount > 0
        finally:
            conn.close()

    def evaluate_snapshot(self, snapshot: Any) -> AlertEvaluationReport:
        """Evalúa todas las reglas activas frente a un MarketSnapshot y actualiza estado."""
        now_iso = datetime.now(UTC).isoformat()
        quotes = getattr(snapshot, "quotes", []) or []
        by_symbol = {str(getattr(q, "symbol", "")).upper(): q for q in quotes}
        reit_spread = float(getattr(snapshot, "reit_vs_bond10y_spread_pct", 0.0))

        rules = self.list_rules()
        updated_rules: list[AlertRule] = []
        conn = self._connect()
        try:
            for rule in rules:
                quote = by_symbol.get(rule.symbol.upper())
                current_val: float | None = None
                is_triggered = False

                if rule.condition == "reit_spread_above":
                    current_val = round(reit_spread, 4)
                    is_triggered = current_val >= rule.threshold
                elif quote is not None:
                    if rule.condition == "price_below":
                        current_val = float(getattr(quote, "price_eur", 0.0))
                        is_triggered = current_val <= rule.threshold
                    elif rule.condition == "price_above":
                        current_val = float(getattr(quote, "price_eur", 0.0))
                        is_triggered = current_val >= rule.threshold
                    elif rule.condition == "drop_24h_below":
                        current_val = float(getattr(quote, "change_24h_pct", 0.0))
                        is_triggered = current_val <= rule.threshold

                triggered_at = now_iso if is_triggered else ""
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
