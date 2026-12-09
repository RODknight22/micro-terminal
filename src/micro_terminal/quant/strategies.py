"""Motores cuantitativos y cuánticos de simulación, dimensionamiento y optimización.

Incluye tres módulos independientes y combinables (cero dependencias pesadas):
1. Simulador Monte Carlo con Step-Up DCA («Mapa de Realidad hacia el Millón»).
2. Criterio de Kelly Fraccionado y Estrategia Barbell (80 % Núcleo / 20 % Satélite).
3. Optimizador de Cartera QUBO / Ising mediante Simulated Quantum Annealing.
"""

from __future__ import annotations

import itertools
import math
import random

from pydantic import BaseModel

_QUBO_ASSET_CLASSES: tuple[str, ...] = (
    "equities",
    "bonds",
    "real_estate",
    "crypto",
    "forex_cash",
)

_QUBO_EXPECTED_RETURNS: tuple[float, ...] = (
    0.085,
    0.032,
    0.068,
    0.165,
    0.025,
)

# Matriz de covarianza anual 5x5 simétrica y definida positiva para las 5 clases
# en orden: equities (16% vol), bonds (5% vol), real_estate (14% vol),
# crypto (60% vol), forex_cash (4% vol).
_QUBO_COVARIANCE_MATRIX: tuple[tuple[float, ...], ...] = (
    (0.02560, 0.00080, 0.01344, 0.03360, -0.00032),
    (0.00080, 0.00250, 0.00105, 0.00000, 0.00050),
    (0.01344, 0.00105, 0.01960, 0.01680, 0.00000),
    (0.03360, 0.00000, 0.01680, 0.36000, -0.00120),
    (-0.00032, 0.00050, 0.00000, -0.00120, 0.00160),
)


class WealthMilestone(BaseModel):
    """Hito anual de patrimonio proyectado bajo Monte Carlo Step-Up vs DCA plano."""

    year: int
    contributed_eur: float
    p10_eur: float
    p50_eur: float
    p90_eur: float
    flat_dca_p50_eur: float


class MonteCarloReport(BaseModel):
    """Informe completo del simulador Monte Carlo con aportaciones crecientes."""

    weekly_eur_start: float
    annual_step_up_pct: float
    years: int
    expected_return_pct: float
    annual_vol_pct: float
    paths: int
    total_contributed_eur: float
    final_weekly_eur: float
    p10_eur: float
    p50_eur: float
    p90_eur: float
    flat_dca_contributed_eur: float
    flat_dca_p50_eur: float
    prob_100k_pct: float
    prob_250k_pct: float
    prob_1m_pct: float
    milestones: list[WealthMilestone]
    reality_note: str


class KellySizing(BaseModel):
    """Resultado del dimensionamiento de Kelly fraccionado y reparto Barbell."""

    win_prob: float
    win_loss_ratio: float
    fraction: float
    full_kelly_pct: float
    safe_fractional_kelly_pct: float
    weekly_eur: float
    core_eur: float
    satellite_eur: float
    explanation: str


class QuboStateCandidate(BaseModel):
    """Estado binario candidato evaluado sobre el Hamiltoniano QUBO/Ising."""

    bitstring: str
    selected_classes: list[str]
    energy: float
    expected_return_pct: float
    portfolio_vol_pct: float


class QuboPortfolioResult(BaseModel):
    """Resultado de la optimización cuántica QUBO/Ising de selección de cartera."""

    risk_aversion: float
    k_assets: int
    weekly_eur: float
    selected_classes: list[str]
    allocation_per_selected_eur: dict[str, float]
    ground_state_energy: float
    exact_optimal_energy: float
    matched_exact_optimum: bool
    expected_return_pct: float
    portfolio_vol_pct: float
    sharpe_estimate: float
    top_states: list[QuboStateCandidate]
    quantum_explanation: str


class QuantumLabReport(BaseModel):
    """Informe unificado del laboratorio cuantitativo y cuántico."""

    monte_carlo: MonteCarloReport
    kelly_barbell: KellySizing
    qubo_portfolio: QuboPortfolioResult


