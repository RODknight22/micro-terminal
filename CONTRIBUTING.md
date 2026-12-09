# Guía de Contribución y Flujo Gitflow

`micro-terminal` sigue estrictamente **Gitflow** para que tú o múltiples agentes pequeños trabajéis en paralelo sin romper la versión estable.

## Estructura de Ramas

| Rama | Propósito | Regla de fusión |
| :--- | :--- | :--- |
| `main` | Código estable listo para uso diario o release etiquetada (`vX.Y.Z`). | Solo recibe merges de `release/*` o `hotfix/*`. |
| `develop` | Integración continua de nuevas capacidades. | Recibe merges `--no-ff` desde `feature/*`. |
| `feature/<modulo>` | Desarrollo aislado de un conector, comando o panel (una tarea = una rama). | Nace de `develop`, vuelve a `develop`. |
| `release/vX.Y.Z` | Preparación de versión, bump de `pyproject.toml` y pruebas finales. | Nace de `develop`, vuelve a `main` y `develop`. |
| `hotfix/<fix>` | Corrección urgente sobre producción. | Nace de `main`, vuelve a `main` y `develop`. |

## Trabajar con Múltiples Agentes en Paralelo

Puedes aislar cada agente pequeño en su propio `git worktree` usando:

```bash
make worktree NAME=sqlite-portfolio-ledger
```

Esto crea `.worktrees/sqlite-portfolio-ledger` con la rama `feature/sqlite-portfolio-ledger` basada en `develop`. Al terminar:

```bash
cd .worktrees/sqlite-portfolio-ledger && uv run pytest -v
cd ../..
git checkout develop
git merge --no-ff feature/sqlite-portfolio-ledger -m "Merge branch 'feature/sqlite-portfolio-ledger' into develop"
git worktree remove .worktrees/sqlite-portfolio-ledger
```
