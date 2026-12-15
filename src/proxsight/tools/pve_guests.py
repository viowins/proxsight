"""Proxmox VE guest tools: list, search, status and configuration of VMs and containers."""

from __future__ import annotations

import asyncio
import ipaddress
from typing import Any, Literal

from ..client import ProxmoxClient
from ..errors import ProxsightError, ValidationError
from ..formatting import as_float, cpu_percent, duration, human_bytes, usage
from ..masking import mask_config
from ..paths import api_path, validate_guest_type, validate_node, validate_tag
from ..registry import Registry
from .pve_common import (
    Guest,
    bounded,
    config_ips,
    fetch_guests,
    live_ips,
    locate_guest,
    nothing_visible,
    per_server,
)

GuestStatus = Literal["running", "stopped"]
GuestType = Literal["qemu", "lxc"]
MAX_MATCHES = 50
MAX_VALUE_LEN = 300


# --- list_vms ---------------------------------------------------------------------


async def list_vms(
    registry: Registry,
    server: str | None = None,
    node: str | None = None,
    status: GuestStatus | None = None,
    tag: str | None = None,
    guest_type: GuestType | None = None,
    include_templates: bool = False,
) -> str:
    if node is not None:
        validate_node(node)
    wanted_tag = validate_tag(tag) if tag is not None else None
    if guest_type is not None:
        validate_guest_type(guest_type)

    def keep(g: Guest) -> bool:
        return (
            (include_templates or not g.template)
            and (node is None or g.node == node)
            and (status is None or g.status == status)
            and (wanted_tag is None or wanted_tag in g.tags)
            and (guest_type is None or g.type == guest_type)
        )

    async def run(client: ProxmoxClient) -> str:
        everything = await fetch_guests(client)
        guests = [g for g in everything if keep(g)]
        running = sum(1 for g in guests if g.status == "running")
        head = f"{client.server.name}: {len(guests)} guest(s), {running} running"
        if not everything:
            return f"{head}\n{nothing_visible('guests')}"
        if not guests:
            return f"{head}\n  (no guests match the filters)"
        return "\n".join([head, *(f"  {_guest_line(g)}" for g in guests)])

    return "\n\n".join(await per_server(registry, server, run))


def _guest_line(g: Guest) -> str:
    r = g.raw
    parts = [f"{g.label} {g.status}"]
    if g.template:
        parts[0] += " (template)"
    if g.status == "running":
        parts.append(f"CPU {cpu_percent(as_float(r.get('cpu')))} of {r.get('maxcpu', '?')}")
        parts.append(f"RAM {usage(r.get('mem'), r.get('maxmem'))}")
    elif r.get("maxcpu") or r.get("maxmem"):
        sizes = []
        if r.get("maxcpu"):
            sizes.append(f"{r['maxcpu']} vCPU")
        if r.get("maxmem"):
            sizes.append(f"{human_bytes(r['maxmem'])} RAM")
        parts.append(", ".join(sizes))
    if g.status == "unknown":
        parts.append("node not reporting (offline or removed from the cluster?)")
    if g.type == "lxc" and r.get("disk"):
        parts.append(f"disk {usage(r.get('disk'), r.get('maxdisk'))}")
    elif r.get("maxdisk"):
        parts.append(f"disk {human_bytes(r.get('maxdisk'))}")
    if g.status == "running" and r.get("uptime"):
        parts.append(f"up {duration(r.get('uptime'))}")
    if g.tags:
        parts.append(f"tags {', '.join(g.tags)}")
    if r.get("lock"):
        parts.append(f"LOCKED ({r['lock']})")
    return " · ".join(parts)


# --- find_vm ----------------------------------------------------------------------


async def find_vm(registry: Registry, query: str, server: str | None = None) -> str:
    """Search by VMID, name (substring), tag or IP address."""
    q = query.strip()
    if not q or len(q) > 128:
        raise ValidationError("query must be 1-128 characters")
    try:
        ip: str | None = str(ipaddress.ip_address(q))
    except ValueError:
        ip = None

    async def run(client: ProxmoxClient) -> str:
        guests = await fetch_guests(client)
        if ip is not None:
            matches = await _match_ip(client, guests, ip)
        else:
            matches = _match_text(guests, q)
        name = client.server.name
        if not matches:
            return f"{name}: no match"
        shown = matches[:MAX_MATCHES]
        more = len(matches) - len(shown)
        lines = [f"{name}: {len(matches)} match(es)"]
        lines += [f"  {g.label} {g.status} - {why}" for g, why in shown]
        if more:
            lines.append(f"  ... and {more} more; narrow the query")
        return "\n".join(lines)

    return "\n\n".join(await per_server(registry, server, run))


