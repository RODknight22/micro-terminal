"""Subpaquete de micro-agentes financieros (`gemini-4-hydrogen` / `Ollama` / `quant-fallback`)."""

from __future__ import annotations

from micro_terminal.agents.provider import MicroModelProvider, ProviderResult
from micro_terminal.agents.swarm import (
    AgentSignal,
    Chief25EurAllocatorAgent,
    CryptoScoutAgent,
    EquitiesAnalystAgent,
    FixedIncomeAgent,
    ForexMacroAgent,
    RealEstateAgent,
    SwarmBriefing,
    run_swarm_briefing,
)

__all__ = [
    "MicroModelProvider",
    "ProviderResult",
    "AgentSignal",
    "SwarmBriefing",
    "CryptoScoutAgent",
    "EquitiesAnalystAgent",
    "ForexMacroAgent",
    "FixedIncomeAgent",
    "RealEstateAgent",
    "Chief25EurAllocatorAgent",
    "run_swarm_briefing",
]
