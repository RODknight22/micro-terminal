"""Conector gratuito del Crypto Fear & Greed Index (alternative.me) con respaldo offline."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, ClassVar

from pydantic import BaseModel, Field

from micro_terminal.connectors.base import SQLiteQuoteCache

try:
    import httpx
except ImportError:  # pragma: no cover
    httpx = None  # type: ignore[assignment]

FNG_URL = "https://api.alternative.me/fng/?limit=1&format=json"
CACHE_KEY = "sentiment:fng:v1"
FALLBACK_UPDATED_AT = "2026-01-30T00:00:00+00:00"


class FearGreedReading(BaseModel):
    """Lectura normalizada del índice Fear & Greed y multiplicador contrarian DCA."""

    value: int = Field(ge=0, le=100)
    classification_es: str
    raw_classification: str
    dca_multiplier: float
    signal_es: str
    updated_at: str
    source: str
    is_live: bool = False


def classify_fear_greed(value: int) -> tuple[str, float, str]:
    """Clasifica el índice Fear & Greed (0..100) en 5 tramos con sesgo contrarian DCA."""
    clamped = max(0, min(100, int(value)))
    if clamped <= 24:
        return (
            "Miedo Extremo",
            1.25,
            "Sesgo contrarian: acelerar DCA en descuentos",
        )
    if clamped <= 44:
        return (
            "Miedo",
            1.10,
            "Sentimiento deprimido: acumular con disciplina",
        )
    if clamped <= 55:
        return (
            "Neutral",
            1.00,
            "Sentimiento equilibrado: DCA estándar",
        )
    if clamped <= 74:
        return (
            "Codicia",
            0.90,
            "Optimismo elevado: moderar tamaño de compra",
        )
    return (
        "Codicia Extrema",
        0.75,
        "Euforia de mercado: proteger liquidez / frenar FOMO",
    )


def _fallback_reading() -> FearGreedReading:
    classification_es, dca_multiplier, signal_es = classify_fear_greed(48)
    return FearGreedReading(
        value=48,
        classification_es=classification_es,
        raw_classification="Neutral",
        dca_multiplier=dca_multiplier,
        signal_es=signal_es,
        updated_at=FALLBACK_UPDATED_AT,
        source="alternative-me-fallback",
        is_live=False,
    )


def _parse_timestamp_iso(raw_ts: Any) -> str:
    if raw_ts is not None and not isinstance(raw_ts, bool):
        if isinstance(raw_ts, (int, float)):
            try:
                return datetime.fromtimestamp(float(raw_ts), tz=UTC).isoformat()
            except (ValueError, OverflowError, OSError):
                pass
        elif isinstance(raw_ts, str):
            text = raw_ts.strip()
            if text:
                try:
                    return datetime.fromtimestamp(float(text), tz=UTC).isoformat()
                except (ValueError, OverflowError, OSError):
                    pass
                try:
                    parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
                    if parsed.tzinfo is None:
                        parsed = parsed.replace(tzinfo=UTC)
                    return parsed.astimezone(UTC).isoformat()
                except ValueError:
                    pass
    return datetime.now(UTC).isoformat()


class SentimentConnector:
    """Conector asíncrono del Crypto Fear & Greed Index con caché SQLite y timeout corto."""

    FNG_URL: ClassVar[str] = FNG_URL
    CACHE_KEY: ClassVar[str] = CACHE_KEY

    def __init__(
        self,
        cache: SQLiteQuoteCache | None = None,
        timeout: float = 2.5,
        transport: Any | None = None,
    ) -> None:
        self.cache = cache
        self.timeout = timeout
        self.transport = transport

    async def fetch_fear_greed(
        self,
        live: bool = False,
        force_refresh: bool = False,
    ) -> FearGreedReading:
        """Obtiene el índice Fear & Greed o degrada limpiamente al fallback determinista."""
        if not live:
            return _fallback_reading()

        if self.cache is not None and not force_refresh:
            cached = self.cache.get(self.CACHE_KEY)
            if isinstance(cached, dict) and cached:
                try:
                    return FearGreedReading.model_validate(cached)
                except Exception:
                    pass

        if httpx is None:
            return _fallback_reading()

        client_kwargs: dict[str, Any] = {"timeout": self.timeout}
        if self.transport is not None:
            client_kwargs["transport"] = self.transport

        try:
            async with httpx.AsyncClient(**client_kwargs) as client:
                response = await client.get(self.FNG_URL)
                response.raise_for_status()
                payload = response.json()

            if not isinstance(payload, dict):
                return _fallback_reading()

            metadata = payload.get("metadata")
            if isinstance(metadata, dict) and metadata.get("error"):
                return _fallback_reading()

            data_list = payload.get("data")
            if not isinstance(data_list, list) or not data_list:
                return _fallback_reading()

            entry = data_list[0]
            if not isinstance(entry, dict) or "value" not in entry:
                return _fallback_reading()

            raw_val = entry["value"]
            if isinstance(raw_val, bool):
                return _fallback_reading()

            parsed_value = max(0, min(100, int(raw_val)))
            classification_es, dca_multiplier, signal_es = classify_fear_greed(parsed_value)

            raw_classification = str(entry.get("value_classification") or "").strip()
            if not raw_classification:
                raw_classification = classification_es

            updated_at = _parse_timestamp_iso(entry.get("timestamp"))

            reading = FearGreedReading(
                value=parsed_value,
                classification_es=classification_es,
                raw_classification=raw_classification,
                dca_multiplier=dca_multiplier,
                signal_es=signal_es,
                updated_at=updated_at,
                source="alternative-me-live",
                is_live=True,
            )
            if self.cache is not None:
                self.cache.set(self.CACHE_KEY, reading.model_dump())
            return reading
        except Exception:
            return _fallback_reading()


__all__ = [
    "CACHE_KEY",
    "FNG_URL",
    "FearGreedReading",
    "SentimentConnector",
    "classify_fear_greed",
]
