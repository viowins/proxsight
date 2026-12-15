"""Proxmox VE cluster-level tools: cluster status, node networking and tasks."""

from __future__ import annotations

import asyncio
import time
from typing import Any

from ..client import ProxmoxClient
from ..errors import ProxsightError, ValidationError
from ..formatting import duration, when
from ..paths import api_path, validate_node, validate_vmid
from ..registry import Registry
from .pve_common import online_nodes, per_server

MAX_TASKS = 200


# --- cluster_status -------------------------------------------------------------


async def cluster_status(registry: Registry, server: str | None = None) -> str:
    return "\n\n".join(await per_server(registry, server, _cluster))


async def _cluster(client: ProxmoxClient) -> str:
    entries, version = await asyncio.gather(
        client.get(api_path("cluster_status")), client.get(api_path("version"))
    )
    name = client.server.name
    pve = version.get("version", "?") if isinstance(version, dict) else "?"
    cluster = next((e for e in entries if e.get("type") == "cluster"), None)
    nodes = sorted((e for e in entries if e.get("type") == "node"), key=lambda e: e.get("name"))
    online = sum(1 for n in nodes if n.get("online"))

    if cluster is None:
        head = f"{name}: standalone node (no cluster), PVE {pve}"
    else:
        quorum = "quorate" if cluster.get("quorate") else "NOT QUORATE"
        head = (
            f"{name}: cluster {cluster.get('name', '?')!r}, {quorum}, "
            f"{len(nodes)} node(s) ({online} online), "
            f"config version {cluster.get('version', '?')}, PVE {pve}"
        )

    lines = [head]
    for n in nodes:
        state = "online" if n.get("online") else "OFFLINE"
        parts = [f"  {n.get('name', '?')}  {state}"]
        if n.get("nodeid") is not None:
            parts.append(f"id {n['nodeid']}")
        if n.get("ip"):
            parts.append(str(n["ip"]))
        if n.get("local"):
            parts.append("(answered this query)")
        lines.append(" · ".join(parts))
    return "\n".join(lines)


# --- node_network -----------------------------------------------------------------


async def node_network(
    registry: Registry, server: str | None = None, node: str | None = None
) -> str:
    if node is not None:
        validate_node(node)
    sections = await per_server(registry, server, lambda c: _server_network(c, node))
    if node is not None and not sections:
        raise ValidationError(f"Node {node!r} is not online on any selected server.")
    return "\n\n".join(sections)


async def _server_network(client: ProxmoxClient, only: str | None) -> str | None:
    nodes = await online_nodes(client)
    if only is not None:
        if only not in nodes:
            return None
        nodes = [only]
    blocks = await asyncio.gather(*(_node_ifaces(client, n) for n in nodes))
    return "\n".join([f"{client.server.name}: {len(nodes)} online node(s)", *blocks])


async def _node_ifaces(client: ProxmoxClient, node: str) -> str:
    try:
        ifaces: list[dict[str, Any]] = await client.get(api_path("node_network", node=node))
    except ProxsightError as exc:
        return f"{node}: ERROR - {exc}"
    order = {"bridge": 0, "OVSBridge": 0, "bond": 1, "OVSBond": 1, "vlan": 2, "eth": 3}
    ifaces = sorted(ifaces, key=lambda i: (order.get(str(i.get("type")), 4), str(i.get("iface"))))
    return "\n".join([f"{node}:", *(f"  {_iface_line(i)}" for i in ifaces)])


def _iface_line(i: dict[str, Any]) -> str:
    parts = [str(i.get("iface", "?")), str(i.get("type", "?"))]
    parts.append("active" if i.get("active") else "inactive")
    if address := i.get("cidr") or _cidr(i.get("address"), i.get("netmask")):
        parts.append(str(address))
    if i.get("cidr6"):
        parts.append(str(i["cidr6"]))
    if i.get("gateway"):
        parts.append(f"gw {i['gateway']}")
    if i.get("bridge_ports"):
        parts.append(f"ports {i['bridge_ports']}")
    if i.get("bridge_vlan_aware"):
        parts.append("vlan-aware")
    if i.get("slaves"):
        parts.append(f"slaves {i['slaves']}")
    if i.get("bond_mode"):
        parts.append(f"mode {i['bond_mode']}")
    if i.get("vlan-raw-device"):
        parts.append(f"on {i['vlan-raw-device']}")
    if i.get("mtu"):
        parts.append(f"mtu {i['mtu']}")
    if i.get("comments"):
        parts.append(f'"{str(i["comments"]).strip()}"')
    return "  ".join(parts)


