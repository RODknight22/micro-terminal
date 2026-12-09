"""Enjambre de 6 micro-agentes financieros para micro-inversión de 25 EUR/semana."""

from __future__ import annotations

import asyncio
import math
from typing import Any, ClassVar, Literal

from pydantic import BaseModel, Field

from micro_terminal.agents.provider import MicroModelProvider
from micro_terminal.config import Settings

Stance = Literal["ACUMULAR", "NEUTRAL", "CAUTELA"]
_VALID_STANCES: tuple[str, ...] = ("ACUMULAR", "NEUTRAL", "CAUTELA")


class AgentSignal(BaseModel):
    """Señal compacta emitida por un micro-agente vertical."""

    agent_id: str
    asset_class: str
    model_used: str
    stance: Stance
    score: int = Field(ge=-100, le=100)
    headline: str
    rationale: str
    top_pick: str
    estimated_tokens: int = Field(default=0, ge=0)


class SwarmBriefing(BaseModel):
    """Resumen consolidado del enjambre de 6 micro-agentes."""

    provider_mode: str
    weekly_budget_eur: float
    signals: list[AgentSignal]
    recommended_action: str
    risk_note: str
    total_estimated_tokens: int = Field(default=0, ge=0)


class ChiefDecision(BaseModel):
    """Decisión sintetizada por el agente coordinador de 25 EUR."""

    recommended_action: str
    risk_note: str
    model_used: str = "quant-fallback"
    estimated_tokens: int = Field(default=0, ge=0)