def _match_text(guests: list[Guest], q: str) -> list[tuple[Guest, str]]:
    needle = q.lower()
    matches: list[tuple[Guest, str]] = []
    for g in guests:
        if q.isdigit() and g.vmid == int(q):
            matches.append((g, "VMID"))
        elif needle == g.name.lower():
            matches.append((g, "name"))
        elif needle in g.tags:
            matches.append((g, f"tag {needle}"))
        elif needle in g.name.lower():
            matches.append((g, "name contains query"))
    rank = {"VMID": 0, "name": 1}
    return sorted(matches, key=lambda m: rank.get(m[1], 2))


async def _match_ip(client: ProxmoxClient, guests: list[Guest], ip: str) -> list[tuple[Guest, str]]:
    async def check(g: Guest) -> tuple[Guest, str] | None:
        try:
            config = await client.get(
                api_path("guest_config", node=g.node, guest_type=g.type, vmid=g.vmid)
            )
        except ProxsightError:
            config = {}
        if ip in config_ips(config):
            return g, f"static IP {ip} in config"
        if ip in await live_ips(client, g):
            source = "container" if g.type == "lxc" else "guest agent"
            return g, f"IP {ip} reported by {source}"
        return None

    results = await bounded([g for g in guests if not g.template], check)
    return [r for r in results if r is not None]


# --- vm_status --------------------------------------------------------------------


async def vm_status(registry: Registry, vmid: int, server: str | None = None) -> str:
    client, g = await locate_guest(registry, vmid, server)
    path = api_path("guest_status", node=g.node, guest_type=g.type, vmid=g.vmid)
    status, ips = await asyncio.gather(client.get(path), live_ips(client, g))

    state = str(status.get("status", g.status))
    if status.get("qmpstatus") and status["qmpstatus"] != state:
        state += f" ({status['qmpstatus']})"
    head = f"{g.vmid} {status.get('name', g.name)} ({g.type}) on {g.node} [{g.server}]: {state}"
    if status.get("uptime"):
        head += f", up {duration(status['uptime'])}"

    cpus = status.get("cpus") or status.get("maxcpu") or "?"
    lines = [
        head,
        f"  CPU {cpu_percent(as_float(status.get('cpu')))} of {cpus} vCPU"
        f" · RAM {usage(status.get('mem'), status.get('maxmem'))}",
    ]
    if g.type == "lxc" and status.get("maxdisk"):
        lines.append(f"  Root disk {usage(status.get('disk'), status.get('maxdisk'))}")
    elif status.get("maxdisk"):
        lines.append(f"  Boot disk size {human_bytes(status.get('maxdisk'))}")
    if any(status.get(k) for k in ("netin", "netout", "diskread", "diskwrite")):
        lines.append(
            f"  Since start: disk read {human_bytes(status.get('diskread'))}, "
            f"write {human_bytes(status.get('diskwrite'))} · net in "
            f"{human_bytes(status.get('netin'))}, out {human_bytes(status.get('netout'))}"
        )

    extra: list[str] = []
    ha = status.get("ha") or {}
    if ha.get("managed"):
        extra.append(f"HA managed ({ha.get('state', '?')})")
    if status.get("lock"):
        extra.append(f"LOCKED ({status['lock']})")
    if g.type == "qemu":
        extra.append("guest agent " + ("enabled" if status.get("agent") else "not enabled"))
    if g.tags:
        extra.append(f"tags {', '.join(g.tags)}")
    if extra:
        lines.append("  " + " · ".join(extra))
    if ips:
        lines.append(f"  IPs: {', '.join(ips)}")
    return "\n".join(lines)


# --- vm_config --------------------------------------------------------------------

_SKIP_KEYS = {"digest"}


async def vm_config(registry: Registry, vmid: int, server: str | None = None) -> str:
    client, g = await locate_guest(registry, vmid, server)
    path = api_path("guest_config", node=g.node, guest_type=g.type, vmid=g.vmid)
    config: dict[str, Any] = mask_config(await client.get(path))

    lines = [f"{g.vmid} {g.name} ({g.type}) on {g.node} [{g.server}] configuration:"]
    for key in sorted(config, key=_config_order):
        if key in _SKIP_KEYS:
            continue
        value = str(config[key]).replace("\n", " ").strip()
        if len(value) > MAX_VALUE_LEN:
            value = value[:MAX_VALUE_LEN] + "..."
        lines.append(f"  {key}: {value}")
    lines.append("(secrets such as passwords and SSH keys are masked as ***)")
    return "\n".join(lines)


def _config_order(key: str) -> tuple[int, str]:
    first = ["name", "hostname", "description", "tags", "ostype", "cores", "sockets", "memory"]
    return (first.index(key), key) if key in first else (len(first), key)
