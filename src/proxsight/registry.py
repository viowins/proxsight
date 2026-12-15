"""Holds one lazily created API client per configured server."""

from __future__ import annotations

from collections.abc import Callable

import httpx

from .client import ProxmoxClient
from .config import Config, ServerConfig, ServerKind
from .errors import ConfigError

TransportFactory = Callable[[ServerConfig], httpx.AsyncBaseTransport | None]

_KIND_LABEL = {ServerKind.PVE: "Proxmox VE", ServerKind.PBS: "Proxmox Backup Server"}


def kind_label(kind: ServerKind) -> str:
    return _KIND_LABEL[kind]


class Registry:
    def __init__(self, config: Config, transport_factory: TransportFactory | None = None) -> None:
        self.config = config
        self._transport_factory = transport_factory
        self._clients: dict[str, ProxmoxClient] = {}

    def client(self, name: str) -> ProxmoxClient:
        if name not in self._clients:
            server = self.config.get(name)
            transport = self._transport_factory(server) if self._transport_factory else None
            secrets = tuple(s.token_secret.reveal() for s in self.config.servers.values())
            self._clients[name] = ProxmoxClient(server, transport=transport, redact=secrets)
        return self._clients[name]

    def select(self, kind: ServerKind, name: str | None) -> list[ProxmoxClient]:
        """Clients for ``name``, or for every server of ``kind`` when ``name`` is None."""
        if name is not None:
            server = self.config.get(name)
            if server.kind is not kind:
                raise ConfigError(
                    f"Server {name!r} is a {kind_label(server.kind)}, "
                    f"but this tool needs a {kind_label(kind)}."
                )
            return [self.client(name)]
        servers = self.config.of_kind(kind)
        if not servers:
            raise ConfigError(f"No {kind_label(kind)} servers are configured.")
        return [self.client(s.name) for s in servers]

    async def aclose(self) -> None:
        for client in self._clients.values():
            await client.aclose()
        self._clients.clear()
