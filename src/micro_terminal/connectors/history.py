"""Conector de velas históricas multi-activo normalizadas en EUR con caché SQLite TTL."""

from __future__ import annotations

import csv
import io
import math
import random
import sqlite3
import time
import zlib
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

from pydantic import BaseModel

try:
    import httpx
except ImportError:  # pragma: no cover
    httpx = None  # type: ignore[assignment]

COINBASE_CANDLES_URL = (
    "https://api.exchange.coinbase.com/products/{product_id}/candles?granularity=86400"
)
YAHOO_CHART_HISTORY_URL = (
    "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?interval={interval}&range={range}"
)
STOOQ_CSV_URL = "https://stooq.com/q/d/l/?s={symbol}&i={interval}"

ChartRange = Literal["1M", "3M", "6M", "1Y", "5Y", "MAX"]
ChartInterval = Literal["1d", "1wk", "1mo"]

_DEFAULT_FX_RATES: dict[str, float] = {
    "USD": 1.085,
    "GBP": 0.855,
    "CHF": 0.9468,
    "JPY": 162.45,
    "MXN": 21.38,
    "CAD": 1.492,
    "AUD": 1.664,
}

_YAHOO_FX_MAP: dict[str, str] = {
    "EUR/USD": "EURUSD=X",
    "EUR/GBP": "EURGBP=X",
    "EUR/CHF": "EURCHF=X",
    "EUR/JPY": "EURJPY=X",
    "EUR/MXN": "EURMXN=X",
}

_KNOWN_BASE_PRICES_EUR: dict[str, float] = {
    "BTC/EUR": 88450.0,
    "ETH/EUR": 3125.0,
    "SOL/EUR": 184.5,
    "XRP/EUR": 2.34,
    "ADA/EUR": 0.892,
    "AVAX/EUR": 34.2,
    "LINK/EUR": 21.6,
    "DOT/EUR": 6.45,
    "DOGE/EUR": 0.314,
    "SUI/EUR": 3.85,
    "RENDER/EUR": 6.9,
    "NEAR/EUR": 5.15,
    "VWCE.DE": 134.35,
    "CSPX.L": 558.2,
    "MEUD.PA": 238.9,
    "ASML.AS": 684.5,
    "MSFT": 394.8,
    "SPY": 552.4,
    "VUAA.DE": 108.65,
    "PLTR": 76.4,
    "IONQ": 34.8,
    "NVDA": 126.9,
    "QCOM": 149.3,
    "MP": 21.45,
    "AMD": 112.6,
    "AVGO": 204.5,
    "TSM": 182.3,
    "RGTI": 9.85,
    "QBTS": 6.4,
    "AAPL": 218.5,
    "GOOGL": 176.2,
    "AMZN": 206.8,
    "META": 594.0,
    "TSLA": 352.4,
    "EQQQ.DE": 472.3,
    "SAP.DE": 248.6,
    "SAN.MC": 5.18,
    "IBE.MC": 13.62,
    "ITX.MC": 51.4,
    "XEON.DE": 143.55,
    "EUNH.DE": 112.4,
    "DE10Y": 100.0,
    "IWDP.L": 23.6,
    "MRL.MC": 10.68,
    "COL.MC": 5.82,
    "O": 52.1,
    "EUR/USD": 1.0852,
    "EUR/GBP": 0.8542,
    "EUR/CHF": 0.9468,
    "EUR/JPY": 162.45,
    "EUR/MXN": 21.38,
}

_OFFLINE_END_DATE = date(2026, 1, 30)


class HistoricalCandle(BaseModel):
    """Vela histórica diaria o semanal con cierre normalizado en EUR."""

    date: str
    close_eur: float


class HistoricalSeries(BaseModel):
    """Serie histórica ordenada cronológicamente de un instrumento financiero."""

    symbol: str
    interval: Literal["1d", "1wk"]
    candles: list[HistoricalCandle]
    source: str
    is_live: bool

    def closes(self) -> list[float]:
        """Devuelve la lista cronológica de precios de cierre en EUR."""
        return [c.close_eur for c in self.candles]


class OhlcvCandle(BaseModel):
    """Vela OHLCV completa normalizada en EUR para terminal gráfica interactiva."""

    date: str
    open_eur: float
    high_eur: float
    low_eur: float
    close_eur: float
    volume: float = 0.0


class OhlcvChartSeries(BaseModel):
    """Serie OHLCV multi-rango (1M..MAX) con métricas de periodo."""

    symbol: str
    range_key: ChartRange
    interval: ChartInterval
    candles: list[OhlcvCandle]
    period_change_pct: float
    period_high_eur: float
    period_low_eur: float
    first_date: str
    last_date: str
    source: str
    is_live: bool


