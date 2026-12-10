"""Aplicación FastAPI principal para micro-terminal."""

from __future__ import annotations

import asyncio
import hmac
import math
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Path as FastApiPath, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field, field_validator, model_validator

from micro_terminal import __version__
from micro_terminal.academy import AcademyCatalog, get_academy_catalog
from micro_terminal.agents import SwarmBriefing, run_swarm_briefing
from micro_terminal.config import Settings
from micro_terminal.connectors import (
    AssetQuote,
    ChartRange,
    CustomTickerCreate,
    CustomTickerItem,
    CustomWatchlistConnector,
    CustomWatchlistStore,
    FearGreedReading,
    ForexConnector,
    HistoricalCandlesConnector,
    HistoricalSeries,
    MacroConnector,
    MacroSnapshot,
    MarketSnapshot,
    OhlcvChartSeries,
    SQLiteCandleStore,
    SQLiteQuoteCache,
    SentimentConnector,
    fetch_market_snapshot,
)
from micro_terminal.connectors.coinbase import CoinbaseConnector, CoinbaseSpreadReport
from micro_terminal.dca import WeeklyPlan, build_weekly_plan
from micro_terminal.integrations import (
    AlertEvaluationReport,
    AlertRule,
    AlertRuleCreate,
    PriceAlertStore,
    TradingViewAlert,
    TradingViewSignalsBundle,
    TradingViewWebhookStore,
    build_default_tv_signals,
)
from micro_terminal.portfolio import PortfolioLedger, PortfolioSummary, TradeCreate, TradeRecord
from micro_terminal.quant import QuantumLabReport, run_quantum_lab
from micro_terminal.quant.backtest import (
    DcaBacktestComparison,
    run_dca_backtest_with_history,
)

_UI_INDEX_PATH = Path(__file__).resolve().parent.parent / "ui" / "index.html"
_SQLITE_MAX_INT64 = 9_223_372_036_854_775_807
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost", "testclient"})


class DcaPlanRequest(BaseModel):
    """Parámetros de entrada para calcular el plan semanal DCA."""

    weekly_eur: float = Field(default=25.0, ge=1.0, le=10000.0, allow_inf_nan=False)
    profile: Literal["conservador", "equilibrado", "crecimiento"] = "equilibrado"
    mode: Literal["rotation", "split"] = "rotation"
    fixed_fee_eur: float = Field(default=0.0, ge=0.0, le=10000.0, allow_inf_nan=False)
    pct_fee: float = Field(default=0.002, ge=0.0, le=0.2, allow_inf_nan=False)
    current_holdings: dict[str, float] | None = None
    use_portfolio_holdings: bool = False

    @field_validator("current_holdings")
    @classmethod
    def _validate_holdings(cls, value: dict[str, float] | None) -> dict[str, float] | None:
        if value is None:
            return None
        if len(value) > 20:
            raise ValueError("current_holdings no puede superar 20 clases.")
        cleaned: dict[str, float] = {}
        for k, v in value.items():
            key = str(k).strip()
            if not key or len(key) > 32:
                raise ValueError("Clave de current_holdings inválida.")
            numeric = float(v)
            if not math.isfinite(numeric) or numeric < 0.0 or numeric > 1_000_000_000.0:
                raise ValueError("Los valores de current_holdings deben ser finitos >= 0.")
            cleaned[key] = numeric
        return cleaned


class BriefingRequest(DcaPlanRequest):
    """Parámetros de entrada para ejecutar el briefing del enjambre de agentes."""

    live: bool = False


