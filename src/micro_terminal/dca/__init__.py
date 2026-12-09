"""Módulo DCA de 25 EUR/semana, rotación semanal y proyecciones compuestas."""

from __future__ import annotations

from micro_terminal.dca.allocator import (
    ASSET_CLASSES,
    PROFILE_WEIGHTS,
    AllocationSlice,
    GrowthPoint,
    RotationWeek,
    WeeklyPlan,
    build_weekly_plan,
    project_dca_growth,
)

__all__ = [
    "ASSET_CLASSES",
    "PROFILE_WEIGHTS",
    "AllocationSlice",
    "GrowthPoint",
    "RotationWeek",
    "WeeklyPlan",
    "build_weekly_plan",
    "project_dca_growth",
]
