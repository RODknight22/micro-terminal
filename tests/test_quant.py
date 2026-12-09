"""Pruebas unitarias del laboratorio cuantitativo y cuántico (Monte Carlo, Kelly, QUBO)."""

from __future__ import annotations

import pytest

from micro_terminal.quant import (
    KellySizing,
    MonteCarloReport,
    QuantumLabReport,
    QuboPortfolioResult,
    compute_fractional_kelly,
    run_quantum_lab,
    simulate_wealth_paths,
    solve_qubo_portfolio,
)


def test_monte_carlo_reproducibility_and_step_up_advantage() -> None:
    """Monte Carlo debe ser reproducible, respetar percentiles y superar al DCA plano."""
    report_a = simulate_wealth_paths(
        weekly_eur=25.0,
        years=25,
        annual_step_up_pct=15.0,
        expected_return_pct=9.0,
        annual_vol_pct=16.0,
        paths=400,
        seed=42,
    )
    report_b = simulate_wealth_paths(
        weekly_eur=25.0,
        years=25,
        annual_step_up_pct=15.0,
        expected_return_pct=9.0,
        annual_vol_pct=16.0,
        paths=400,
        seed=42,
    )

    assert isinstance(report_a, MonteCarloReport)
    assert report_a == report_b
    assert report_a.p90_eur > report_a.p50_eur > report_a.p10_eur > 0.0
    assert report_a.p50_eur > report_a.flat_dca_p50_eur
    assert report_a.total_contributed_eur > report_a.flat_dca_contributed_eur
    assert 0.0 <= report_a.prob_1m_pct <= report_a.prob_250k_pct <= report_a.prob_100k_pct <= 100.0

    milestone_years = [m.year for m in report_a.milestones]
    assert milestone_years == [1, 5, 10, 15, 20, 25]
    assert report_a.milestones[-1].p50_eur == report_a.p50_eur
    assert "25.00" in report_a.reality_note


def test_fractional_kelly_bounds_and_barbell_split() -> None:
    """Kelly fraccionado debe mantenerse en [0, 100] y respetar el núcleo >= 80%."""
    kelly = compute_fractional_kelly(
        win_prob=0.56,
        win_loss_ratio=1.6,
        fraction=0.25,
        weekly_eur=25.0,
    )
    assert isinstance(kelly, KellySizing)
    assert 0.0 <= kelly.full_kelly_pct <= 100.0
    assert 0.0 <= kelly.safe_fractional_kelly_pct <= 100.0
    assert round(kelly.core_eur + kelly.satellite_eur, 2) == 25.00
    assert kelly.core_eur >= 20.00
    assert kelly.satellite_eur <= 5.00

    # Ventaja muy alta: el bloque satélite sigue acotado al 20% máximo (Barbell 80/20)
    capped = compute_fractional_kelly(
        win_prob=0.80,
        win_loss_ratio=2.5,
        fraction=0.50,
        weekly_eur=33.33,
    )
    assert round(capped.core_eur + capped.satellite_eur, 2) == 33.33
    assert capped.satellite_eur <= round(33.33 * 0.20, 2)
    assert capped.core_eur >= round(33.33 * 0.80, 2)

    # Sin esperanza positiva: Kelly = 0 y 100% al núcleo
    no_edge = compute_fractional_kelly(
        win_prob=0.35,
        win_loss_ratio=1.0,
        fraction=0.25,
        weekly_eur=25.0,
    )
    assert no_edge.full_kelly_pct == 0.0
    assert no_edge.safe_fractional_kelly_pct == 0.0
    assert no_edge.satellite_eur == 0.0
    assert no_edge.core_eur == 25.00


def test_qubo_portfolio_matches_exact_optimum_and_budget() -> None:
    """El optimizador QUBO debe hallar el óptimo exacto y repartir weekly_eur al céntimo."""
    res = solve_qubo_portfolio(
        risk_aversion=0.5,
        k_assets=3,
        weekly_eur=25.0,
        steps=600,
        seed=42,
    )
    assert isinstance(res, QuboPortfolioResult)
    assert res.matched_exact_optimum is True
    assert res.ground_state_energy == res.exact_optimal_energy
    assert len(res.selected_classes) == 3
    assert set(res.allocation_per_selected_eur.keys()) == set(res.selected_classes)
    assert round(sum(res.allocation_per_selected_eur.values()), 2) == 25.00
    assert len(res.top_states) == 4
    assert res.top_states[0].energy == pytest.approx(res.exact_optimal_energy, abs=1e-6)
    assert "QAOA" in res.quantum_explanation or "D-Wave" in res.quantum_explanation

    # Verificación con k_assets=2 y presupuesto no divisible
    res_two = solve_qubo_portfolio(
        risk_aversion=0.1,
        k_assets=2,
        weekly_eur=33.33,
        steps=600,
        seed=7,
    )
    assert res_two.matched_exact_optimum is True
    assert res_two.ground_state_energy == res_two.exact_optimal_energy
    assert len(res_two.selected_classes) == 2
    assert round(sum(res_two.allocation_per_selected_eur.values()), 2) == 33.33


def test_run_quantum_lab_integrates_all_engines() -> None:
    """run_quantum_lab debe devolver un QuantumLabReport coherente con los 3 motores."""
    report = run_quantum_lab(weekly_eur=25.0, years=10, paths=100, seed=42)
    assert isinstance(report, QuantumLabReport)
    assert [m.year for m in report.monte_carlo.milestones] == [1, 5, 10]
    assert round(report.kelly_barbell.core_eur + report.kelly_barbell.satellite_eur, 2) == 25.00
    assert report.qubo_portfolio.matched_exact_optimum is True
    assert round(sum(report.qubo_portfolio.allocation_per_selected_eur.values()), 2) == 25.00
