"""Helpers shared by the Proxmox VE tools: nodes, guests and guest IP discovery."""

from __future__ import annotations

import asyncio
import ipaddress
import re
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from typing import Any, TypeVar

from ..client import PERMISSION_HELP, ProxmoxClient
from ..config import ServerKind
from ..errors import ProxsightError, ValidationError
from ..formatting import split_tags
from ..paths import api_path, validate_vmid
from ..registry import Registry

T = TypeVar("T")

# Upper bound on concurrent per-guest requests (IP lookups), to be gentle on the API.
PER_GUEST_CONCURRENCY = 8


@dataclass(frozen=True)
class Guest:
    server: str
    vmid: int
    name: str
    type: str  # "qemu" or "lxc"
    node: str
    status: str
    tags: tuple[str, ...]
    template: bool
    raw: dict[str, Any] = field(repr=False, compare=False)

    @property
    def label(self) -> str:
        return f"{self.vmid} {self.name} [{self.type}, {self.node}]"


def guest_from_resource(server: str, item: dict[str, Any]) -> Guest:
    return Guest(
        server=server,
        vmid=int(item.get("vmid", 0)),
        name=str(item.get("name") or f"vm{item.get('vmid')}"),
        type=str(item.get("type", "qemu")),
        node=str(item.get("node", "?")),
        status=str(item.get("status", "unknown")),
        tags=tuple(t.lower() for t in split_tags(item.get("tags"))),
        template=bool(item.get("template")),
        raw=item,
    )


def nothing_visible(what: str) -> str:
    """Proxmox returns empty lists, not errors, for objects a token may not see."""
    return (
        f"  (no {what} visible. If you expected some, the token may lack its role: "
        f"{PERMISSION_HELP})"
    )


async def fetch_guests(client: ProxmoxClient) -> list[Guest]:
    data = await client.get(api_path("cluster_resources"), params={"type": "vm"})
    guests = [
        guest_from_resource(client.server.name, item)
        for item in data
        if item.get("type") in ("qemu", "lxc")
    ]
    return sorted(guests, key=lambda g: g.vmid)


async def online_nodes(client: ProxmoxClient) -> list[str]:
    nodes = await client.get(api_path("nodes"))
    return sorted(str(n["node"]) for n in nodes if n.get("status") == "online")


async def per_server(
    registry: Registry,
    server: str | None,
    fn: Callable[[ProxmoxClient], Awaitable[str | None]],
    kind: ServerKind = ServerKind.PVE,
) -> list[str]:
    """Run ``fn`` for each selected server; an API failure becomes an error line."""
    clients = registry.select(kind, server)

    async def safe(client: ProxmoxClient) -> str | None:
        try:
            return await fn(client)
        except ValidationError:
            raise
        except ProxsightError as exc:
            return f"{client.server.name}: ERROR - {exc}"

    return [s for s in await asyncio.gather(*(safe(c) for c in clients)) if s is not None]


async def locate_guest(
    registry: Registry, vmid: int | str, server: str | None
) -> tuple[ProxmoxClient, Guest]:
    """Find the server and node that hold ``vmid``."""
    wanted = int(validate_vmid(vmid))
    clients = registry.select(ServerKind.PVE, server)
    results = await asyncio.gather(*(fetch_guests(c) for c in clients), return_exceptions=True)

    found: list[tuple[ProxmoxClient, Guest]] = []
    errors: list[str] = []
    for client, result in zip(clients, results, strict=True):
        if isinstance(result, ProxsightError):
            errors.append(str(result))
        elif isinstance(result, BaseException):
            raise result
        else:
            found.extend((client, g) for g in result if g.vmid == wanted)

    if len(found) > 1:
        names = ", ".join(c.server.name for c, _ in found)
        raise ValidationError(f"VMID {wanted} exists on several servers ({names}); pass `server`.")
    if not found:
        hint = f" Some servers could not be queried: {'; '.join(errors)}" if errors else ""
        raise ValidationError(f"VMID {wanted} was not found.{hint}")
    return found[0]


async def bounded(items: Iterable[T], fn: Callable[[T], Awaitable[Any]]) -> list[Any]:
    semaphore = asyncio.Semaphore(PER_GUEST_CONCURRENCY)

    async def run(item: T) -> Any:
        async with semaphore:
            return await fn(item)

    return list(await asyncio.gather(*(run(i) for i in items)))


# --- IP addresses -------------------------------------------------------------

_CONFIG_IP_RE = re.compile(r"(?:^|,)ip6?=([^,]+)")


def _clean_ip(raw: str) -> str | None:
    text = raw.split("/")[0].strip()
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return None  # dhcp, auto, manual, ...
    if ip.is_loopback or ip.is_link_local:
        return None
    return str(ip)


def config_ips(config: dict[str, Any]) -> list[str]:
    """Static IPs from cloud-init ``ipconfigN`` (QEMU) or ``netN`` (LXC) options."""
    ips: list[str] = []
    for key, value in config.items():
        if not isinstance(value, str) or not re.match(r"^(ipconfig|net)\d+$", key):
            continue
        for raw in _CONFIG_IP_RE.findall(value):
            if (ip := _clean_ip(raw)) and ip not in ips:
                ips.append(ip)
    return ips


async def live_ips(client: ProxmoxClient, guest: Guest) -> list[str]:
    """IPs reported by the running guest. Best effort: [] if unavailable or not permitted."""
    if guest.status != "running":
        return []
    ips: list[str] = []
    try:
        if guest.type == "lxc":
            path = api_path("lxc_interfaces", node=guest.node, vmid=guest.vmid)
            for iface in await client.get(path) or []:
                for key in ("inet", "inet6"):
                    if isinstance(iface.get(key), str) and (ip := _clean_ip(iface[key])):
                        ips.append(ip)
        else:
            path = api_path("qemu_agent_network", node=guest.node, vmid=guest.vmid)
            data = await client.get(path) or {}
            for iface in data.get("result", []):
                for addr in iface.get("ip-addresses", []):
                    if (ip := _clean_ip(str(addr.get("ip-address", "")))) and ip not in ips:
                        ips.append(ip)
    except ProxsightError:
        return []
    return ips
