# micro-terminal

> Terminal financiera personal estilo Bloomberg **a escala**, open source (MIT) y diseñada para invertir **25 €/semana** en criptomonedas, acciones/ETFs, divisas, bonos y bienes raíces, impulsada por micro-agentes ligeros (`gemini-4-hydrogen`, `Ollama` o motor cuantitativo local).

## Arranque en 10 segundos

```bash
# 1. Instalar dependencias ligeras con uv
uv sync --extra dev

# 2. Ejecutar tests
uv run pytest -v

# 3. Lanzar la terminal web estilo Bloomberg
uv run micro-terminal
```

Abre en tu navegador `http://127.0.0.1:8000`.

## Comandos Estilo Bloomberg (`<GO>`) y Modo Sencillo

Puedes escribir comandos rápidos arriba (pulsa `/` o `Ctrl+K` para enfocar) o hacer clic en los botones de Modo Sencillo:

- `ALL` — Vista global de los 5 mercados en EUR
- `CRYPTO` — 12 criptomonedas en EUR (`BTC/EUR`, `ETH/EUR`, `SOL/EUR`, `XRP/EUR`, `ADA/EUR`, `AVAX/EUR`, `LINK/EUR`, `DOT/EUR`, `DOGE/EUR`, `SUI/EUR`, `RENDER/EUR`, `NEAR/EUR`)
- `STOCKS` — 27 acciones y ETFs globales (`VWCE.DE`, `SPY`, `VUAA.DE`, `CSPX.L`, `PLTR`, `IONQ`, `NVDA`, `QCOM`, `MP`, `ASML.AS`, `MSFT`, etc.) + búsqueda instantánea
- `VELAS` / `MAX` — Visor interactivo in-app de velas OHLCV en EUR (`1M`–`MAX` histórico completo, volumen, EMA 20 / SMA 50, zoom y paneo)
- `ADD` — `Watchlist SQLite` personalizada (`POST /api/watchlist`) para añadir o quitar cualquier ticker/token manualmente
- `FX` — Divisas del BCE (`EUR/USD`, `EUR/GBP`, `EUR/CHF`, `EUR/JPY`, `EUR/MXN`) con variación 24h real
- `BONDS` — Curva de tipos Eurozona BCE + `XEON.DE` / `EUNH.DE`
- `REIT` — Bienes raíces cotizados (`MRL.MC`, `COL.MC`, `O`, `IWDP.L`) + spread vs Bono 10Y
- `MACRO` — Indicadores BCE (`HICP YoY`, tipo de depósito, tipo real neto, `Euríbor 12M`, `FRED` opcional) + índice `Fear & Greed` contrarian
- `DCA 25` — Planificador de 25 €/semana con Escudo Anti-Comisiones y rebalanceo con cartera real SQLite
- `AGENTS` — Ejecutar briefing de los 6 micro-agentes especialistas
- `QUANTUM` — Simulador Monte Carlo + Step-Up DCA, Quarter-Kelly Barbell y Solver QUBO/Ising
- `BACKTEST` — Backtester comparativo `DCA Estándar` vs `Quant Z-Score DCA` (con velas históricas reales SQLite en modo `--live`)
- `COINBASE` / `TV` / `ALERTS` — Spread Coinbase Advanced vs Simple, señales RSI/Z-Score con velas reales, Webhooks TradingView y alertas SQLite
- `PORTFOLIO` — Libro contable personal en SQLite (`POST /api/portfolio/trades`, exportación CSV anti-inyección)
- `APRENDER` — Academia práctica de Bienes Raíces (`REIT/SOCIMI`, `FFO`, `NAV`, `Spread 10Y`, `LTV`) y Quant Finance

## Micro-Agentes, Datos en Vivo y Seguridad

Por defecto funciona **sin claves ni costes** (`quant-fallback` y respaldo determinista offline). Opcionalmente puedes activar:

- **Modo En Vivo al arrancar**: `uv run micro-terminal --live` (o `make run-live`)
- **Gemini 4 Hydrogen** (`gemini-4-hydrogen`): exporta `GEMINI_API_KEY=...` (enviada por cabecera HTTP)
- **Ollama local** (`qwen2.5:3b`, `gemma3:4b`, etc.): exporta `MICRO_TERMINAL_PROVIDER=ollama`
- **FRED opcional** (`FEDFUNDS`): exporta `FRED_API_KEY=...`
- **Token de escritura** (`X-API-Token`): exporta `MICRO_TERMINAL_API_TOKEN=...` para exigir token en rutas mutadoras (sin él, la escritura queda restringida a `127.0.0.1`)

## Flujo de Desarrollo (Gitflow + Worktrees)

Consulta [CONTRIBUTING.md](CONTRIBUTING.md) y [AGENTS.md](AGENTS.md). Para ver el alcance completo del proyecto lee [docs/SCOPE.md](docs/SCOPE.md).
