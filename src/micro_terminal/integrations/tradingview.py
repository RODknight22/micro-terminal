"""Indicadores técnicos estilo TradingView, URLs de gráficos y almacén SQLite de alertas."""

from __future__ import annotations

import math
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from urllib.parse import quote

from pydantic import BaseModel, Field, field_validator

_TV_SYMBOL_MAP: dict[str, str] = {
    "BTC/EUR": "COINBASE:BTCEUR",
    "BTC-EUR": "COINBASE:BTCEUR",
    "ETH/EUR": "COINBASE:ETHEUR",
    "ETH-EUR": "COINBASE:ETHEUR",
    "SOL/EUR": "COINBASE:SOLEUR",
    "SOL-EUR": "COINBASE:SOLEUR",
    "XRP/EUR": "COINBASE:XRPEUR",
    "XRP-EUR": "COINBASE:XRPEUR",
    "ADA/EUR": "COINBASE:ADAEUR",
    "ADA-EUR": "COINBASE:ADAEUR",
    "AVAX/EUR": "COINBASE:AVAXEUR",
    "AVAX-EUR": "COINBASE:AVAXEUR",
    "LINK/EUR": "COINBASE:LINKEUR",
    "LINK-EUR": "COINBASE:LINKEUR",
    "DOT/EUR": "COINBASE:DOTEUR",
    "DOT-EUR": "COINBASE:DOTEUR",
    "DOGE/EUR": "COINBASE:DOGEEUR",
    "DOGE-EUR": "COINBASE:DOGEEUR",
    "SUI/EUR": "COINBASE:SUIEUR",
    "SUI-EUR": "COINBASE:SUIEUR",
    "RENDER/EUR": "COINBASE:RENDEREUR",
    "RENDER-EUR": "COINBASE:RENDEREUR",
    "NEAR/EUR": "COINBASE:NEAREUR",
    "NEAR-EUR": "COINBASE:NEAREUR",
    "VWCE.DE": "XETR:VWCE",
    "VUAA.DE": "XETR:VUAA",
    "EQQQ.DE": "XETR:EQQQ",
    "SAP.DE": "XETR:SAP",
    "XEON.DE": "XETR:XEON",
    "EUNH.DE": "XETR:EUNH",
    "CSPX.L": "LSE:CSPX",
    "IWDP.L": "LSE:IWDP",
    "MEUD.PA": "EURONEXT:MEUD",
    "ASML.AS": "EURONEXT:ASML",
    "MRL.MC": "BME:MRL",
    "COL.MC": "BME:COL",
    "SAN.MC": "BME:SAN",
    "IBE.MC": "BME:IBE",
    "ITX.MC": "BME:ITX",
    "MSFT": "NASDAQ:MSFT",
    "SPY": "AMEX:SPY",
    "PLTR": "NASDAQ:PLTR",
    "IONQ": "NYSE:IONQ",
    "NVDA": "NASDAQ:NVDA",
    "QCOM": "NASDAQ:QCOM",
    "MP": "NYSE:MP",
    "AMD": "NASDAQ:AMD",
    "AVGO": "NASDAQ:AVGO",
    "TSM": "NYSE:TSM",
    "RGTI": "NASDAQ:RGTI",
    "QBTS": "NYSE:QBTS",
    "AAPL": "NASDAQ:AAPL",
    "GOOGL": "NASDAQ:GOOGL",
    "AMZN": "NASDAQ:AMZN",
    "META": "NASDAQ:META",
    "TSLA": "NASDAQ:TSLA",
    "O": "NYSE:O",
    "DE10Y": "TVC:DE10Y",
    "EUR/USD": "FX:EURUSD",
    "EUR/GBP": "FX:EURGBP",
    "EUR/CHF": "FX:EURCHF",
    "EUR/JPY": "FX:EURJPY",
    "EUR/MXN": "FX:EURMXN",
}

