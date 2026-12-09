"""Motor de backtesting histórico y sintético para DCA Estándar vs Smart DCA (Z-Score).

Compara de forma justa (misma aportación semanal acumulada) dos estrategias:
1. DCA Estándar: compra fija semanal sin importar el régimen de precio.
2. Quant Z-Score DCA (Smart DCA): ajusta la ejecución usando el Z-Score móvil
   de 12 semanas, aparcando un 25 % en reserva monetaria remunerada (3,15 % TAE BCE)
   en euforia (`z >= +1.5`) y desplegando reserva en caídas (`z <= -1.0`).
"""

from __future__ import annotations

import math
import random
import statistics
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel

from micro_terminal.connectors.history import HistoricalCandlesConnector, SQLiteCandleStore

_BCE_ANNUAL_RATE: float = 0.0315
_RISK_FREE_ANNUAL_RATE: float = 0.02
_ZSCORE_WINDOW: int = 12


@dataclass(frozen=True)
class _AssetPreset:
    """Parámetros calibrados por activo para generación determinista de series semanales."""

    base_price_eur: float
    annual_return: float
    annual_vol: float
    cycle_amp: float
    cycle_period_weeks: float
    secondary_amp: float
    secondary_period_weeks: float


_ASSET_PRESETS: dict[str, _AssetPreset] = {
    "BTC/EUR": _AssetPreset(
        base_price_eur=28_500.0,
        annual_return=0.32,
        annual_vol=0.58,
        cycle_amp=0.22,
        cycle_period_weeks=42.0,
        secondary_amp=0.09,
        secondary_period_weeks=18.0,
    ),
    "VWCE.DE": _AssetPreset(
        base_price_eur=102.0,
        annual_return=0.085,
        annual_vol=0.15,
        cycle_amp=0.065,
        cycle_period_weeks=34.0,
        secondary_amp=0.025,
        secondary_period_weeks=15.0,
    ),
    "MRL.MC": _AssetPreset(
        base_price_eur=8.90,
        annual_return=0.075,
        annual_vol=0.23,
        cycle_amp=0.11,
        cycle_period_weeks=44.0,
        secondary_amp=0.04,
        secondary_period_weeks=19.0,
    ),
    "O": _AssetPreset(
        base_price_eur=52.50,
        annual_return=0.07,
        annual_vol=0.20,
        cycle_amp=0.095,
        cycle_period_weeks=38.0,
        secondary_amp=0.035,
        secondary_period_weeks=16.0,
    ),
}

_GENERIC_PRESET = _AssetPreset(
    base_price_eur=100.0,
    annual_return=0.09,
    annual_vol=0.22,
    cycle_amp=0.09,
    cycle_period_weeks=36.0,
    secondary_amp=0.035,
    secondary_period_weeks=16.0,
)


class StrategyMetrics(BaseModel):
    """Métricas de rendimiento y riesgo de una estrategia DCA."""

    strategy_id: str
    label: str
    weeks: int
    total_contributed_eur: float
    final_value_eur: float
    cash_reserve_eur: float
    total_return_pct: float
    cagr_pct: float
    max_drawdown_pct: float
    sharpe_ratio: float
    total_fees_eur: float


class BacktestPoint(BaseModel):
    """Instantánea semanal de la curva de capital y señal estadística."""

    week: int
    contributed_eur: float
    standard_value_eur: float
    quant_value_eur: float
    asset_price_eur: float
    zscore: float


class DcaBacktestComparison(BaseModel):
    """Comparativa completa entre DCA Estándar y Smart DCA basado en Z-Score."""

    asset: str
    weekly_eur: float
    weeks: int
    standard: StrategyMetrics
    quant_zscore: StrategyMetrics
    outperformance_eur: float
    drawdown_reduction_pct: float
    equity_curve: list[BacktestPoint]
    educational_takeaway: str
    price_source: str = "synthetic-gbm"
    is_live_history: bool = False