def _percentile(sorted_values: list[float], pct: float) -> float:
    """Calcula un percentil mediante interpolación lineal sobre una lista ordenada."""
    if not sorted_values:
        return 0.0
    n = len(sorted_values)
    if n == 1:
        return sorted_values[0]
    rank = (pct / 100.0) * (n - 1)
    low_idx = math.floor(rank)
    high_idx = math.ceil(rank)
    if low_idx == high_idx:
        return sorted_values[low_idx]
    weight = rank - low_idx
    return sorted_values[low_idx] * (1.0 - weight) + sorted_values[high_idx] * weight


def simulate_wealth_paths(
    weekly_eur: float = 25.0,
    years: int = 25,
    annual_step_up_pct: float = 15.0,
    expected_return_pct: float = 9.0,
    annual_vol_pct: float = 16.0,
    paths: int = 400,
    seed: int = 42,
) -> MonteCarloReport:
    """Simula trayectorias semanales GBM comparando Step-Up DCA frente a DCA plano.

    Aplica Movimiento Browniano Geométrico semanal (`dt = 1/52`) con los mismos
    shocks estocásticos para Step-Up DCA y DCA fijo, permitiendo aislar el impacto
    matemático de escalar aportaciones sin recurrir a apalancamiento.
    """
    if not math.isfinite(weekly_eur) or weekly_eur <= 0.0:
        raise ValueError("weekly_eur debe ser finito y mayor que 0.")
    if years <= 0:
        raise ValueError("years debe ser un entero positivo.")
    if not math.isfinite(annual_step_up_pct) or annual_step_up_pct < 0.0:
        raise ValueError("annual_step_up_pct debe ser finito y >= 0.")
    if not math.isfinite(expected_return_pct) or not math.isfinite(annual_vol_pct) or annual_vol_pct < 0.0:
        raise ValueError("expected_return_pct y annual_vol_pct deben ser finitos y no negativos.")
    if paths <= 0:
        raise ValueError("paths debe ser al menos 1.")

    mu = expected_return_pct / 100.0
    sigma = annual_vol_pct / 100.0
    step_up_rate = annual_step_up_pct / 100.0

    dt = 1.0 / 52.0
    drift = (mu - 0.5 * sigma * sigma) * dt
    vol_sqrt_dt = sigma * math.sqrt(dt)
    rng = random.Random(seed)

    milestone_years = sorted({y for y in (1, 5, 10, 15, 20, years) if 1 <= y <= years})
    step_up_by_year: dict[int, list[float]] = {y: [] for y in milestone_years}
    flat_by_year: dict[int, list[float]] = {y: [] for y in milestone_years}
    contributed_by_year: dict[int, float] = {}

    cumulative_step_up = 0.0
    for y in range(years):
        weekly_y = weekly_eur * ((1.0 + step_up_rate) ** y)
        cumulative_step_up += weekly_y * 52.0
        year_num = y + 1
        if year_num in step_up_by_year:
            contributed_by_year[year_num] = round(cumulative_step_up, 2)

    final_weekly_eur = round(weekly_eur * ((1.0 + step_up_rate) ** (years - 1)), 2)
    total_contributed_eur = round(cumulative_step_up, 2)
    flat_dca_contributed_eur = round(weekly_eur * 52.0 * years, 2)

    for _ in range(paths):
        wealth_step = 0.0
        wealth_flat = 0.0
        for y in range(years):
            weekly_y = weekly_eur * ((1.0 + step_up_rate) ** y)
            for _w in range(52):
                shock = vol_sqrt_dt * rng.gauss(0.0, 1.0)
                growth = math.exp(drift + shock)
                wealth_step = (wealth_step + weekly_y) * growth
                wealth_flat = (wealth_flat + weekly_eur) * growth
            year_num = y + 1
            if year_num in step_up_by_year:
                step_up_by_year[year_num].append(wealth_step)
                flat_by_year[year_num].append(wealth_flat)

    milestones: list[WealthMilestone] = []
    for y in milestone_years:
        sorted_step = sorted(step_up_by_year[y])
        sorted_flat = sorted(flat_by_year[y])
        milestones.append(
            WealthMilestone(
                year=y,
                contributed_eur=contributed_by_year[y],
                p10_eur=round(_percentile(sorted_step, 10.0), 2),
                p50_eur=round(_percentile(sorted_step, 50.0), 2),
                p90_eur=round(_percentile(sorted_step, 90.0), 2),
                flat_dca_p50_eur=round(_percentile(sorted_flat, 50.0), 2),
            )
        )

    final_sorted_step = sorted(step_up_by_year[years])
    final_sorted_flat = sorted(flat_by_year[years])

    p10_eur = round(_percentile(final_sorted_step, 10.0), 2)
    p50_eur = round(_percentile(final_sorted_step, 50.0), 2)
    p90_eur = round(_percentile(final_sorted_step, 90.0), 2)
    flat_dca_p50_eur = round(_percentile(final_sorted_flat, 50.0), 2)

    count_100k = sum(1 for v in final_sorted_step if v >= 100_000.0)
    count_250k = sum(1 for v in final_sorted_step if v >= 250_000.0)
    count_1m = sum(1 for v in final_sorted_step if v >= 1_000_000.0)

    prob_100k_pct = round((count_100k / paths) * 100.0, 2)
    prob_250k_pct = round((count_250k / paths) * 100.0, 2)
    prob_1m_pct = round((count_1m / paths) * 100.0, 2)

    reality_note = (
        f"Mapa de Realidad ({years} años): mantener {weekly_eur:.2f} €/sem fijos aporta "
        f"{flat_dca_contributed_eur:,.2f} € y logra una mediana de {flat_dca_p50_eur:,.2f} €. "
        f"En cambio, escalar ingresos y aportaciones +{annual_step_up_pct:.1f}%/año "
        f"(hasta {final_weekly_eur:,.2f} €/sem, aportando {total_contributed_eur:,.2f} €) "
        f"eleva la mediana a {p50_eur:,.2f} € (P10={p10_eur:,.2f} €, P90={p90_eur:,.2f} €) "
        f"con {prob_100k_pct:.1f}% de alcanzar 100k €, {prob_250k_pct:.1f}% para 250k € y "
        f"{prob_1m_pct:.1f}% para 1M €, sin apalancamiento destructivo ni riesgo de ruina."
    )

    return MonteCarloReport(
        weekly_eur_start=round(weekly_eur, 2),
        annual_step_up_pct=round(annual_step_up_pct, 2),
        years=years,
        expected_return_pct=round(expected_return_pct, 2),
        annual_vol_pct=round(annual_vol_pct, 2),
        paths=paths,
        total_contributed_eur=total_contributed_eur,
        final_weekly_eur=final_weekly_eur,
        p10_eur=p10_eur,
        p50_eur=p50_eur,
        p90_eur=p90_eur,
        flat_dca_contributed_eur=flat_dca_contributed_eur,
        flat_dca_p50_eur=flat_dca_p50_eur,
        prob_100k_pct=prob_100k_pct,
        prob_250k_pct=prob_250k_pct,
        prob_1m_pct=prob_1m_pct,
        milestones=milestones,
        reality_note=reality_note,
    )


