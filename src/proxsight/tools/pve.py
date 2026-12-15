"""Proxmox VE tools."""

from __future__ import annotations

import asyncio
from typing import Any

from ..client import ProxmoxClient
from ..config import ServerKind
from ..errors import ProxsightError, ValidationError
from ..formatting import as_float, cpu_percent, duration, usage
from ..paths import api_path, validate_node
from ..registry import Registry


async def node_status(
    registry: Registry, server: str | None = None, node: str | None = None
) -> str:
    if node is not None:
        validate_node(node)
    clients = registry.select(ServerKind.PVE, server)
    sections = await asyncio.gather(*(_server_nodes(c, node) for c in clients))
    if node is not None and all(s is None for s in sections):
        raise ValidationError(f"Node {node!r} was not found on any selected server.")
    return "\n\n".join(s for s in sections if s is not None)


async def _server_nodes(client: ProxmoxClient, only: str | None) -> str | None:
    name = client.server.name
    try:
        nodes: list[dict[str, Any]] = await client.get(api_path("nodes"))
    except ProxsightError as exc:
        return f"{name}: ERROR - {exc}"

    nodes = sorted(nodes, key=lambda n: str(n.get("node", "")))
    if only is not None:
        nodes = [n for n in nodes if n.get("node") == only]
        if not nodes:
            return None

    online = [n for n in nodes if n.get("status") == "online"]
    details = await asyncio.gather(*(_node_detail(client, n) for n in online))
    by_name = dict(zip((n["node"] for n in online), details, strict=True))

    header = f"{name}: {len(nodes)} node(s), {len(online)} online"
    blocks = [header]
    for n in nodes:
        node_name = str(n.get("node", "?"))
        if node_name in by_name:
            blocks.append(by_name[node_name])
        else:
            blocks.append(f"{node_name}  {n.get('status', 'unknown')}")
    return "\n".join(blocks)


async def _node_detail(client: ProxmoxClient, summary: dict[str, Any]) -> str:
    """Rich status from /nodes/{node}/status, falling back to the /nodes summary."""
    node = str(summary["node"])
    try:
        status: dict[str, Any] = await client.get(api_path("node_status", node=node))
    except ProxsightError as exc:
        return _summary_lines(node, summary, exc)

    cpuinfo = status.get("cpuinfo") or {}
    memory = status.get("memory") or {}
    rootfs = status.get("rootfs") or {}
    swap = status.get("swap") or {}
    load = status.get("loadavg") or []
    load_text = " / ".join(str(x) for x in load[:3]) if load else "?"

    lines = [
        f"{node}  online",
        f"  CPU {cpu_percent(as_float(status.get('cpu')))} of {cpuinfo.get('cpus', '?')} cores"
        f" · load {load_text}",
        f"  RAM {usage(memory.get('used'), memory.get('total'))}",
    ]
    if swap.get("total"):
        lines.append(f"  Swap {usage(swap.get('used'), swap.get('total'))}")
    lines.append(f"  Root disk {usage(rootfs.get('used'), rootfs.get('total'))}")

    extra = [f"Uptime {duration(status.get('uptime'))}"]
    if version := _pve_version(status.get("pveversion")):
        extra.append(f"pve-manager {version}")
    if kernel := _kernel(status):
        extra.append(f"kernel {kernel}")
    lines.append("  " + " · ".join(extra))
    return "\n".join(lines)


def _summary_lines(node: str, summary: dict[str, Any], exc: ProxsightError) -> str:
    """What /nodes reported, skipping fields a narrow token does not get to see."""
    lines = [f"{node}  online (details unavailable: {exc})"]
    if summary.get("maxcpu"):
        lines.append(
            f"  CPU {cpu_percent(as_float(summary.get('cpu')))} of {summary['maxcpu']} cores"
        )
    if summary.get("maxmem"):
        lines.append(f"  RAM {usage(summary.get('mem'), summary['maxmem'])}")
    if summary.get("maxdisk"):
        lines.append(f"  Root disk {usage(summary.get('disk'), summary['maxdisk'])}")
    if summary.get("uptime"):
        lines.append(f"  Uptime {duration(summary['uptime'])}")
    return "\n".join(lines)


def _pve_version(raw: Any) -> str | None:
    # "pve-manager/8.3.2/3e76eec21c4a14a7" -> "8.3.2"
    if not isinstance(raw, str):
        return None
    parts = raw.split("/")
    return parts[1] if len(parts) > 1 else raw


def _kernel(status: dict[str, Any]) -> str | None:
    info = status.get("current-kernel")
    if isinstance(info, dict) and info.get("release"):
        return str(info["release"])
    raw = status.get("kversion")
    # "Linux 6.8.12-4-pve #1 SMP PREEMPT_DYNAMIC ..." -> "6.8.12-4-pve"
    if isinstance(raw, str) and raw.startswith("Linux "):
        return raw.split()[1]
    return None