def generate_weekly_price_series(
    asset: str = "BTC/EUR",
    weeks: int = 156,
    seed: int = 42,
) -> list[float]:
    """Genera una serie semanal determinista y realista para un activo.

    Combina tendencia estocástica (GBM semanal reproducible mediante `seed`) con
    ondas cíclicas deterministas para producir regímenes reales de sobrecompra
    (`z >= 1.5`) y descuento estadístico (`z <= -1.0`).
    """
    if weeks <= 0:
        raise ValueError("weeks debe ser un entero positivo.")

    preset = _ASSET_PRESETS.get(asset.strip().upper(), _GENERIC_PRESET)
    rng = random.Random(seed)

    dt = 1.0 / 52.0
    drift = (preset.annual_return - 0.5 * preset.annual_vol * preset.annual_vol) * dt
    vol_sqrt_dt = preset.annual_vol * math.sqrt(dt)

    prices: list[float] = [round(preset.base_price_eur, 4)]
    stochastic_log = 0.0

    for week_idx in range(1, weeks):
        shock = vol_sqrt_dt * rng.gauss(0.0, 1.0)
        stochastic_log += drift + shock
        cycle_primary = preset.cycle_amp * math.sin(
            2.0 * math.pi * week_idx / preset.cycle_period_weeks
        )
        cycle_secondary = preset.secondary_amp * math.cos(
            2.0 * math.pi * week_idx / preset.secondary_period_weeks
        )
        price = preset.base_price_eur * math.exp(
            stochastic_log + cycle_primary + cycle_secondary
        )
        prices.append(round(max(price, 1e-4), 4))

    return prices


def _compute_zscore(prices: list[float], idx: int, window: int = _ZSCORE_WINDOW) -> float:
    """Calcula el Z-Score de la semana `idx` sobre la ventana móvil de hasta `window` semanas."""
    start = max(0, idx - window + 1)
    slice_prices = prices[start : idx + 1]
    if len(slice_prices) < 2:
        return 0.0
    mean_val = statistics.mean(slice_prices)
    std_val = statistics.stdev(slice_prices)
    if std_val <= 1e-12:
        return 0.0
    return (prices[idx] - mean_val) / std_val


def _compute_max_drawdown_pct(values: list[float]) -> float:
    """Calcula el máximo drawdown porcentual pico-a-valle sobre la curva semanal."""
    peak = 0.0
    max_dd = 0.0
    for val in values:
        if val > peak:
            peak = val
        if peak > 0.0:
            dd = (peak - val) / peak
            if dd > max_dd:
                max_dd = dd
    return round(max_dd * 100.0, 2)


def _compute_sharpe_ratio(values: list[float], weekly_eur: float) -> float:
    """Calcula el ratio de Sharpe anualizado sobre retornos semanales netos de aportaciones."""
    if len(values) < 3:
        return 0.0

    rf_weekly = _RISK_FREE_ANNUAL_RATE / 52.0
    excess_returns: list[float] = []
    for idx in range(1, len(values)):
        prev_val = values[idx - 1]
        if prev_val <= 0.0:
            continue
        net_weekly_return = (values[idx] - prev_val - weekly_eur) / prev_val
        excess_returns.append(net_weekly_return - rf_weekly)

    if len(excess_returns) < 2:
        return 0.0

    std_ret = statistics.stdev(excess_returns)
    if std_ret <= 1e-12:
        return 0.0
    mean_ret = statistics.mean(excess_returns)
    return round((mean_ret / std_ret) * math.sqrt(52.0), 3)


def _build_strategy_metrics(
    strategy_id: str,
    label: str,
    weeks: int,
    weekly_eur: float,
    values: list[float],
    cash_reserve: float,
    total_fees: float,
) -> StrategyMetrics:
    """Agrupa las métricas finales de una estrategia simulada."""
    total_contributed = round(weekly_eur * weeks, 2)
    final_value = round(values[-1], 2)
    total_return_pct = (
        round(((final_value / total_contributed) - 1.0) * 100.0, 2)
        if total_contributed > 0.0
        else 0.0
    )

    years = weeks / 52.0
    if total_contributed > 0.0 and final_value > 0.0 and years > 0.0:
        cagr_pct = round((((final_value / total_contributed) ** (1.0 / years)) - 1.0) * 100.0, 2)
    else:
        cagr_pct = -100.0

    return StrategyMetrics(
        strategy_id=strategy_id,
        label=label,
        weeks=weeks,
        total_contributed_eur=total_contributed,
        final_value_eur=final_value,
        cash_reserve_eur=round(cash_reserve, 2),
        total_return_pct=total_return_pct,
        cagr_pct=cagr_pct,
        max_drawdown_pct=_compute_max_drawdown_pct(values),
        sharpe_ratio=_compute_sharpe_ratio(values, weekly_eur),
        total_fees_eur=round(total_fees, 2),
    )


def _sample_equity_curve(points: list[BacktestPoint], max_points: int = 60) -> list[BacktestPoint]:
    """Devuelve todos los puntos si `len <= 260` o muestrea ~60 manteniendo primero y último."""
    total = len(points)
    if total <= 260 or total <= max_points:
        return points

    indices: list[int] = [0]
    step = (total - 1) / (max_points - 1)
    for slot in range(1, max_points - 1):
        idx = round(slot * step)
        if idx > indices[-1] and idx < total - 1:
            indices.append(idx)
    indices.append(total - 1)
    return [points[i] for i in indices]


