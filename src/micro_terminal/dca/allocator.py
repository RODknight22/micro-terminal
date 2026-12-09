"""Motor DCA de 25 EUR/semana con rotación anti-comisiones e interés compuesto."""

from __future__ import annotations

from pydantic import BaseModel

ASSET_CLASSES: tuple[str, ...] = (
    "equities",
    "bonds",
    "real_estate",
    "crypto",
    "forex_cash",
)

PROFILE_WEIGHTS: dict[str, dict[str, float]] = {
    "conservador": {
        "equities": 0.30,
        "bonds": 0.45,
        "real_estate": 0.10,
        "crypto": 0.05,
        "forex_cash": 0.10,
    },
    "equilibrado": {
        "equities": 0.45,
        "bonds": 0.25,
        "real_estate": 0.15,
        "crypto": 0.10,
        "forex_cash": 0.05,
    },
    "crecimiento": {
        "equities": 0.55,
        "bonds": 0.05,
        "real_estate": 0.15,
        "crypto": 0.20,
        "forex_cash": 0.05,
    },
}

_INSTRUMENT_META: dict[str, tuple[str, str, str]] = {
    "equities": (
        "VWCE.DE",
        "Vanguard FTSE All-World UCITS ETF",
        "Motor principal de largo plazo diversificado globalmente en EUR",
    ),
    "bonds": (
        "XEON.DE",
        "Xtrackers II EUR Overnight Rate Swap ETF",
        "Reserva remunerada ligada al tipo BCE con liquidez y baja volatilidad",
    ),
    "real_estate": (
        "IWDP.L",
        "iShares Developed Markets Property Yield ETF",
        "Flujo de rentas inmobiliarias globales sin requerir entrada hipotecaria",
    ),
    "crypto": (
        "BTC/EUR",
        "Bitcoin (fraccionado EUR)",
        "Exposición asimétrica de crecimiento desde 1 EUR en fracciones",
    ),
    "forex_cash": (
        "EUR/USD",
        "Liquidez multicivisa EUR/USD",
        "Cobertura cambiaria y colchón de liquidez para oportunidades",
    ),
}


class AllocationSlice(BaseModel):
    """Partida de asignación semanal para una clase de activo."""

    asset_class: str
    ticker: str
    name: str
    amount_eur: float
    target_weight_pct: float
    estimated_fee_eur: float
    fee_pct: float
    rationale: str


class RotationWeek(BaseModel):
    """Entrada del calendario de rotación de 4 semanas."""

    week: int
    asset_class: str
    ticker: str
    amount_eur: float
    note: str


class GrowthPoint(BaseModel):
    """Proyección de capital acumulado con interés compuesto semanal."""

    years: int
    contributed_eur: float
    projected_eur: float
    gain_eur: float


class WeeklyPlan(BaseModel):
    """Plan semanal completo de micro-inversión DCA y escudo anti-comisiones."""

    weekly_eur: float
    profile: str
    mode: str
    allocations: list[AllocationSlice]
    total_allocated_eur: float
    total_fee_eur: float
    effective_fee_pct: float
    fee_shield_triggered: bool
    fee_shield_message: str
    four_week_schedule: list[RotationWeek]
    projections: list[GrowthPoint]


def _pick_most_underweight_class(
    holdings: dict[str, float],
    weights: dict[str, float],
) -> tuple[str, float, float]:
    """Devuelve (asset_class, peso_actual_pct, peso_objetivo_pct) de la más infraponderada."""
    total_holdings = sum(max(0.0, v) for v in holdings.values())

    def _score(asset_class: str) -> tuple[float, float, str]:
        target = weights[asset_class]
        current = (max(0.0, holdings.get(asset_class, 0.0)) / total_holdings) if total_holdings > 0 else 0.0
        deficit = target - current
        return (deficit, target, asset_class)

    chosen = max(weights.keys(), key=_score)
    current_pct = (
        (max(0.0, holdings.get(chosen, 0.0)) / total_holdings) * 100.0
        if total_holdings > 0
        else 0.0
    )
    target_pct = weights[chosen] * 100.0
    return chosen, round(current_pct, 1), round(target_pct, 1)


def _simulate_four_week_schedule(
    weekly_amount: float,
    holdings: dict[str, float],
    weights: dict[str, float],
) -> list[RotationWeek]:
    """Simula 4 semanas consecutivas de rotación 1-orden actualizando tenencias."""
    sim_holdings = {cls: max(0.0, float(holdings.get(cls, 0.0))) for cls in weights}
    schedule: list[RotationWeek] = []
    for week_num in range(1, 5):
        chosen, current_pct, target_pct = _pick_most_underweight_class(sim_holdings, weights)
        ticker, _, _ = _INSTRUMENT_META[chosen]
        schedule.append(
            RotationWeek(
                week=week_num,
                asset_class=chosen,
                ticker=ticker,
                amount_eur=weekly_amount,
                note=(
                    f"Peso actual {current_pct:.1f}% vs objetivo {target_pct:.1f}% "
                    f"(mayor déficit del perfil)"
                ),
            )
        )
        sim_holdings[chosen] = sim_holdings.get(chosen, 0.0) + weekly_amount
    return schedule


def project_dca_growth(
    weekly_eur: float = 25.0,
    years_list: list[int] | None = None,
    annual_return_pct: float = 7.2,
) -> list[GrowthPoint]:
    """Proyecta interés compuesto semanal (52 semanas/año) para distintos horizontes."""
    horizons = years_list if years_list is not None else [1, 3, 5, 10]
    weekly_rate = (1.0 + annual_return_pct / 100.0) ** (1.0 / 52.0) - 1.0

    points: list[GrowthPoint] = []
    for years in horizons:
        n_weeks = max(0, int(years) * 52)
        balance = 0.0
        for _ in range(n_weeks):
            balance = balance * (1.0 + weekly_rate) + weekly_eur

        contributed = round(weekly_eur * n_weeks, 2)
        projected = round(balance, 2)
        gain = round(projected - contributed, 2)
        points.append(
            GrowthPoint(
                years=int(years),
                contributed_eur=contributed,
                projected_eur=projected,
                gain_eur=gain,
            )
        )
    return points