class SQLiteCandleStore:
    """Almacén SQLite con TTL para velas históricas multi-activo en EUR."""

    def __init__(self, db_path: Path | str, ttl_sec: int = 21600) -> None:
        self.db_path = Path(db_path)
        self.ttl_sec = max(0, int(ttl_sec))
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.execute("PRAGMA busy_timeout = 5000")
        return conn

    def _init_db(self) -> None:
        try:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS historical_candles (
                        symbol TEXT,
                        interval TEXT,
                        ts_date TEXT,
                        close_eur REAL NOT NULL,
                        source TEXT NOT NULL,
                        updated_at REAL NOT NULL,
                        PRIMARY KEY (symbol, interval, ts_date)
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS historical_ohlcv (
                        symbol TEXT,
                        range_key TEXT,
                        interval TEXT NOT NULL,
                        ts_date TEXT,
                        open_eur REAL NOT NULL,
                        high_eur REAL NOT NULL,
                        low_eur REAL NOT NULL,
                        close_eur REAL NOT NULL,
                        volume REAL NOT NULL DEFAULT 0.0,
                        source TEXT NOT NULL,
                        updated_at REAL NOT NULL,
                        PRIMARY KEY (symbol, range_key, ts_date)
                    )
                    """
                )
                conn.commit()
            finally:
                conn.close()
        except Exception:
            return

    def get_series(
        self,
        symbol: str,
        interval: Literal["1d", "1wk"],
        min_points: int = 1,
        ignore_ttl: bool = False,
    ) -> HistoricalSeries | None:
        """Recupera una serie histórica si cumple `min_points` y frescura TTL (salvo `ignore_ttl`)."""
        clean_symbol = symbol.strip().upper()
        safe_min = max(1, int(min_points))
        if not ignore_ttl and self.ttl_sec <= 0:
            return None

        try:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT ts_date, close_eur, source, updated_at
                    FROM historical_candles
                    WHERE symbol = ? AND interval = ?
                    ORDER BY ts_date ASC
                    """,
                    (clean_symbol, interval),
                ).fetchall()
            finally:
                conn.close()

            if len(rows) < safe_min:
                return None

            latest_updated_at = max(float(row[3]) for row in rows)
            is_expired = (self.ttl_sec <= 0) or ((time.time() - latest_updated_at) > self.ttl_sec)
            if not ignore_ttl and is_expired:
                return None

            latest_source = str(max(rows, key=lambda r: (float(r[3]), str(r[0])))[2])
            candles = [
                HistoricalCandle(date=str(row[0]), close_eur=float(row[1]))
                for row in rows
                if math.isfinite(float(row[1])) and float(row[1]) > 0.0
            ]
            if len(candles) < safe_min:
                return None

            is_live = (not is_expired) and ("fallback" not in latest_source.lower())
            return HistoricalSeries(
                symbol=clean_symbol,
                interval=interval,
                candles=candles,
                source=latest_source,
                is_live=is_live,
            )
        except Exception:
            return None

    def save_series(
        self,
        symbol: str,
        interval: Literal["1d", "1wk"],
        candles: list[HistoricalCandle],
        source: str,
    ) -> None:
        """Guarda o actualiza velas históricas en SQLite tolerando errores de disco."""
        clean_symbol = symbol.strip().upper()
        valid_candles = [
            c
            for c in candles
            if c.date.strip() and math.isfinite(c.close_eur) and c.close_eur > 0.0
        ]
        if not valid_candles:
            return

        now = time.time()
        params = [
            (clean_symbol, interval, c.date.strip(), float(c.close_eur), source, now)
            for c in valid_candles
        ]
        try:
            conn = self._connect()
            try:
                conn.executemany(
                    """
                    INSERT INTO historical_candles (
                        symbol, interval, ts_date, close_eur, source, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(symbol, interval, ts_date) DO UPDATE SET
                        close_eur = excluded.close_eur,
                        source = excluded.source,
                        updated_at = excluded.updated_at
                    """,
                    params,
                )
                conn.commit()
            finally:
                conn.close()
        except Exception:
            return

    def get_ohlcv_series(
        self,
        symbol: str,
        range_key: ChartRange,
        ignore_ttl: bool = False,
    ) -> OhlcvChartSeries | None:
        """Recupera velas OHLCV cacheadas en SQLite para un rango concreto."""
        clean_symbol = symbol.strip().upper()
        if not ignore_ttl and self.ttl_sec <= 0:
            return None
        try:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT interval, ts_date, open_eur, high_eur, low_eur, close_eur,
                           volume, source, updated_at
                    FROM historical_ohlcv
                    WHERE symbol = ? AND range_key = ?
                    ORDER BY ts_date ASC
                    """,
                    (clean_symbol, range_key),
                ).fetchall()
            finally:
                conn.close()

            if not rows:
                return None

            latest_updated_at = max(float(row[8]) for row in rows)
            is_expired = (self.ttl_sec <= 0) or ((time.time() - latest_updated_at) > self.ttl_sec)
            if not ignore_ttl and is_expired:
                return None

            newest_row = max(rows, key=lambda r: (float(r[8]), str(r[1])))
            latest_interval_raw = str(newest_row[0])
            latest_interval: ChartInterval = (
                latest_interval_raw
                if latest_interval_raw in {"1d", "1wk", "1mo"}
                else "1d"
            )  # type: ignore[assignment]
            latest_source = str(newest_row[7])

            candles: list[OhlcvCandle] = []
            for row in rows:
                o_v, h_v, l_v, c_v, vol_v = (
                    float(row[2]),
                    float(row[3]),
                    float(row[4]),
                    float(row[5]),
                    float(row[6]),
                )
                if not all(math.isfinite(x) and x > 0.0 for x in (o_v, h_v, l_v, c_v)):
                    continue
                candles.append(
                    OhlcvCandle(
                        date=str(row[1]),
                        open_eur=o_v,
                        high_eur=max(o_v, h_v, l_v, c_v),
                        low_eur=min(o_v, h_v, l_v, c_v),
                        close_eur=c_v,
                        volume=vol_v if math.isfinite(vol_v) and vol_v >= 0 else 0.0,
                    )
                )

            if not candles:
                return None

            is_live = (not is_expired) and ("fallback" not in latest_source.lower())
            return _build_ohlcv_chart_series(
                clean_symbol,
                range_key,
                latest_interval,
                candles,
                source=latest_source,
                is_live=is_live,
            )
        except Exception:
            return None

    def save_ohlcv_series(
        self,
        symbol: str,
        range_key: ChartRange,
        interval: ChartInterval,
        candles: list[OhlcvCandle],
        source: str,
    ) -> None:
        """Guarda velas OHLCV en `historical_ohlcv` reemplazando instantánea previa del rango."""
        clean_symbol = symbol.strip().upper()
        valid = [
            c
            for c in candles
            if c.date.strip()
            and all(
                math.isfinite(x) and x > 0.0
                for x in (c.open_eur, c.high_eur, c.low_eur, c.close_eur)
            )
        ]
        if not valid:
            return

        now = time.time()
        params = [
            (
                clean_symbol,
                range_key,
                interval,
                c.date.strip(),
                float(c.open_eur),
                float(max(c.open_eur, c.high_eur, c.low_eur, c.close_eur)),
                float(min(c.open_eur, c.high_eur, c.low_eur, c.close_eur)),
                float(c.close_eur),
                float(c.volume if math.isfinite(c.volume) and c.volume >= 0 else 0.0),
                source,
                now,
            )
            for c in valid
        ]
        try:
            conn = self._connect()
            try:
                conn.execute(
                    "DELETE FROM historical_ohlcv WHERE symbol = ? AND range_key = ?",
                    (clean_symbol, range_key),
                )
                conn.executemany(
                    """
                    INSERT INTO historical_ohlcv (
                        symbol, range_key, interval, ts_date,
                        open_eur, high_eur, low_eur, close_eur, volume,
                        source, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    params,
                )
                conn.commit()
            finally:
                conn.close()
        except Exception:
            return


def _is_crypto_symbol(symbol: str) -> bool:
    clean = symbol.strip().upper()
    if clean in {"BTC/EUR", "ETH/EUR", "SOL/EUR", "BTC-EUR", "ETH-EUR", "SOL-EUR"}:
        return True
    return (clean.endswith("/EUR") or clean.endswith("-EUR")) and not clean.startswith("EUR")


def _is_fx_symbol(symbol: str) -> bool:
    clean = symbol.strip().upper()
    if clean in _YAHOO_FX_MAP or clean.endswith("=X"):
        return True
    return "/" in clean and not _is_crypto_symbol(clean)


def _to_coinbase_product_id(symbol: str) -> str:
    clean = symbol.strip().upper()
    return clean.replace("/", "-")


