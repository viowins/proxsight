"""MCP server wiring: registers the read-only tools on an ``MCPServer``."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from . import __version__
from .config import Config
from .errors import ProxsightError
from .registry import Registry, TransportFactory
from .tools import common, pve

INSTRUCTIONS = """\
proxsight gives read-only access to Proxmox VE (PVE) and Proxmox Backup Server (PBS).
No tool can change anything on the servers. Call list_servers first to see which
servers are configured. When a tool takes an optional `server`, leaving it out
queries every server of the matching kind.
"""

READ_ONLY = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=True,
)

ServerArg = Annotated[
    str | None,
    Field(description="Configured server name from list_servers. Omit to query all PVE servers."),
]
NodeArg = Annotated[
    str | None,
    Field(description="Node name, e.g. 'pve1'. Omit for every node."),
]


async def _run(call: Awaitable[str]) -> str:
    """Turn expected failures into tool errors the model can read and act on."""
    try:
        return await call
    except ProxsightError as exc:
        raise ToolError(str(exc)) from exc


def create_server(config: Config, transport_factory: TransportFactory | None = None) -> MCPServer:
    registry = Registry(config, transport_factory)

    @asynccontextmanager
    async def lifespan(_: MCPServer[Any]) -> AsyncIterator[None]:
        try:
            yield None
        finally:
            await registry.aclose()

    app: MCPServer[Any] = MCPServer(
        name="proxsight",
        version=__version__,
        instructions=INSTRUCTIONS,
        lifespan=lifespan,
    )

    def tool(
        title: str,
    ) -> Callable[[Callable[..., Awaitable[str]]], Callable[..., Awaitable[str]]]:
        return app.tool(title=title, annotations=READ_ONLY, structured_output=False)

    @tool("List servers")
    async def list_servers() -> str:
        """List the configured Proxmox VE and Backup servers and check that each one is
        reachable: API version, round-trip time and how TLS is verified."""
        return await _run(common.list_servers(registry))

    @tool("Node status")
    async def node_status(server: ServerArg = None, node: NodeArg = None) -> str:
        """Health of Proxmox VE nodes: online state, CPU usage and core count, load
        average, RAM, swap and root disk usage with percentages, uptime, PVE and kernel
        versions."""
        return await _run(pve.node_status(registry, server, node))

    return app
