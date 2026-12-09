## Resumen Gitflow

- **Tipo de rama**: `feature/*` | `release/*` | `hotfix/*`
- **Rama destino**: `develop` (para features) | `main` (para release/hotfix)
- **Módulo afectado**: `connectors/` | `dca/` | `agents/` | `api/` | `ui/` | `docs/`

## Checklist para Agentes Pequeños / Contribuidores

- [ ] Cambios limitados al contrato del módulo (sin tocar ficheros ajenos).
- [ ] Cero secretos o claves API hardcodeadas en el código.
- [ ] `uv run pytest -v` pasa al 100 % en local.
- [ ] Documentación actualizada si se añade un comando `<GO>` o variable `.env`.
