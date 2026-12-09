"""Aplicación FastAPI principal para micro-terminal."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse, PlainTextResponse
from pydantic import BaseModel, Field

from micro_terminal import __version__
from micro_terminal.academy import AcademyCatalog, get_academy_catalog
from micro_terminal.agents import SwarmBriefing, run_swarm_briefing
from micro_terminal.config import Settings
from micro_terminal.connectors import MarketSnapshot, fetch_market_snapshot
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
from micro_terminal.quant.backtest import DcaBacktestComparison, run_dca_backtest

_UI_INDEX_PATH = Path(__file__).resolve().parent.parent / "ui" / "index.html"


class DcaPlanRequest(BaseModel):
    """Parámetros de entrada para calcular el plan semanal DCA."""

    weekly_eur: float = Field(default=25.0, ge=1.0, le=10000.0)
    profile: Literal["conservador", "equilibrado", "crecimiento"] = "equilibrado"
    mode: Literal["rotation", "split"] = "rotation"
    fixed_fee_eur: float = Field(default=0.0, ge=0.0)
    pct_fee: float = Field(default=0.002, ge=0.0, le=0.2)
    current_holdings: dict[str, float] | None = None
    use_portfolio_holdings: bool = False


class BriefingRequest(DcaPlanRequest):
    """Parámetros de entrada para ejecutar el briefing del enjambre de agentes."""

    live: bool = False


class TradingViewWebhookRequest(BaseModel):
    """Carga útil recibida desde una alerta Webhook de TradingView."""

    symbol: str = Field(min_length=1, max_length=40)
    action: Literal["BUY", "SELL", "ALERT"] = "ALERT"
    price: float = Field(default=0.0, ge=0.0)
    strategy_name: str = Field(default="micro-terminal-tv", max_length=80)
    timeframe: str = Field(default="1D", max_length=20)
    note: str = Field(default="", max_length=400)


class QuantLabRequest(BaseModel):
    """Parámetros configurables para Monte Carlo, Kelly Barbell y Solver QUBO."""

    weekly_eur: float = Field(default=25.0, ge=1.0, le=10000.0)
    years: int = Field(default=25, ge=1, le=50)
    annual_step_up_pct: float = Field(default=15.0, ge=0.0, le=50.0)
    expected_return_pct: float = Field(default=9.0, ge=0.0, le=40.0)
    annual_vol_pct: float = Field(default=16.0, ge=1.0, le=100.0)
    paths: int = Field(default=400, ge=50, le=2000)
    win_prob: float = Field(default=0.56, gt=0.0, lt=1.0)
    win_loss_ratio: float = Field(default=1.6, gt=0.1, le=20.0)
    kelly_fraction: float = Field(default=0.25, gt=0.0, le=1.0)
    risk_aversion: float = Field(default=0.5, ge=0.0, le=10.0)
    k_assets: int = Field(default=3, ge=1, le=5)


class BacktestRequest(BaseModel):
    """Parámetros de entrada para ejecutar el backtester comparativo DCA."""

    asset: str = Field(default="BTC/EUR", min_length=1, max_length=24)
    symbol: str | None = Field(default=None, min_length=1, max_length=24)
    weekly_eur: float = Field(default=25.0, ge=1.0, le=10000.0)
    weeks: int = Field(default=156, ge=24, le=520)
    fixed_fee_eur: float = Field(default=0.0, ge=0.0)
    pct_fee: float = Field(default=0.002, ge=0.0, le=0.2)

    def resolved_asset(self) -> str:
        return (self.symbol or self.asset).strip()


def create_app(settings: Settings | None = None) -> FastAPI:
    """Construye y configura la instancia de FastAPI."""
    cfg = settings or Settings.from_env()

    async def _build_price_map(live: bool = False) -> dict[str, float]:
        snapshot = await fetch_market_snapshot(
            live=live,
            cache_db_path=cfg.cache_db_path,
            ttl_sec=cfg.cache_ttl_sec,
        )
        return {q.symbol.upper(): q.price_eur for q in snapshot.quotes}

    application = FastAPI(
        title="micro-terminal",
        version=__version__,
        description="Terminal financiera personal estilo Bloomberg optimizada para 25 EUR/semana.",
    )

    @application.get("/api/health")
    async def health() -> dict[str, object]:
        return {
            "status": "ok",
            "version": __version__,
            "provider_mode": cfg.resolved_provider_mode(),
            "default_weekly_eur": cfg.weekly_eur,
            "live_default": cfg.live_default,
            "cache_ttl_sec": cfg.cache_ttl_sec,
        }

    @application.get("/api/markets")
    async def get_markets(live: bool = False, force_refresh: bool = False) -> MarketSnapshot:
        return await fetch_market_snapshot(
            live=live,
            cache_db_path=cfg.cache_db_path,
            ttl_sec=cfg.cache_ttl_sec,
            force_refresh=force_refresh,
        )

    @application.post("/api/dca/plan")
    async def create_dca_plan(payload: DcaPlanRequest) -> WeeklyPlan:
        holdings = payload.current_holdings
        if payload.use_portfolio_holdings and holdings is None:
            price_map = await _build_price_map(live=False)
            holdings = PortfolioLedger(cfg.portfolio_db_path).summarize(price_map).holdings_by_class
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
        )
        holdings = payload.current_holdings
        if payload.use_portfolio_holdings and holdings is None:
            price_map = {q.symbol.upper(): q.price_eur for q in snapshot.quotes}
            holdings = PortfolioLedger(cfg.portfolio_db_path).summarize(price_map).holdings_by_class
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
        store = TradingViewWebhookStore(cfg.webhooks_db_path)
        price_overrides = await _build_price_map(live=True) if live else None
        return TradingViewSignalsBundle(
            summaries=build_default_tv_signals(price_overrides=price_overrides),
            recent_alerts=store.list_recent(limit=limit),
        )

    @application.post("/api/webhooks/tradingview")
    async def receive_tradingview_webhook(
        payload: TradingViewWebhookRequest,
    ) -> TradingViewAlert:
        store = TradingViewWebhookStore(cfg.webhooks_db_path)
        alert = TradingViewAlert(
            symbol=payload.symbol,
            action=payload.action,
            price=payload.price,
            strategy_name=payload.strategy_name,
            timeframe=payload.timeframe,
            note=payload.note,
        )
        return store.save_alert(alert)

    @application.get("/api/webhooks/tradingview")
    async def list_tradingview_webhooks(
        limit: int = Query(default=20, ge=1, le=100),
    ) -> list[TradingViewAlert]:
        store = TradingViewWebhookStore(cfg.webhooks_db_path)
        return store.list_recent(limit=limit)

    @application.get("/api/alerts")
    async def list_price_alerts() -> list[AlertRule]:
        return PriceAlertStore(cfg.alerts_db_path).list_rules()

    @application.post("/api/alerts")
    async def create_price_alert(payload: AlertRuleCreate) -> AlertRule:
        try:
            return PriceAlertStore(cfg.alerts_db_path).create_rule(payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @application.delete("/api/alerts/{rule_id}")
    async def delete_price_alert(rule_id: int) -> dict[str, object]:
        deleted = PriceAlertStore(cfg.alerts_db_path).delete_rule(rule_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Regla de alerta no encontrada")
        return {"deleted": True, "id": rule_id}

    @application.post("/api/alerts/evaluate")
    async def evaluate_price_alerts(live: bool = False) -> AlertEvaluationReport:
        snapshot = await fetch_market_snapshot(
            live=live,
            cache_db_path=cfg.cache_db_path,
            ttl_sec=cfg.cache_ttl_sec,
        )
        return PriceAlertStore(cfg.alerts_db_path).evaluate_snapshot(snapshot)

    @application.post("/api/quant/lab")
    async def compute_quant_lab(payload: QuantLabRequest) -> QuantumLabReport:
        return run_quantum_lab(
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

    @application.post("/api/quant/backtest")
    async def compute_quant_backtest(payload: BacktestRequest) -> DcaBacktestComparison:
        try:
            return run_dca_backtest(
                asset=payload.resolved_asset(),
                weekly_eur=payload.weekly_eur,
                weeks=payload.weeks,
                fixed_fee_eur=payload.fixed_fee_eur,
                pct_fee=payload.pct_fee,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @application.get("/api/portfolio")
    async def get_portfolio_summary(live: bool = False) -> PortfolioSummary:
        price_map = await _build_price_map(live=live)
        return PortfolioLedger(cfg.portfolio_db_path).summarize(price_map)

    @application.post("/api/portfolio/trades")
    async def record_portfolio_trade(payload: TradeCreate) -> TradeRecord:
        try:
            return PortfolioLedger(cfg.portfolio_db_path).record_trade(payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @application.delete("/api/portfolio/trades/{trade_id}")
    async def delete_portfolio_trade(trade_id: int) -> dict[str, object]:
        deleted = PortfolioLedger(cfg.portfolio_db_path).delete_trade(trade_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Operación no encontrada")
        return {"deleted": True, "id": trade_id}

    @application.get("/api/portfolio/export.csv")
    async def export_portfolio_csv() -> PlainTextResponse:
        csv_text = PortfolioLedger(cfg.portfolio_db_path).export_csv()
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
        html = _UI_INDEX_PATH.read_text(encoding="utf-8")
        return HTMLResponse(content=html, status_code=200)

    return application


app = create_app()