_COINGECKO_SLUG_MAP: dict[str, str] = {
    "BTC/EUR": "bitcoin",
    "BTC-EUR": "bitcoin",
    "ETH/EUR": "ethereum",
    "ETH-EUR": "ethereum",
    "SOL/EUR": "solana",
    "SOL-EUR": "solana",
    "XRP/EUR": "xrp",
    "XRP-EUR": "xrp",
    "ADA/EUR": "cardano",
    "ADA-EUR": "cardano",
    "AVAX/EUR": "avalanche",
    "AVAX-EUR": "avalanche",
    "LINK/EUR": "chainlink",
    "LINK-EUR": "chainlink",
    "DOT/EUR": "polkadot",
    "DOT-EUR": "polkadot",
    "DOGE/EUR": "dogecoin",
    "DOGE-EUR": "dogecoin",
    "SUI/EUR": "sui",
    "SUI-EUR": "sui",
    "RENDER/EUR": "render",
    "RENDER-EUR": "render",
    "NEAR/EUR": "near",
    "NEAR-EUR": "near",
}


class TechnicalSummary(BaseModel):
    """Resumen técnico estilo TradingView para un instrumento financiero."""

    symbol: str
    last_price: float
    ema_12: float
    ema_26: float
    ema_trend: Literal["ALCISTA", "BAJISTA", "LATERAL"]
    rsi_14: float
    bollinger_zscore: float
    signal: Literal["COMPRA_DCA", "NEUTRAL", "SOBRECOMPRA"]
    rationale: str
    tradingview_url: str


