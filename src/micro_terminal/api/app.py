"""Aplicación FastAPI principal para micro-terminal."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from micro_terminal import __version__
from micro_terminal.agents import SwarmBriefing, run_swarm_briefing
from micro_terminal.config import Settings
from micro_terminal.connectors import MarketSnapshot, fetch_market_snapshot
from micro_terminal.dca import WeeklyPlan, build_weekly_plan

_UI_INDEX_PATH = Path(__file__).resolve().parent.parent / "ui" / "index.html"


class DcaPlanRequest(BaseModel):
    """Parámetros de entrada para calcular el plan semanal DCA."""

    weekly_eur: float = Field(default=25.0, ge=1.0, le=10000.0)
    profile: Literal["conservador", "equilibrado", "crecimiento"] = "equilibrado"
    mode: Literal["rotation", "split"] = "rotation"
    fixed_fee_eur: float = Field(default=0.0, ge=0.0)
    pct_fee: float = Field(default=0.002, ge=0.0, le=0.2)
    current_holdings: dict[str, float] | None = None


class BriefingRequest(DcaPlanRequest):
    """Parámetros de entrada para ejecutar el briefing del enjambre de agentes."""

    live: bool = False


def create_app(settings: Settings | None = None) -> FastAPI:
    """Construye y configura la instancia de FastAPI."""
    cfg = settings or Settings.from_env()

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
        }

    @application.get("/api/markets")
    async def get_markets(live: bool = False) -> MarketSnapshot:
        return await fetch_market_snapshot(
            live=live,
            cache_db_path=cfg.cache_db_path,
            ttl_sec=cfg.cache_ttl_sec,
        )

    @application.post("/api/dca/plan")
    async def create_dca_plan(payload: DcaPlanRequest) -> WeeklyPlan:
        return build_weekly_plan(
            weekly_eur=payload.weekly_eur,
            profile=payload.profile,
            mode=payload.mode,
            fixed_fee_eur=payload.fixed_fee_eur,
            pct_fee=payload.pct_fee,
            current_holdings=payload.current_holdings,
        )

    @application.post("/api/agents/briefing")
    async def create_agents_briefing(payload: BriefingRequest) -> SwarmBriefing:
        snapshot = await fetch_market_snapshot(
            live=payload.live,
            cache_db_path=cfg.cache_db_path,
            ttl_sec=cfg.cache_ttl_sec,
        )
        plan = build_weekly_plan(
            weekly_eur=payload.weekly_eur,
            profile=payload.profile,
            mode=payload.mode,
            fixed_fee_eur=payload.fixed_fee_eur,
            pct_fee=payload.pct_fee,
            current_holdings=payload.current_holdings,
        )
        return await run_swarm_briefing(snapshot, plan, settings=cfg)

    @application.get("/", response_class=HTMLResponse)
    async def serve_terminal_ui() -> HTMLResponse:
        html = _UI_INDEX_PATH.read_text(encoding="utf-8")
        return HTMLResponse(content=html, status_code=200)

    return application


app = create_app()
