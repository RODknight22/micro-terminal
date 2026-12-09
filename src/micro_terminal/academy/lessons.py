"""Lecciones y glosario inmobiliario de la Academia Financiera de micro-terminal."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

AcademyCategory = Literal[
    "bienes_raices",
    "quant_quantum",
    "estrategia_capital",
    "ejecucion_herramientas",
]


class AcademyLesson(BaseModel):
    """Lección estructurada y sin humo orientada a inversores de 25 €/semana."""

    slug: str
    title: str
    category: AcademyCategory
    read_time_min: int = Field(gt=0)
    summary: str
    key_metrics: list[str] = Field(min_length=1)
    practical_25eur_rule: str


class RealEstateExplainer(BaseModel):
    """Explicación en español llano de una métrica inmobiliaria cotizada."""

    concept: str
    plain_spanish: str
    formula_hint: str
    good_threshold: str
    why_it_matters_for_25eur: str


class AcademyCatalog(BaseModel):
    """Catálogo completo de la Academia Financiera integrada."""

    lessons: list[AcademyLesson]
    real_estate_glossary: list[RealEstateExplainer]


_LESSONS: tuple[AcademyLesson, ...] = (
    AcademyLesson(
        slug="bienes-raices-25eur",
        title="Bienes Raíces desde 25 €: REITs y SOCIMIs sin entrada ni hipoteca",
        category="bienes_raices",
        read_time_min=6,
        summary=(
            "No necesitas 50.000 € de entrada ni lidiar con inquilinos o derramas para "
            "tener exposición al ladrillo productivo. Los REITs internacionales (como "
            "Realty Income `O` o ETFs como `IWDP.L`) y las SOCIMIs españolas (como "
            "Merlin Properties `MRL.MC` o Colonial `COL.MC`) son empresas dueñas de "
            "oficinas, naves logísticas, centros de datos y locales comerciales que "
            "cotizan en bolsa desde importes pequeños. Por ley fiscal suelen estar "
            "obligadas a repartir entre el 80 % y el 90 % de su beneficio recurrente "
            "en dividendos. Para analizarlas bien hay que ignorar el PER contable "
            "clásico y vigilar cuatro pilares: flujo de caja operativo real (FFO), "
            "descuento o prima sobre el valor de tasación neto (NAV), apalancamiento "
            "prudente (LTV) y cuánto extra pagan sobre el Bono soberano a 10 años."
        ),
        key_metrics=[
            "FFO / AFFO (flujo de caja inmobiliario real, no beneficio contable)",
            "Precio / NAV (descuento o prima frente al valor tasado menos deuda)",
            "LTV (Loan-to-Value) y porcentaje de deuda a tipo fijo",
            "Spread de dividendo frente al Bono 10Y (Bund / Tesoro)",
            "Tasa de ocupación y vencimiento medio de contratos (WAULT)",
        ],
        practical_25eur_rule=(
            "Si esta semana toca ladrillo en tu rotación de 25 €, prioriza un REIT/SOCIMI "
            "o ETF inmobiliario con comisiones <= 0,25 € (<= 1 %) y compra solo cuando "
            "su dividendo supere al Bono 10Y en al menos +1,50 % y su LTV sea inferior al 45 %."
        ),
    ),
    AcademyLesson(
        slug="quant-vs-quantum",
        title="Quant Finance vs Quantum Finance: estadística diaria frente a optimización QUBO",
        category="quant_quantum",
        read_time_min=7,
        summary=(
            "Conviene separar la ingeniería real del marketing. Quant Finance es "
            "matemática aplicada y disciplina repetible para eliminar impulsos: usar "
            "RSI y Z-Score para medir si un activo está estadísticamente barato frente "
            "a su media reciente, ratio de Sharpe para premiar rentabilidad por unidad "
            "de volatilidad, criterio fraccional de Kelly para dimensionar riesgo sin "
            "quebrar y simulaciones de Monte Carlo para estimar escenarios adversos. "
            "Quantum Finance, en cambio, no predice el futuro ni lee velas mágicas: "
            "formula la selección óptima de cartera con matriz de covarianzas y "
            "restricciones de presupuesto como un problema QUBO (Quadratic Unconstrained "
            "Binary Optimization) o Hamiltoniano de Ising de mínima energía, resoluble "
            "con algoritmos variacionales como QAOA o recocido cuántico (y simulado "
            "clásicamente cuando manejamos pocos activos)."
        ),
        key_metrics=[
            "RSI (14 días) y Z-Score sobre media móvil de 50/200 sesiones",
            "Ratio de Sharpe y Sortino (retorno ajustado a volatilidad / caída)",
            "Criterio de Kelly fraccional (0,25x–0,50x) para evitar sobreapuesta",
            "Simulación de Monte Carlo (percentiles P10, P50 y P90 de patrimonio)",
            "Formulación QUBO / Ising: minimizar riesgo + covarianza menos retorno esperado",
        ],
        practical_25eur_rule=(
            "Con 25 €/semana el Quant clásico (Z-Score negativo + filtro de comisiones) "
            "te da el 99 % del valor práctico hoy; usa el enfoque QUBO únicamente para "
            "entender correlaciones y evitar comprar dos activos que caen exactamente igual."
        ),
    ),
    AcademyLesson(
        slug="ruta-al-millon-realista",
        title="La ruta matemática al millón empezando con 25 €/semana (sin cuentos)",
        category="estrategia_capital",
        read_time_min=6,
        summary=(
            "Hagamos las cuentas sin autoengaños: aportar 25 € fijos cada semana "
            "(1.300 €/año) durante 25 años al 9 % anual compuesto genera alrededor de "
            "110.000–125.000 €. No te hace millonario por sí solo, pero cumple la "
            "función más difícil: construye el hábito automático, la tolerancia a las "
            "caídas y el 'motor' financiero antes de tener grandes ingresos. Llegar "
            "hacia cifras de seis o siete ceros exige activar tres palancas reales: "
            "(1) cero comisiones fijas + constancia innegociable cada semana; "
            "(2) Step-Up DCA, es decir, subir la aportación semanal cada año o con "
            "cada mejora salarial/profesional (de 25 € a 50 €, 100 €, 250 €...); y "
            "(3) arquitectura Barbell: 80 % en un núcleo global diversificado y de "
            "bajo coste, y 20 % en apuestas de asimetría controlada sin apalancamiento."
        ),
        key_metrics=[
            "25 €/sem x 25 años al 9 % ≈ 115k–125k € (base real, sin promesas falsas)",
            "Arrastre de comisiones (Fee Drag) <= 0,5 % sobre cada orden",
            "Step-Up DCA: incrementar aportación +15 % a +25 % anual con tus ingresos",
            "Estructura Barbell 80/20: núcleo indexado sólido + satélite asimétrico",
            "Apalancamiento = 0x para no ser expulsado del mercado en un -40 %",
        ],
        practical_25eur_rule=(
            "Blinda tus 25 €/semana como factura fija los lunes con <0,20 € de comisión "
            "y comprométete por escrito a destinar al menos el 50 % de cualquier subida "
            "de sueldo o ingreso extra a escalar tu Step-Up DCA."
        ),
    ),
    AcademyLesson(
        slug="tradingview-y-coinbase",
        title="Ejecución sin fugas: alertas en TradingView y órdenes Limit en Coinbase",
        category="ejecucion_herramientas",
        read_time_min=5,
        summary=(
            "La mayoría de pequeños inversores pierden dinero antes de empezar por "
            "impulsividad y malas pantallas de compra. TradingView no debe usarse "
            "para hacer day-trading nervioso en velas de 5 minutos, sino como radar "
            "pasivo: configura alertas gratuitas en gráficos diarios/semanales cuando "
            "el Z-Score baje de -1,0 o el RSI entre en sobreventa, y cierra la pestaña "
            "hasta que suene el aviso. En criptoactivos con tickets de 25 €, usar la "
            "pantalla estándar 'Coinbase Simple' cobra comisiones fijas mínimas más "
            "spread oculto cercanos a ~1,99 €–2,49 € por orden (~8–10 % perdido cada "
            "semana). Cambiar a Coinbase Advanced con órdenes Limit Post-Only reduce "
            "el coste a ~0,10 € por orden (maker fee 0,40 %), ahorrando unos ~98 €/año reales."
        ),
        key_metrics=[
            "Comisión Coinbase Simple (~1,99–2,49 €/orden) vs Advanced Limit (~0,10 €)",
            "Ahorro anual estimado en 52 semanas de 25 €: ~98,28 €/año recuperados",
            "Alertas pasivas TradingView: Z-Score <= -1,0 o RSI(14) < 35 en gráfico 1D",
            "Tipo de orden: Limit Post-Only ligeramente bajo el precio Ask actual",
        ],
        practical_25eur_rule=(
            "Nunca ejecutes una compra de 25 € a mercado en Coinbase Simple: activa el "
            "modo Advanced, pon una orden Limit Post-Only al mejor Bid y deja que "
            "TradingView te avise solo en días de descuento estadístico."
        ),
    ),
)


_REAL_ESTATE_GLOSSARY: tuple[RealEstateExplainer, ...] = (
    RealEstateExplainer(
        concept="REIT / SOCIMI",
        plain_spanish=(
            "Empresas inmobiliarias cotizadas (REIT en EE. UU./Europa, SOCIMI en España) "
            "que poseen edificios, naves o locales en alquiler y gozan de un régimen "
            "fiscal especial a cambio de repartir casi todo su beneficio recurrente en "
            "dividendos cada año."
        ),
        formula_hint="Regla legal típica: >= 80 % del beneficio de alquileres repartido como dividendo",
        good_threshold="Cartera diversificada (> 50 inmuebles), ocupación > 93 % y dividendo cubierto",
        why_it_matters_for_25eur=(
            "Te permite comprar fracciones de centros logísticos, oficinas prime o "
            "retail desde 25 € con liquidez diaria en bolsa y cobro periódico de rentas."
        ),
    ),
    RealEstateExplainer(
        concept="FFO (Funds From Operations)",
        plain_spanish=(
            "Es el dinero real que entra en caja por los alquileres tras pagar gastos e "
            "intereses. En inmuebles el PER tradicional engaña muchísimo porque la "
            "contabilidad obliga a restar grandes amortizaciones ficticias aunque los "
            "edificios bien mantenidos no pierdan valor."
        ),
        formula_hint="FFO = Beneficio Neto + Amortizaciones/Depreciación - Plusvalías por ventas",
        good_threshold="Precio / FFO entre 10x y 16x; Payout sobre AFFO <= 85 %",
        why_it_matters_for_25eur=(
            "Evita caer en trampas de dividendo: si una SOCIMI paga 1,00 € de dividendo "
            "pero solo genera 0,80 € de FFO por acción, acabará recortando el pago."
        ),
    ),
    RealEstateExplainer(
        concept="NAV (Net Asset Value)",
        plain_spanish=(
            "Valor neto de liquidación de los inmuebles: lo que valen hoy los edificios "
            "según tasadores independientes menos toda la deuda neta de la empresa. "
            "Permite saber si estás comprando ladrillo en bolsa con rebaja o con sobreprecio."
        ),
        formula_hint="NAV por acción = (Valor Tasado Inmuebles - Deuda Neta) / Acciones Totales",
        good_threshold="Descuento sobre NAV (Precio/NAV <= 0,85x) sin deterioro operativo grave",
        why_it_matters_for_25eur=(
            "Comprar con un 20–30 % de descuento sobre NAV con tus 25 € equivale a "
            "adquirir metros cuadrados tasados a 100 € pagando solo 70–80 €."
        ),
    ),
    RealEstateExplainer(
        concept="Spread Dividendo vs Bono 10Y",
        plain_spanish=(
            "La prima de rentabilidad extra que te ofrece un REIT frente a prestarle "
            "dinero sin riesgo de inquilinos al Estado a 10 años. Si un bono soberano "
            "paga 3,2 % y una SOCIMI paga 3,4 %, asumir riesgo inmobiliario apenas compensa."
        ),
        formula_hint="Spread = Rentabilidad por Dividendo REIT (%) - TIR Bono 10Y (%)",
        good_threshold="Spread >= +1,50 % (+150 puntos básicos) sobre el Bono 10Y local",
        why_it_matters_for_25eur=(
            "Te da una regla binaria sencilla para rotar tus 25 €: si el spread es "
            "estrecho, mejor aparcar en renta fija o renta variable global."
        ),
    ),
    RealEstateExplainer(
        concept="LTV (Loan-to-Value) y Tipos BCE",
        plain_spanish=(
            "Porcentaje del valor de los edificios que está financiado con deuda. "
            "Cuando el BCE sube tipos de interés, la deuda nueva se encarece y presiona "
            "a las inmobiliarias muy endeudadas; cuando los baja, suele actuar como viento "
            "de cola tanto para sus costes financieros como para sus tasaciones."
        ),
        formula_hint="LTV (%) = (Deuda Neta Total / Valor Bruto Tasado de Activos) x 100",
        good_threshold="LTV <= 40 %–45 %, deuda > 75 % a tipo fijo y cobertura de intereses >= 3,0x",
        why_it_matters_for_25eur=(
            "Con aportes pequeños no quieres sustos por ampliaciones de capital: un LTV "
            "bajo protege tu dividendo si los tipos del BCE tardan en bajar."
        ),
    ),
)


def list_lessons() -> list[AcademyLesson]:
    """Devuelve las 4 lecciones oficiales de la Academia Financiera."""
    return [lesson.model_copy(deep=True) for lesson in _LESSONS]


def get_real_estate_glossary() -> list[RealEstateExplainer]:
    """Devuelve el glosario de métricas inmobiliarias explicadas en español claro."""
    return [item.model_copy(deep=True) for item in _REAL_ESTATE_GLOSSARY]


def get_academy_catalog() -> AcademyCatalog:
    """Devuelve el catálogo unificado de lecciones y glosario inmobiliario."""
    return AcademyCatalog(
        lessons=list_lessons(),
        real_estate_glossary=get_real_estate_glossary(),
    )