def _get_field(obj: Any, name: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _to_float(value: Any, default: float | None = None) -> float | None:
    if value is None or isinstance(value, bool):
        return default
    try:
        numeric = float(value)
        if not math.isfinite(numeric):
            return default
        return numeric
    except (TypeError, ValueError, OverflowError):
        return default


def _quote_symbol(quote: Any) -> str:
    return str(_get_field(quote, "symbol") or _get_field(quote, "ticker") or "").strip()


def _quote_price(quote: Any) -> float | None:
    for key in ("price_eur", "price", "rate", "value", "last"):
        val = _to_float(_get_field(quote, key))
        if val is not None:
            return val
    return None


def _quote_change_pct(quote: Any) -> float | None:
    for key in ("change_24h_pct", "change_pct", "change_1d_pct", "delta_pct"):
        val = _to_float(_get_field(quote, key))
        if val is not None:
            return val
    return None


def _quote_yield_pct(quote: Any) -> float | None:
    for key in ("dividend_yield_pct", "yield_pct", "annual_yield_pct", "coupon_pct"):
        val = _to_float(_get_field(quote, key))
        if val is not None:
            return val
    return None


def _extract_quotes_for_class(snapshot: Any, asset_class: str) -> list[Any]:
    """Extrae cotizaciones de una clase desde un MarketSnapshot o dict compatible."""
    collected: list[Any] = []
    seen_symbols: set[str] = set()

    def _add_item(item: Any) -> None:
        if item is None:
            return
        sym = _quote_symbol(item).upper()
        if sym and sym in seen_symbols:
            return
        if sym:
            seen_symbols.add(sym)
        collected.append(item)

    direct = _get_field(snapshot, asset_class)
    if isinstance(direct, dict):
        for val in direct.values():
            _add_item(val)
    elif isinstance(direct, (list, tuple)):
        for item in direct:
            _add_item(item)

    raw_quotes = _get_field(snapshot, "quotes")
    items: list[Any] = []
    if isinstance(raw_quotes, dict):
        items = list(raw_quotes.values())
    elif isinstance(raw_quotes, (list, tuple)):
        items = list(raw_quotes)

    for item in items:
        item_cls = str(_get_field(item, "asset_class") or "").strip().lower()
        if item_cls == asset_class.lower():
            _add_item(item)

    return collected


def _find_quote(quotes: list[Any], *symbols: str) -> Any | None:
    targets = {sym.upper() for sym in symbols}
    for quote in quotes:
        if _quote_symbol(quote).upper() in targets:
            return quote
    return None


def _format_quotes_compact(quotes: list[Any], limit: int = 4) -> str:
    if not quotes:
        return "sin cotizaciones en vivo"
    parts: list[str] = []
    for quote in quotes[:limit]:
        sym = _quote_symbol(quote) or "N/A"
        price = _quote_price(quote)
        chg = _quote_change_pct(quote)
        yld = _quote_yield_pct(quote)
        piece = f"{sym}={price:.2f}" if price is not None else sym
        if chg is not None:
            piece += f"({chg:+.1f}%)"
        if yld is not None:
            piece += f"[yld:{yld:.2f}%]"
        parts.append(piece)
    return "; ".join(parts)


def _clamp_score(value: Any, fallback: int) -> int:
    try:
        numeric = float(value)
        if not math.isfinite(numeric):
            return fallback
        parsed = int(round(numeric))
    except (TypeError, ValueError, OverflowError):
        return fallback
    return max(-100, min(100, parsed))


def _normalize_stance(value: Any, fallback: Stance) -> Stance:
    if isinstance(value, str):
        candidate = value.strip().upper()
        if candidate in _VALID_STANCES:
            return candidate  # type: ignore[return-value]
    return fallback


class BaseMarketAgent:
    """Clase base compacta para los 5 micro-agentes verticales por clase de activo."""

    agent_id: ClassVar[str] = "base_agent"
    asset_class: ClassVar[str] = "generic"
    system_prompt: ClassVar[str] = (
        "Eres un micro-analista financiero para cartera DCA de 25 EUR/semana. "
        "Responde SOLO JSON válido con claves: "
        '{"stance":"ACUMULAR|NEUTRAL|CAUTELA","score":-100..100,'
        '"headline":"<=80 chars","rationale":"<=160 chars","top_pick":"ticker"}.'
    )

    def build_user_prompt(self, snapshot: Any) -> str:
        quotes = _extract_quotes_for_class(snapshot, self.asset_class)
        return f"Clase={self.asset_class} | Datos: {_format_quotes_compact(quotes)}"

    def build_fallback(self, snapshot: Any) -> dict[str, Any]:
        raise NotImplementedError

    async def analyze(self, snapshot: Any, provider: MicroModelProvider) -> AgentSignal:
        user_prompt = self.build_user_prompt(snapshot)
        fallback = self.build_fallback(snapshot)
        result = await provider.generate_json(self.system_prompt, user_prompt, fallback)
        payload = result.parsed_json if isinstance(result.parsed_json, dict) else fallback

        fallback_stance: Stance = fallback["stance"]
        fallback_score = int(fallback["score"])
        stance = _normalize_stance(payload.get("stance"), fallback_stance)
        score = _clamp_score(payload.get("score"), fallback_score)

        headline = str(payload.get("headline") or fallback["headline"]).strip()[:140]
        rationale = str(payload.get("rationale") or fallback["rationale"]).strip()[:280]
        top_pick = str(payload.get("top_pick") or fallback["top_pick"]).strip()[:40]

        return AgentSignal(
            agent_id=self.agent_id,
            asset_class=self.asset_class,
            model_used=result.model_used,
            stance=stance,
            score=score,
            headline=headline,
            rationale=rationale,
            top_pick=top_pick,
            estimated_tokens=result.estimated_tokens,
        )


class CryptoScoutAgent(BaseMarketAgent):
    """Evalúa caídas/subidas 24h en BTC/ETH/SOL para compras DCA fraccionadas."""

    agent_id: ClassVar[str] = "crypto_scout"
    asset_class: ClassVar[str] = "crypto"
    system_prompt: ClassVar[str] = (
        "Eres CryptoScoutAgent (DCA 25 EUR/sem). Evalúa variación 24h en BTC/ETH/SOL "
        "para evitar FOMO y aprovechar retrocesos. Responde SOLO JSON: "
        '{"stance":"ACUMULAR|NEUTRAL|CAUTELA","score":-100..100,'
        '"headline":"...","rationale":"...","top_pick":"BTC/EUR|ETH/EUR|SOL/EUR"}.'
    )

    @staticmethod
    def _extract_fear_greed(snapshot: Any) -> tuple[int, str, float] | None:
        fg = _get_field(snapshot, "fear_greed")
        if fg is None:
            return None
        fg_val = _to_float(_get_field(fg, "value"))
        if fg_val is None:
            return None

        fg_int = max(0, min(100, int(fg_val)))
        fg_cls = str(_get_field(fg, "classification_es", "") or "").strip()
        fg_mult = _to_float(_get_field(fg, "dca_multiplier"))

        if not fg_cls or fg_mult is None:
            if fg_int <= 24:
                default_cls, default_mult = "Miedo Extremo", 1.25
            elif fg_int <= 44:
                default_cls, default_mult = "Miedo", 1.10
            elif fg_int <= 55:
                default_cls, default_mult = "Neutral", 1.00
            elif fg_int <= 74:
                default_cls, default_mult = "Codicia", 0.90
            else:
                default_cls, default_mult = "Codicia Extrema", 0.75
            if not fg_cls:
                fg_cls = default_cls
            if fg_mult is None:
                fg_mult = default_mult

        return fg_int, fg_cls, fg_mult

    def build_user_prompt(self, snapshot: Any) -> str:
        base_prompt = super().build_user_prompt(snapshot)
        fg_data = self._extract_fear_greed(snapshot)
        if fg_data is None:
            return base_prompt
        fg_int, fg_cls, fg_mult = fg_data
        return f"{base_prompt} | F&G={fg_int}/100 ({fg_cls}, {fg_mult:.2f}x)"

    def build_fallback(self, snapshot: Any) -> dict[str, Any]:
        quotes = _extract_quotes_for_class(snapshot, self.asset_class)
        btc = _find_quote(quotes, "BTC/EUR", "BTC-EUR", "BTC") or (quotes[0] if quotes else None)
        top_pick = _quote_symbol(btc) if btc else "BTC/EUR"
        if not top_pick:
            top_pick = "BTC/EUR"

        changes = [c for c in (_quote_change_pct(q) for q in quotes) if c is not None]
        primary_chg = _quote_change_pct(btc) if btc is not None else None
        ref_chg = primary_chg if primary_chg is not None else (
            sum(changes) / len(changes) if changes else 0.0
        )
        price = _quote_price(btc)
        price_txt = f" ({price:,.0f} EUR)" if price is not None else ""

        if ref_chg <= -2.5:
            base_stance: Stance = "ACUMULAR"
            base_score = min(85, int(round(45 + abs(ref_chg) * 4)))
            base_headline = f"Descuento 24h en {top_pick} ({ref_chg:+.1f}%)"
            base_rationale = (
                f"{top_pick}{price_txt} corrige {ref_chg:+.1f}% en 24h; "
                "ventana favorable para DCA sin apalancamiento."
            )
        elif ref_chg <= -0.5:
            base_stance = "ACUMULAR"
            base_score = 30
            base_headline = f"Retroceso moderado en {top_pick} ({ref_chg:+.1f}%)"
            base_rationale = (
                f"Ligera caída de {ref_chg:+.1f}% en {top_pick}{price_txt}; "
                "acumulación gradual eficiente."
            )
        elif ref_chg >= 6.0:
            base_stance = "CAUTELA"
            base_score = max(-75, int(round(-25 - ref_chg * 2)))
            base_headline = f"Sobreextensión 24h en {top_pick} ({ref_chg:+.1f}%)"
            base_rationale = (
                f"Rally rápido de {ref_chg:+.1f}% en {top_pick}{price_txt}; "
                "evitar perseguir velas verdes con 25 EUR."
            )
        else:
            base_stance = "NEUTRAL"
            base_score = 10
            base_headline = f"Rango estable en {top_pick} ({ref_chg:+.1f}%)"
            base_rationale = (
                f"Variación 24h contenida ({ref_chg:+.1f}%) en {top_pick}{price_txt}; "
                "mantener peso objetivo sin urgencia."
            )

        fg_data = self._extract_fear_greed(snapshot)
        if fg_data is None:
            return {
                "stance": base_stance,
                "score": base_score,
                "headline": base_headline,
                "rationale": base_rationale,
                "top_pick": top_pick,
            }

        fg_int, fg_cls, fg_mult = fg_data
        if fg_int <= 24:
            delta = 25
            fg_note = f"F&G {fg_int}/100 ({fg_cls}, {fg_mult:.2f}x): acelerar DCA contrarian."
        elif fg_int <= 44:
            delta = 15
            fg_note = f"F&G {fg_int}/100 ({fg_cls}, {fg_mult:.2f}x): acumular con disciplina."
        elif fg_int <= 55:
            delta = 0
            fg_note = f"F&G {fg_int}/100 ({fg_cls}, {fg_mult:.2f}x): DCA estándar."
        elif fg_int <= 74:
            delta = -15
            fg_note = f"F&G {fg_int}/100 ({fg_cls}, {fg_mult:.2f}x): moderar compras."
        else:
            delta = -45
            fg_note = f"F&G {fg_int}/100 ({fg_cls}, {fg_mult:.2f}x): cautela y proteger liquidez."

        new_score = max(-100, min(100, base_score + delta))
        if delta == 0:
            new_stance = base_stance
        elif new_score >= 25:
            new_stance = "ACUMULAR"
        elif new_score <= -15:
            new_stance = "CAUTELA"
        else:
            new_stance = "NEUTRAL"

        headline = base_headline
        if new_stance != base_stance:
            if new_stance == "ACUMULAR":
                headline = f"{fg_cls} (F&G {fg_int}): oportunidad DCA en {top_pick}"
            elif new_stance == "CAUTELA":
                headline = f"{fg_cls} (F&G {fg_int}) en {top_pick}: frenar FOMO"
            else:
                headline = f"{top_pick} ({ref_chg:+.1f}%) moderado por F&G {fg_int}"

        rationale = f"{base_rationale} {fg_note}"
        return {
            "stance": new_stance,
            "score": new_score,
            "headline": headline,
            "rationale": rationale,
            "top_pick": top_pick,
        }


class EquitiesAnalystAgent(BaseMarketAgent):
    """Analiza renta variable global UCITS priorizando VWCE.DE."""

    agent_id: ClassVar[str] = "equities_analyst"
    asset_class: ClassVar[str] = "equities"
    system_prompt: ClassVar[str] = (
        "Eres EquitiesAnalystAgent (DCA 25 EUR/sem). Prioriza ETFs UCITS núcleo como VWCE.DE "
        "y CSPX.L de bajo TER. Responde SOLO JSON: "
        '{"stance":"ACUMULAR|NEUTRAL|CAUTELA","score":-100..100,'
        '"headline":"...","rationale":"...","top_pick":"VWCE.DE"}.'
    )

    def build_fallback(self, snapshot: Any) -> dict[str, Any]:
        quotes = _extract_quotes_for_class(snapshot, self.asset_class)
        vwce = _find_quote(quotes, "VWCE.DE", "VWCE")
        anchor = vwce or _find_quote(quotes, "CSPX.L", "MEUD.PA") or (quotes[0] if quotes else None)
        top_pick = _quote_symbol(vwce) if vwce else (_quote_symbol(anchor) if anchor else "VWCE.DE")
        if not top_pick:
            top_pick = "VWCE.DE"

        chg = _quote_change_pct(anchor)
        if chg is None:
            changes = [c for c in (_quote_change_pct(q) for q in quotes) if c is not None]
            chg = sum(changes) / len(changes) if changes else 0.0

        price = _quote_price(anchor)
        price_txt = f" a {price:.2f} EUR" if price is not None else ""

        if chg <= -1.2:
            return {
                "stance": "ACUMULAR",
                "score": 65,
                "headline": f"Retroceso atractivo en {top_pick} ({chg:+.1f}%)",
                "rationale": (
                    f"{top_pick}{price_txt} cede {chg:+.1f}%; oportunidad sólida para "
                    "reforzar el motor global UCITS a bajo coste."
                ),
                "top_pick": top_pick,
            }
        if chg >= 3.0:
            return {
                "stance": "NEUTRAL",
                "score": 20,
                "headline": f"Impulso alcista en {top_pick} ({chg:+.1f}%)",
                "rationale": (
                    f"{top_pick}{price_txt} avanza {chg:+.1f}%; mantener disciplina DCA "
                    "sin concentrar compras tras subida fuerte."
                ),
                "top_pick": top_pick,
            }
        return {
            "stance": "ACUMULAR",
            "score": 45,
            "headline": f"Núcleo global estable en {top_pick}",
            "rationale": (
                f"{top_pick}{price_txt} ({chg:+.1f}%) sigue como eje diversificado "
                "de largo plazo para aportaciones semanales."
            ),
            "top_pick": top_pick,
        }


class ForexMacroAgent(BaseMarketAgent):
    """Evalúa EUR/USD y su impacto al comprar activos globales desde euros."""

    agent_id: ClassVar[str] = "forex_macro"
    asset_class: ClassVar[str] = "forex"
    system_prompt: ClassVar[str] = (
        "Eres ForexMacroAgent. Evalúa el tipo EUR/USD para un inversor en EUR. "
        "EUR fuerte abarata activos USD; EUR débil exige cautela cambiaria. Responde SOLO JSON: "
        '{"stance":"ACUMULAR|NEUTRAL|CAUTELA","score":-100..100,'
        '"headline":"...","rationale":"...","top_pick":"EUR/USD"}.'
    )

    def _extract_eur_usd(self, snapshot: Any, quotes: list[Any]) -> tuple[float, float | None]:
        eur_usd_quote = _find_quote(quotes, "EUR/USD", "EURUSD", "EURUSD=X")
        rate = _to_float(_get_field(snapshot, "eur_usd"))
        if rate is None and eur_usd_quote is not None:
            rate = _quote_price(eur_usd_quote)
        if rate is None:
            rate = 1.08
        chg = _quote_change_pct(eur_usd_quote) if eur_usd_quote is not None else None
        return rate, chg

    def build_user_prompt(self, snapshot: Any) -> str:
        quotes = _extract_quotes_for_class(snapshot, self.asset_class)
        rate, _ = self._extract_eur_usd(snapshot, quotes)
        return (
            f"Clase=forex | EUR/USD={rate:.4f} | "
            f"Pares: {_format_quotes_compact(quotes)}"
        )

    def build_fallback(self, snapshot: Any) -> dict[str, Any]:
        quotes = _extract_quotes_for_class(snapshot, self.asset_class)
        rate, chg = self._extract_eur_usd(snapshot, quotes)
        chg_txt = f" ({chg:+.2f}%)" if chg is not None else ""

        if rate >= 1.12:
            return {
                "stance": "ACUMULAR",
                "score": 55,
                "headline": f"Euro fuerte: EUR/USD en {rate:.4f}{chg_txt}",
                "rationale": (
                    f"Con EUR/USD en {rate:.4f}, cada euro compra más exposición en USD "
                    "para activos globales sin sobrecoste de divisa."
                ),
                "top_pick": "EUR/USD",
            }
        if rate <= 1.04:
            return {
                "stance": "CAUTELA",
                "score": -35,
                "headline": f"Euro débil: EUR/USD en {rate:.4f}{chg_txt}",
                "rationale": (
                    f"EUR/USD bajo ({rate:.4f}) encarece activos en dólares; "
                    "preferir instrumentos en EUR o cobertura parcial."
                ),
                "top_pick": "EUR/USD",
            }
        return {
            "stance": "NEUTRAL",
            "score": 10,
            "headline": f"Tipo de cambio equilibrado EUR/USD {rate:.4f}",
            "rationale": (
                f"EUR/USD en zona neutra ({rate:.4f}{chg_txt}); "
                "sin distorsión relevante de divisa para la compra semanal."
            ),
            "top_pick": "EUR/USD",
        }


class FixedIncomeAgent(BaseMarketAgent):
    """Analiza pendiente 2Y vs 10Y de la curva Eurozona y ETF monetario XEON.DE."""

    agent_id: ClassVar[str] = "fixed_income"
    asset_class: ClassVar[str] = "bonds"
    system_prompt: ClassVar[str] = (
        "Eres FixedIncomeAgent. Analiza pendiente de curva Eurozona (2Y vs 10Y) y XEON.DE. "
        "Responde SOLO JSON: "
        '{"stance":"ACUMULAR|NEUTRAL|CAUTELA","score":-100..100,'
        '"headline":"...","rationale":"...","top_pick":"XEON.DE|EUNH.DE"}.'
    )

    @staticmethod
    def _extract_macro_context(snapshot: Any) -> tuple[float, float] | None:
        macro = _get_field(snapshot, "macro")
        if macro is None:
            return None
        hicp = _to_float(_get_field(macro, "hicp_yoy_pct"))
        real_dep = _to_float(_get_field(macro, "real_deposit_rate_pct"))
        if hicp is None or real_dep is None:
            return None
        return hicp, real_dep

    def _extract_curve_metrics(
        self, snapshot: Any, quotes: list[Any]
    ) -> tuple[float | None, float | None, float, float | None]:
        def _first_float(*vals: float | None) -> float | None:
            for v in vals:
                if v is not None:
                    return v
            return None

        y2 = _first_float(
            _to_float(_get_field(snapshot, "bond_2y_pct")),
            _to_float(_get_field(snapshot, "yield_2y_pct")),
            _to_float(_get_field(snapshot, "eur_2y_yield_pct")),
        )
        y10 = _first_float(
            _to_float(_get_field(snapshot, "bond_10y_pct")),
            _to_float(_get_field(snapshot, "bond_10y_yield_pct")),
            _to_float(_get_field(snapshot, "yield_10y_pct")),
            _to_float(_get_field(snapshot, "eur_10y_yield_pct")),
        )

        curve_obj = _get_field(snapshot, "yield_curve")
        if isinstance(curve_obj, (list, tuple)):
            for pt in curve_obj:
                mat = str(_get_field(pt, "maturity") or _get_field(pt, "tenor") or "").strip().upper()
                val = _first_float(
                    _to_float(_get_field(pt, "yield_pct")),
                    _to_float(_get_field(pt, "rate_pct")),
                )
                if mat == "2Y" and y2 is None:
                    y2 = val
                elif mat == "10Y" and y10 is None:
                    y10 = val
        elif curve_obj is not None:
            if y2 is None:
                y2 = _first_float(
                    _to_float(_get_field(curve_obj, "y2")),
                    _to_float(_get_field(curve_obj, "2Y")),
                )
            if y10 is None:
                y10 = _first_float(
                    _to_float(_get_field(curve_obj, "y10")),
                    _to_float(_get_field(curve_obj, "10Y")),
                )

        if y2 is None:
            q2 = _find_quote(quotes, "DE2Y", "EU2Y", "ECB_2Y", "2Y")
            if q2 is not None:
                y2 = _first_float(_quote_yield_pct(q2), _quote_price(q2))
        if y10 is None:
            q10 = _find_quote(quotes, "DE10Y", "EU10Y", "ECB_10Y", "10Y")
            if q10 is not None:
                y10 = _first_float(_quote_yield_pct(q10), _quote_price(q10))

        explicit_slope = _first_float(
            _to_float(_get_field(snapshot, "curve_slope_2y_10y_pct")),
            _to_float(_get_field(snapshot, "yield_curve_slope_pct")),
        )
        if y2 is not None and y10 is not None:
            slope = y10 - y2
        elif explicit_slope is not None:
            slope = explicit_slope
        else:
            slope = 0.25

        xeon = _find_quote(quotes, "XEON.DE", "XEON")
        xeon_yield = _quote_yield_pct(xeon) if xeon is not None else None
        return y2, y10, slope, xeon_yield

    def build_user_prompt(self, snapshot: Any) -> str:
        quotes = _extract_quotes_for_class(snapshot, self.asset_class)
        y2, y10, slope, xeon_yield = self._extract_curve_metrics(snapshot, quotes)
        y2_txt = f"{y2:.2f}%" if y2 is not None else "n/d"
        y10_txt = f"{y10:.2f}%" if y10 is not None else "n/d"
        xeon_txt = f"{xeon_yield:.2f}%" if xeon_yield is not None else "n/d"
        macro_ctx = self._extract_macro_context(snapshot)
        macro_txt = (
            f" | HICP={macro_ctx[0]:.2f}%, TipoReal={macro_ctx[1]:+.2f}%"
            if macro_ctx is not None
            else ""
        )
        return (
            f"Clase=bonds | 2Y={y2_txt}, 10Y={y10_txt}, pendiente={slope:+.2f}%, "
            f"XEON_yield={xeon_txt}{macro_txt} | {_format_quotes_compact(quotes)}"
        )

    def build_fallback(self, snapshot: Any) -> dict[str, Any]:
        quotes = _extract_quotes_for_class(snapshot, self.asset_class)
        y2, y10, slope, xeon_yield = self._extract_curve_metrics(snapshot, quotes)
        xeon_txt = f" (TIR ~{xeon_yield:.2f}%)" if xeon_yield is not None else ""
        macro_ctx = self._extract_macro_context(snapshot)
        macro_note = (
            f" BCE tipo real neto: {macro_ctx[1]:+.2f}% (HICP {macro_ctx[0]:.2f}%)."
            if macro_ctx is not None
            else ""
        )

        if slope < 0.0:
            return {
                "stance": "ACUMULAR",
                "score": 55,
                "headline": f"Curva invertida ({slope:+.2f}%): liquidez en XEON.DE",
                "rationale": (
                    f"El tramo corto supera al 10Y (pendiente {slope:+.2f}%); "
                    f"XEON.DE{xeon_txt} captura rentabilidad sin riesgo de duración.{macro_note}"
                ),
                "top_pick": "XEON.DE",
            }
        if slope >= 0.50 and (y10 is None or y10 >= 2.5):
            return {
                "stance": "ACUMULAR",
                "score": 40,
                "headline": f"Curva positiva ({slope:+.2f}%): valor en EUNH.DE",
                "rationale": (
                    f"Pendiente 2Y-10Y saludable ({slope:+.2f}%); "
                    f"bonos soberanos Eurozona (EUNH.DE) compensan la duración frente a XEON.DE.{macro_note}"
                ),
                "top_pick": "EUNH.DE",
            }
        return {
            "stance": "NEUTRAL",
            "score": 20,
            "headline": f"Curva plana ({slope:+.2f}%): colchón en XEON.DE",
            "rationale": (
                f"Diferencial 2Y-10Y moderado ({slope:+.2f}%); "
                f"XEON.DE{xeon_txt} sirve como reserva remunerada estable.{macro_note}"
            ),
            "top_pick": "XEON.DE",
        }


class RealEstateAgent(BaseMarketAgent):
    """Compara el spread de dividendo REIT/SOCIMI frente al bono soberano 10Y."""

    agent_id: ClassVar[str] = "real_estate"
    asset_class: ClassVar[str] = "real_estate"
    system_prompt: ClassVar[str] = (
        "Eres RealEstateAgent. Evalúa REITs/SOCIMIs comparando reit_vs_bond10y_spread_pct. "
        "Responde SOLO JSON: "
        '{"stance":"ACUMULAR|NEUTRAL|CAUTELA","score":-100..100,'
        '"headline":"...","rationale":"...","top_pick":"MRL.MC|IWDP.L|O"}.'
    )

    def _extract_spread(self, snapshot: Any, quotes: list[Any]) -> float:
        explicit = _to_float(_get_field(snapshot, "reit_vs_bond10y_spread_pct"))
        if explicit is not None:
            return explicit

        macro = _get_field(snapshot, "macro")
        macro_spread = _to_float(_get_field(macro, "reit_vs_bond10y_spread_pct"))
        if macro_spread is not None:
            return macro_spread

        reit_yields = [y for y in (_quote_yield_pct(q) for q in quotes) if y is not None]
        bond_10y = _to_float(
            _get_field(snapshot, "bond_10y_pct")
            or _get_field(snapshot, "yield_10y_pct")
            or _get_field(snapshot, "eur_10y_yield_pct")
        )
        if reit_yields and bond_10y is not None:
            return (sum(reit_yields) / len(reit_yields)) - bond_10y
        return 1.25

    def build_user_prompt(self, snapshot: Any) -> str:
        quotes = _extract_quotes_for_class(snapshot, self.asset_class)
        spread = self._extract_spread(snapshot, quotes)
        return (
            f"Clase=real_estate | reit_vs_bond10y_spread_pct={spread:+.2f}% | "
            f"{_format_quotes_compact(quotes)}"
        )

    def build_fallback(self, snapshot: Any) -> dict[str, Any]:
        quotes = _extract_quotes_for_class(snapshot, self.asset_class)
        spread = self._extract_spread(snapshot, quotes)
        preferred = _find_quote(quotes, "MRL.MC", "IWDP.L", "EPRA", "O", "COL.MC")
        anchor = preferred or (quotes[0] if quotes else None)
        top_pick = _quote_symbol(anchor) if anchor else "MRL.MC"
        if not top_pick:
            top_pick = "MRL.MC"

        if spread >= 2.0:
            return {
                "stance": "ACUMULAR",
                "score": 55,
                "headline": f"Spread REIT vs 10Y atractivo ({spread:+.2f}%)",
                "rationale": (
                    f"Prima de dividendo inmobiliario de {spread:+.2f}% sobre el bono 10Y; "
                    f"rentas atractivas vía {top_pick}."
                ),
                "top_pick": top_pick,
            }
        if spread <= 0.5:
            return {
                "stance": "CAUTELA",
                "score": -35,
                "headline": f"Spread REIT vs 10Y comprimido ({spread:+.2f}%)",
                "rationale": (
                    f"Diferencial reducido ({spread:+.2f}%) frente al bono 10Y libre de riesgo; "
                    f"limitar exposición en {top_pick}."
                ),
                "top_pick": top_pick,
            }
        return {
            "stance": "NEUTRAL",
            "score": 15,
            "headline": f"Spread REIT vs 10Y moderado ({spread:+.2f}%)",
            "rationale": (
                f"Prima inmobiliaria intermedia ({spread:+.2f}%) frente al bono 10Y; "
                f"mantener peso objetivo en {top_pick}."
            ),
            "top_pick": top_pick,
        }


class Chief25EurAllocatorAgent:
    """Agente coordinador que traduce las 5 señales y el WeeklyPlan en acción semanal."""

    agent_id: ClassVar[str] = "chief_25eur_allocator"
    system_prompt: ClassVar[str] = (
        "Eres Chief25EurAllocatorAgent. Sintetiza 5 señales y el plan semanal de 25 EUR "
        "protegiendo contra comisiones (>1%). Responde SOLO JSON en español: "
        '{"recommended_action":"<=220 chars","risk_note":"<=220 chars"}.'
    )

    def _build_user_prompt(self, signals: list[AgentSignal], plan: Any) -> str:
        weekly_eur = _to_float(_get_field(plan, "weekly_eur"), 25.0) or 25.0
        fee_shield = bool(_get_field(plan, "fee_shield_triggered", False))
        allocations = _get_field(plan, "allocations", []) or []

        alloc_parts: list[str] = []
        for alloc in list(allocations)[:4]:
            cls_name = str(_get_field(alloc, "asset_class") or "")
            sym = str(
                _get_field(alloc, "symbol")
                or _get_field(alloc, "ticker")
                or _get_field(alloc, "instrument")
                or cls_name
                or "activo"
            )
            amt = _to_float(_get_field(alloc, "amount_eur") or _get_field(alloc, "eur"), 0.0)
            alloc_parts.append(f"{sym}:{amt:.2f}EUR")

        sig_parts = [
            f"{s.asset_class}={s.stance}({s.score:+d},{s.top_pick})" for s in signals
        ]
        return (
            f"Presupuesto={weekly_eur:.2f}EUR | EscudoComisiones={fee_shield} | "
            f"Plan=[{', '.join(alloc_parts) or 'sin detalle'}] | "
            f"Señales=[{'; '.join(sig_parts)}]"
        )

    def build_fallback(self, signals: list[AgentSignal], plan: Any) -> dict[str, str]:
        weekly_eur = _to_float(_get_field(plan, "weekly_eur"), 25.0) or 25.0
        fee_shield = bool(_get_field(plan, "fee_shield_triggered", False))
        allocations = list(_get_field(plan, "allocations", []) or [])

        best_signal = max(signals, key=lambda s: s.score) if signals else None
        caution_signals = [s for s in signals if s.stance == "CAUTELA"]

        if allocations:
            sorted_allocs = sorted(
                allocations,
                key=lambda a: _to_float(
                    _get_field(a, "amount_eur") or _get_field(a, "eur"), 0.0
                )
                or 0.0,
                reverse=True,
            )
            primary = sorted_allocs[0]
            primary_amt = (
                _to_float(
                    _get_field(primary, "amount_eur") or _get_field(primary, "eur"),
                    weekly_eur,
                )
                or weekly_eur
            )
            primary_cls = str(_get_field(primary, "asset_class") or "").strip()
            primary_sym = str(
                _get_field(primary, "symbol")
                or _get_field(primary, "ticker")
                or _get_field(primary, "instrument")
                or (best_signal.top_pick if best_signal else "VWCE.DE")
            )
            cls_suffix = f" ({primary_cls})" if primary_cls else ""
            if len(sorted_allocs) == 1:
                recommended_action = (
                    f"Ejecutar orden única semanal de {primary_amt:.2f} € en "
                    f"{primary_sym}{cls_suffix} manteniendo la rotación DCA de {weekly_eur:.2f} €."
                )
            else:
                recommended_action = (
                    f"Asignar {weekly_eur:.2f} € esta semana priorizando {primary_amt:.2f} € "
                    f"en {primary_sym}{cls_suffix} según el rebalanceo objetivo."
                )
        elif best_signal is not None:
            recommended_action = (
                f"Concentrar los {weekly_eur:.2f} € de la semana en {best_signal.top_pick} "
                f"({best_signal.asset_class}, señal {best_signal.stance} {best_signal.score:+d})."
            )
        else:
            recommended_action = (
                f"Mantener aportación disciplinada de {weekly_eur:.2f} € en cartera núcleo UCITS."
            )

        risk_parts: list[str] = []
        if fee_shield:
            risk_parts.append(
                "Escudo Anti-Comisiones activo: agrupar en 1 sola orden para evitar "
                "comisiones fijas > 1% del capital semanal."
            )
        else:
            max_fee = weekly_eur * 0.01
            risk_parts.append(
                f"Verificar que la comisión del bróker sea <= {max_fee:.2f} € (1% de {weekly_eur:.2f} €)."
            )

        if caution_signals:
            caution_names = ", ".join(f"{s.asset_class} ({s.top_pick})" for s in caution_signals)
            risk_parts.append(f"Cautela activa en: {caution_names}.")

        return {
            "recommended_action": recommended_action,
            "risk_note": " ".join(risk_parts),
        }

    async def synthesize(
        self,
        signals: list[AgentSignal],
        plan: Any,
        provider: MicroModelProvider,
    ) -> ChiefDecision:
        user_prompt = self._build_user_prompt(signals, plan)
        fallback = self.build_fallback(signals, plan)
        result = await provider.generate_json(self.system_prompt, user_prompt, fallback)
        payload = result.parsed_json if isinstance(result.parsed_json, dict) else fallback

        recommended_action = str(
            payload.get("recommended_action") or fallback["recommended_action"]
        ).strip()
        risk_note = str(payload.get("risk_note") or fallback["risk_note"]).strip()

        return ChiefDecision(
            recommended_action=recommended_action,
            risk_note=risk_note,
            model_used=result.model_used,
            estimated_tokens=result.estimated_tokens,
        )


async def run_swarm_briefing(
    snapshot: Any,
    plan: Any,
    settings: Settings | None = None,
    provider: MicroModelProvider | None = None,
) -> SwarmBriefing:
    """Ejecuta los 5 micro-agentes en paralelo y sintetiza la orden semanal de 25 EUR."""
    active_settings = settings or (provider.settings if provider is not None else Settings.from_env())
    active_provider = provider or MicroModelProvider(settings=active_settings)

    agents: list[BaseMarketAgent] = [
        CryptoScoutAgent(),
        EquitiesAnalystAgent(),
        ForexMacroAgent(),
        FixedIncomeAgent(),
        RealEstateAgent(),
    ]

    signals = list(
        await asyncio.gather(*(agent.analyze(snapshot, active_provider) for agent in agents))
    )

    chief = Chief25EurAllocatorAgent()
    decision = await chief.synthesize(signals, plan, active_provider)

    weekly_budget_eur = _to_float(
        _get_field(plan, "weekly_eur"), active_settings.weekly_eur
    )
    if weekly_budget_eur is None:
        weekly_budget_eur = active_settings.weekly_eur

    total_estimated_tokens = sum(sig.estimated_tokens for sig in signals) + decision.estimated_tokens

    used_models = [sig.model_used for sig in signals if sig.model_used != "quant-fallback"]
    if decision.model_used != "quant-fallback":
        used_models.append(decision.model_used)

    provider_mode = used_models[0] if used_models else "quant-fallback"

    return SwarmBriefing(
        provider_mode=provider_mode,
        weekly_budget_eur=float(weekly_budget_eur),
        signals=signals,
        recommended_action=decision.recommended_action,
        risk_note=decision.risk_note,
        total_estimated_tokens=total_estimated_tokens,
    )