def _cidr(address: Any, netmask: Any) -> str | None:
    if not address:
        return None
    return f"{address}/{netmask}" if netmask and str(netmask).isdigit() else str(address)


# --- list_tasks ---------------------------------------------------------------------


async def list_tasks(
    registry: Registry,
    server: str | None = None,
    node: str | None = None,
    limit: int = 20,
    errors_only: bool = False,
    vmid: int | None = None,
    since_hours: float | None = None,
    now: float | None = None,
) -> str:
    if node is not None:
        validate_node(node)
    if not 1 <= limit <= MAX_TASKS:
        raise ValidationError(f"limit must be between 1 and {MAX_TASKS}")
    if since_hours is not None and not 0 < since_hours <= 24 * 366:
        raise ValidationError("since_hours must be between 0 and 8784")
    params: dict[str, str | int] = {"limit": limit, "source": "all"}
    if errors_only:
        params["errors"] = 1
    if vmid is not None:
        params["vmid"] = int(validate_vmid(vmid))
    current = time.time() if now is None else now
    if since_hours is not None:
        params["since"] = int(current - since_hours * 3600)

    async def run(client: ProxmoxClient) -> str | None:
        return await _server_tasks(client, node, params, limit, current)

    sections = await per_server(registry, server, run)
    if node is not None and not sections:
        raise ValidationError(f"Node {node!r} is not online on any selected server.")
    return "\n\n".join(sections)


async def _server_tasks(
    client: ProxmoxClient,
    only: str | None,
    params: dict[str, str | int],
    limit: int,
    now: float,
) -> str | None:
    nodes = await online_nodes(client)
    if only is not None:
        if only not in nodes:
            return None
        nodes = [only]

    results = await asyncio.gather(
        *(client.get(api_path("node_tasks", node=n), params=params) for n in nodes),
        return_exceptions=True,
    )
    tasks: list[dict[str, Any]] = []
    problems: list[str] = []
    for n, result in zip(nodes, results, strict=True):
        if isinstance(result, ProxsightError):
            problems.append(f"  {n}: ERROR - {result}")
        elif isinstance(result, BaseException):
            raise result
        else:
            tasks.extend(result)

    tasks.sort(key=lambda t: t.get("starttime", 0), reverse=True)
    tasks = tasks[:limit]
    failed = sum(1 for t in tasks if _is_failure(t))
    head = f"{client.server.name}: {len(tasks)} task(s), {failed} failed (times in UTC)"
    if not tasks and not problems:
        return f"{head}\n  (no matching tasks)"
    return "\n".join([head, *(f"  {_task_line(t, now)}" for t in tasks), *problems])


def _is_failure(task: dict[str, Any]) -> bool:
    status = task.get("status")
    return bool(status) and status != "OK" and not str(status).startswith("WARNINGS")


def _task_line(t: dict[str, Any], now: float) -> str:
    status = t.get("status")
    if not status:
        state = "RUNNING"
    elif status == "OK":
        state = "OK"
    elif str(status).startswith("WARNINGS"):
        state = str(status)
    else:
        state = f"FAILED: {str(status)[:160]}"
    parts = [when(t.get("starttime"), now), str(t.get("node", "?")), str(t.get("type", "?"))]
    if t.get("id"):
        parts.append(str(t["id"]))
    parts.append(state)
    if t.get("endtime") and t.get("starttime"):
        parts.append(f"took {duration(int(t['endtime']) - int(t['starttime']))}")
    if t.get("user"):
        parts.append(str(t["user"]))
    return " · ".join(parts)
