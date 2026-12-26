"""Universal cross-platform server entry point.

Examples:
    python server.py
    python server.py --port 8787
    python server.py --host 127.0.0.1 --port 8000 --reload
"""

from __future__ import annotations

import argparse
import sys

import uvicorn

from app.config import get_settings


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    settings = get_settings()
    parser = argparse.ArgumentParser(
        description="Run the Hack the Flame 2.0 AI-Agent Search Engine server."
    )
    parser.add_argument(
        "--host",
        default=settings.host,
        help=f"Host interface to bind (default: {settings.host})",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=settings.port,
        help=f"TCP port to listen on (default: {settings.port})",
    )
    parser.add_argument(
        "--log-level",
        default=settings.log_level.lower(),
        choices=["critical", "error", "warning", "info", "debug"],
        help=f"Uvicorn log level (default: {settings.log_level.lower()})",
    )
    parser.add_argument(
        "--reload",
        action="store_true",
        help="Enable auto-reload for local development.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    if sys.version_info < (3, 11):
        print(
            f"Error: Python 3.11+ is required, found {sys.version.split()[0]}.",
            file=sys.stderr,
        )
        return 1

    args = parse_args(argv)
    if not (1 <= args.port <= 65535):
        print(f"Error: --port must be between 1 and 65535, got {args.port}.", file=sys.stderr)
        return 2

    url = f"http://{args.host}:{args.port}"
    print(f"Server URL:       {url}")
    print(f"Health-check URL: {url}/health")
    print(f"OpenAPI docs URL: {url}/docs")

    uvicorn.run(
        "app.main:app",
        host=args.host,
        port=args.port,
        log_level=args.log_level,
        reload=args.reload,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