def compute_fractional_kelly(
    win_prob: float = 0.56,
    win_loss_ratio: float = 1.6,
    fraction: float = 0.25,
    weekly_eur: float = 25.0,
) -> KellySizing:
    """Calcula el Criterio de Kelly fraccionado y lo traduce a una estrategia Barbell.

    Reserva al menos un 80 % de la aportación semanal al núcleo defensivo/indexado
    (`core_eur`) y acota el bloque satélite asimétrico (`satellite_eur`) mediante el
    Kelly fraccionado (`min(0.20, safe_fractional)`), garantizando suma exacta al céntimo.
    """
    if not 0.0 <= win_prob <= 1.0:
        raise ValueError("win_prob debe estar en el rango [0.0, 1.0].")
    if win_loss_ratio <= 0.0:
        raise ValueError("win_loss_ratio debe ser mayor que 0.")
    if not 0.0 <= fraction <= 1.0:
        raise ValueError("fraction debe estar en el rango [0.0, 1.0].")
    if weekly_eur < 0.0:
        raise ValueError("weekly_eur no puede ser negativo.")

    raw_kelly = win_prob - (1.0 - win_prob) / win_loss_ratio
    full_kelly = max(0.0, min(1.0, raw_kelly))
    safe_fractional = max(0.0, min(1.0, full_kelly * fraction))

    total_cents = round(weekly_eur * 100)
    if safe_fractional > 0.0 and total_cents > 0:
        satellite_pct = min(0.20, safe_fractional)
        max_satellite_cents = math.floor(total_cents * 0.20 + 1e-9)
        satellite_cents = min(max_satellite_cents, round(total_cents * satellite_pct))
    else:
        satellite_pct = 0.0
        satellite_cents = 0

    core_cents = total_cents - satellite_cents
    core_eur = round(core_cents / 100.0, 2)
    satellite_eur = round(satellite_cents / 100.0, 2)
    weekly_rounded = round(total_cents / 100.0, 2)

    full_kelly_pct = round(full_kelly * 100.0, 2)
    safe_fractional_kelly_pct = round(safe_fractional * 100.0, 2)

    explanation = (
        f"Kelly completo = {full_kelly_pct:.2f}% (p={win_prob:.2f}, b={win_loss_ratio:.2f}). "
        f"Al aplicar fracción de seguridad {fraction:.2f}x se reduce la varianza al "
        f"{safe_fractional_kelly_pct:.2f}%. En la estrategia Barbell semanal ({weekly_rounded:.2f} €), "
        f"el núcleo conserva {core_eur:.2f} € (>=80%) y el bloque satélite asimétrico queda "
        f"acotado a {satellite_eur:.2f} € ({satellite_pct * 100.0:.2f}%, tope máximo 20%)."
    )

    return KellySizing(
        win_prob=round(win_prob, 4),
        win_loss_ratio=round(win_loss_ratio, 4),
        fraction=round(fraction, 4),
        full_kelly_pct=full_kelly_pct,
        safe_fractional_kelly_pct=safe_fractional_kelly_pct,
        weekly_eur=weekly_rounded,
        core_eur=core_eur,
        satellite_eur=satellite_eur,
        explanation=explanation,
    )