def _to_yahoo_symbol(symbol: str) -> str:
    clean = symbol.strip().upper()
    if clean in _YAHOO_FX_MAP:
        return _YAHOO_FX_MAP[clean]
    if _is_crypto_symbol(clean):
        return clean.replace("/", "-")
    if "/" in clean:
        return f"{clean.replace('/', '')}=X"
    return clean


def _to_stooq_spec(symbol: str) -> tuple[str, str]:
    """Mapea un ticker del terminal al código Stooq CSV y su divisa esperada."""
    clean = symbol.strip().upper()
    if _is_fx_symbol(clean):
        return (clean.replace("/", "").replace("=X", "").lower(), "FX")
    if _is_crypto_symbol(clean):
        base = clean.split("/")[0].split("-")[0].lower()
        return (f"{base}eur.v", "EUR")
    if clean.endswith(".DE"):
        return (f"{clean[:-3].lower()}.de", "EUR")
    if clean.endswith(".MC"):
        return (f"{clean[:-3].lower()}.es", "EUR")
    if clean.endswith(".PA"):
        return (f"{clean[:-3].lower()}.fr", "EUR")
    if clean.endswith(".AS"):
        return (f"{clean[:-3].lower()}.nl", "EUR")
    if clean.endswith(".L"):
        return (f"{clean[:-2].lower()}.uk", "GBP")
    if "." not in clean and "/" not in clean:
        return (f"{clean.lower()}.us", "USD")
    return (clean.lower(), "EUR")


def _convert_to_eur(price: float, raw_currency: str, fx_rates: dict[str, float]) -> float | None:
    """Convierte un precio desde EUR, USD, GBP, GBp/GBX o divisas presentes en `fx_rates`."""
    if not math.isfinite(price) or price <= 0.0:
        return None
    if raw_currency in {"GBp", "GBX", "GBx"}:
        gbp_per_eur = fx_rates.get("GBP", _DEFAULT_FX_RATES["GBP"])
        return (price / 100.0) / gbp_per_eur if gbp_per_eur > 0 else None
    ccy = raw_currency.strip().upper()
    if ccy == "EUR":
        return price
    rate = fx_rates.get(ccy)
    if rate is not None and rate > 0.0:
        return price / rate
    return None


def _aggregate_daily_to_weekly(daily_candles: list[HistoricalCandle]) -> list[HistoricalCandle]:
    """Agrupa velas diarias ascendentes por semana ISO manteniendo el último cierre semanal."""
    buckets: dict[tuple[int, int], HistoricalCandle] = {}
    for candle in sorted(daily_candles, key=lambda c: c.date):
        try:
            dt = date.fromisoformat(candle.date)
        except ValueError:
            continue
        iso = dt.isocalendar()
        buckets[(iso.year, iso.week)] = candle
    return list(buckets.values())


def _generate_deterministic_daily_prices(
    symbol: str,
    count: int,
    anchor_end_price: float | None = None,
) -> list[float]:
    """Genera `count` cierres diarios deterministas positivos sin red."""
    clean = symbol.strip().upper()
    seed = zlib.crc32(clean.encode("utf-8")) & 0xFFFFFFFF
    rng = random.Random(seed)

    base = (
        anchor_end_price
        if anchor_end_price is not None and anchor_end_price > 0.0
        else _KNOWN_BASE_PRICES_EUR.get(clean, 100.0)
    )
    daily_vol = 0.014 if _is_crypto_symbol(clean) else (0.0025 if _is_fx_symbol(clean) else 0.008)

    rel_levels = [1.0]
    for idx in range(1, count):
        wave = 0.004 * math.sin(2.0 * math.pi * idx / 11.0)
        shock = rng.gauss(0.0, daily_vol)
        prev = rel_levels[-1]
        nxt = max(0.25, prev * math.exp(shock + wave * 0.25))
        rel_levels.append(nxt)

    # Ancla el último punto cerca de `base` si es serie sintética independiente
    scale = base / rel_levels[-1]
    return [round(max(1e-4, level * scale), 6) for level in rel_levels]


def _build_offline_series(
    symbol: str,
    interval: Literal["1d", "1wk"],
    limit: int,
) -> HistoricalSeries:
    """Construye una serie determinista offline con fechas ISO fijas terminando en 2026-01-30."""
    clean_symbol = symbol.strip().upper()
    safe_limit = max(1, int(limit))

    if interval == "1d":
        from micro_terminal.integrations.tradingview import default_demo_series

        demo_map = default_demo_series()
        if clean_symbol in demo_map:
            demo_prices = [float(p) for p in demo_map[clean_symbol]]
            if safe_limit <= len(demo_prices):
                prices = demo_prices[-safe_limit:]
            else:
                extra_count = safe_limit - len(demo_prices)
                prefix = _generate_deterministic_daily_prices(
                    clean_symbol,
                    extra_count + 1,
                    anchor_end_price=demo_prices[0],
                )[:-1]
                prices = prefix + demo_prices
        else:
            prices = _generate_deterministic_daily_prices(clean_symbol, safe_limit)

        candles = [
            HistoricalCandle(
                date=(_OFFLINE_END_DATE - timedelta(days=len(prices) - 1 - idx)).isoformat(),
                close_eur=round(float(price), 6),
            )
            for idx, price in enumerate(prices)
        ]
    else:
        from micro_terminal.quant.backtest import generate_weekly_price_series

        prices = generate_weekly_price_series(asset=clean_symbol, weeks=safe_limit, seed=42)
        candles = [
            HistoricalCandle(
                date=(_OFFLINE_END_DATE - timedelta(weeks=len(prices) - 1 - idx)).isoformat(),
                close_eur=round(float(price), 6),
            )
            for idx, price in enumerate(prices)
        ]

    return HistoricalSeries(
        symbol=clean_symbol,
        interval=interval,
        candles=candles,
        source="deterministic-fallback",
        is_live=False,
    )


def _aggregate_daily_to_weekly_ohlcv(candles: list[OhlcvCandle]) -> list[OhlcvCandle]:
    """Agrupa velas OHLCV diarias ascendentes por semana ISO manteniendo OHLCV consistente."""
    buckets: dict[tuple[int, int], list[OhlcvCandle]] = {}
    for candle in sorted(candles, key=lambda c: c.date):
        try:
            dt = date.fromisoformat(candle.date)
        except ValueError:
            continue
        iso = dt.isocalendar()
        buckets.setdefault((iso.year, iso.week), []).append(candle)

    out: list[OhlcvCandle] = []
    for _, grp in sorted(buckets.items(), key=lambda kv: kv[1][-1].date):
        o = grp[0].open_eur
        c = grp[-1].close_eur
        h = max(x.high_eur for x in grp)
        lo = min(x.low_eur for x in grp)
        vol = sum(x.volume for x in grp)
        out.append(
            OhlcvCandle(
                date=grp[-1].date,
                open_eur=round(o, 6),
                high_eur=round(max(h, o, c), 6),
                low_eur=round(min(lo, o, c), 6),
                close_eur=round(c, 6),
                volume=round(vol, 2),
            )
        )
    return out


