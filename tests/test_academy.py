"""Tests unitarios para la Academia Financiera integrada en micro-terminal."""

from __future__ import annotations

from micro_terminal.academy import (
    AcademyCatalog,
    AcademyLesson,
    RealEstateExplainer,
    get_academy_catalog,
    get_real_estate_glossary,
    list_lessons,
)


EXPECTED_SLUGS = [
    "bienes-raices-25eur",
    "quant-vs-quantum",
    "ruta-al-millon-realista",
    "tradingview-y-coinbase",
]

EXPECTED_CATEGORIES = {
    "bienes-raices-25eur": "bienes_raices",
    "quant-vs-quantum": "quant_quantum",
    "ruta-al-millon-realista": "estrategia_capital",
    "tradingview-y-coinbase": "ejecucion_herramientas",
}


def test_list_lessons_returns_expected_four_spanish_lessons() -> None:
    lessons = list_lessons()
    assert len(lessons) == 4
    assert all(isinstance(lesson, AcademyLesson) for lesson in lessons)
    assert [lesson.slug for lesson in lessons] == EXPECTED_SLUGS

    for lesson in lessons:
        assert lesson.category == EXPECTED_CATEGORIES[lesson.slug]
        assert lesson.read_time_min > 0
        assert lesson.title.strip() != ""
        assert lesson.summary.strip() != ""
        assert len(lesson.key_metrics) > 0
        assert all(metric.strip() != "" for metric in lesson.key_metrics)
        assert lesson.practical_25eur_rule.strip() != ""


def test_lessons_cover_core_concepts() -> None:
    by_slug = {lesson.slug: lesson for lesson in list_lessons()}

    re_lesson = by_slug["bienes-raices-25eur"]
    assert "MRL.MC" in re_lesson.summary
    assert "FFO" in re_lesson.summary
    assert "NAV" in re_lesson.summary

    quant_lesson = by_slug["quant-vs-quantum"]
    assert "QUBO" in quant_lesson.summary
    assert "QAOA" in quant_lesson.summary
    assert "Sharpe" in quant_lesson.summary

    million_lesson = by_slug["ruta-al-millon-realista"]
    assert "Step-Up DCA" in million_lesson.summary
    assert "Barbell" in million_lesson.summary

    tools_lesson = by_slug["tradingview-y-coinbase"]
    assert "TradingView" in tools_lesson.summary
    assert "Post-Only" in tools_lesson.summary
    assert "98" in tools_lesson.summary


def test_real_estate_glossary_includes_ffo_nav_and_spread() -> None:
    glossary = get_real_estate_glossary()
    assert len(glossary) >= 5
    assert all(isinstance(item, RealEstateExplainer) for item in glossary)

    concepts_joined = " | ".join(item.concept for item in glossary)
    assert "REIT" in concepts_joined
    assert "FFO" in concepts_joined
    assert "NAV" in concepts_joined
    assert "Spread" in concepts_joined
    assert "LTV" in concepts_joined

    for item in glossary:
        assert item.plain_spanish.strip() != ""
        assert item.formula_hint.strip() != ""
        assert item.good_threshold.strip() != ""
        assert item.why_it_matters_for_25eur.strip() != ""


def test_get_academy_catalog_combines_lessons_and_glossary() -> None:
    catalog = get_academy_catalog()
    assert isinstance(catalog, AcademyCatalog)
    assert [lesson.slug for lesson in catalog.lessons] == EXPECTED_SLUGS
    assert len(catalog.real_estate_glossary) >= 5
