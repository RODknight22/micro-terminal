# Alcance de `micro-terminal` (Edición 25 €/semana)

## 1. Filosofía del Proyecto

Una terminal Bloomberg real cuesta ~24.000 \$/año porque agrega flujos institucionales y ejecución de órdenes de millones. Para un inversor personal que aporta **25 €/semana** (~100 €/mes, 1.300 €/año), el cuello de botella **no** es la latencia en milisegundos, sino:

1. **Visión unificada y sin ruido** de 5 clases de activos en euros (`EUR`).
2. **Protección contra comisiones ("Escudo Anti-Comisiones")**: pagar 1 € o 2 € de comisión fija por comprar 5 € de algo destruye entre el 20 % y el 40 % del capital el día 1.
3. **Sencillez de uso**: abrir la terminal con 1 comando (`uv run micro-terminal`) y combinar comandos rápidos tipo Bloomberg (`CRYPTO <GO>`, `DCA 25 <GO>`) con botones visuales de 1 clic.
4. **Cero coste fijo en IA y datos**: APIs públicas gratuitas con caché SQLite local + micro-agentes compatibles con `gemini-4-hydrogen`, Ollama local o modo cuantitativo local gratuito.

## 2. Cobertura de los 5 Mercados con 25 €/semana

| Mercado | Instrumentos viables desde 25 € | Fuentes gratuitas / Open Source | Rol en la cartera |
| :--- | :--- | :--- | :--- |
| **Criptomonedas** | `BTC/EUR`, `ETH/EUR`, `SOL/EUR`, `XRP/EUR`, `ADA/EUR`, `AVAX/EUR`, `LINK/EUR`, `DOT/EUR`, `DOGE/EUR`, `SUI/EUR`, `RENDER/EUR`, `NEAR/EUR` | CoinGecko / Coinbase Public API + caché | Asimetría / Alto crecimiento |
| **Acciones / ETFs** | 27 activos incl. `VWCE.DE`, `CSPX.L`, `SPY`, `VUAA.DE` (S&P 500), `PLTR`, `IONQ`, `NVDA`, `QCOM`, `MP`, `ASML.AS`, `MSFT` + tickers manuales | Yahoo/Stooq/EOD público + caché | Motor principal largo plazo |
| **Divisas (FX)** | `EUR/USD`, `EUR/GBP`, `EUR/CHF`, `EUR/JPY`, `EUR/MXN` | Frankfurter / Banco Central Europeo (BCE) | Cobertura de tipo de cambio al invertir fuera de la Eurozona |
| **Bonos / Renta Fija** | Curva soberana Eurozona (`3M`–`30Y`) + ETF monetario `XEON.DE` y bonos gobierno `EUNH.DE` | BCE Data Portal / SDMX | Reserva líquida remunerada y amortiguador |
| **Bienes Raíces** | REITs y SOCIMIs cotizadas (`MRL.MC`, `COL.MC`, `O`, ETF `EPRA` / `IWDP.L`) | Feeds públicos + spread dividendo vs Bono 10Y | Flujo de rentas sin necesitar entrada hipotecaria |

## 3. Motor de Rotación Semanal (Cómo invertir 25 €/sem sin perder en comisiones)

En lugar de dividir 25 € en 5 compras minúsculas de 5 € cada lunes:

- **Modo Rotación 1-Orden (Recomendado)**: compara tu cartera actual contra tus pesos objetivo (`conservador`, `equilibrado` o `crecimiento`), detecta la clase más infraponderada y asigna **los 25 € íntegros de la semana a 1 sola orden** (y te muestra el calendario de las próximas 4 semanas = 100 €/mes).
- **Modo Fraccionado**: útil solo si tu bróker tiene 0 € de comisión fija y permite órdenes fraccionadas desde 1 €–5 €. Si detecta comisión fija > 1 % del importe, dispara el **Escudo Anti-Comisiones**.

## 4. Arquitectura de Micro-Agentes (`gemini-4-hydrogen` / Ollama / Quant)

1. `CryptoScoutAgent`: volatilidad 24h y sesgo de acumulación en criptoactivos EUR.
2. `EquitiesAnalystAgent`: valoración relativa y peso núcleo en ETFs UCITS y acciones globales.
3. `ForexMacroAgent`: impacto del `EUR/USD` sobre activos estadounidenses comprados desde euros.
4. `FixedIncomeAgent`: pendiente de la curva BCE (2Y vs 10Y) y rentabilidad real de `XEON.DE`.
5. `RealEstateAgent`: diferencial entre dividendo de REITs/SOCIMIs y rendimiento del Bono 10Y.
6. `Chief25EurAllocatorAgent`: sintetiza las 5 señales en una acción semanal concreta para tus 25 €.

## 5. Hoja de Ruta (Gitflow)

- **v0.1.0**: Estructura Gitflow, 5 conectores EUR con caché SQLite y fallback, motor DCA 25 €/sem, enjambre de 6 micro-agentes (`Hydrogen` / `Ollama` / `Quant`) y Terminal Web Bloomberg base.
- **v0.2.0**: Conector Coinbase Exchange + comparador Simple vs Advanced, indicadores RSI/EMA/Z-Score y Webhooks TradingView, Laboratorio Quant & Quantum (`Monte Carlo Step-Up`, `Quarter-Kelly Barbell`, `Solver QUBO/Ising`) y Academia práctica de Bienes Raíces.
- **v0.3.0**: Libro contable personal en SQLite con exportación CSV integrado con rotación DCA, Backtester semanal `DCA Estándar` vs `Quant Z-Score DCA`, y Terminal Web unificada de 3 vistas (`TERMINAL`, `QUANTUM & BACKTEST`, `CARTERA & ACADEMIA`).
- **v0.4.0**: Feeds en vivo (`--live` / auto-refresh), alertas automáticas SQLite (`ALERTS`), velas históricas reales en SQLite (`Coinbase` / `Yahoo` / `Stooq`), índice `Fear & Greed` contrarian, indicadores macro BCE (`HICP`, facilidad de depósito, `Euríbor 12M` + `FRED_API_KEY` opcional) y hardening CIA (`MICRO_TERMINAL_API_TOKEN`, cabeceras HTTP, saneamiento CSV/XSS).
- **v0.5.0 (Release actual)**: Universo ampliado a 50+ activos EUR (27 acciones/ETFs incl. `PLTR`, `IONQ`, `NVDA`, `QCOM`, `SPY`/`VUAA.DE`/`CSPX.L`, `MP` + 12 tokens cripto), `Watchlist SQLite` personalizada (`+ Añadir Ticker` / `/api/watchlist`) y visor interactivo in-app de velas OHLCV con histórico completo `MAX` (`VELAS` / `MAX <GO>`, EMA 20 / SMA 50, volumen y zoom/paneo).
- **v1.0.0**: Alertas push externas (`ntfy.sh` / Telegram), importador CSV de brókers, módulo fiscal FIFO España y lanzamiento Open Source público v1.0.