def _aggregate_weekly_to_monthly_ohlcv(candles: list[OhlcvCandle]) -> list[OhlcvCandle]:
    """Agrupa velas OHLCV semanales en mensuales para históricos multi-década en rango MAX."""
    buckets: dict[tuple[int, int], list[OhlcvCandle]] = {}
    for candle in sorted(candles, key=lambda c: c.date):
        try:
            dt = date.fromisoformat(candle.date)
        except ValueError:
            continue
        buckets.setdefault((dt.year, dt.month), []).append(candle)

    out: list[OhlcvCandle] = []
    for _, grp in sorted(buckets.items(), key=lambda kv: kv[1][-1].date):
        o = grp[0].open_eur
        c = grp[-1].close_eur
        h = max(x.high_eur for x in grp)
        lo = min(x.low_eur for x in grp)
        vol = sum(x.volume for x in grp)
        out.append(
            OhlcvCandle(
                date=grp[-1].date,
                open_eur=round(o, 6),
                high_eur=round(max(h, o, c), 6),
                low_eur=round(min(lo, o, c), 6),
                close_eur=round(c, 6),
                volume=round(vol, 2),
            )
        )
    return out


def _build_ohlcv_chart_series(
    symbol: str,
    range_key: ChartRange,
    interval: ChartInterval,
    candles: list[OhlcvCandle],
    source: str,
    is_live: bool,
) -> OhlcvChartSeries:
    first_c = candles[0].close_eur
    last_c = candles[-1].close_eur
    chg_pct = ((last_c - first_c) / first_c * 100.0) if first_c > 0 else 0.0
    p_high = max(c.high_eur for c in candles)
    p_low = min(c.low_eur for c in candles)
    return OhlcvChartSeries(
        symbol=symbol,
        range_key=range_key,
        interval=interval,
        candles=candles,
        period_change_pct=round(chg_pct, 2),
        period_high_eur=round(p_high, 6),
        period_low_eur=round(p_low, 6),
        first_date=candles[0].date,
        last_date=candles[-1].date,
        source=source,
        is_live=is_live,
    )


def _month_end_sequence(count: int, end_dt: date = _OFFLINE_END_DATE) -> list[str]:
    dates: list[str] = []
    yr, mo = end_dt.year, end_dt.month
    for idx in range(count):
        if idx == 0:
            dates.append(end_dt.isoformat())
            continue
        mo -= 1
        if mo == 0:
            mo = 12
            yr -= 1
        dates.append(date(yr, mo, 28).isoformat())
    dates.reverse()
    return dates


def _build_offline_ohlcv_series(
    symbol: str,
    range_key: ChartRange,
    base_price_hint_eur: float | None = None,
) -> OhlcvChartSeries:
    """Construye una serie OHLCV determinista sin red para 1M..MAX (hasta 12 años mensuales)."""
    clean_symbol = symbol.strip().upper()
    range_specs: dict[ChartRange, tuple[ChartInterval, int]] = {
        "1M": ("1d", 30),
        "3M": ("1d", 90),
        "6M": ("1d", 180),
        "1Y": ("1d", 252),
        "5Y": ("1wk", 260),
        "MAX": ("1mo", 144),
    }
    interval, count = range_specs[range_key]
    hint = (
        float(base_price_hint_eur)
        if base_price_hint_eur is not None
        and math.isfinite(float(base_price_hint_eur))
        and float(base_price_hint_eur) > 0
        else None
    )
    anchor_end = hint if hint is not None else _KNOWN_BASE_PRICES_EUR.get(clean_symbol, 100.0)

    seed = zlib.crc32(f"{clean_symbol}:{range_key}".encode("utf-8")) & 0xFFFFFFFF
    rng = random.Random(seed)
    step_vol = (
        0.055 if interval == "1mo" else (0.025 if interval == "1wk" else 0.013)
    )
    if _is_fx_symbol(clean_symbol):
        step_vol *= 0.25
    elif not _is_crypto_symbol(clean_symbol):
        step_vol *= 0.72

    drift = 0.0045 if interval == "1mo" else (0.0014 if interval == "1wk" else 0.00035)
    if _is_fx_symbol(clean_symbol):
        drift = 0.0

    levels = [1.0]
    for idx in range(1, count):
        wave = 0.008 * math.sin(2.0 * math.pi * idx / max(6.0, count / 4.0))
        shock = rng.gauss(drift, step_vol)
        levels.append(max(0.15, levels[-1] * math.exp(shock + wave * 0.2)))

    scale = anchor_end / levels[-1]
    closes = [max(1e-4, lv * scale) for lv in levels]

    if interval == "1d":
        dates = [
            (_OFFLINE_END_DATE - timedelta(days=count - 1 - idx)).isoformat()
            for idx in range(count)
        ]
    elif interval == "1wk":
        dates = [
            (_OFFLINE_END_DATE - timedelta(weeks=count - 1 - idx)).isoformat()
            for idx in range(count)
        ]
    else:
        dates = _month_end_sequence(count, _OFFLINE_END_DATE)

    wick_base = step_vol * 0.65
    ohlcv_candles: list[OhlcvCandle] = []
    prev_close = closes[0] * math.exp(rng.gauss(0.0, wick_base * 0.5))
    base_vol = 250_000.0 if _is_crypto_symbol(clean_symbol) else 1_200_000.0
    for idx, (dt_str, c_val) in enumerate(zip(dates, closes)):
        o_val = prev_close if idx > 0 else c_val * (1.0 + rng.uniform(-wick_base, wick_base) * 0.4)
        o_val = max(1e-4, o_val)
        up_wick = abs(rng.gauss(0.0, wick_base))
        dn_wick = abs(rng.gauss(0.0, wick_base))
        h_val = max(o_val, c_val) * (1.0 + up_wick)
        l_val = max(1e-4, min(o_val, c_val) * max(0.2, 1.0 - dn_wick))
        move_ratio = abs(c_val - o_val) / max(1e-6, o_val)
        vol_val = base_vol * (0.65 + move_ratio * 18.0 + rng.uniform(0.0, 0.8))
        ohlcv_candles.append(
            OhlcvCandle(
                date=dt_str,
                open_eur=round(o_val, 6),
                high_eur=round(h_val, 6),
                low_eur=round(l_val, 6),
                close_eur=round(c_val, 6),
                volume=round(vol_val, 2),
            )
        )
        prev_close = c_val

    return _build_ohlcv_chart_series(
        clean_symbol,
        range_key,
        interval,
        ohlcv_candles,
        source="deterministic-fallback",
        is_live=False,
    )


