.PHONY: install run run-live test worktree clean

install:
	uv sync --extra dev

run:
	uv run micro-terminal --host 127.0.0.1 --port 8000

run-live:
	uv run micro-terminal --host 127.0.0.1 --port 8000 --live

test:
	uv run pytest -v

worktree:
	@if [ -z "$(NAME)" ]; then echo "Uso: make worktree NAME=nombre-feature"; exit 1; fi
	./scripts/spawn_worktree.sh "$(NAME)"

clean:
	rm -rf .pytest_cache __pycache__ .venv/
	find src tests -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
