"""Command-line entry point: ``proxsight`` (or ``uvx proxsight``)."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path

from . import __version__
from .config import load_config
from .errors import ConfigError
from .registry import Registry
from .server import create_server
from .tools.common import list_servers


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="proxsight",
        description="Read-only MCP server for Proxmox VE and Proxmox Backup Server (stdio).",
    )
    parser.add_argument(
        "--config",
        type=Path,
        help="TOML config file (default: $PROXSIGHT_CONFIG or ~/.config/proxsight/config.toml)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="test the connection to every configured server and exit",
    )
    parser.add_argument(
        "--log-level",
        default="WARNING",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="log level for messages on stderr (default: WARNING)",
    )
    parser.add_argument("--version", action="version", version=f"proxsight {__version__}")
    return parser


async def _check(registry: Registry) -> int:
    try:
        report = await list_servers(registry)
    finally:
        await registry.aclose()
    print(report)
    return 1 if "UNREACHABLE" in report or "LIMITED PERMISSIONS" in report else 0


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    # stdout carries the MCP protocol; all logs go to stderr.
    logging.basicConfig(
        stream=sys.stderr,
        level=args.log_level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # httpx logs full request URLs at INFO; keep it quiet unless debugging.
    logging.getLogger("httpx").setLevel(max(logging.WARNING, logging.getLevelName(args.log_level)))

    try:
        config = load_config(config_path=args.config)
    except ConfigError as exc:
        print(f"proxsight: configuration error: {exc}", file=sys.stderr)
        return 2

    if args.check:
        return asyncio.run(_check(Registry(config)))

    create_server(config).run("stdio")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
