"""Tests para el enjambre de 6 micro-agentes y MicroModelProvider."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx

from micro_terminal.agents import (
    AgentSignal,
    Chief25EurAllocatorAgent,
    CryptoScoutAgent,
    EquitiesAnalystAgent,
    FixedIncomeAgent,
    ForexMacroAgent,
    MicroModelProvider,
    RealEstateAgent,
    SwarmBriefing,
    run_swarm_briefing,
)
from micro_terminal.agents.provider import parse_json_safe
from micro_terminal.config import Settings


def _make_realistic_snapshot() -> SimpleNamespace:
    quotes = [
        SimpleNamespace(
            symbol="BTC/EUR",
            asset_class="crypto",
            price_eur=61200.0,
            change_24h_pct=-3.8,
        ),
        SimpleNamespace(
            symbol="ETH/EUR",
            asset_class="crypto",
            price_eur=2950.0,
            change_24h_pct=-2.9,
        ),
        SimpleNamespace(
            symbol="VWCE.DE",
            asset_class="equities",
            price_eur=124.5,
            change_24h_pct=-0.8,
        ),
        SimpleNamespace(
            symbol="CSPX.L",
            asset_class="equities",
            price_eur=540.0,
            change_24h_pct=-0.6,
        ),
        SimpleNamespace(
            symbol="EUR/USD",
            asset_class="forex",
            price_eur=1.085,
            change_24h_pct=0.15,
        ),
        SimpleNamespace(
            symbol="XEON.DE",
            asset_class="bonds",
            price_eur=142.3,
            yield_pct=3.15,
            change_24h_pct=0.01,
        ),
        SimpleNamespace(
            symbol="MRL.MC",
            asset_class="real_estate",
            price_eur=10.4,
            dividend_yield_pct=5.1,
            change_24h_pct=-0.4,
        ),
    ]
    return SimpleNamespace(
        quotes=quotes,
        eur_usd=1.085,
        bond_2y_pct=2.75,
        bond_10y_pct=2.45,
        reit_vs_bond10y_spread_pct=2.65,
    )


def _make_plan(weekly_eur: float = 25.0, fee_shield: bool = True) -> SimpleNamespace:
    return SimpleNamespace(
        weekly_eur=weekly_eur,
        fee_shield_triggered=fee_shield,
        allocations=[
            SimpleNamespace(
                asset_class="equities",
                symbol="VWCE.DE",
                amount_eur=weekly_eur,
            )
        ],
    )


def test_parse_json_safe_handles_markdown_fences() -> None:
    fenced = 'Aquí tienes la señal:\n```json\n{"stance": "ACUMULAR", "score": 45}\n```'
    parsed = parse_json_safe(fenced)
    assert parsed == {"stance": "ACUMULAR", "score": 45}
    assert parse_json_safe("texto sin json") is None


def test_run_swarm_briefing_quant_fallback_minimal_mocks() -> None:
    snapshot = SimpleNamespace(quotes=[])
    plan = SimpleNamespace(weekly_eur=25.0, allocations=[], fee_shield_triggered=False)
    settings = Settings(provider="quant", gemini_api_key=None)

    briefing = asyncio.run(run_swarm_briefing(snapshot, plan, settings=settings))

    assert isinstance(briefing, SwarmBriefing)
    assert briefing.provider_mode == "quant-fallback"
    assert briefing.weekly_budget_eur == 25.0
    assert briefing.total_estimated_tokens == 0
    assert len(briefing.signals) == 5
    assert [s.asset_class for s in briefing.signals] == [
        "crypto",
        "equities",
        "forex",
        "bonds",
        "real_estate",
    ]
    assert briefing.recommended_action.strip() != ""
    assert briefing.risk_note.strip() != ""


def test_run_swarm_briefing_quant_fallback_realistic_snapshot() -> None:
    snapshot = _make_realistic_snapshot()
    plan = _make_plan(weekly_eur=25.0, fee_shield=True)
    settings = Settings(provider="auto", gemini_api_key=None)

    briefing = asyncio.run(run_swarm_briefing(snapshot, plan, settings=settings))

    assert briefing.provider_mode == "quant-fallback"
    assert briefing.weekly_budget_eur == 25.0
    assert len(briefing.signals) == 5

    by_class = {sig.asset_class: sig for sig in briefing.signals}
    assert by_class["crypto"].stance == "ACUMULAR"
    assert by_class["crypto"].top_pick == "BTC/EUR"
    assert by_class["equities"].top_pick == "VWCE.DE"
    assert by_class["forex"].stance == "NEUTRAL"
    assert by_class["bonds"].top_pick == "XEON.DE"
    assert by_class["real_estate"].stance == "ACUMULAR"
    assert "VWCE.DE" in briefing.recommended_action
    assert "Escudo Anti-Comisiones" in briefing.risk_note


def test_vertical_agents_quantitative_fallback_sensitivity() -> None:
    # RealEstateAgent con spread comprimido -> CAUTELA
    reit = RealEstateAgent()
    low_spread = reit.build_fallback(SimpleNamespace(reit_vs_bond10y_spread_pct=0.2, quotes=[]))
    assert low_spread["stance"] == "CAUTELA"
    assert low_spread["score"] < 0

    # FixedIncomeAgent con curva positiva -> EUNH.DE
    fi = FixedIncomeAgent()
    steep_curve = fi.build_fallback(
        SimpleNamespace(bond_2y_pct=2.1, bond_10y_pct=3.0, quotes=[])
    )
    assert steep_curve["stance"] == "ACUMULAR"
    assert steep_curve["top_pick"] == "EUNH.DE"

    # ForexMacroAgent con EUR fuerte -> ACUMULAR
    fx = ForexMacroAgent()
    strong_eur = fx.build_fallback(SimpleNamespace(eur_usd=1.14, quotes=[]))
    assert strong_eur["stance"] == "ACUMULAR"

    # CryptoScoutAgent con rally excesivo -> CAUTELA
    crypto = CryptoScoutAgent()
    rally = crypto.build_fallback(
        SimpleNamespace(
            quotes=[
                SimpleNamespace(
                    symbol="BTC/EUR",
                    asset_class="crypto",
                    price_eur=70000.0,
                    change_24h_pct=8.5,
                )
            ]
        )
    )
    assert rally["stance"] == "CAUTELA"

    # EquitiesAnalystAgent prioriza VWCE.DE
    eq = EquitiesAnalystAgent()
    eq_fb = eq.build_fallback(_make_realistic_snapshot())
    assert eq_fb["top_pick"] == "VWCE.DE"


def test_micro_model_provider_gemini_mock_and_token_sum() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        body = json.loads(request.content.decode("utf-8"))
        user_text = body["contents"][0]["parts"][0]["text"]
        if "Presupuesto=" in user_text:
            payload = {
                "recommended_action": "Comprar 25.00 € de VWCE.DE esta semana.",
                "risk_note": "Comisión controlada bajo el 1%.",
            }
        else:
            payload = {
                "stance": "ACUMULAR",
                "score": 52,
                "headline": "Señal simulada Gemini Hydrogen",
                "rationale": "Entrada disciplinada semanal en euros.",
                "top_pick": "VWCE.DE",
            }

        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [{"text": json.dumps(payload)}],
                        }
                    }
                ],
                "usageMetadata": {"totalTokenCount": 42},
            },
        )

    transport = httpx.MockTransport(handler)
    settings = Settings(
        provider="gemini",
        gemini_model="gemini-4-hydrogen",
        gemini_api_key="test-key-123",
    )

    async def _run() -> tuple[SwarmBriefing, object]:
        async with httpx.AsyncClient(transport=transport) as client:
            provider = MicroModelProvider(settings=settings, http_client=client)
            single = await provider.generate_json(
                "sys",
                "user",
                {"stance": "NEUTRAL", "score": 0},
            )
            briefing = await run_swarm_briefing(
                _make_realistic_snapshot(),
                _make_plan(),
                settings=settings,
                provider=provider,
            )
            return briefing, single

    briefing, single = asyncio.run(_run())

    assert single.model_used == "gemini-4-hydrogen"
    assert single.used_fallback is False
    assert single.estimated_tokens == 42
    assert single.parsed_json is not None and single.parsed_json["score"] == 52

    assert briefing.provider_mode == "gemini-4-hydrogen"
    assert len(briefing.signals) == 5
    assert all(sig.model_used == "gemini-4-hydrogen" for sig in briefing.signals)
    # 5 agentes + 1 Chief25EurAllocatorAgent = 6 * 42 = 252 tokens
    assert briefing.total_estimated_tokens == 252
    assert "VWCE.DE" in briefing.recommended_action
    assert len(calls) == 7
    assert "gemini-4-hydrogen:generateContent" in str(calls[0].url)


def test_micro_model_provider_ollama_mock() -> None:
    captured_payloads: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_payloads.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={
                "model": "qwen2.5:3b",
                "response": '```json\n{"stance": "NEUTRAL", "score": 12, "headline": "OK", "rationale": "Local Ollama", "top_pick": "XEON.DE"}\n```',
                "prompt_eval_count": 30,
                "eval_count": 18,
            },
        )

    transport = httpx.MockTransport(handler)
    settings = Settings(
        provider="ollama",
        ollama_base_url="http://localhost:11434",
        ollama_model="qwen2.5:3b",
    )

    async def _run() -> object:
        async with httpx.AsyncClient(transport=transport) as client:
            provider = MicroModelProvider(settings=settings, http_client=client)
            return await provider.generate_json(
                "sys",
                "user",
                {"stance": "ACUMULAR", "score": 50},
            )

    result = asyncio.run(_run())

    assert result.used_fallback is False
    assert "qwen2.5:3b" in result.model_used
    assert result.estimated_tokens == 48
    assert result.parsed_json is not None
    assert result.parsed_json["top_pick"] == "XEON.DE"
    assert captured_payloads[0]["model"] == "qwen2.5:3b"
    assert captured_payloads[0]["format"] == "json"
    assert captured_payloads[0]["stream"] is False


def test_micro_model_provider_fallback_on_http_500_and_timeout() -> None:
    fallback = {
        "stance": "ACUMULAR",
        "score": 45,
        "headline": "Fallback",
        "rationale": "Cuantitativo",
        "top_pick": "VWCE.DE",
    }

    def handler_500(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "server error"})

    def handler_timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    settings_gemini = Settings(
        provider="gemini",
        gemini_model="gemini-4-hydrogen",
        gemini_api_key="test-key",
    )
    settings_ollama = Settings(
        provider="ollama",
        ollama_model="qwen2.5:3b",
    )

    async def _run_both() -> tuple[object, object]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler_500)) as c500:
            p500 = MicroModelProvider(settings=settings_gemini, http_client=c500)
            r500 = await p500.generate_json("sys", "user", fallback)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler_timeout)) as cto:
            pto = MicroModelProvider(settings=settings_ollama, http_client=cto)
            rto = await pto.generate_json("sys", "user", fallback)

        return r500, rto

    res_500, res_timeout = asyncio.run(_run_both())

    for res in (res_500, res_timeout):
        assert res.used_fallback is True
        assert res.model_used == "quant-fallback"
        assert res.estimated_tokens == 0
        assert res.parsed_json == fallback


def test_exports_smoke() -> None:
    assert AgentSignal is not None
    assert Chief25EurAllocatorAgent is not None
