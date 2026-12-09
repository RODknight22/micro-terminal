"""Punto de entrada CLI para lanzar la terminal web micro-terminal."""

from __future__ import annotations

import argparse
import os

import uvicorn

from micro_terminal import __version__


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="micro-terminal",
        description="Terminal financiera personal estilo Bloomberg optimizada para 25 EUR/semana.",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Dirección IP de escucha (default: 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8000,
        help="Puerto HTTP del servidor (default: 8000)",
    )
    parser.add_argument(
        "--reload",
        action="store_true",
        help="Activa autoreload para desarrollo",
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help="Activa el modo En Vivo (APIs públicas) por defecto al abrir la UI",
    )
    return parser


def _print_banner(host: str, port: int, live: bool = False) -> None:
    url = f"http://{host}:{port}"
    mode_txt = "EN VIVO (APIs ON)" if live else "OFFLINE / CACHÉ (toggle en UI)"
    banner = f"""
+----------------------------------------------------------------------+
|  MICRO-TERMINAL v{__version__:<8} // BLOOMBERG-STYLE PERSONAL WORKSTATION    |
+----------------------------------------------------------------------+
|  URL      : {url:<56} |
|  MODO     : {mode_txt:<56} |
|  PRESUP.  : 25.00 EUR / SEMANA (100.00 EUR / MES)                    |
|  COMANDOS : ALL | CRYPTO | STOCKS | FX | BONDS | REIT | DCA 25       |
|             AGENTS | QUANTUM | BACKTEST | PORTFOLIO | ALERTS <GO>    |
+----------------------------------------------------------------------+
"""
    print(banner.strip("\n"))


def main(argv: list[str] | None = None) -> None:
    """Arranca el servidor Uvicorn de micro-terminal."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.live:
        os.environ["MICRO_TERMINAL_LIVE_DEFAULT"] = "true"
    _print_banner(args.host, args.port, live=bool(args.live))
    uvicorn.run(
        "micro_terminal.api.app:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
    )


if __name__ == "__main__":
    main()