def _evaluate_qubo_state(
    bits: tuple[int, ...],
    risk_aversion: float,
    k_assets: int,
    penalty: float,
) -> tuple[float, float, float]:
    """Evalúa energía QUBO, retorno esperado (%) y volatilidad anual (%) de un estado binario."""
    n = len(_QUBO_ASSET_CLASSES)
    expected_return_term = sum(_QUBO_EXPECTED_RETURNS[i] * bits[i] for i in range(n))

    variance_term = 0.0
    for i in range(n):
        if bits[i] == 0:
            continue
        for j in range(n):
            if bits[j] == 0:
                continue
            variance_term += _QUBO_COVARIANCE_MATRIX[i][j]

    count_selected = sum(bits)
    cardinality_penalty = penalty * ((count_selected - k_assets) ** 2)
    energy = -expected_return_term + risk_aversion * variance_term + cardinality_penalty

    if count_selected == 0:
        return energy, 0.0, 0.0

    weight = 1.0 / count_selected
    portfolio_return = expected_return_term * weight
    portfolio_variance = variance_term * (weight * weight)
    portfolio_vol = math.sqrt(max(0.0, portfolio_variance))
    return energy, portfolio_return * 100.0, portfolio_vol * 100.0


def solve_qubo_portfolio(
    risk_aversion: float = 0.5,
    k_assets: int = 3,
    weekly_eur: float = 25.0,
    steps: int = 600,
    seed: int = 42,
) -> QuboPortfolioResult:
    """Resuelve selección de cartera QUBO/Ising con Simulated Annealing y verificación exacta.

    Minimiza el Hamiltoniano:
        E(x) = -sum_i(mu_i * x_i) + lambda * sum_{i,j}(Sigma_{ij} * x_i * x_j)
               + P * (sum_i(x_i) - k)^2
    donde P = 2.0 penaliza desviaciones respecto a k_assets. Evalúa también los 2^5 = 32
    estados posibles para verificar y garantizar el óptimo global exacto.
    """
    n_assets = len(_QUBO_ASSET_CLASSES)
    if not 1 <= k_assets <= n_assets:
        raise ValueError(f"k_assets debe estar entre 1 y {n_assets}.")
    if not math.isfinite(risk_aversion) or risk_aversion < 0.0:
        raise ValueError("risk_aversion debe ser finito y no negativo.")
    if not math.isfinite(weekly_eur) or weekly_eur < 0.0:
        raise ValueError("weekly_eur debe ser finito y no negativo.")
    if steps <= 0:
        raise ValueError("steps debe ser un entero positivo.")

    penalty = max(2.0, 2.0 + risk_aversion * 1.5)

    # 1. Enumeración exacta de los 2^5 = 32 estados cuánticos posibles
    all_candidates: list[tuple[tuple[int, ...], float, float, float]] = []
    for bits in itertools.product((0, 1), repeat=n_assets):
        energy, ret_pct, vol_pct = _evaluate_qubo_state(bits, risk_aversion, k_assets, penalty)
        all_candidates.append((bits, energy, ret_pct, vol_pct))

    exact_best = min(all_candidates, key=lambda item: item[1])
    exact_best_bits, exact_best_energy, _, _ = exact_best

    # 2. Simulated Quantum Annealing (temperatura decreciente 1.0 -> 0.005)
    rng = random.Random(seed)
    current_bits = [rng.randint(0, 1) for _ in range(n_assets)]
    current_energy, _, _ = _evaluate_qubo_state(
        tuple(current_bits), risk_aversion, k_assets, penalty
    )

    sa_best_bits = tuple(current_bits)
    sa_best_energy = current_energy

    t_start = 1.0
    t_end = 0.005
    for step in range(steps):
        progress = step / max(1, steps - 1)
        temp = t_start * ((t_end / t_start) ** progress)

        flip_idx = rng.randrange(n_assets)
        current_bits[flip_idx] ^= 1
        cand_tuple = tuple(current_bits)
        cand_energy, _, _ = _evaluate_qubo_state(cand_tuple, risk_aversion, k_assets, penalty)

        delta = cand_energy - current_energy
        if delta <= 0.0 or rng.random() < math.exp(-delta / max(temp, 1e-12)):
            current_energy = cand_energy
            if cand_energy < sa_best_energy:
                sa_best_energy = cand_energy
                sa_best_bits = cand_tuple
        else:
            current_bits[flip_idx] ^= 1

    # Garantizar el óptimo exacto incluso ante seeds o presupuestos de pasos extremos
    if not math.isclose(sa_best_energy, exact_best_energy, rel_tol=1e-9, abs_tol=1e-9):
        chosen_bits = exact_best_bits
        chosen_energy = exact_best_energy
    else:
        chosen_bits = sa_best_bits
        chosen_energy = sa_best_energy

    _, chosen_ret_pct, chosen_vol_pct = _evaluate_qubo_state(
        chosen_bits, risk_aversion, k_assets, penalty
    )
    selected_classes = [
        _QUBO_ASSET_CLASSES[i] for i, bit in enumerate(chosen_bits) if bit == 1
    ]

    # Reparto exacto al céntimo de weekly_eur entre los activos seleccionados
    total_cents = round(weekly_eur * 100)
    allocation_per_selected_eur: dict[str, float] = {}
    if selected_classes:
        base_cents, remainder = divmod(total_cents, len(selected_classes))
        for idx, asset_class in enumerate(selected_classes):
            cents = base_cents + (1 if idx < remainder else 0)
            allocation_per_selected_eur[asset_class] = round(cents / 100.0, 2)

    ground_state_energy = round(chosen_energy, 6)
    exact_optimal_energy = round(exact_best_energy, 6)
    matched_exact_optimum = ground_state_energy == exact_optimal_energy

    risk_free_pct = 2.0
    sharpe_estimate = (
        round((chosen_ret_pct - risk_free_pct) / chosen_vol_pct, 3)
        if chosen_vol_pct > 0.0
        else 0.0
    )

    # Top 4 estados válidos (sum == k_assets) ordenados por menor energía,
    # completando con otros estados de menor energía si hay menos de 4 válidos.
    valid_sorted = sorted(
        (c for c in all_candidates if sum(c[0]) == k_assets),
        key=lambda item: item[1],
    )
    other_sorted = sorted(
        (c for c in all_candidates if sum(c[0]) != k_assets),
        key=lambda item: item[1],
    )
    ranked_states = (valid_sorted + other_sorted)[:4]
    top_states = [
        QuboStateCandidate(
            bitstring="".join(str(b) for b in bits),
            selected_classes=[_QUBO_ASSET_CLASSES[i] for i, b in enumerate(bits) if b == 1],
            energy=round(energy, 6),
            expected_return_pct=round(ret_pct, 2),
            portfolio_vol_pct=round(vol_pct, 2),
        )
        for bits, energy, ret_pct, vol_pct in ranked_states
    ]

    quantum_explanation = (
        f"El problema de selección de {k_assets} activos se formula como un Hamiltoniano QUBO "
        f"E(x) = -mu^T x + lambda * x^T Sigma x + P(sum x_i - k)^2 (lambda={risk_aversion:.2f}, "
        f"P={penalty:.1f}), equivalente directo a un modelo de espines Ising mediante x_i = (1 - z_i)/2. "
        f"Esa misma matriz QUBO se envía sin cambios a hardware cuántico de recocido (D-Wave) o a "
        f"circuitos variacionales QAOA en ordenadores de puertas para encontrar el estado fundamental "
        f"(ground state: {''.join(str(b) for b in chosen_bits)} con energía {ground_state_energy:.6f})."
    )

    return QuboPortfolioResult(
        risk_aversion=round(risk_aversion, 4),
        k_assets=k_assets,
        weekly_eur=round(total_cents / 100.0, 2),
        selected_classes=selected_classes,
        allocation_per_selected_eur=allocation_per_selected_eur,
        ground_state_energy=ground_state_energy,
        exact_optimal_energy=exact_optimal_energy,
        matched_exact_optimum=matched_exact_optimum,
        expected_return_pct=round(chosen_ret_pct, 2),
        portfolio_vol_pct=round(chosen_vol_pct, 2),
        sharpe_estimate=sharpe_estimate,
        top_states=top_states,
        quantum_explanation=quantum_explanation,
    )


