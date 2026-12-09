"""Pruebas unitarias para el libro mayor de cartera (PortfolioLedger)."""

from __future__ import annotations

import csv
import io
from pathlib import Path

import pytest

from micro_terminal.dca import build_weekly_plan
from micro_terminal.portfolio import (
    HoldingPosition,
    PortfolioLedger,
    PortfolioSummary,
    TradeCreate,
    TradeRecord,
)


def test_record_weekly_25_eur_trades_net_units_and_fee_pct(tmp_path: Path) -> None:
    """Registra compras semanales de 25 EUR calculando unidades netas y % comisión."""
    db_path = tmp_path / "nested" / "portfolio.db"
    ledger = PortfolioLedger(db_path=db_path)
    assert db_path.exists()

    trade1 = ledger.record_trade(
        TradeCreate(
            symbol=" btc/eur ",
            asset_class="crypto",
            amount_eur=25.0,
            price_eur=50000.0,
            fee_eur=0.25,
            broker="Coinbase",
            notes="Semana 1 DCA",
        )
    )
    assert isinstance(trade1, TradeRecord)
    assert trade1.symbol == "BTC/EUR"
    assert trade1.units == round((25.0 - 0.25) / 50000.0, 8)
    assert trade1.effective_fee_pct == 1.0
    assert "T" in trade1.created_at

    trade2 = ledger.record_trade(
        TradeCreate(
            symbol="vwce.de",
            asset_class="equities",
            amount_eur=25.0,
            price_eur=125.0,
            fee_eur=0.0,
            broker="TradeRepublic",
        )
    )
    assert trade2.symbol == "VWCE.DE"
    assert trade2.units == 0.2
    assert trade2.effective_fee_pct == 0.0

    listed = ledger.list_trades()
    assert [t.id for t in listed] == [trade2.id, trade1.id]

    with pytest.raises(ValueError):
        ledger.record_trade(
            TradeCreate(
                symbol="BTC/EUR",
                asset_class="crypto",
                amount_eur=25.0,
                price_eur=50000.0,
                fee_eur=25.0,
            )
        )


def test_high_fees_negative_pnl_and_price_map_valuation(tmp_path: Path) -> None:
    """Comisiones altas producen P&L negativo a precio constante y price_map revaloriza."""
    ledger = PortfolioLedger(tmp_path / "ledger.db")

    ledger.record_trade(
        TradeCreate(
            symbol="VWCE.DE",
            asset_class="equities",
            amount_eur=25.0,
            price_eur=100.0,
            fee_eur=2.5,
        )
    )

    summary_at_entry = ledger.summarize()
    assert isinstance(summary_at_entry, PortfolioSummary)
    assert summary_at_entry.trades_count == 1
    assert summary_at_entry.total_invested_eur == 25.0
    assert summary_at_entry.total_fees_eur == 2.5
    assert summary_at_entry.fee_drag_pct == 10.0
    assert summary_at_entry.total_market_value_eur == 22.5
    assert summary_at_entry.total_pnl_eur == -2.5
    assert summary_at_entry.total_pnl_pct == -10.0

    pos = summary_at_entry.positions[0]
    assert isinstance(pos, HoldingPosition)
    assert pos.pnl_eur == -2.5
    assert pos.weight_pct == 100.0

    # Valoración con price_map case-insensitive (+20% sobre precio de entrada -> 120 EUR)
    summary_revalued = ledger.summarize(price_map={"vwce.de": 120.0})
    assert summary_revalued.total_market_value_eur == 27.0
    assert summary_revalued.total_pnl_eur == 2.0
    assert summary_revalued.total_pnl_pct == 8.0
    assert summary_revalued.positions[0].current_price_eur == 120.0


def test_holdings_by_class_maps_forex_and_integrates_with_dca(tmp_path: Path) -> None:
    """holdings_by_class incluye las 5 claves y mapea 'forex' -> 'forex_cash'."""
    ledger = PortfolioLedger(tmp_path / "classes.db")

    ledger.record_trade(
        TradeCreate(
            symbol="EUR/USD",
            asset_class="forex",
            amount_eur=25.0,
            price_eur=1.0,
            fee_eur=0.0,
        )
    )
    ledger.record_trade(
        TradeCreate(
            symbol="BTC/EUR",
            asset_class="crypto",
            amount_eur=25.0,
            price_eur=50000.0,
            fee_eur=0.0,
        )
    )

    summary = ledger.summarize()
    expected_keys = {"equities", "bonds", "real_estate", "crypto", "forex_cash"}
    assert set(summary.holdings_by_class.keys()) == expected_keys
    assert summary.holdings_by_class["forex_cash"] == 25.0
    assert summary.holdings_by_class["crypto"] == 25.0
    assert summary.holdings_by_class["equities"] == 0.0
    assert summary.holdings_by_class["bonds"] == 0.0
    assert summary.holdings_by_class["real_estate"] == 0.0

    # Compatibilidad directa con build_weekly_plan
    plan = build_weekly_plan(
        weekly_eur=25.0,
        profile="equilibrado",
        mode="rotation",
        current_holdings=summary.holdings_by_class,
    )
    assert plan.allocations[0].asset_class == "equities"


def test_delete_trade_and_export_csv(tmp_path: Path) -> None:
    """delete_trade borra por id y export_csv genera cabecera y filas válidas."""
    ledger = PortfolioLedger(tmp_path / "export.db")

    t1 = ledger.record_trade(
        TradeCreate(
            symbol="XEON.DE",
            asset_class="bonds",
            amount_eur=25.0,
            price_eur=140.0,
            fee_eur=0.0,
            broker="MyInvestor",
            notes="Reserva BCE",
        )
    )
    t2 = ledger.record_trade(
        TradeCreate(
            symbol="IWDP.L",
            asset_class="real_estate",
            amount_eur=25.0,
            price_eur=20.0,
            fee_eur=0.5,
            broker="DEGIRO",
            notes="REIT global",
        )
    )

    assert ledger.delete_trade(t1.id) is True
    assert ledger.delete_trade(t1.id) is False
    assert [t.id for t in ledger.list_trades()] == [t2.id]

    csv_content = ledger.export_csv()
    rows = list(csv.reader(io.StringIO(csv_content)))
    assert rows[0] == [
        "id",
        "created_at",
        "symbol",
        "asset_class",
        "amount_eur",
        "fee_eur",
        "price_eur",
        "units",
        "broker",
        "notes",
    ]
    assert len(rows) == 2
    assert rows[1][0] == str(t2.id)
    assert rows[1][2] == "IWDP.L"
    assert rows[1][3] == "real_estate"
    assert float(rows[1][4]) == 25.0
    assert float(rows[1][5]) == 0.5
    assert float(rows[1][6]) == 20.0
    assert float(rows[1][7]) == t2.units
    assert rows[1][8] == "DEGIRO"
    assert rows[1][9] == "REIT global"
