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
- `CRYPTO` — Criptomonedas (`BTC/EUR`, `ETH/EUR`, `SOL/EUR`)
- `STOCKS` — Acciones y ETFs globales fraccionables (`VWCE.DE`, `CSPX.L`, `ASML.AS`, `MSFT`)
- `FX` — Divisas del BCE (`EUR/USD`, `EUR/GBP`, `EUR/CHF`, `EUR/JPY`, `EUR/MXN`)
- `BONDS` — Curva de tipos Eurozona BCE + `XEON.DE` / `EUNH.DE`
- `REIT` — Bienes raíces cotizados (`MRL.MC`, `COL.MC`, `O`, `IWDP.L`) + spread vs Bono 10Y
- `DCA 25` — Planificador de 25 €/semana con Escudo Anti-Comisiones y rebalanceo con cartera real SQLite
- `AGENTS` — Ejecutar briefing de los 6 micro-agentes especialistas
- `QUANTUM` — Simulador Monte Carlo + Step-Up DCA, Quarter-Kelly Barbell y Solver QUBO/Ising
- `BACKTEST` — Backtester comparativo `DCA Estándar` vs `Quant Z-Score DCA`
- `COINBASE` / `TV` — Spread Coinbase Advanced vs Simple + señales RSI/Z-Score y Webhooks TradingView
- `PORTFOLIO` — Libro contable personal en SQLite (`POST /api/portfolio/trades`, exportación CSV)
- `APRENDER` — Academia práctica de Bienes Raíces (`REIT/SOCIMI`, `FFO`, `NAV`, `Spread 10Y`, `LTV`) y Quant Finance

## Micro-Agentes con Modelos Pequeños

Por defecto funciona **sin claves ni costes** (`quant-fallback`). Opcionalmente puedes activar:

- **Gemini 4 Hydrogen** (`gemini-4-hydrogen`): exporta `GEMINI_API_KEY=...`
- **Ollama local** (`qwen2.5:3b`, `gemma3:4b`, etc.): exporta `MICRO_TERMINAL_PROVIDER=ollama`

## Flujo de Desarrollo (Gitflow + Worktrees)

Consulta [CONTRIBUTING.md](CONTRIBUTING.md) y [AGENTS.md](AGENTS.md). Para ver el alcance completo del proyecto lee [docs/SCOPE.md](docs/SCOPE.md).