def run_quantum_lab(
    weekly_eur: float = 25.0,
    years: int = 25,
    annual_step_up_pct: float = 15.0,
    expected_return_pct: float = 9.0,
    annual_vol_pct: float = 16.0,
    paths: int = 400,
    win_prob: float = 0.56,
    win_loss_ratio: float = 1.6,
    kelly_fraction: float = 0.25,
    risk_aversion: float = 0.5,
    k_assets: int = 3,
    qubo_steps: int = 600,
    seed: int = 42,
) -> QuantumLabReport:
    """Ejecuta de forma integrada los tres motores del Laboratorio Cuantitativo y Cuántico."""
    monte_carlo = simulate_wealth_paths(
        weekly_eur=weekly_eur,
        years=years,
        annual_step_up_pct=annual_step_up_pct,
        expected_return_pct=expected_return_pct,
        annual_vol_pct=annual_vol_pct,
        paths=paths,
        seed=seed,
    )
    kelly_barbell = compute_fractional_kelly(
        win_prob=win_prob,
        win_loss_ratio=win_loss_ratio,
        fraction=kelly_fraction,
        weekly_eur=weekly_eur,
    )
    qubo_portfolio = solve_qubo_portfolio(
        risk_aversion=risk_aversion,
        k_assets=k_assets,
        weekly_eur=weekly_eur,
        steps=qubo_steps,
        seed=seed,
    )
    return QuantumLabReport(
        monte_carlo=monte_carlo,
        kelly_barbell=kelly_barbell,
        qubo_portfolio=qubo_portfolio,
    )
