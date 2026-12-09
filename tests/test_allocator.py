"""Pruebas unitarias del motor DCA de 25 EUR/semana y conectores de mercado."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from micro_terminal.connectors import (
    BondsConnector,
    MarketSnapshot,
    SQLiteQuoteCache,
    fetch_market_snapshot,
)
from micro_terminal.dca import (
    PROFILE_WEIGHTS,
    build_weekly_plan,
    project_dca_growth,
)


def test_profile_weights_sum_to_one() -> None:
    """Cada perfil de cartera debe sumar exactamente 1.0 entre las 5 clases."""
    assert set(PROFILE_WEIGHTS.keys()) == {"conservador", "equilibrado", "crecimiento"}
    for profile, weights in PROFILE_WEIGHTS.items():
        assert len(weights) == 5
        assert sum(weights.values()) == pytest.approx(1.0, abs=1e-9), profile


def test_rotation_picks_most_underweight_class() -> None:
    """En modo rotación debe elegir 1 sola orden hacia la clase con mayor déficit."""
    holdings = {
        "equities": 100.0,
        "bonds": 100.0,
        "real_estate": 100.0,
        "crypto": 0.0,
        "forex_cash": 100.0,
    }
    plan = build_weekly_plan(
        weekly_eur=25.0,
        profile="equilibrado",
        mode="rotation",
        current_holdings=holdings,
    )

    assert len(plan.allocations) == 1
    # equities tiene 25% actual vs 45% objetivo (+20% déficit > +10% déficit de crypto)
    assert plan.allocations[0].asset_class == "equities"
    assert plan.allocations[0].amount_eur == 25.0
    assert plan.total_allocated_eur == 25.0

    # Si equities está sobreponderado, crypto (0% vs 10%) pasa a ser el más infraponderado
    holdings_overweight_eq = {
        "equities": 300.0,
        "bonds": 100.0,
        "real_estate": 75.0,
        "crypto": 0.0,
        "forex_cash": 25.0,
    }
    plan_crypto = build_weekly_plan(
        weekly_eur=25.0,
        profile="equilibrado",
        mode="rotation",
        current_holdings=holdings_overweight_eq,
    )
    assert len(plan_crypto.allocations) == 1
    assert plan_crypto.allocations[0].asset_class == "crypto"
    assert plan_crypto.allocations[0].amount_eur == 25.0


def test_exact_sum_25_eur_in_rotation_and_split() -> None:
    """La suma asignada debe coincidir exactamente con 25.00 EUR en ambos modos."""
    rotation_plan = build_weekly_plan(weekly_eur=25.0, profile="equilibrado", mode="rotation")
    assert rotation_plan.total_allocated_eur == 25.00
    assert round(sum(s.amount_eur for s in rotation_plan.allocations), 2) == 25.00
    assert len(rotation_plan.four_week_schedule) == 4
    assert round(sum(w.amount_eur for w in rotation_plan.four_week_schedule), 2) == 100.00

    for profile in PROFILE_WEIGHTS:
        split_plan = build_weekly_plan(weekly_eur=25.0, profile=profile, mode="split")
        assert split_plan.total_allocated_eur == 25.00
        assert round(sum(s.amount_eur for s in split_plan.allocations), 2) == 25.00

    # Prueba con importe no divisible para verificar ajuste de céntimos residuales
    odd_split = build_weekly_plan(weekly_eur=33.33, profile="equilibrado", mode="split")
    assert odd_split.total_allocated_eur == 33.33
    assert round(sum(s.amount_eur for s in odd_split.allocations), 2) == 33.33


def test_fee_shield_triggered_with_fixed_fee() -> None:
    """Con fixed_fee_eur=1.0 el Escudo Anti-Comisiones debe dispararse (> 1%)."""
    shielded_rot = build_weekly_plan(
        weekly_eur=25.0,
        profile="equilibrado",
        mode="rotation",
        fixed_fee_eur=1.0,
        pct_fee=0.002,
    )
    assert shielded_rot.fee_shield_triggered is True
    assert shielded_rot.effective_fee_pct > 1.0
    assert "rotación semanal" in shielded_rot.fee_shield_message.lower()

    shielded_split = build_weekly_plan(
        weekly_eur=25.0,
        profile="equilibrado",
        mode="split",
        fixed_fee_eur=1.0,
        pct_fee=0.002,
    )
    assert shielded_split.fee_shield_triggered is True
    assert shielded_split.total_fee_eur > shielded_rot.total_fee_eur

    clean_rot = build_weekly_plan(
        weekly_eur=25.0,
        profile="equilibrado",
        mode="rotation",
        fixed_fee_eur=0.0,
        pct_fee=0.002,
    )
    assert clean_rot.fee_shield_triggered is False
    assert clean_rot.effective_fee_pct == pytest.approx(0.2, abs=1e-4)


def test_project_dca_growth_weekly_compounding() -> None:
    """La proyección semanal de 25 EUR/sem debe crecer con interés compuesto positivo."""
    points = project_dca_growth(weekly_eur=25.0, annual_return_pct=7.2)
    assert [p.years for p in points] == [1, 3, 5, 10]

    for p in points:
        expected_contributed = round(25.0 * 52 * p.years, 2)
        assert p.contributed_eur == expected_contributed
        assert p.projected_eur > p.contributed_eur
        assert p.gain_eur == round(p.projected_eur - p.contributed_eur, 2)

    assert points[-1].contributed_eur == 13000.0
    assert points[-1].projected_eur > 18000.0


def test_fetch_market_snapshot_offline_five_classes_and_spread() -> None:
    """fetch_market_snapshot(live=False) debe devolver 5 clases y spread REIT vs Bono 10Y."""
    snapshot = asyncio.run(fetch_market_snapshot(live=False))
    assert isinstance(snapshot, MarketSnapshot)
    assert snapshot.live_requested is False

    classes = {q.asset_class for q in snapshot.quotes}
    assert classes == {"crypto", "equities", "forex", "bonds", "real_estate"}
    assert all(q.is_live is False for q in snapshot.quotes)
    assert [pt.maturity for pt in snapshot.yield_curve] == ["3M", "1Y", "2Y", "5Y", "10Y", "30Y"]

    assert 4.0 <= snapshot.reit_avg_yield_pct <= 5.8
    assert snapshot.bond_10y_yield_pct > 0.0
    assert snapshot.reit_vs_bond10y_spread_pct == round(
        snapshot.reit_avg_yield_pct - snapshot.bond_10y_yield_pct, 2
    )


def test_sqlite_quote_cache_and_yield_curve(tmp_path: Path) -> None:
    """La caché SQLite debe guardar/leer JSON y tolerar rutas inválidas sin fallar."""
    db_file = tmp_path / "nested" / "cache.db"
    cache = SQLiteQuoteCache(db_path=db_file, ttl_sec=60)
    cache.set("sample", {"price_eur": 25.0})
    assert cache.get("sample") == {"price_eur": 25.0}

    expired_cache = SQLiteQuoteCache(db_path=db_file, ttl_sec=0)
    assert expired_cache.get("sample") is None

    # Disco inaccesible: nunca debe lanzar excepción
    broken_cache = SQLiteQuoteCache(db_path=Path("/proc/nonexistent/cache.db"), ttl_sec=60)
    broken_cache.set("k", {"v": 1})
    assert broken_cache.get("k") is None

    curve = asyncio.run(BondsConnector(cache=cache).fetch_yield_curve(live=False))
    assert len(curve) == 6
