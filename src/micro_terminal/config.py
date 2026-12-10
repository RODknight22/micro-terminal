"""Configuración ligera de micro-terminal basada en variables de entorno."""

from __future__ import annotations

import math
import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse


def _sanitize_http_url(raw: str, default: str) -> str:
    candidate = raw.strip().rstrip("/")
    try:
        parsed = urlparse(candidate)
    except ValueError:
        return default
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return default
    if parsed.username or parsed.password:
        return default
    return candidate


@dataclass(frozen=True, slots=True)
class Settings:
    """Parámetros de ejecución con valores seguros para 25 EUR/semana."""

    weekly_eur: float = 25.0
    provider: str = "auto"  # auto | gemini | ollama | quant
    gemini_model: str = "gemini-4-hydrogen"
    gemini_api_key: str | None = field(default=None, repr=False)
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "qwen2.5:3b"
    cache_ttl_sec: int = 300
    live_default: bool = False
    api_token: str | None = field(default=None, repr=False)
    fred_api_key: str | None = field(default=None, repr=False)
    cache_db_path: Path = Path.home() / ".cache" / "micro_terminal" / "cache.db"
    webhooks_db_path: Path = Path.home() / ".cache" / "micro_terminal" / "webhooks.db"
    portfolio_db_path: Path = Path.home() / ".cache" / "micro_terminal" / "portfolio.db"
    alerts_db_path: Path = Path.home() / ".cache" / "micro_terminal" / "alerts.db"
    candles_db_path: Path = Path.home() / ".cache" / "micro_terminal" / "candles.db"
    watchlist_db_path: Path = Path.home() / ".cache" / "micro_terminal" / "watchlist.db"

    @classmethod
    def from_env(cls) -> Settings:
        """Carga la configuración desde variables de entorno con defaults seguros."""
        raw_weekly = os.getenv("MICRO_TERMINAL_WEEKLY_EUR", "25.0")
        try:
            parsed_weekly = float(raw_weekly)
            weekly_eur = max(1.0, parsed_weekly) if math.isfinite(parsed_weekly) else 25.0
        except ValueError:
            weekly_eur = 25.0

        raw_ttl = os.getenv("MICRO_TERMINAL_CACHE_TTL_SEC", "300")
        try:
            cache_ttl_sec = max(0, int(raw_ttl))
        except ValueError:
            cache_ttl_sec = 300

        live_default = os.getenv("MICRO_TERMINAL_LIVE_DEFAULT", "false").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }

        cache_path_env = os.getenv("MICRO_TERMINAL_CACHE_DB")
        cache_db_path = (
            Path(cache_path_env)
            if cache_path_env
            else Path.home() / ".cache" / "micro_terminal" / "cache.db"
        )

        webhooks_path_env = os.getenv("MICRO_TERMINAL_WEBHOOKS_DB")
        webhooks_db_path = (
            Path(webhooks_path_env)
            if webhooks_path_env
            else Path.home() / ".cache" / "micro_terminal" / "webhooks.db"
        )

        portfolio_path_env = os.getenv("MICRO_TERMINAL_PORTFOLIO_DB")
        portfolio_db_path = (
            Path(portfolio_path_env)
            if portfolio_path_env
            else Path.home() / ".cache" / "micro_terminal" / "portfolio.db"
        )

        alerts_path_env = os.getenv("MICRO_TERMINAL_ALERTS_DB")
        alerts_db_path = (
            Path(alerts_path_env)
            if alerts_path_env
            else Path.home() / ".cache" / "micro_terminal" / "alerts.db"
        )

        candles_path_env = os.getenv("MICRO_TERMINAL_CANDLES_DB")
        candles_db_path = (
            Path(candles_path_env)
            if candles_path_env
            else Path.home() / ".cache" / "micro_terminal" / "candles.db"
        )

        watchlist_path_env = os.getenv("MICRO_TERMINAL_WATCHLIST_DB")
        watchlist_db_path = (
            Path(watchlist_path_env)
            if watchlist_path_env
            else Path.home() / ".cache" / "micro_terminal" / "watchlist.db"
        )

        gemini_key = os.getenv("GEMINI_API_KEY", "").strip() or None
        api_token = os.getenv("MICRO_TERMINAL_API_TOKEN", "").strip() or None
        fred_key = os.getenv("FRED_API_KEY", "").strip() or None
        ollama_url = _sanitize_http_url(
            os.getenv("OLLAMA_BASE_URL", "http://localhost:11434"),
            default="http://localhost:11434",
        )

        return cls(
            weekly_eur=weekly_eur,
            provider=os.getenv("MICRO_TERMINAL_PROVIDER", "auto").strip().lower() or "auto",
            gemini_model=os.getenv("MICRO_TERMINAL_MODEL", "gemini-4-hydrogen").strip()
            or "gemini-4-hydrogen",
            gemini_api_key=gemini_key,
            ollama_base_url=ollama_url,
            ollama_model=os.getenv("OLLAMA_MODEL", "qwen2.5:3b").strip() or "qwen2.5:3b",
            cache_ttl_sec=cache_ttl_sec,
            live_default=live_default,
            api_token=api_token,
            fred_api_key=fred_key,
            cache_db_path=cache_db_path,
            webhooks_db_path=webhooks_db_path,
            portfolio_db_path=portfolio_db_path,
            alerts_db_path=alerts_db_path,
            candles_db_path=candles_db_path,
            watchlist_db_path=watchlist_db_path,
        )

    def resolved_provider_mode(self) -> str:
        """Determina el modo efectivo de proveedor IA sin realizar red."""
        if self.provider == "quant":
            return "quant-fallback"
        if self.provider == "gemini":
            return self.gemini_model if self.gemini_api_key else "quant-fallback"
        if self.provider == "ollama":
            return f"ollama:{self.ollama_model}"
        # auto
        if self.gemini_api_key:
            return self.gemini_model
        return "quant-fallback"