class HistoricalCandlesConnector:
    """Conector asíncrono de velas históricas diarias/semanales en EUR."""

    def __init__(
        self,
        store: SQLiteCandleStore | None = None,
        timeout: float = 2.5,
        transport: Any | None = None,
    ) -> None:
        self.store = store
        self.timeout = min(2.5, max(0.1, float(timeout)))
        self.transport = transport

    async def _fetch_coinbase_candles(
        self,
        client: httpx.AsyncClient,
        symbol: str,
        interval: Literal["1d", "1wk"],
    ) -> list[HistoricalCandle] | None:
        product_id = _to_coinbase_product_id(symbol)
        url = COINBASE_CANDLES_URL.format(product_id=product_id)
        try:
            resp = await client.get(url, headers={"User-Agent": "micro-terminal/0.4"})
            resp.raise_for_status()
            payload = resp.json()
            if not isinstance(payload, list):
                return None

            parsed: list[tuple[int, float]] = []
            for row in payload:
                if not isinstance(row, (list, tuple)) or len(row) < 5:
                    continue
                try:
                    ts = int(float(row[0]))
                    close_val = float(row[4])
                except (TypeError, ValueError):
                    continue
                if ts <= 0 or not math.isfinite(close_val) or close_val <= 0.0:
                    continue
                parsed.append((ts, close_val))

            if not parsed:
                return None

            # Coinbase devuelve descendente; ordenamos ascendente y deduplicamos por fecha UTC
            parsed.sort(key=lambda item: item[0])
            by_date: dict[str, float] = {}
            for ts, close_val in parsed:
                dt_str = datetime.fromtimestamp(ts, tz=UTC).date().isoformat()
                by_date[dt_str] = round(close_val, 6)

            daily = [
                HistoricalCandle(date=dt_str, close_eur=val)
                for dt_str, val in sorted(by_date.items(), key=lambda kv: kv[0])
            ]
            if not daily:
                return None
            if interval == "1wk":
                weekly = _aggregate_daily_to_weekly(daily)
                return weekly or None
            return daily
        except Exception:
            return None

    async def _fetch_yahoo_candles(
        self,
        client: httpx.AsyncClient,
        symbol: str,
        interval: Literal["1d", "1wk"],
        fx_rates: dict[str, float],
    ) -> list[HistoricalCandle] | None:
        yahoo_symbol = _to_yahoo_symbol(symbol)
        yahoo_range = "10y" if interval == "1wk" else "6mo"
        url = YAHOO_CHART_HISTORY_URL.format(
            symbol=quote(yahoo_symbol, safe="=-."),
            interval=interval,
            range=yahoo_range,
        )
        is_fx = _is_fx_symbol(symbol) or yahoo_symbol.endswith("=X")

        try:
            resp = await client.get(url, headers={"User-Agent": "micro-terminal/0.4"})
            resp.raise_for_status()
            payload = resp.json()
            chart = payload.get("chart")
            results = chart.get("result") if isinstance(chart, dict) else None
            if not isinstance(results, list) or not results:
                return None

            result = results[0]
            meta = result.get("meta") or {}
            raw_currency = str(meta.get("currency", "EUR"))
            timestamps = result.get("timestamp")
            indicators = result.get("indicators") or {}

            closes_raw: Any = None
            quote_list = indicators.get("quote")
            if isinstance(quote_list, list) and quote_list and isinstance(quote_list[0], dict):
                closes_raw = quote_list[0].get("close")
            if closes_raw is None:
                adj_list = indicators.get("adjclose")
                if isinstance(adj_list, list) and adj_list and isinstance(adj_list[0], dict):
                    closes_raw = adj_list[0].get("adjclose")

            if not isinstance(timestamps, list) or not isinstance(closes_raw, list):
                return None

            parsed: list[tuple[int, float]] = []
            for ts_raw, close_raw in zip(timestamps, closes_raw):
                if ts_raw is None or close_raw is None:
                    continue
                try:
                    ts = int(float(ts_raw))
                    raw_val = float(close_raw)
                except (TypeError, ValueError):
                    continue
                if ts <= 0 or not math.isfinite(raw_val) or raw_val <= 0.0:
                    continue

                if is_fx:
                    close_eur: float | None = raw_val
                else:
                    close_eur = _convert_to_eur(raw_val, raw_currency, fx_rates)

                if close_eur is None or not math.isfinite(close_eur) or close_eur <= 0.0:
                    continue
                parsed.append((ts, close_eur))

            if not parsed:
                return None

            parsed.sort(key=lambda item: item[0])
            by_date: dict[str, float] = {}
            for ts, close_eur in parsed:
                dt_str = datetime.fromtimestamp(ts, tz=UTC).date().isoformat()
                by_date[dt_str] = round(close_eur, 6)

            candles = [
                HistoricalCandle(date=dt_str, close_eur=val)
                for dt_str, val in sorted(by_date.items(), key=lambda kv: kv[0])
            ]
            return candles or None
        except Exception:
            return None

    async def _fetch_stooq_candles(
        self,
        client: httpx.AsyncClient,
        symbol: str,
        interval: Literal["1d", "1wk"],
        fx_rates: dict[str, float],
    ) -> list[HistoricalCandle] | None:
        stooq_symbol, stooq_ccy = _to_stooq_spec(symbol)
        stooq_interval = "w" if interval == "1wk" else "d"
        url = STOOQ_CSV_URL.format(symbol=stooq_symbol, interval=stooq_interval)

        try:
            resp = await client.get(url, headers={"User-Agent": "micro-terminal/0.4"})
            resp.raise_for_status()
            text = resp.text.strip()
            if not text or "no data" in text.lower() or "<html" in text.lower():
                return None

            reader = csv.DictReader(io.StringIO(text))
            if not reader.fieldnames:
                return None
            col_map = {col.strip().lower(): col for col in reader.fieldnames if col}
            date_col = col_map.get("date")
            close_col = col_map.get("close")
            if not date_col or not close_col:
                return None

            by_date: dict[str, float] = {}
            for row in reader:
                raw_date = str(row.get(date_col) or "").strip()
                raw_close = str(row.get(close_col) or "").strip()
                if not raw_date or not raw_close:
                    continue
                try:
                    iso_date = date.fromisoformat(raw_date).isoformat()
                    raw_val = float(raw_close)
                except ValueError:
                    continue
                if not math.isfinite(raw_val) or raw_val <= 0.0:
                    continue

                if stooq_ccy == "FX":
                    close_eur: float | None = raw_val
                else:
                    close_eur = _convert_to_eur(raw_val, stooq_ccy, fx_rates)

                if close_eur is None or not math.isfinite(close_eur) or close_eur <= 0.0:
                    continue
                by_date[iso_date] = round(close_eur, 6)

            if not by_date:
                return None

            return [
                HistoricalCandle(date=dt_str, close_eur=val)
                for dt_str, val in sorted(by_date.items(), key=lambda kv: kv[0])
            ]
        except Exception:
            return None

    async def _download_live_candles(
        self,
        clean_symbol: str,
        interval: Literal["1d", "1wk"],
        safe_limit: int,
        rates: dict[str, float],
    ) -> tuple[list[HistoricalCandle], str] | None:
        if httpx is None:
            return None

        client_kwargs: dict[str, Any] = {"timeout": self.timeout}
        if self.transport is not None:
            client_kwargs["transport"] = self.transport

        try:
            async with httpx.AsyncClient(**client_kwargs) as client:
                if _is_crypto_symbol(clean_symbol):
                    if interval == "1d" or safe_limit <= 40:
                        cb = await self._fetch_coinbase_candles(client, clean_symbol, interval)
                        if cb:
                            src = (
                                "coinbase-candles"
                                if interval == "1d"
                                else "coinbase-candles-weekly"
                            )
                            return cb, src
                        yh = await self._fetch_yahoo_candles(client, clean_symbol, interval, rates)
                        if yh:
                            return yh, "yahoo-chart-live"
                    else:
                        yh = await self._fetch_yahoo_candles(client, clean_symbol, interval, rates)
                        if yh:
                            return yh, "yahoo-chart-live"
                        cb = await self._fetch_coinbase_candles(client, clean_symbol, interval)
                        if cb:
                            return cb, "coinbase-candles-weekly"

                    stooq = await self._fetch_stooq_candles(client, clean_symbol, interval, rates)
                    if stooq:
                        return stooq, "stooq-csv"
                else:
                    yh = await self._fetch_yahoo_candles(client, clean_symbol, interval, rates)
                    if yh:
                        return yh, "yahoo-chart-live"
                    stooq = await self._fetch_stooq_candles(client, clean_symbol, interval, rates)
                    if stooq:
                        return stooq, "stooq-csv"
        except Exception:
            return None

        return None

    async def fetch_series(
        self,
        symbol: str,
        interval: Literal["1d", "1wk"] = "1wk",
        limit: int = 156,
        live: bool = False,
        force_refresh: bool = False,
        fx_rates: dict[str, float] | None = None,
    ) -> HistoricalSeries:
        """Obtiene una serie histórica en EUR con caché SQLite TTL y fallback offline."""
        clean_symbol = symbol.strip().upper()
        safe_limit = max(1, int(limit))

        if not live:
            return _build_offline_series(clean_symbol, interval, safe_limit)

        if interval == "1d":
            min_points = min(safe_limit, 15)
        elif safe_limit < 24:
            min_points = min(safe_limit, 5)
        else:
            min_points = min(safe_limit, 24)

        if self.store is not None and not force_refresh:
            cached = self.store.get_series(
                clean_symbol,
                interval,
                min_points=min_points,
                ignore_ttl=False,
            )
            if cached is not None and (
                cached.is_live or (cached.source and "fallback" not in cached.source.lower())
            ):
                return cached.model_copy(update={"candles": cached.candles[-safe_limit:]})

        rates = dict(_DEFAULT_FX_RATES)
        if fx_rates:
            for k, v in fx_rates.items():
                if v is not None and float(v) > 0.0:
                    rates[k.strip().upper()] = float(v)

        downloaded = await self._download_live_candles(clean_symbol, interval, safe_limit, rates)
        if downloaded is not None:
            candles, source = downloaded
            if self.store is not None:
                self.store.save_series(clean_symbol, interval, candles, source=source)
            return HistoricalSeries(
                symbol=clean_symbol,
                interval=interval,
                candles=candles[-safe_limit:],
                source=source,
                is_live=True,
            )

        if self.store is not None:
            stale = self.store.get_series(
                clean_symbol,
                interval,
                min_points=min_points,
                ignore_ttl=True,
            )
            if stale is not None and stale.candles:
                return HistoricalSeries(
                    symbol=clean_symbol,
                    interval=interval,
                    candles=stale.candles[-safe_limit:],
                    source="sqlite-stale-cache",
                    is_live=False,
                )

        return _build_offline_series(clean_symbol, interval, safe_limit)

    async def _fetch_coinbase_ohlcv(
        self,
        client: httpx.AsyncClient,
        symbol: str,
        range_key: ChartRange,
    ) -> tuple[list[OhlcvCandle], ChartInterval] | None:
        product_id = _to_coinbase_product_id(symbol)
        url = COINBASE_CANDLES_URL.format(product_id=quote(product_id, safe="-"))
        try:
            resp = await client.get(url, headers={"User-Agent": "micro-terminal/0.5"})
            resp.raise_for_status()
            payload = resp.json()
            if not isinstance(payload, list):
                return None

            parsed: list[tuple[int, float, float, float, float, float]] = []
            for row in payload:
                if not isinstance(row, (list, tuple)) or len(row) < 5:
                    continue
                try:
                    ts = int(float(row[0]))
                    low_val = float(row[1])
                    high_val = float(row[2])
                    open_val = float(row[3])
                    close_val = float(row[4])
                    vol_val = float(row[5]) if len(row) > 5 and row[5] is not None else 0.0
                except (TypeError, ValueError):
                    continue
                if ts <= 0 or not math.isfinite(close_val) or close_val <= 0.0:
                    continue
                o_val = open_val if math.isfinite(open_val) and open_val > 0 else close_val
                h_val = high_val if math.isfinite(high_val) and high_val > 0 else close_val
                l_val = low_val if math.isfinite(low_val) and low_val > 0 else close_val
                h_safe = max(o_val, h_val, l_val, close_val)
                l_safe = min(o_val, h_val, l_val, close_val)
                v_safe = vol_val if math.isfinite(vol_val) and vol_val >= 0 else 0.0
                parsed.append((ts, o_val, h_safe, l_safe, close_val, v_safe))

            if not parsed:
                return None

            parsed.sort(key=lambda item: item[0])
            by_date: dict[str, OhlcvCandle] = {}
            for ts, o_val, h_val, l_val, c_val, v_val in parsed:
                dt_str = datetime.fromtimestamp(ts, tz=UTC).date().isoformat()
                by_date[dt_str] = OhlcvCandle(
                    date=dt_str,
                    open_eur=round(o_val, 6),
                    high_eur=round(h_val, 6),
                    low_eur=round(l_val, 6),
                    close_eur=round(c_val, 6),
                    volume=round(v_val, 4),
                )

            daily = [by_date[k] for k in sorted(by_date.keys())]
            if not daily:
                return None

            if range_key in {"5Y", "MAX"}:
                weekly = _aggregate_daily_to_weekly_ohlcv(daily)
                return (weekly, "1wk") if weekly else None

            max_days = {"1M": 30, "3M": 90, "6M": 180, "1Y": 365}[range_key]
            return daily[-max_days:], "1d"
        except Exception:
            return None

    async def _fetch_yahoo_ohlcv(
        self,
        client: httpx.AsyncClient,
        symbol: str,
        range_key: ChartRange,
        fx_rates: dict[str, float],
    ) -> tuple[list[OhlcvCandle], ChartInterval] | None:
        yahoo_symbol = _to_yahoo_symbol(symbol)
        yahoo_range_map: dict[ChartRange, tuple[str, ChartInterval]] = {
            "1M": ("1mo", "1d"),
            "3M": ("3mo", "1d"),
            "6M": ("6mo", "1d"),
            "1Y": ("1y", "1d"),
            "5Y": ("5y", "1wk"),
            "MAX": ("max", "1wk"),
        }
        yh_range, req_interval = yahoo_range_map[range_key]
        url = YAHOO_CHART_HISTORY_URL.format(
            symbol=quote(yahoo_symbol, safe="=-."),
            interval=req_interval,
            range=yh_range,
        )
        is_fx = _is_fx_symbol(symbol) or yahoo_symbol.endswith("=X")

        try:
            resp = await client.get(url, headers={"User-Agent": "micro-terminal/0.5"})
            resp.raise_for_status()
            payload = resp.json()
            chart = payload.get("chart")
            results = chart.get("result") if isinstance(chart, dict) else None
            if not isinstance(results, list) or not results:
                return None

            result = results[0]
            meta = result.get("meta") or {}
            raw_currency = str(meta.get("currency", "EUR"))
            timestamps = result.get("timestamp")
            indicators = result.get("indicators") or {}
            quote_list = indicators.get("quote")
            q_dict = quote_list[0] if isinstance(quote_list, list) and quote_list and isinstance(quote_list[0], dict) else {}

            closes_raw = q_dict.get("close")
            if closes_raw is None:
                adj_list = indicators.get("adjclose")
                if isinstance(adj_list, list) and adj_list and isinstance(adj_list[0], dict):
                    closes_raw = adj_list[0].get("adjclose")

            if not isinstance(timestamps, list) or not isinstance(closes_raw, list):
                return None

            opens_raw = q_dict.get("open") if isinstance(q_dict.get("open"), list) else []
            highs_raw = q_dict.get("high") if isinstance(q_dict.get("high"), list) else []
            lows_raw = q_dict.get("low") if isinstance(q_dict.get("low"), list) else []
            vols_raw = q_dict.get("volume") if isinstance(q_dict.get("volume"), list) else []

            def _to_eur_val(val: Any) -> float | None:
                if val is None:
                    return None
                try:
                    num = float(val)
                except (TypeError, ValueError):
                    return None
                if not math.isfinite(num) or num <= 0.0:
                    return None
                if is_fx:
                    return num
                conv = _convert_to_eur(num, raw_currency, fx_rates)
                return conv if (conv is not None and math.isfinite(conv) and conv > 0.0) else None

            parsed: list[tuple[int, OhlcvCandle]] = []
            for idx, (ts_raw, c_raw) in enumerate(zip(timestamps, closes_raw)):
                if ts_raw is None:
                    continue
                try:
                    ts = int(float(ts_raw))
                except (TypeError, ValueError):
                    continue
                if ts <= 0:
                    continue
                c_eur = _to_eur_val(c_raw)
                if c_eur is None:
                    continue

                o_eur = _to_eur_val(opens_raw[idx]) if idx < len(opens_raw) else None
                h_eur = _to_eur_val(highs_raw[idx]) if idx < len(highs_raw) else None
                l_eur = _to_eur_val(lows_raw[idx]) if idx < len(lows_raw) else None
                o_val = o_eur if o_eur is not None else c_eur
                h_val = max(o_val, h_eur if h_eur is not None else c_eur, l_eur if l_eur is not None else c_eur, c_eur)
                l_val = min(o_val, h_eur if h_eur is not None else c_eur, l_eur if l_eur is not None else c_eur, c_eur)

                vol_val = 0.0
                if idx < len(vols_raw) and vols_raw[idx] is not None:
                    try:
                        cand_v = float(vols_raw[idx])
                        if math.isfinite(cand_v) and cand_v >= 0.0:
                            vol_val = cand_v
                    except (TypeError, ValueError):
                        pass

                dt_str = datetime.fromtimestamp(ts, tz=UTC).date().isoformat()
                parsed.append(
                    (
                        ts,
                        OhlcvCandle(
                            date=dt_str,
                            open_eur=round(o_val, 6),
                            high_eur=round(h_val, 6),
                            low_eur=round(l_val, 6),
                            close_eur=round(c_eur, 6),
                            volume=round(vol_val, 2),
                        ),
                    )
                )

            if not parsed:
                return None

            parsed.sort(key=lambda item: item[0])
            by_date: dict[str, OhlcvCandle] = {c.date: c for _, c in parsed}
            candles = [by_date[k] for k in sorted(by_date.keys())]
            if not candles:
                return None

            eff_interval: ChartInterval = req_interval
            if range_key == "MAX" and len(candles) > 420:
                candles = _aggregate_weekly_to_monthly_ohlcv(candles)
                eff_interval = "1mo"

            return (candles, eff_interval) if candles else None
        except Exception:
            return None

    async def _fetch_stooq_ohlcv(
        self,
        client: httpx.AsyncClient,
        symbol: str,
        range_key: ChartRange,
        fx_rates: dict[str, float],
    ) -> tuple[list[OhlcvCandle], ChartInterval] | None:
        stooq_symbol, stooq_ccy = _to_stooq_spec(symbol)
        eff_interval: ChartInterval = "1wk" if range_key in {"5Y", "MAX"} else "1d"
        stooq_interval = "w" if eff_interval == "1wk" else "d"
        url = STOOQ_CSV_URL.format(symbol=quote(stooq_symbol, safe="."), interval=stooq_interval)

        try:
            resp = await client.get(url, headers={"User-Agent": "micro-terminal/0.5"})
            resp.raise_for_status()
            text = resp.text.strip()
            if not text or "no data" in text.lower() or "<html" in text.lower():
                return None

            reader = csv.DictReader(io.StringIO(text))
            if not reader.fieldnames:
                return None
            col_map = {col.strip().lower(): col for col in reader.fieldnames if col}
            date_col = col_map.get("date")
            close_col = col_map.get("close")
            open_col = col_map.get("open")
            high_col = col_map.get("high")
            low_col = col_map.get("low")
            vol_col = col_map.get("volume")
            if not date_col or not close_col:
                return None

            def _conv(raw_str: str | None) -> float | None:
                if not raw_str:
                    return None
                try:
                    raw_val = float(raw_str.strip())
                except ValueError:
                    return None
                if not math.isfinite(raw_val) or raw_val <= 0.0:
                    return None
                if stooq_ccy == "FX":
                    return raw_val
                conv = _convert_to_eur(raw_val, stooq_ccy, fx_rates)
                return conv if (conv is not None and math.isfinite(conv) and conv > 0.0) else None

            by_date: dict[str, OhlcvCandle] = {}
            for row in reader:
                raw_date = str(row.get(date_col) or "").strip()
                if not raw_date:
                    continue
                try:
                    iso_date = date.fromisoformat(raw_date).isoformat()
                except ValueError:
                    continue
                c_eur = _conv(row.get(close_col))
                if c_eur is None:
                    continue
                o_eur = _conv(row.get(open_col)) if open_col else None
                h_eur = _conv(row.get(high_col)) if high_col else None
                l_eur = _conv(row.get(low_col)) if low_col else None
                o_val = o_eur if o_eur is not None else c_eur
                h_val = max(o_val, h_eur if h_eur is not None else c_eur, l_eur if l_eur is not None else c_eur, c_eur)
                l_val = min(o_val, h_eur if h_eur is not None else c_eur, l_eur if l_eur is not None else c_eur, c_eur)
                vol_val = 0.0
                if vol_col and row.get(vol_col):
                    try:
                        cand_v = float(str(row.get(vol_col)).strip())
                        if math.isfinite(cand_v) and cand_v >= 0.0:
                            vol_val = cand_v
                    except ValueError:
                        pass
                by_date[iso_date] = OhlcvCandle(
                    date=iso_date,
                    open_eur=round(o_val, 6),
                    high_eur=round(h_val, 6),
                    low_eur=round(l_val, 6),
                    close_eur=round(c_eur, 6),
                    volume=round(vol_val, 2),
                )

            candles = [by_date[k] for k in sorted(by_date.keys())]
            if not candles:
                return None

            if range_key == "MAX" and len(candles) > 420:
                candles = _aggregate_weekly_to_monthly_ohlcv(candles)
                eff_interval = "1mo"
            elif range_key != "MAX":
                limit_map = {"1M": 30, "3M": 90, "6M": 180, "1Y": 260, "5Y": 260}
                candles = candles[-limit_map[range_key] :]

            return (candles, eff_interval) if candles else None
        except Exception:
            return None

    async def _download_live_ohlcv(
        self,
        clean_symbol: str,
        range_key: ChartRange,
        rates: dict[str, float],
    ) -> tuple[list[OhlcvCandle], ChartInterval, str] | None:
        if httpx is None:
            return None

        client_kwargs: dict[str, Any] = {"timeout": self.timeout}
        if self.transport is not None:
            client_kwargs["transport"] = self.transport

        try:
            async with httpx.AsyncClient(**client_kwargs) as client:
                if _is_crypto_symbol(clean_symbol) and range_key in {"1M", "3M", "6M"}:
                    cb = await self._fetch_coinbase_ohlcv(client, clean_symbol, range_key)
                    if cb:
                        return cb[0], cb[1], "coinbase-candles"
                    yh = await self._fetch_yahoo_ohlcv(client, clean_symbol, range_key, rates)
                    if yh:
                        return yh[0], yh[1], "yahoo-chart-live"
                else:
                    yh = await self._fetch_yahoo_ohlcv(client, clean_symbol, range_key, rates)
                    if yh:
                        return yh[0], yh[1], "yahoo-chart-live"
                    if _is_crypto_symbol(clean_symbol):
                        cb = await self._fetch_coinbase_ohlcv(client, clean_symbol, range_key)
                        if cb:
                            return cb[0], cb[1], "coinbase-candles"

                stooq = await self._fetch_stooq_ohlcv(client, clean_symbol, range_key, rates)
                if stooq:
                    return stooq[0], stooq[1], "stooq-csv"
        except Exception:
            return None
        return None

    async def fetch_ohlcv_chart(
        self,
        symbol: str,
        range_key: ChartRange = "1Y",
        live: bool = False,
        force_refresh: bool = False,
        fx_rates: dict[str, float] | None = None,
        base_price_hint_eur: float | None = None,
    ) -> OhlcvChartSeries:
        """Obtiene serie histórica OHLCV en EUR (1M, 3M, 6M, 1Y, 5Y o MAX todo el tiempo)."""
        clean_symbol = symbol.strip().upper()
        if not live:
            return _build_offline_ohlcv_series(
                clean_symbol, range_key, base_price_hint_eur=base_price_hint_eur
            )

        if self.store is not None and not force_refresh:
            cached = self.store.get_ohlcv_series(clean_symbol, range_key, ignore_ttl=False)
            if cached is not None and (
                cached.is_live or (cached.source and "fallback" not in cached.source.lower())
            ):
                return cached

        rates = dict(_DEFAULT_FX_RATES)
        if fx_rates:
            for k, v in fx_rates.items():
                if v is not None and float(v) > 0.0:
                    rates[k.strip().upper()] = float(v)

        downloaded = await self._download_live_ohlcv(clean_symbol, range_key, rates)
        if downloaded is not None:
            candles, interval, source = downloaded
            if self.store is not None:
                self.store.save_ohlcv_series(clean_symbol, range_key, interval, candles, source)
            return _build_ohlcv_chart_series(
                clean_symbol, range_key, interval, candles, source=source, is_live=True
            )

        if self.store is not None:
            stale = self.store.get_ohlcv_series(clean_symbol, range_key, ignore_ttl=True)
            if stale is not None and stale.candles:
                return stale.model_copy(
                    update={"source": "sqlite-stale-cache", "is_live": False}
                )

        return _build_offline_ohlcv_series(
            clean_symbol, range_key, base_price_hint_eur=base_price_hint_eur
        )


__all__ = [
    "COINBASE_CANDLES_URL",
    "ChartInterval",
    "ChartRange",
    "HistoricalCandle",
    "HistoricalCandlesConnector",
    "HistoricalSeries",
    "OhlcvCandle",
    "OhlcvChartSeries",
    "SQLiteCandleStore",
    "STOOQ_CSV_URL",
    "YAHOO_CHART_HISTORY_URL",
]
