# Guía para Agentes Pequeños (`gemini-4-hydrogen`, `flash`, `Ollama SLMs`)

Este repositorio está diseñado expresamente para que **modelos rápidos, pequeños y económicos** (como `gemini-4-hydrogen`, modelos `flash` o modelos locales vía `Ollama`) puedan leer un único módulo en menos de 10k tokens y entregar cambios verificados en ramas `feature/*`.

## Regla de Oro: Aislamiento por Módulo

Cada agente asignado a una rama `feature/*` debe limitarse a su carpeta de dominio:

- `src/micro_terminal/connectors/`: Conectores gratuitos multi-activo (`AssetQuote`, caché SQLite TTL, respaldo offline).
- `src/micro_terminal/dca/`: Lógica pura de asignación de **25 €/semana**, rotación anti-comisiones e interés compuesto.
- `src/micro_terminal/agents/`: Enjambre de 6 micro-agentes (`MicroModelProvider` + `SwarmBriefing`).
- `src/micro_terminal/api/`: Rutas FastAPI y servidor CLI (`__main__.py`).
- `src/micro_terminal/ui/`: Interfaz Web estilo Bloomberg autocontenida (cero build de Node.js).

## Contratos de Datos Compartidos

1. Todos los precios normalizados entre módulos se expresan en **EUR (`price_eur`)**.
2. Los conectores **nunca** deben bloquear ni lanzar excepción no capturada si no hay red: deben degradar al snapshot de respaldo con `is_live=False` y timeout corto (`<= 2.5s`).
3. El motor DCA debe garantizar que la suma de importes asignados por semana coincida exactamente (al céntimo) con `weekly_eur`.
4. Los micro-agentes internos deben emitir respuestas JSON compactas (`<= 350` tokens por agente) y soportar el modo `quant-fallback` cuando no exista `GEMINI_API_KEY` ni Ollama activo.

## Verificación Antes de Merge a `develop`

```bash
uv sync --extra dev
uv run pytest -v
```
