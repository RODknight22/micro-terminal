"""Tests unitarios para SentimentConnector (Fear & Greed Index) y CryptoScoutAgent."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import httpx

from micro_terminal.agents.provider import MicroModelProvider, estimate_tokens
from micro_terminal.agents.swarm import CryptoScoutAgent
from micro_terminal.config import Settings
from micro_terminal.connectors.base import SQLiteQuoteCache
from micro_terminal.connectors.sentiment import (
    CACHE_KEY,
    FNG_URL,
    FearGreedReading,
    SentimentConnector,
    classify_fear_greed,
)


def _patch_async_client(monkeypatch: object, handler: object) -> None:
    transport = httpx.MockTransport(handler)  # type: ignore[arg-type]
    real_async_client = httpx.AsyncClient

    def _factory(*args: object, **kwargs: object) -> httpx.AsyncClient:
        kwargs["transport"] = transport
        return real_async_client(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(httpx, "AsyncClient", _factory)  # type: ignore[attr-defined]


def test_classify_fear_greed_five_tiers_and_clamping() -> None:
    expected_tiers = [
        (-10, ("Miedo Extremo", 1.25, "Sesgo contrarian: acelerar DCA en descuentos")),
        (0, ("Miedo Extremo", 1.25, "Sesgo contrarian: acelerar DCA en descuentos")),
        (24, ("Miedo Extremo", 1.25, "Sesgo contrarian: acelerar DCA en descuentos")),
        (25, ("Miedo", 1.10, "Sentimiento deprimido: acumular con disciplina")),
        (44, ("Miedo", 1.10, "Sentimiento deprimido: acumular con disciplina")),
        (45, ("Neutral", 1.00, "Sentimiento equilibrado: DCA estándar")),
        (55, ("Neutral", 1.00, "Sentimiento equilibrado: DCA estándar")),
        (56, ("Codicia", 0.90, "Optimismo elevado: moderar tamaño de compra")),
        (74, ("Codicia", 0.90, "Optimismo elevado: moderar tamaño de compra")),
        (75, ("Codicia Extrema", 0.75, "Euforia de mercado: proteger liquidez / frenar FOMO")),
        (100, ("Codicia Extrema", 0.75, "Euforia de mercado: proteger liquidez / frenar FOMO")),
        (140, ("Codicia Extrema", 0.75, "Euforia de mercado: proteger liquidez / frenar FOMO")),
    ]
    for raw_value, expected in expected_tiers:
        assert classify_fear_greed(raw_value) == expected


def test_sentiment_connector_offline_deterministic() -> None:
    connector = SentimentConnector()
    first = asyncio.run(connector.fetch_fear_greed(live=False))
    second = asyncio.run(connector.fetch_fear_greed(live=False))

    assert isinstance(first, FearGreedReading)
    assert first == second
    assert first.value == 48
    assert first.classification_es == "Neutral"
    assert first.raw_classification == "Neutral"
    assert first.dca_multiplier == 1.0
    assert first.signal_es == "Sentimiento equilibrado: DCA estándar"
    assert first.updated_at == "2026-01-30T00:00:00+00:00"
    assert first.source == "alternative-me-fallback"
    assert first.is_live is False


def test_sentiment_connector_live_cache_and_force_refresh(
    tmp_path: Path,
    monkeypatch: object,
) -> None:
    cache = SQLiteQuoteCache(tmp_path / "sentiment_cache.db", ttl_sec=300)
    calls: list[str] = []
    responses = [
        {
            "name": "Fear and Greed Index",
            "data": [
                {
                    "value": "19",
                    "value_classification": "Extreme Fear",
                    "timestamp": "1738195200",
                }
            ],
            "metadata": {"error": None},
        },
        {
            "name": "Fear and Greed Index",
            "data": [
                {
                    "value": "82",
                    "value_classification": "Extreme Greed",
                    "timestamp": "1738281600",
                }
            ],
            "metadata": {"error": None},
        },
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        payload = responses[min(len(calls) - 1, len(responses) - 1)]
        return httpx.Response(200, json=payload)

    _patch_async_client(monkeypatch, handler)
    connector = SentimentConnector(cache=cache)

    live_first = asyncio.run(connector.fetch_fear_greed(live=True))
    assert len(calls) == 1
    assert calls[0] == FNG_URL
    assert live_first.value == 19
    assert live_first.classification_es == "Miedo Extremo"
    assert live_first.raw_classification == "Extreme Fear"
    assert live_first.dca_multiplier == 1.25
    assert live_first.updated_at == "2025-01-30T00:00:00+00:00"
    assert live_first.source == "alternative-me-live"
    assert live_first.is_live is True

    cached_raw = cache.get(CACHE_KEY)
    assert isinstance(cached_raw, dict)
    assert cached_raw["value"] == 19

    # Cache hit: no debe disparar petición HTTP nueva
    cached_second = asyncio.run(connector.fetch_fear_greed(live=True))
    assert len(calls) == 1
    assert cached_second == live_first

    # force_refresh=True: ignora caché y refresca desde alternative.me
    refreshed = asyncio.run(connector.fetch_fear_greed(live=True, force_refresh=True))
    assert len(calls) == 2
    assert refreshed.value == 82
    assert refreshed.classification_es == "Codicia Extrema"
    assert refreshed.raw_classification == "Extreme Greed"
    assert refreshed.dca_multiplier == 0.75
    assert refreshed.source == "alternative-me-live"
    assert refreshed.is_live is True


def test_sentiment_connector_degrades_on_http_timeout_and_invalid_json(
    tmp_path: Path,
    monkeypatch: object,
) -> None:
    cache = SQLiteQuoteCache(tmp_path / "sentiment_err.db", ttl_sec=300)
    connector = SentimentConnector(cache=cache)

    def handler_500(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "upstream down"})

    _patch_async_client(monkeypatch, handler_500)
    res_500 = asyncio.run(connector.fetch_fear_greed(live=True))
    assert res_500.is_live is False
    assert res_500.source == "alternative-me-fallback"
    assert res_500.value == 48
    assert cache.get(CACHE_KEY) is None

    def handler_timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    _patch_async_client(monkeypatch, handler_timeout)
    res_timeout = asyncio.run(connector.fetch_fear_greed(live=True))
    assert res_timeout.is_live is False
    assert res_timeout.source == "alternative-me-fallback"
    assert res_timeout.value == 48

    def handler_bad_json(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>not json</html>")

    _patch_async_client(monkeypatch, handler_bad_json)
    res_bad_json = asyncio.run(connector.fetch_fear_greed(live=True))
    assert res_bad_json.is_live is False
    assert res_bad_json.value == 48

    def handler_invalid_shape(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [{"value": "invalid-int"}]})

    _patch_async_client(monkeypatch, handler_invalid_shape)
    res_invalid_shape = asyncio.run(connector.fetch_fear_greed(live=True))
    assert res_invalid_shape.is_live is False
    assert res_invalid_shape.value == 48


def test_crypto_scout_agent_backward_compatible_without_fear_greed() -> None:
    agent = CryptoScoutAgent()
    neutral_snapshot = SimpleNamespace(
        quotes=[
            SimpleNamespace(
                symbol="BTC/EUR",
                asset_class="crypto",
                price_eur=88450.0,
                change_24h_pct=1.0,
            )
        ]
    )
    prompt = agent.build_user_prompt(neutral_snapshot)
    fb = agent.build_fallback(neutral_snapshot)

    assert "F&G=" not in prompt
    assert fb["stance"] == "NEUTRAL"
    assert fb["score"] == 10
    assert fb["top_pick"] == "BTC/EUR"
    assert estimate_tokens(agent.system_prompt, prompt, json.dumps(fb, ensure_ascii=False)) <= 350

    malformed_fg_snapshot = SimpleNamespace(
        quotes=neutral_snapshot.quotes,
        fear_greed={"value": None},
    )
    assert agent.build_user_prompt(malformed_fg_snapshot) == prompt
    assert agent.build_fallback(malformed_fg_snapshot) == fb


def test_crypto_scout_agent_with_extreme_fear_and_extreme_greed_and_token_limit() -> None:
    agent = CryptoScoutAgent()
    base_quotes = [
        SimpleNamespace(
            symbol="BTC/EUR",
            asset_class="crypto",
            price_eur=88450.0,
            change_24h_pct=1.2,
        ),
        SimpleNamespace(
            symbol="ETH/EUR",
            asset_class="crypto",
            price_eur=3125.0,
            change_24h_pct=0.8,
        ),
        SimpleNamespace(
            symbol="SOL/EUR",
            asset_class="crypto",
            price_eur=184.5,
            change_24h_pct=-0.4,
        ),
    ]

    fear_reading = FearGreedReading(
        value=14,
        classification_es="Miedo Extremo",
        raw_classification="Extreme Fear",
        dca_multiplier=1.25,
        signal_es="Sesgo contrarian: acelerar DCA en descuentos",
        updated_at="2026-01-30T00:00:00+00:00",
        source="alternative-me-live",
        is_live=True,
    )
    greed_dict = {
        "value": 88,
        "classification_es": "Codicia Extrema",
        "dca_multiplier": 0.75,
    }

    snap_neutral = SimpleNamespace(quotes=base_quotes)
    snap_fear = SimpleNamespace(quotes=base_quotes, fear_greed=fear_reading)
    snap_greed = SimpleNamespace(quotes=base_quotes, fear_greed=greed_dict)

    fb_base = agent.build_fallback(snap_neutral)
    fb_fear = agent.build_fallback(snap_fear)
    fb_greed = agent.build_fallback(snap_greed)

    prompt_fear = agent.build_user_prompt(snap_fear)
    prompt_greed = agent.build_user_prompt(snap_greed)

    assert "| F&G=14/100 (Miedo Extremo, 1.25x)" in prompt_fear
    assert "| F&G=88/100 (Codicia Extrema, 0.75x)" in prompt_greed

    assert fb_fear["stance"] == "ACUMULAR"
    assert fb_fear["score"] > fb_base["score"]
    assert "Miedo Extremo" in fb_fear["rationale"]

    assert fb_greed["stance"] == "CAUTELA"
    assert fb_greed["score"] < fb_base["score"]
    assert fb_greed["score"] < 0
    assert "Codicia Extrema" in fb_greed["rationale"]

    for prompt, fb in ((prompt_fear, fb_fear), (prompt_greed, fb_greed)):
        compact_json = json.dumps(fb, ensure_ascii=False)
        assert estimate_tokens(agent.system_prompt, prompt, compact_json) <= 350

    provider = MicroModelProvider(settings=Settings(provider="quant", gemini_api_key=None))
    signal_fear = asyncio.run(agent.analyze(snap_fear, provider))
    signal_greed = asyncio.run(agent.analyze(snap_greed, provider))

    assert signal_fear.stance == "ACUMULAR"
    assert signal_greed.stance == "CAUTELA"
    assert signal_fear.score > signal_greed.score

    # Verifica también snapshot tipo dict y ejecución completa de run_swarm_briefing
    from micro_terminal.agents.swarm import run_swarm_briefing

    dict_snap = {"quotes": base_quotes, "fear_greed": fear_reading}
    plan = SimpleNamespace(weekly_eur=25.0, allocations=[], fee_shield_triggered=False)
    briefing = asyncio.run(
        run_swarm_briefing(
            dict_snap,
            plan,
            settings=Settings(provider="quant", gemini_api_key=None),
        )
    )
    crypto_sig = next(s for s in briefing.signals if s.asset_class == "crypto")
    assert crypto_sig.stance == "ACUMULAR"
    assert crypto_sig.score == signal_fear.score
    assert "Miedo Extremo" in crypto_sig.rationale