def _validate_backtest_params(
    weekly_eur: float,
    weeks: int,
    fixed_fee_eur: float,
    pct_fee: float,
) -> None:
    if not math.isfinite(weekly_eur) or weekly_eur <= 0.0:
        raise ValueError("weekly_eur debe ser finito y mayor que 0.")
    if weeks <= 0:
        raise ValueError("weeks debe ser un entero positivo.")
    if not math.isfinite(fixed_fee_eur) or fixed_fee_eur < 0.0:
        raise ValueError("fixed_fee_eur debe ser finito y no negativo.")
    if not math.isfinite(pct_fee) or not 0.0 <= pct_fee < 1.0:
        raise ValueError("pct_fee debe ser finito y estar en [0.0, 1.0).")
    if fixed_fee_eur + weekly_eur * pct_fee >= weekly_eur:
        raise ValueError(
            "La comisión por operación (fixed_fee_eur + weekly_eur * pct_fee) "
            "debe ser estrictamente inferior a weekly_eur."
        )


def run_dca_backtest(
    asset: str = "BTC/EUR",
    weekly_eur: float = 25.0,
    weeks: int = 156,
    fixed_fee_eur: float = 0.0,
    pct_fee: float = 0.002,
    prices: list[float] | None = None,
    seed: int = 42,
    price_source: str = "synthetic-gbm",
    is_live_history: bool = False,
) -> DcaBacktestComparison:
    """Ejecuta un backtest comparativo entre DCA Estándar y Smart DCA (Z-Score + Reserva BCE).

    Ambas estrategias reciben exactamente la misma aportación semanal acumulada
    (`weekly_eur * weeks`), garantizando una comparación financieramente justa.
    """
    _validate_backtest_params(
        weekly_eur=weekly_eur,
        weeks=weeks,
        fixed_fee_eur=fixed_fee_eur,
        pct_fee=pct_fee,
    )

    if prices is not None:
        if len(prices) < weeks:
            raise ValueError(
                f"La lista prices debe tener al menos {weeks} precios (recibidos: {len(prices)})."
            )
        series = [float(p) for p in prices[:weeks]]
        if any((not math.isfinite(p)) or p <= 0.0 for p in series):
            raise ValueError("Todos los precios de la serie deben ser finitos y mayores que 0.")
    else:
        series = generate_weekly_price_series(asset=asset, weeks=weeks, seed=seed)

    weekly_bce_yield = _BCE_ANNUAL_RATE / 52.0

    std_units = 0.0
    std_fees = 0.0
    std_values: list[float] = []

    quant_units = 0.0
    quant_cash_reserve = 0.0
    quant_fees = 0.0
    quant_values: list[float] = []

    raw_points: list[BacktestPoint] = []
    discount_triggers = 0
    euphoria_triggers = 0

    for idx in range(weeks):
        price = series[idx]
        zscore = _compute_zscore(series, idx, window=_ZSCORE_WINDOW)

        # 1. DCA Estándar: invierte 100 % de weekly_eur cada semana
        std_fee = fixed_fee_eur + weekly_eur * pct_fee
        std_net_invest = weekly_eur - std_fee
        std_units += std_net_invest / price
        std_fees += std_fee
        std_value = std_units * price
        std_values.append(std_value)

        # 2. Quant Z-Score DCA (Smart DCA con reserva monetaria BCE 3,15 % TAE)
        quant_cash_reserve *= 1.0 + weekly_bce_yield

        if zscore <= -1.0:
            discount_triggers += 1
            extra_deploy = min(quant_cash_reserve, weekly_eur * 0.50)
            quant_cash_reserve -= extra_deploy
            quant_gross_invest = weekly_eur + extra_deploy
        elif zscore >= 1.5:
            euphoria_triggers += 1
            quant_gross_invest = weekly_eur * 0.75
            quant_cash_reserve += weekly_eur * 0.25
        else:
            quant_gross_invest = weekly_eur

        quant_fee = min(quant_gross_invest, fixed_fee_eur + quant_gross_invest * pct_fee)
        quant_net_invest = quant_gross_invest - quant_fee
        quant_units += quant_net_invest / price
        quant_fees += quant_fee
        quant_value = quant_units * price + quant_cash_reserve
        quant_values.append(quant_value)

        raw_points.append(
            BacktestPoint(
                week=idx + 1,
                contributed_eur=round(weekly_eur * (idx + 1), 2),
                standard_value_eur=round(std_value, 2),
                quant_value_eur=round(quant_value, 2),
                asset_price_eur=round(price, 4),
                zscore=round(zscore, 3),
            )
        )

    standard_metrics = _build_strategy_metrics(
        strategy_id="standard_dca",
        label="DCA Estándar",
        weeks=weeks,
        weekly_eur=weekly_eur,
        values=std_values,
        cash_reserve=0.0,
        total_fees=std_fees,
    )
    quant_metrics = _build_strategy_metrics(
        strategy_id="quant_zscore_dca",
        label="Smart DCA Z-Score (Reserva BCE 3,15 %)",
        weeks=weeks,
        weekly_eur=weekly_eur,
        values=quant_values,
        cash_reserve=quant_cash_reserve,
        total_fees=quant_fees,
    )

    outperformance_eur = round(
        quant_metrics.final_value_eur - standard_metrics.final_value_eur, 2
    )
    drawdown_reduction_pct = round(
        standard_metrics.max_drawdown_pct - quant_metrics.max_drawdown_pct, 2
    )

    dd_summary = (
        f"reduce el drawdown máximo en {drawdown_reduction_pct:.2f} puntos porcentuales"
        if drawdown_reduction_pct >= 0.0
        else f"sitúa el diferencial de drawdown máximo en {drawdown_reduction_pct:+.2f} puntos porcentuales"
    )

    educational_takeaway = (
        f"En {asset} ({weeks} semanas a {weekly_eur:.2f} €/sem, aportación total idéntica de "
        f"{standard_metrics.total_contributed_eur:,.2f} €), frenar ligeramente las compras en fases "
        f"de euforia (z >= +1.5, {euphoria_triggers} semanas aparcando el 25 % al 3,15 % TAE del BCE) "
        f"y desplegar esa reserva en descuentos estadísticos (z <= -1.0, {discount_triggers} semanas "
        f"con refuerzo de hasta +50 %) {dd_summary} y aprovecha la reversión a la media "
        f"sin hacer market timing agresivo (diferencia neta: {outperformance_eur:+.2f} €)."
    )

    return DcaBacktestComparison(
        asset=asset,
        weekly_eur=round(weekly_eur, 2),
        weeks=weeks,
        standard=standard_metrics,
        quant_zscore=quant_metrics,
        outperformance_eur=outperformance_eur,
        drawdown_reduction_pct=drawdown_reduction_pct,
        equity_curve=_sample_equity_curve(raw_points),
        educational_takeaway=educational_takeaway,
        price_source=price_source,
        is_live_history=is_live_history,
    )