def build_weekly_plan(
    weekly_eur: float = 25.0,
    profile: str = "equilibrado",
    mode: str = "rotation",
    current_holdings: dict[str, float] | None = None,
    fixed_fee_eur: float = 0.0,
    pct_fee: float = 0.002,
) -> WeeklyPlan:
    """Construye el plan DCA semanal en modo rotación (1 orden) o fraccionado (split)."""
    profile_key = profile.strip().lower()
    if profile_key not in PROFILE_WEIGHTS:
        raise ValueError(
            f"Perfil '{profile}' no soportado. Usa uno de: {', '.join(PROFILE_WEIGHTS)}."
        )

    mode_key = mode.strip().lower()
    if mode_key not in {"rotation", "split"}:
        raise ValueError(f"Modo '{mode}' no soportado. Usa 'rotation' o 'split'.")

    weekly_amount = round(float(weekly_eur), 2)
    if weekly_amount <= 0:
        raise ValueError("weekly_eur debe ser mayor que 0.")

    fixed_fee = max(0.0, float(fixed_fee_eur))
    variable_pct_fee = max(0.0, float(pct_fee))
    weights = PROFILE_WEIGHTS[profile_key]
    holdings = {
        cls: max(0.0, float((current_holdings or {}).get(cls, 0.0)))
        for cls in weights
    }

    four_week_schedule = _simulate_four_week_schedule(weekly_amount, holdings, weights)
    allocations: list[AllocationSlice] = []

    if mode_key == "rotation":
        chosen, current_pct, target_pct = _pick_most_underweight_class(holdings, weights)
        ticker, name, base_rationale = _INSTRUMENT_META[chosen]
        est_fee = round(fixed_fee + weekly_amount * variable_pct_fee, 4)
        fee_pct = round((est_fee / weekly_amount) * 100.0, 4)
        allocations.append(
            AllocationSlice(
                asset_class=chosen,
                ticker=ticker,
                name=name,
                amount_eur=weekly_amount,
                target_weight_pct=round(weights[chosen] * 100.0, 1),
                estimated_fee_eur=est_fee,
                fee_pct=fee_pct,
                rationale=(
                    f"Rotación 1-orden: {chosen} está en {current_pct:.1f}% frente a "
                    f"{target_pct:.1f}% objetivo. {base_rationale}."
                ),
            )
        )
    else:
        total_cents = int(round(weekly_amount * 100))
        cents_by_class = {
            cls: int(round(total_cents * weight)) for cls, weight in weights.items()
        }
        residual_cents = total_cents - sum(cents_by_class.values())
        if residual_cents != 0:
            largest_cls = max(
                weights,
                key=lambda cls: (cents_by_class[cls], weights[cls], cls),
            )
            cents_by_class[largest_cls] += residual_cents

        for cls, weight in weights.items():
            amount = round(cents_by_class[cls] / 100.0, 2)
            if amount <= 0:
                continue
            ticker, name, base_rationale = _INSTRUMENT_META[cls]
            est_fee = round(fixed_fee + amount * variable_pct_fee, 4)
            fee_pct = round((est_fee / amount) * 100.0, 4)
            allocations.append(
                AllocationSlice(
                    asset_class=cls,
                    ticker=ticker,
                    name=name,
                    amount_eur=amount,
                    target_weight_pct=round(weight * 100.0, 1),
                    estimated_fee_eur=est_fee,
                    fee_pct=fee_pct,
                    rationale=f"Reparto proporcional ({weight * 100:.0f}%). {base_rationale}.",
                )
            )

    total_allocated_eur = round(sum(s.amount_eur for s in allocations), 2)
    total_fee_eur = round(sum(s.estimated_fee_eur for s in allocations), 4)
    effective_fee_pct = (
        round((total_fee_eur / total_allocated_eur) * 100.0, 4)
        if total_allocated_eur > 0
        else 0.0
    )

    split_slice_over_1pct = mode_key == "split" and any(s.fee_pct > 1.0 for s in allocations)
    fee_shield_triggered = effective_fee_pct > 1.0 or split_slice_over_1pct

    if fee_shield_triggered:
        fee_shield_message = (
            f"Escudo Anti-Comisiones activado: las comisiones estimadas alcanzan el "
            f"{effective_fee_pct:.2f}% ({total_fee_eur:.2f} EUR). "
            "Se recomienda consolidar el aporte en 1 sola orden mediante rotación semanal "
            "o operar con un bróker de 0 EUR de comisión fija."
        )
    else:
        fee_shield_message = (
            f"Escudo Anti-Comisiones OK: impacto de comisiones del {effective_fee_pct:.2f}% "
            f"({total_fee_eur:.2f} EUR), por debajo del umbral máximo del 1.00%."
        )

    return WeeklyPlan(
        weekly_eur=weekly_amount,
        profile=profile_key,
        mode=mode_key,
        allocations=allocations,
        total_allocated_eur=total_allocated_eur,
        total_fee_eur=total_fee_eur,
        effective_fee_pct=effective_fee_pct,
        fee_shield_triggered=fee_shield_triggered,
        fee_shield_message=fee_shield_message,
        four_week_schedule=four_week_schedule,
        projections=project_dca_growth(weekly_eur=weekly_amount),
    )