class TradingViewWebhookRequest(BaseModel):
    """Carga útil recibida desde una alerta Webhook de TradingView."""

    symbol: str = Field(min_length=1, max_length=40)
    action: Literal["BUY", "SELL", "ALERT"] = "ALERT"
    price: float = Field(default=0.0, ge=0.0, le=1_000_000_000.0, allow_inf_nan=False)
    strategy_name: str = Field(default="micro-terminal-tv", max_length=80)
    timeframe: str = Field(default="1D", max_length=20)
    note: str = Field(default="", max_length=400)

    @field_validator("symbol")
    @classmethod
    def _clean_symbol(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if not cleaned or any(ord(ch) < 32 for ch in cleaned):
            raise ValueError("symbol inválido o vacío.")
        return cleaned


class QuantLabRequest(BaseModel):
    """Parámetros configurables para Monte Carlo, Kelly Barbell y Solver QUBO."""

    weekly_eur: float = Field(default=25.0, ge=1.0, le=10000.0, allow_inf_nan=False)
    years: int = Field(default=25, ge=1, le=50)
    annual_step_up_pct: float = Field(default=15.0, ge=0.0, le=50.0, allow_inf_nan=False)
    expected_return_pct: float = Field(default=9.0, ge=0.0, le=40.0, allow_inf_nan=False)
    annual_vol_pct: float = Field(default=16.0, ge=1.0, le=100.0, allow_inf_nan=False)
    paths: int = Field(default=400, ge=50, le=2000)
    win_prob: float = Field(default=0.56, gt=0.0, lt=1.0, allow_inf_nan=False)
    win_loss_ratio: float = Field(default=1.6, gt=0.1, le=20.0, allow_inf_nan=False)
    kelly_fraction: float = Field(default=0.25, gt=0.0, le=1.0, allow_inf_nan=False)
    risk_aversion: float = Field(default=0.5, ge=0.0, le=10.0, allow_inf_nan=False)
    k_assets: int = Field(default=3, ge=1, le=5)


class BacktestRequest(BaseModel):
    """Parámetros de entrada para ejecutar el backtester comparativo DCA."""

    asset: str = Field(default="BTC/EUR", min_length=1, max_length=24)
    symbol: str | None = Field(default=None, min_length=1, max_length=24)
    weekly_eur: float = Field(default=25.0, ge=1.0, le=10000.0, allow_inf_nan=False)
    weeks: int = Field(default=156, ge=24, le=520)
    fixed_fee_eur: float = Field(default=0.0, ge=0.0, le=10000.0, allow_inf_nan=False)
    pct_fee: float = Field(default=0.002, ge=0.0, le=0.2, allow_inf_nan=False)
    live: bool = False

    @model_validator(mode="after")
    def _validate_asset_symbol(self) -> BacktestRequest:
        resolved = (self.symbol or self.asset or "").strip()
        if not resolved or any(ord(ch) < 32 for ch in resolved):
            raise ValueError("asset/symbol no puede estar vacío.")
        return self

    def resolved_asset(self) -> str:
        return (self.symbol or self.asset).strip()


class MacroBundleResponse(BaseModel):
    """Respuesta combinada de indicadores macro BCE (+ FRED opcional) y Fear & Greed Index."""

    macro: MacroSnapshot
    fear_greed: FearGreedReading
    fetched_at: str


def _is_loopback_host(host: str | None) -> bool:
    if not host:
        return False
    normalized = host.strip().lower()
    if normalized in _LOOPBACK_HOSTS or normalized.startswith("127."):
        return True
    return False


def create_app(settings: Settings | None = None) -> FastAPI:
    """Construye y configura la instancia de FastAPI."""
    cfg = settings or Settings.from_env()
    ui_html_cache: str | None = None

    async def _require_write_access(request: Request) -> None:
        if cfg.api_token:
            provided = request.headers.get("X-API-Token", "")
            if not provided or not hmac.compare_digest(provided, cfg.api_token):
                raise HTTPException(
                    status_code=401,
                    detail="Token API requerido o inválido (cabecera X-API-Token).",
                )
            return
        client_host = request.client.host if request.client else None
        if not _is_loopback_host(client_host):
            raise HTTPException(
                status_code=403,
                detail="Escritura restringida a localhost sin MICRO_TERMINAL_API_TOKEN.",
            )

    async def _require_tv_webhook_access(
        request: Request,
        token: str | None = Query(default=None, max_length=256),
    ) -> None:
        if cfg.api_token:
            provided = request.headers.get("X-API-Token") or token or ""
            if not provided or not hmac.compare_digest(provided, cfg.api_token):
                raise HTTPException(
                    status_code=401,
                    detail="Token webhook requerido o inválido (X-API-Token o ?token=).",
                )
            return
        client_host = request.client.host if request.client else None
        if not _is_loopback_host(client_host):
            raise HTTPException(
                status_code=403,
                detail="Webhook restringido a localhost sin MICRO_TERMINAL_API_TOKEN.",
            )

    async def _build_price_map(live: bool = False) -> dict[str, float]:
        snapshot = await fetch_market_snapshot(
            live=live,
            cache_db_path=cfg.cache_db_path,
            ttl_sec=cfg.cache_ttl_sec,
            watchlist_db_path=cfg.watchlist_db_path,
        )
        return {q.symbol.upper(): q.price_eur for q in snapshot.quotes}

    application = FastAPI(
        title="micro-terminal",
        version=__version__,
        description="Terminal financiera personal estilo Bloomberg optimizada para 25 EUR/semana.",
    )

    def _sanitize_json_value(obj: object) -> object:
        if isinstance(obj, float):
            return obj if math.isfinite(obj) else str(obj)
        if isinstance(obj, dict):
            return {k: _sanitize_json_value(v) for k, v in obj.items()}
        if isinstance(obj, (list, tuple)):
            return [_sanitize_json_value(v) for v in obj]
        if isinstance(obj, Exception):
            return str(obj)
        return obj

    @application.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={"detail": _sanitize_json_value(list(exc.errors()))},
        )

    @application.middleware("http")
    async def add_security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = (
            "geolocation=(), microphone=(), camera=(), payment=()"
        )
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "script-src 'self' 'unsafe-inline'; "
            "style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; "
            "connect-src 'self'; "
            "object-src 'none'; "
            "base-uri 'self'; "
            "form-action 'self'; "
            "frame-ancestors 'none'"
        )
        if request.url.path.startswith(
            ("/api/portfolio", "/api/alerts", "/api/webhooks", "/api/watchlist")
        ):
            response.headers["Cache-Control"] = "no-store"
        return response

    @application.get("/api/health")
    async def health() -> dict[str, object]:
        return {
            "status": "ok",
            "version": __version__,
            "provider_mode": cfg.resolved_provider_mode(),
            "default_weekly_eur": cfg.weekly_eur,
            "live_default": cfg.live_default,
            "cache_ttl_sec": cfg.cache_ttl_sec,
            "auth_required": bool(cfg.api_token),
        }

    @application.get("/api/markets")
    async def get_markets(live: bool = False, force_refresh: bool = False) -> MarketSnapshot:
        return await fetch_market_snapshot(
            live=live,
            cache_db_path=cfg.cache_db_path,
            ttl_sec=cfg.cache_ttl_sec,
            force_refresh=force_refresh,
            fred_api_key=cfg.fred_api_key,
            watchlist_db_path=cfg.watchlist_db_path,
        )

    @application.post("/api/dca/plan")
    async def create_dca_plan(payload: DcaPlanRequest) -> WeeklyPlan:
        holdings = payload.current_holdings
        if payload.use_portfolio_holdings and holdings is None:
            price_map = await _build_price_map(live=False)
            try:
                summary = await asyncio.to_thread(
                    lambda: PortfolioLedger(cfg.portfolio_db_path).summarize(price_map)
                )
                holdings = summary.holdings_by_class
            except sqlite3.Error:
                holdings = None
        return build_weekly_plan(
            weekly_eur=payload.weekly_eur,
            profile=payload.profile,
            mode=payload.mode,
            fixed_fee_eur=payload.fixed_fee_eur,
            pct_fee=payload.pct_fee,
            current_holdings=holdings,
        )

    @application.post("/api/agents/briefing")
    async def create_agents_briefing(payload: BriefingRequest) -> SwarmBriefing:
        snapshot = await fetch_market_snapshot(
            live=payload.live,
            cache_db_path=cfg.cache_db_path,
            ttl_sec=cfg.cache_ttl_sec,
            fred_api_key=cfg.fred_api_key,
            watchlist_db_path=cfg.watchlist_db_path,
        )
        holdings = payload.current_holdings
        if payload.use_portfolio_holdings and holdings is None:
            price_map = {q.symbol.upper(): q.price_eur for q in snapshot.quotes}
            try:
                summary = await asyncio.to_thread(
                    lambda: PortfolioLedger(cfg.portfolio_db_path).summarize(price_map)
                )
                holdings = summary.holdings_by_class
            except sqlite3.Error:
                holdings = None
        plan = build_weekly_plan(
            weekly_eur=payload.weekly_eur,
            profile=payload.profile,
            mode=payload.mode,
            fixed_fee_eur=payload.fixed_fee_eur,
            pct_fee=payload.pct_fee,
            current_holdings=holdings,
        )
        return await run_swarm_briefing(snapshot, plan, settings=cfg)

    @application.get("/api/coinbase/spread")
    async def get_coinbase_spread(
        live: bool = False,
        order_eur: float = Query(default=25.0, ge=1.0, le=10000.0),
    ) -> CoinbaseSpreadReport:
        connector = CoinbaseConnector()
        return await connector.fetch_spread_report(live=live, order_eur=order_eur)

    @application.get("/api/tradingview/signals")
    async def get_tradingview_signals(
        limit: int = Query(default=20, ge=1, le=100),
        live: bool = False,
    ) -> TradingViewSignalsBundle:
        recent_alerts: list[TradingViewAlert] = []
        try:
            recent_alerts = await asyncio.to_thread(
                lambda: TradingViewWebhookStore(cfg.webhooks_db_path).list_recent(limit=limit)
            )
        except sqlite3.Error:
            recent_alerts = []
        price_overrides: dict[str, float] | None = None
        series_overrides: dict[str, list[float]] | None = None
        if live:
            tv_symbols = ("BTC/EUR", "VWCE.DE", "MRL.MC", "EUR/USD", "XEON.DE")
            candle_store = SQLiteCandleStore(
                db_path=cfg.candles_db_path,
                ttl_sec=max(300, cfg.cache_ttl_sec),
            )
            candles_conn = HistoricalCandlesConnector(store=candle_store)
            price_map_task = _build_price_map(live=True)
            candles_tasks = [
                candles_conn.fetch_series(symbol=sym, interval="1d", limit=35, live=True)
                for sym in tv_symbols
            ]
            gathered = await asyncio.gather(price_map_task, *candles_tasks)
            price_overrides = gathered[0]
            series_overrides = {
                sym: s.closes()
                for sym, s in zip(tv_symbols, gathered[1:])
                if (s.is_live or s.source == "sqlite-stale-cache") and len(s.candles) >= 15
            }
        return TradingViewSignalsBundle(
            summaries=build_default_tv_signals(
                price_overrides=price_overrides,
                series_overrides=series_overrides,
            ),
            recent_alerts=recent_alerts,
        )

    @application.post(
        "/api/webhooks/tradingview",
        dependencies=[Depends(_require_tv_webhook_access)],
    )
    async def receive_tradingview_webhook(
        payload: TradingViewWebhookRequest,
    ) -> TradingViewAlert:
        try:
            alert = TradingViewAlert(
                symbol=payload.symbol,
                action=payload.action,
                price=payload.price,
                strategy_name=payload.strategy_name,
                timeframe=payload.timeframe,
                note=payload.note,
            )
            return await asyncio.to_thread(
                lambda: TradingViewWebhookStore(cfg.webhooks_db_path).save_alert(alert)
            )
        except sqlite3.Error as exc:
            raise HTTPException(
                status_code=503, detail="Almacén de webhooks temporalmente no disponible."
            ) from exc

    @application.get("/api/webhooks/tradingview")
    async def list_tradingview_webhooks(
        limit: int = Query(default=20, ge=1, le=100),
    ) -> list[TradingViewAlert]:
        try:
            return await asyncio.to_thread(
                lambda: TradingViewWebhookStore(cfg.webhooks_db_path).list_recent(limit=limit)
            )
        except sqlite3.Error as exc:
            raise HTTPException(
                status_code=503, detail="Almacén de webhooks temporalmente no disponible."
            ) from exc

    @application.get("/api/alerts")
    async def list_price_alerts() -> list[AlertRule]:
        try:
            return await asyncio.to_thread(
                lambda: PriceAlertStore(cfg.alerts_db_path).list_rules()
            )
        except sqlite3.Error as exc:
            raise HTTPException(
                status_code=503, detail="Base de datos de alertas temporalmente no disponible."
            ) from exc

    @application.post(
        "/api/alerts",
        dependencies=[Depends(_require_write_access)],
    )
    async def create_price_alert(payload: AlertRuleCreate) -> AlertRule:
        try:
            return await asyncio.to_thread(
                lambda: PriceAlertStore(cfg.alerts_db_path).create_rule(payload)
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except sqlite3.Error as exc:
            raise HTTPException(
                status_code=503, detail="Base de datos de alertas temporalmente no disponible."
            ) from exc

    @application.delete(
        "/api/alerts/{rule_id}",
        dependencies=[Depends(_require_write_access)],
    )
    async def delete_price_alert(
        rule_id: Annotated[int, FastApiPath(ge=1, le=_SQLITE_MAX_INT64)],
    ) -> dict[str, object]:
        try:
            deleted = await asyncio.to_thread(
                lambda: PriceAlertStore(cfg.alerts_db_path).delete_rule(rule_id)
            )
        except sqlite3.Error as exc:
            raise HTTPException(
                status_code=503, detail="Base de datos de alertas temporalmente no disponible."
            ) from exc
        if not deleted:
            raise HTTPException(status_code=404, detail="Regla de alerta no encontrada")
        return {"deleted": True, "id": rule_id}

    @application.post(
        "/api/alerts/evaluate",
        dependencies=[Depends(_require_write_access)],
    )
    async def evaluate_price_alerts(live: bool = False) -> AlertEvaluationReport:
        snapshot = await fetch_market_snapshot(
            live=live,
            cache_db_path=cfg.cache_db_path,
            ttl_sec=cfg.cache_ttl_sec,
            fred_api_key=cfg.fred_api_key,
            watchlist_db_path=cfg.watchlist_db_path,
        )
        try:
            return await asyncio.to_thread(
                lambda: PriceAlertStore(cfg.alerts_db_path).evaluate_snapshot(snapshot)
            )
        except sqlite3.Error as exc:
            raise HTTPException(
                status_code=503, detail="Base de datos de alertas temporalmente no disponible."
            ) from exc

    @application.post("/api/quant/lab")
    async def compute_quant_lab(payload: QuantLabRequest) -> QuantumLabReport:
        try:
            return await asyncio.to_thread(
                run_quantum_lab,
                weekly_eur=payload.weekly_eur,
                years=payload.years,
                annual_step_up_pct=payload.annual_step_up_pct,
                expected_return_pct=payload.expected_return_pct,
                annual_vol_pct=payload.annual_vol_pct,
                paths=payload.paths,
                win_prob=payload.win_prob,
                win_loss_ratio=payload.win_loss_ratio,
                kelly_fraction=payload.kelly_fraction,
                risk_aversion=payload.risk_aversion,
                k_assets=payload.k_assets,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @application.get("/api/macro")
    async def get_macro_and_sentiment(
        live: bool = False,
        force_refresh: bool = False,
    ) -> MacroBundleResponse:
        cache = SQLiteQuoteCache(db_path=cfg.cache_db_path, ttl_sec=cfg.cache_ttl_sec)
        macro_res, fg_res = await asyncio.gather(
            MacroConnector(cache=cache, fred_api_key=cfg.fred_api_key).fetch_macro(
                live=live, force_refresh=force_refresh
            ),
            SentimentConnector(cache=cache).fetch_fear_greed(
                live=live, force_refresh=force_refresh
            ),
        )
        return MacroBundleResponse(
            macro=macro_res,
            fear_greed=fg_res,
            fetched_at=datetime.now(UTC).isoformat(),
        )

    @application.get("/api/watchlist")
    async def list_custom_watchlist() -> list[CustomTickerItem]:
        try:
            return await asyncio.to_thread(
                lambda: CustomWatchlistStore(cfg.watchlist_db_path).list_items()
            )
        except sqlite3.Error as exc:
            raise HTTPException(
                status_code=503, detail="Watchlist SQLite temporalmente no disponible."
            ) from exc

    @application.post(
        "/api/watchlist",
        dependencies=[Depends(_require_write_access)],
    )
    async def add_custom_watchlist_ticker(
        payload: CustomTickerCreate,
        live: bool = True,
    ) -> AssetQuote:
        try:
            builtin_snap = await fetch_market_snapshot(
                live=False,
                cache_db_path=cfg.cache_db_path,
                ttl_sec=cfg.cache_ttl_sec,
                fred_api_key=cfg.fred_api_key,
            )
            fx_rates: dict[str, float] | None = None
            if live:
                cache = SQLiteQuoteCache(db_path=cfg.cache_db_path, ttl_sec=cfg.cache_ttl_sec)
                fx_quotes = await ForexConnector(cache=cache).fetch_quotes(live=True)
                fx_rates = {
                    fq.symbol.split("/")[1]: fq.price_eur
                    for fq in fx_quotes
                    if fq.symbol.startswith("EUR/") and "/" in fq.symbol and fq.price_eur > 0
                }
            conn = CustomWatchlistConnector(CustomWatchlistStore(cfg.watchlist_db_path))
            return await conn.add_ticker(
                payload,
                live=live,
                fx_rates=fx_rates,
                existing_builtin_quotes=builtin_snap.quotes,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except sqlite3.Error as exc:
            raise HTTPException(
                status_code=503, detail="Watchlist SQLite temporalmente no disponible."
            ) from exc

    @application.delete(
        "/api/watchlist/{symbol:path}",
        dependencies=[Depends(_require_write_access)],
    )
    async def delete_custom_watchlist_ticker(symbol: str) -> dict[str, object]:
        clean_symbol = symbol.strip().upper()
        if not clean_symbol or len(clean_symbol) > 32 or any(ord(ch) < 32 for ch in clean_symbol):
            raise HTTPException(status_code=400, detail="symbol inválido o vacío.")
        try:
            deleted = await asyncio.to_thread(
                lambda: CustomWatchlistStore(cfg.watchlist_db_path).delete(clean_symbol)
            )
        except sqlite3.Error as exc:
            raise HTTPException(
                status_code=503, detail="Watchlist SQLite temporalmente no disponible."
            ) from exc
        if not deleted:
            raise HTTPException(status_code=404, detail="Ticker personalizado no encontrado")
        return {"deleted": True, "symbol": clean_symbol}

    @application.get("/api/chart/{symbol:path}")
    async def get_ohlcv_chart(
        symbol: str,
        range_key: ChartRange = Query(default="1Y"),
        live: bool = False,
        force_refresh: bool = False,
    ) -> OhlcvChartSeries:
        clean_symbol = symbol.strip().upper()
        if (
            not clean_symbol
            or len(clean_symbol) > 40
            or ".." in clean_symbol
            or any(ord(ch) < 32 for ch in clean_symbol)
        ):
            raise HTTPException(status_code=400, detail="symbol inválido o vacío.")

        hint_price: float | None = None
        try:
            custom_item = await asyncio.to_thread(
                lambda: CustomWatchlistStore(cfg.watchlist_db_path).get(clean_symbol)
            )
            if custom_item is not None:
                hint_price = custom_item.fallback_price_eur
        except sqlite3.Error:
            hint_price = None

        fx_rates: dict[str, float] | None = None
        if live:
            cache = SQLiteQuoteCache(db_path=cfg.cache_db_path, ttl_sec=cfg.cache_ttl_sec)
            fx_quotes = await ForexConnector(cache=cache).fetch_quotes(live=True)
            fx_rates = {
                fq.symbol.split("/")[1]: fq.price_eur
                for fq in fx_quotes
                if fq.symbol.startswith("EUR/") and "/" in fq.symbol and fq.price_eur > 0
            }

        store = SQLiteCandleStore(
            db_path=cfg.candles_db_path,
            ttl_sec=max(300, cfg.cache_ttl_sec),
        )
        connector = HistoricalCandlesConnector(store=store)
        return await connector.fetch_ohlcv_chart(
            symbol=clean_symbol,
            range_key=range_key,
            live=live,
            force_refresh=force_refresh,
            fx_rates=fx_rates,
            base_price_hint_eur=hint_price,
        )

    @application.get("/api/history/{symbol:path}")
    async def get_historical_candles(
        symbol: str,
        interval: Literal["1d", "1wk"] = "1wk",
        limit: int = Query(default=156, ge=5, le=520),
        live: bool = False,
        force_refresh: bool = False,
    ) -> HistoricalSeries:
        clean_symbol = symbol.strip().upper()
        if not clean_symbol or len(clean_symbol) > 40 or any(ord(ch) < 32 for ch in clean_symbol):
            raise HTTPException(status_code=400, detail="symbol inválido o vacío.")
        store = SQLiteCandleStore(
            db_path=cfg.candles_db_path,
            ttl_sec=max(300, cfg.cache_ttl_sec),
        )
        connector = HistoricalCandlesConnector(store=store)
        return await connector.fetch_series(
            symbol=clean_symbol,
            interval=interval,
            limit=limit,
            live=live,
            force_refresh=force_refresh,
        )

    @application.post("/api/quant/backtest")
    async def compute_quant_backtest(payload: BacktestRequest) -> DcaBacktestComparison:
        try:
            return await run_dca_backtest_with_history(
                asset=payload.resolved_asset(),
                weekly_eur=payload.weekly_eur,
                weeks=payload.weeks,
                fixed_fee_eur=payload.fixed_fee_eur,
                pct_fee=payload.pct_fee,
                live=payload.live,
                candles_db_path=cfg.candles_db_path,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @application.get("/api/portfolio")
    async def get_portfolio_summary(live: bool = False) -> PortfolioSummary:
        price_map = await _build_price_map(live=live)
        try:
            return await asyncio.to_thread(
                lambda: PortfolioLedger(cfg.portfolio_db_path).summarize(price_map)
            )
        except sqlite3.Error as exc:
            raise HTTPException(
                status_code=503, detail="Libro de cartera SQLite temporalmente no disponible."
            ) from exc

    @application.post(
        "/api/portfolio/trades",
        dependencies=[Depends(_require_write_access)],
    )
    async def record_portfolio_trade(payload: TradeCreate) -> TradeRecord:
        try:
            return await asyncio.to_thread(
                lambda: PortfolioLedger(cfg.portfolio_db_path).record_trade(payload)
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except sqlite3.Error as exc:
            raise HTTPException(
                status_code=503, detail="Libro de cartera SQLite temporalmente no disponible."
            ) from exc

    @application.delete(
        "/api/portfolio/trades/{trade_id}",
        dependencies=[Depends(_require_write_access)],
    )
    async def delete_portfolio_trade(
        trade_id: Annotated[int, FastApiPath(ge=1, le=_SQLITE_MAX_INT64)],
    ) -> dict[str, object]:
        try:
            deleted = await asyncio.to_thread(
                lambda: PortfolioLedger(cfg.portfolio_db_path).delete_trade(trade_id)
            )
        except sqlite3.Error as exc:
            raise HTTPException(
                status_code=503, detail="Libro de cartera SQLite temporalmente no disponible."
            ) from exc
        if not deleted:
            raise HTTPException(status_code=404, detail="Operación no encontrada")
        return {"deleted": True, "id": trade_id}

    @application.get("/api/portfolio/export.csv")
    async def export_portfolio_csv() -> PlainTextResponse:
        try:
            csv_text = await asyncio.to_thread(
                lambda: PortfolioLedger(cfg.portfolio_db_path).export_csv()
            )
        except sqlite3.Error as exc:
            raise HTTPException(
                status_code=503, detail="Libro de cartera SQLite temporalmente no disponible."
            ) from exc
        return PlainTextResponse(
            content=csv_text,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="micro-terminal-portfolio.csv"'},
        )

    @application.get("/api/academy/lessons")
    async def get_academy_lessons() -> AcademyCatalog:
        return get_academy_catalog()

    @application.get("/", response_class=HTMLResponse)
    async def serve_terminal_ui() -> HTMLResponse:
        nonlocal ui_html_cache
        if ui_html_cache is None:
            ui_html_cache = await asyncio.to_thread(_UI_INDEX_PATH.read_text, encoding="utf-8")
        return HTMLResponse(content=ui_html_cache, status_code=200)

    return application


app = create_app()