class TradingViewAlert(BaseModel):
    """Alerta recibida desde webhook de TradingView o generada por estrategia."""

    id: int | None = None
    symbol: str = Field(min_length=1, max_length=40)
    action: Literal["BUY", "SELL", "ALERT"] = "ALERT"
    price: float = Field(default=0.0, ge=0.0, le=1_000_000_000.0, allow_inf_nan=False)
    strategy_name: str = Field(default="micro-terminal-tv", max_length=80)
    timeframe: str = Field(default="1D", max_length=20)
    note: str = Field(default="", max_length=400)
    received_at: str = ""

    @field_validator("symbol")
    @classmethod
    def _clean_symbol(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if not cleaned:
            raise ValueError("symbol no puede estar vacío.")
        if any(ord(ch) < 32 for ch in cleaned):
            raise ValueError("symbol contiene caracteres de control no permitidos.")
        return cleaned


class TradingViewSignalsBundle(BaseModel):
    """Paquete combinado de resúmenes técnicos y alertas recientes de TradingView."""

    summaries: list[TechnicalSummary]
    recent_alerts: list[TradingViewAlert]


def resolve_tradingview_url(symbol: str) -> str:
    """Mapea un ticker local al enlace oficial de gráfico TradingView."""
    clean = symbol.strip().upper()
    if clean in _TV_SYMBOL_MAP:
        tv_symbol = _TV_SYMBOL_MAP[clean]
    elif clean.endswith(".DE"):
        tv_symbol = f"XETR:{clean[:-3]}"
    elif clean.endswith(".MC"):
        tv_symbol = f"BME:{clean[:-3]}"
    elif clean.endswith(".L"):
        tv_symbol = f"LSE:{clean[:-2]}"
    elif clean.endswith(".PA") or clean.endswith(".AS"):
        tv_symbol = f"EURONEXT:{clean[:-3]}"
    elif clean.endswith("-EUR") or clean.endswith("/EUR"):
        base = clean[:-4]
        tv_symbol = f"COINBASE:{base}EUR"
    elif "/" in clean:
        tv_symbol = f"FX:{clean.replace('/', '')}"
    else:
        tv_symbol = clean
    return f"https://www.tradingview.com/chart/?symbol={quote(tv_symbol, safe=':')}"


def resolve_market_info_url(symbol: str, asset_class: str = "") -> str:
    """Devuelve una URL pública de ficha de activo (CoinGecko, Yahoo Finance o TradingView)."""
    clean = symbol.strip().upper()
    if clean in _COINGECKO_SLUG_MAP:
        return f"https://www.coingecko.com/en/coins/{_COINGECKO_SLUG_MAP[clean]}"
    if clean == "DE10Y":
        return "https://www.tradingview.com/symbols/TVC-DE10Y/"
    if "/" in clean and (asset_class == "forex" or not clean.endswith("/EUR")):
        return f"https://finance.yahoo.com/quote/{quote(clean.replace('/', ''), safe='')}=X"
    if clean.endswith("-EUR") or clean.endswith("/EUR"):
        base = clean[:-4].lower()
        return f"https://www.coingecko.com/en/search?query={quote(base, safe='')}"
    return f"https://finance.yahoo.com/quote/{quote(clean, safe='')}"


def compute_ema(prices: list[float], period: int = 12) -> float:
    """Calcula la Media Móvil Exponencial (EMA) sin dependencias externas."""
    if not prices:
        return 0.0
    if period <= 1:
        return float(prices[-1])

    alpha = 2.0 / (period + 1.0)
    if len(prices) >= period:
        ema = sum(float(p) for p in prices[:period]) / period
        tail = prices[period:]
    else:
        ema = float(prices[0])
        tail = prices[1:]

    for price in tail:
        ema = (float(price) * alpha) + (ema * (1.0 - alpha))
    return ema


def compute_rsi(prices: list[float], period: int = 14) -> float:
    """Calcula el RSI suavizado de Wilder (0..100) estilo TradingView."""
    if len(prices) < 2:
        return 50.0

    deltas = [float(prices[i]) - float(prices[i - 1]) for i in range(1, len(prices))]
    gains = [max(d, 0.0) for d in deltas]
    losses = [max(-d, 0.0) for d in deltas]

    if period <= 0:
        period = 14

    if len(deltas) >= period:
        avg_gain = sum(gains[:period]) / period
        avg_loss = sum(losses[:period]) / period
        for gain, loss in zip(gains[period:], losses[period:]):
            avg_gain = ((avg_gain * (period - 1)) + gain) / period
            avg_loss = ((avg_loss * (period - 1)) + loss) / period
    else:
        avg_gain = sum(gains) / len(gains)
        avg_loss = sum(losses) / len(losses)

    if avg_gain == 0.0 and avg_loss == 0.0:
        return 50.0
    if avg_loss == 0.0:
        return 100.0
    if avg_gain == 0.0:
        return 0.0

    rs = avg_gain / avg_loss
    rsi = 100.0 - (100.0 / (1.0 + rs))
    return round(min(100.0, max(0.0, rsi)), 2)


def compute_bollinger_zscore(prices: list[float], period: int = 20) -> float:
    """Calcula el Z-Score del último precio respecto a la media y desviación estándar."""
    if len(prices) < 2:
        return 0.0
    if period <= 0:
        period = 20

    window = [float(p) for p in (prices[-period:] if len(prices) >= period else prices)]
    mean = sum(window) / len(window)
    variance = sum((p - mean) ** 2 for p in window) / len(window)
    std = math.sqrt(variance)
    if std == 0.0:
        return 0.0

    zscore = (float(prices[-1]) - mean) / std
    return round(zscore, 4)


def build_tv_technical_summary(symbol: str, prices: list[float]) -> TechnicalSummary:
    """Construye un resumen técnico completo y accionable para DCA semanal."""
    last_price = round(float(prices[-1]), 4) if prices else 0.0
    ema_12_raw = compute_ema(prices, period=12)
    ema_26_raw = compute_ema(prices, period=26)
    ema_12 = round(ema_12_raw, 4)
    ema_26 = round(ema_26_raw, 4)
    rsi_14 = compute_rsi(prices, period=14)
    zscore = compute_bollinger_zscore(prices, period=20)

    if ema_26_raw > 0.0:
        rel_diff = (ema_12_raw - ema_26_raw) / ema_26_raw
    else:
        rel_diff = 0.0

    if rel_diff > 0.002:
        ema_trend: Literal["ALCISTA", "BAJISTA", "LATERAL"] = "ALCISTA"
    elif rel_diff < -0.002:
        ema_trend = "BAJISTA"
    else:
        ema_trend = "LATERAL"

    if rsi_14 >= 70.0 or zscore >= 2.0:
        signal: Literal["COMPRA_DCA", "NEUTRAL", "SOBRECOMPRA"] = "SOBRECOMPRA"
        rationale = (
            f"Lectura extendida (RSI {rsi_14:.1f}, Z-Score {zscore:+.2f}); "
            "evitar perseguir precio y esperar retroceso hacia la media."
        )
    elif rsi_14 <= 42.0 or zscore <= -1.0 or (ema_trend == "ALCISTA" and rsi_14 <= 60.0 and zscore <= 1.2):
        signal = "COMPRA_DCA"
        if rsi_14 <= 42.0 or zscore <= -1.0:
            rationale = (
                f"Retroceso atractivo (RSI {rsi_14:.1f}, Z-Score {zscore:+.2f}); "
                "zona favorable para tramo semanal DCA."
            )
        else:
            rationale = (
                f"Tendencia {ema_trend} controlada (RSI {rsi_14:.1f}, Z-Score {zscore:+.2f}); "
                "continuidad apta para DCA."
            )
    else:
        signal = "NEUTRAL"
        rationale = (
            f"Momentum equilibrado ({ema_trend}, RSI {rsi_14:.1f}, Z-Score {zscore:+.2f}); "
            "mantener aportación programada sin sobreponderar."
        )

    return TechnicalSummary(
        symbol=symbol,
        last_price=last_price,
        ema_12=ema_12,
        ema_26=ema_26,
        ema_trend=ema_trend,
        rsi_14=rsi_14,
        bollinger_zscore=zscore,
        signal=signal,
        rationale=rationale,
        tradingview_url=resolve_tradingview_url(symbol),
    )


class TradingViewWebhookStore:
    """Almacén SQLite ligero para persistir y consultar alertas webhook de TradingView."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        try:
            conn.execute("PRAGMA busy_timeout = 5000")
            conn.execute("PRAGMA journal_mode = WAL")
        except sqlite3.Error:
            pass
        return conn

    def _init_db(self) -> None:
        conn = self._connect()
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS tv_alerts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT NOT NULL,
                    action TEXT NOT NULL,
                    price REAL NOT NULL,
                    strategy_name TEXT NOT NULL,
                    timeframe TEXT NOT NULL,
                    note TEXT NOT NULL,
                    received_at TEXT NOT NULL
                )
                """
            )
            conn.commit()
        finally:
            conn.close()

    def save_alert(self, alert: TradingViewAlert) -> TradingViewAlert:
        """Guarda una alerta en SQLite y devuelve el registro con id y timestamp."""
        received_at = alert.received_at.strip() or datetime.now(UTC).isoformat()
        clean_symbol = alert.symbol.strip().upper()
        conn = self._connect()
        try:
            cursor = conn.execute(
                """
                INSERT INTO tv_alerts (symbol, action, price, strategy_name, timeframe, note, received_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    clean_symbol,
                    alert.action,
                    float(alert.price),
                    alert.strategy_name.strip() or "micro-terminal-tv",
                    alert.timeframe.strip() or "1D",
                    alert.note.strip(),
                    received_at,
                ),
            )
            conn.commit()
            row_id = int(cursor.lastrowid) if cursor.lastrowid is not None else None
        finally:
            conn.close()

        return alert.model_copy(
            update={"id": row_id, "symbol": clean_symbol, "received_at": received_at}
        )

    def list_recent(self, limit: int = 20) -> list[TradingViewAlert]:
        """Lista las alertas más recientes ordenadas de la última a la más antigua."""
        safe_limit = min(500, max(1, int(limit)))
        conn = self._connect()
        try:
            rows = conn.execute(
                """
                SELECT id, symbol, action, price, strategy_name, timeframe, note, received_at
                FROM tv_alerts
                ORDER BY id DESC
                LIMIT ?
                """,
                (safe_limit,),
            ).fetchall()
        finally:
            conn.close()

        return [
            TradingViewAlert(
                id=int(row[0]),
                symbol=str(row[1]),
                action=str(row[2]),  # type: ignore[arg-type]
                price=float(row[3]),
                strategy_name=str(row[4]),
                timeframe=str(row[5]),
                note=str(row[6]),
                received_at=str(row[7]),
            )
            for row in rows
        ]


def default_demo_series() -> dict[str, list[float]]:
    """Series diarias realistas de 30 sesiones para los 5 activos núcleo del terminal."""
    return {
        "BTC/EUR": [
            84100.0, 84350.0, 84620.0, 84280.0, 84910.0,
            85300.0, 85740.0, 85420.0, 85980.0, 86410.0,
            86150.0, 86780.0, 87120.0, 86890.0, 87350.0,
            87600.0, 87220.0, 87840.0, 88110.0, 87790.0,
            88240.0, 88510.0, 88190.0, 88620.0, 88380.0,
            88750.0, 88590.0, 88920.0, 88680.0, 88450.0,
        ],
        "VWCE.DE": [
            128.4, 128.7, 129.0, 128.8, 129.3,
            129.6, 129.9, 129.7, 130.2, 130.6,
            130.4, 130.9, 131.3, 131.1, 131.6,
            132.0, 131.8, 132.4, 132.7, 132.5,
            133.0, 133.4, 133.2, 133.6, 133.9,
            134.1, 133.8, 134.2, 134.0, 134.35,
        ],
        "MRL.MC": [
            11.42, 11.38, 11.34, 11.39, 11.31,
            11.27, 11.22, 11.25, 11.18, 11.14,
            11.16, 11.10, 11.05, 11.08, 11.02,
            10.97, 10.99, 10.93, 10.89, 10.91,
            10.86, 10.82, 10.85, 10.79, 10.76,
            10.78, 10.73, 10.70, 10.72, 10.68,
        ],
        "EUR/USD": [
            1.0885, 1.0879, 1.0882, 1.0874, 1.0869,
            1.0873, 1.0865, 1.0861, 1.0866, 1.0858,
            1.0854, 1.0859, 1.0852, 1.0848, 1.0855,
            1.0850, 1.0846, 1.0851, 1.0849, 1.0853,
            1.0847, 1.0844, 1.0850, 1.0848, 1.0852,
            1.0849, 1.0854, 1.0851, 1.0849, 1.0852,
        ],
        "XEON.DE": [
            142.10, 142.15, 142.20, 142.25, 142.30,
            142.35, 142.40, 142.45, 142.50, 142.55,
            142.60, 142.65, 142.70, 142.75, 142.80,
            142.85, 142.90, 142.95, 143.00, 143.05,
            143.10, 143.15, 143.20, 143.25, 143.30,
            143.35, 143.40, 143.45, 143.50, 143.55,
        ],
    }


def build_default_tv_signals(
    price_overrides: dict[str, float] | None = None,
    series_overrides: dict[str, list[float]] | None = None,
) -> list[TechnicalSummary]:
    """Genera los resúmenes técnicos TradingView para los 5 activos núcleo.

    Si se pasan `series_overrides` con al menos 15 precios positivos para un símbolo
    (búsqueda insensible a mayúsculas), sustituye la serie demo por la serie real.
    Si se pasan `price_overrides` (precios en vivo), sustituye el último cierre
    ajustando suavemente la serie para que RSI y Z-Score reflejen el precio real.
    """
    overrides = {
        k.strip().upper(): float(v)
        for k, v in (price_overrides or {}).items()
        if v is not None and math.isfinite(float(v)) and float(v) > 0.0
    }
    series_map: dict[str, list[float]] = {}
    for key, raw_series in (series_overrides or {}).items():
        if not raw_series:
            continue
        clean_series = [
            float(p)
            for p in raw_series
            if p is not None and math.isfinite(float(p)) and float(p) > 0.0
        ]
        if len(clean_series) >= 15:
            series_map[key.strip().upper()] = clean_series

    summaries: list[TechnicalSummary] = []
    for symbol, prices in default_demo_series().items():
        series = list(series_map.get(symbol.upper(), prices))
        live_price = overrides.get(symbol.upper())
        if live_price is not None and series and series[-1] > 0:
            # Escalado suave solo si el precio en vivo difiere mucho de la serie base
            ratio = live_price / series[-1]
            if ratio < 0.7 or ratio > 1.3:
                series = [round(p * ratio, 4) for p in series[:-1]] + [round(live_price, 4)]
            else:
                series[-1] = round(live_price, 4)
        summaries.append(build_tv_technical_summary(symbol, series))
    return summaries
