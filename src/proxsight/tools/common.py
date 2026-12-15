"""Tools that work on every configured server, PVE and PBS alike."""

from __future__ import annotations

import asyncio
import time

from ..config import ServerConfig
from ..errors import ProxsightError
from ..paths import api_path
from ..registry import Registry, kind_label


def _tls_mode(server: ServerConfig) -> str:
    if server.insecure:
        return "TLS NOT VERIFIED"
    if server.fingerprint:
        return "TLS pinned"
    if server.ca_file:
        return "TLS verified (custom CA)"
    return "TLS verified"


async def _probe(registry: Registry, server: ServerConfig) -> str:
    head = f"- {server.name} ({kind_label(server.kind)}) {server.display_host}, {_tls_mode(server)}"
    started = time.perf_counter()
    try:
        data = await registry.client(server.name).get(api_path("version"))
    except ProxsightError as exc:
        return f"{head}: UNREACHABLE - {exc}"
    elapsed_ms = (time.perf_counter() - started) * 1000
    version = data.get("version", "?") if isinstance(data, dict) else "?"
    release = data.get("release") if isinstance(data, dict) else None
    shown = str(version)
    if release and not shown.startswith(str(release)):
        shown += f" (release {release})"
    return f"{head}: OK, version {shown}, {elapsed_ms:.0f} ms"


async def list_servers(registry: Registry) -> str:
    servers = list(registry.config.servers.values())
    lines = await asyncio.gather(*(_probe(registry, s) for s in servers))
    noun = "server" if len(servers) == 1 else "servers"
    return "\n".join([f"{len(servers)} {noun} configured:", *lines])