async def run_dca_backtest_with_history(
    asset: str = "BTC/EUR",
    weekly_eur: float = 25.0,
    weeks: int = 156,
    fixed_fee_eur: float = 0.0,
    pct_fee: float = 0.002,
    live: bool = False,
    candles_db_path: Path | None = None,
    fx_rates: dict[str, float] | None = None,
) -> DcaBacktestComparison:
    """Ejecuta el backtest DCA usando velas semanales reales en EUR cuando `live=True`.

    Si `live=False` o la serie histórica tiene menos de 24 cierres válidos reales
    (o degrada a fallback sintético), delega limpiamente en el motor sintético GBM.
    """
    _validate_backtest_params(
        weekly_eur=weekly_eur,
        weeks=weeks,
        fixed_fee_eur=fixed_fee_eur,
        pct_fee=pct_fee,
    )

    if not live:
        return run_dca_backtest(
            asset=asset,
            weekly_eur=weekly_eur,
            weeks=weeks,
            fixed_fee_eur=fixed_fee_eur,
            pct_fee=pct_fee,
        )

    try:
        store = SQLiteCandleStore(candles_db_path) if candles_db_path else None
        connector = HistoricalCandlesConnector(store=store)
        series = await connector.fetch_series(
            symbol=asset,
            interval="1wk",
            limit=weeks,
            live=True,
            fx_rates=fx_rates,
        )
        closes = [float(p) for p in series.closes() if math.isfinite(p) and p > 0.0]
        if len(closes) >= 24 and (series.is_live or series.source == "sqlite-stale-cache"):
            effective_weeks = min(weeks, len(closes))
            return run_dca_backtest(
                asset=asset,
                weekly_eur=weekly_eur,
                weeks=effective_weeks,
                fixed_fee_eur=fixed_fee_eur,
                pct_fee=pct_fee,
                prices=closes[-effective_weeks:],
                price_source=series.source,
                is_live_history=series.is_live,
            )
    except Exception:
        pass

    return run_dca_backtest(
        asset=asset,
        weekly_eur=weekly_eur,
        weeks=weeks,
        fixed_fee_eur=fixed_fee_eur,
        pct_fee=pct_fee,
    )
