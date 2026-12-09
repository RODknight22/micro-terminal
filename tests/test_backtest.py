"""Pruebas unitarias del motor de backtesting DCA Estándar vs Smart DCA (Z-Score)."""

from __future__ import annotations

import math

import pytest

from micro_terminal.quant.backtest import (
    BacktestPoint,
    DcaBacktestComparison,
    StrategyMetrics,
    generate_weekly_price_series,
    run_dca_backtest,
)


@pytest.mark.parametrize("asset", ["BTC/EUR", "VWCE.DE", "MRL.MC"])
def test_backtest_reproducibility_and_equal_contributions(asset: str) -> None:
    """El generador y el backtest deben ser deterministas y aportar exactamente lo mismo."""
    series_a = generate_weekly_price_series(asset=asset, weeks=156, seed=42)
    series_b = generate_weekly_price_series(asset=asset, weeks=156, seed=42)
    assert len(series_a) == 156
    assert series_a == series_b
    assert all(p > 0.0 and math.isfinite(p) for p in series_a)

    res_a = run_dca_backtest(asset=asset, weekly_eur=25.0, weeks=156, seed=42)
    res_b = run_dca_backtest(asset=asset, weekly_eur=25.0, weeks=156, seed=42)

    assert isinstance(res_a, DcaBacktestComparison)
    assert isinstance(res_a.standard, StrategyMetrics)
    assert isinstance(res_a.quant_zscore, StrategyMetrics)
    assert res_a == res_b

    expected_contributed = round(25.0 * 156, 2)
    assert res_a.standard.total_contributed_eur == expected_contributed
    assert res_a.quant_zscore.total_contributed_eur == expected_contributed
    assert res_a.standard.cash_reserve_eur == 0.0
    assert res_a.quant_zscore.cash_reserve_eur >= 0.0

    # Debe generar zonas reales de sobrecompra (z >= 1.5) y descuento (z <= -1.0)
    zscores = [pt.zscore for pt in res_a.equity_curve]
    assert any(z >= 1.5 for z in zscores)
    assert any(z <= -1.0 for z in zscores)


def test_equity_curve_length_and_finite_metrics() -> None:
    """equity_curve debe tener la longitud esperada y todas las métricas deben ser finitas."""
    res = run_dca_backtest(asset="BTC/EUR", weekly_eur=25.0, weeks=156, seed=42)
    assert len(res.equity_curve) == 156
    assert all(isinstance(pt, BacktestPoint) for pt in res.equity_curve)
    assert res.equity_curve[0].week == 1
    assert res.equity_curve[-1].week == 156
    assert res.equity_curve[-1].contributed_eur == res.standard.total_contributed_eur
    assert res.equity_curve[-1].standard_value_eur == pytest.approx(
        res.standard.final_value_eur, abs=0.05
    )
    assert res.equity_curve[-1].quant_value_eur == pytest.approx(
        res.quant_zscore.final_value_eur, abs=0.05
    )

    for metrics in (res.standard, res.quant_zscore):
        assert metrics.max_drawdown_pct >= 0.0
        for value in (
            metrics.total_contributed_eur,
            metrics.final_value_eur,
            metrics.cash_reserve_eur,
            metrics.total_return_pct,
            metrics.cagr_pct,
            metrics.max_drawdown_pct,
            metrics.sharpe_ratio,
            metrics.total_fees_eur,
        ):
            assert math.isfinite(value)

    assert res.outperformance_eur == pytest.approx(
        round(res.quant_zscore.final_value_eur - res.standard.final_value_eur, 2),
        abs=1e-6,
    )
    assert res.drawdown_reduction_pct == pytest.approx(
        round(res.standard.max_drawdown_pct - res.quant_zscore.max_drawdown_pct, 2),
        abs=1e-6,
    )
    assert "z >= +1.5" in res.educational_takeaway
    assert "z <= -1.0" in res.educational_takeaway

    # Series largas (> 260 semanas) se muestrean manteniendo semana 1 y última semana
    long_res = run_dca_backtest(asset="O", weekly_eur=25.0, weeks=320, seed=42)
    assert len(long_res.equity_curve) <= 60
    assert long_res.equity_curve[0].week == 1
    assert long_res.equity_curve[-1].week == 320


def test_fixed_fee_reduces_final_value() -> None:
    """Una comisión fija de 1,00 €/operación debe reducir el patrimonio final frente a 0,00 €."""
    no_fixed = run_dca_backtest(
        asset="VWCE.DE",
        weekly_eur=25.0,
        weeks=156,
        fixed_fee_eur=0.0,
        pct_fee=0.002,
        seed=42,
    )
    with_fixed = run_dca_backtest(
        asset="VWCE.DE",
        weekly_eur=25.0,
        weeks=156,
        fixed_fee_eur=1.0,
        pct_fee=0.002,
        seed=42,
    )

    assert with_fixed.standard.total_fees_eur > no_fixed.standard.total_fees_eur
    assert with_fixed.quant_zscore.total_fees_eur > no_fixed.quant_zscore.total_fees_eur
    assert with_fixed.standard.final_value_eur < no_fixed.standard.final_value_eur
    assert with_fixed.quant_zscore.final_value_eur < no_fixed.quant_zscore.final_value_eur
    assert with_fixed.standard.total_fees_eur == pytest.approx(
        round(156 * (1.0 + 25.0 * 0.002), 2), abs=0.01
    )


def test_custom_deterministic_prices_behavior() -> None:
    """Con precios personalizados con euforia y caída, Smart DCA acumula reserva y despliega."""
    # Meseta base -> pico de euforia (z >= 1.5) -> caída fuerte (z <= -1.0) -> recuperación
    custom_prices = [
        100.0,
        100.0,
        100.0,
        100.0,
        100.0,
        100.0,
        100.0,
        100.0,
        100.0,
        100.0,
        140.0,
        145.0,
        75.0,
        70.0,
        115.0,
        120.0,
    ]
    res = run_dca_backtest(
        asset="CUSTOM",
        weekly_eur=25.0,
        weeks=len(custom_prices),
        fixed_fee_eur=0.0,
        pct_fee=0.0,
        prices=custom_prices,
    )

    assert res.weeks == len(custom_prices)
    assert len(res.equity_curve) == len(custom_prices)
    assert res.standard.total_contributed_eur == 400.0
    assert res.quant_zscore.total_contributed_eur == 400.0
    assert res.standard.total_fees_eur == 0.0
    assert res.quant_zscore.total_fees_eur == 0.0
    assert any(pt.zscore >= 1.5 for pt in res.equity_curve)
    assert any(pt.zscore <= -1.0 for pt in res.equity_curve)
    # Al comprar menos en la euforia (140-145) y desplegar reserva en la caída (70-75),
    # Smart DCA supera al DCA estándar en la recuperación a 120.
    assert res.quant_zscore.final_value_eur > res.standard.final_value_eur
    assert res.outperformance_eur > 0.0
    assert res.drawdown_reduction_pct > 0.0


def test_backtest_validation_errors() -> None:
    """Parámetros inválidos (comisiones excesivas o serie insuficiente) deben lanzar ValueError."""
    with pytest.raises(ValueError):
        run_dca_backtest(weekly_eur=25.0, fixed_fee_eur=25.0, pct_fee=0.0)

    with pytest.raises(ValueError):
        run_dca_backtest(prices=[100.0, 102.0], weeks=10)

    with pytest.raises(ValueError):
        run_dca_backtest(prices=[100.0, 0.0, 105.0], weeks=3)
