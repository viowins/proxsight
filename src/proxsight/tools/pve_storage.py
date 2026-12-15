"""Proxmox VE storage and backup tools."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass

from ..client import ProxmoxClient
from ..errors import ProxsightError, ValidationError
from ..formatting import human_bytes, usage, when
from ..paths import api_path, validate_node, validate_vmid
from ..registry import Registry
from .pve_common import Guest, fetch_guests, nothing_visible, per_server

MAX_AGE_HOURS = 24 * 366


# --- list_storage -----------------------------------------------------------------


@dataclass(frozen=True)
class Storage:
    name: str
    node: str
    plugin: str
    status: str
    shared: bool
    content: tuple[str, ...]
    used: int
    total: int


async def fetch_storages(client: ProxmoxClient) -> list[Storage]:
    data = await client.get(api_path("cluster_resources"), params={"type": "storage"})
    return [
        Storage(
            name=str(s.get("storage", "?")),
            node=str(s.get("node", "?")),
            plugin=str(s.get("plugintype", "?")),
            status=str(s.get("status", "unknown")),
            shared=bool(s.get("shared")),
            content=tuple(c for c in str(s.get("content", "")).split(",") if c),
            used=int(s.get("disk") or 0),
            total=int(s.get("maxdisk") or 0),
        )
        for s in data
        if s.get("type") == "storage"
    ]


def _dedupe_shared(storages: list[Storage]) -> list[tuple[Storage, list[str]]]:
    """Shared storages appear once per node; report them once, with their nodes."""
    result: dict[tuple[str, str], tuple[Storage, list[str]]] = {}
    for s in sorted(storages, key=lambda s: (s.status != "available", s.name, s.node)):
        key = (s.name, "*") if s.shared else (s.name, s.node)
        if key in result:
            result[key][1].append(s.node)
        else:
            result[key] = (s, [s.node])
    return sorted(result.values(), key=lambda item: (item[0].name, item[0].node))


async def list_storage(
    registry: Registry, server: str | None = None, node: str | None = None
) -> str:
    if node is not None:
        validate_node(node)

    async def run(client: ProxmoxClient) -> str:
        everything = await fetch_storages(client)
        storages = [s for s in everything if node is None or s.node == node]
        entries = _dedupe_shared(storages)
        head = f"{client.server.name}: {len(entries)} storage(s)"
        if not everything:
            return f"{head}\n{nothing_visible('storages')}"
        if not entries:
            return f"{head}\n  (no storage on node {node})"
        return "\n".join([head, *(f"  {_storage_line(s, nodes)}" for s, nodes in entries)])

    return "\n\n".join(await per_server(registry, server, run))


def _storage_line(s: Storage, nodes: list[str]) -> str:
    where = f"shared ({', '.join(sorted(nodes))})" if s.shared else f"on {s.node}"
    parts = [f"{s.name} ({s.plugin}) {where}"]
    if s.status != "available":
        parts.append(s.status.upper())
    if s.total:
        parts.append(usage(s.used, s.total))
        parts.append(f"{human_bytes(s.total - s.used)} free")
    if s.content:
        parts.append(f"content {','.join(s.content)}")
    return " · ".join(parts)


# --- list_backups -----------------------------------------------------------------


@dataclass(frozen=True)
class Backup:
    vmid: int
    ctime: int
    size: int
    storage: str
    verify: str | None
    protected: bool


async def list_backups(
    registry: Registry,
    server: str | None = None,
    vmid: int | None = None,
    max_age_hours: float | None = None,
    include_templates: bool = False,
    now: float | None = None,
) -> str:
    """Last backup per guest from every backup-capable storage (including PBS storages).

    With ``max_age_hours`` only guests *without* a backup newer than that are listed.
    """
    wanted = int(validate_vmid(vmid)) if vmid is not None else None
    if max_age_hours is not None and not 0 < max_age_hours <= MAX_AGE_HOURS:
        raise ValidationError(f"max_age_hours must be between 0 and {MAX_AGE_HOURS}")
    current = time.time() if now is None else now

    async def run(client: ProxmoxClient) -> str:
        return await _server_backups(client, wanted, max_age_hours, include_templates, current)

    return "\n\n".join(await per_server(registry, server, run))


async def _server_backups(
    client: ProxmoxClient,
    vmid: int | None,
    max_age_hours: float | None,
    include_templates: bool,
    now: float,
) -> str:
    guests, storages = await asyncio.gather(fetch_guests(client), fetch_storages(client))
    guests = [g for g in guests if (include_templates or not g.template)]
    if vmid is not None:
        guests = [g for g in guests if g.vmid == vmid]
        if not guests:
            raise ValidationError(f"VMID {vmid} was not found on {client.server.name}.")

    capable = [s for s, _ in _dedupe_shared(storages) if "backup" in s.content]
    targets = [s for s in capable if s.status == "available"]
    # A backup storage PVE cannot reach (a down PBS, an unmounted NFS share) still
    # holds backups: say so instead of letting its guests read as "no backup".
    skipped = [s for s in capable if s.status != "available"]
    params: dict[str, str | int] = {"content": "backup"}
    if vmid is not None:
        params["vmid"] = vmid
    results = await asyncio.gather(
        *(
            client.get(api_path("storage_content", node=s.node, storage=s.name), params=params)
            for s in targets
        ),
        return_exceptions=True,
    )

    backups: dict[int, list[Backup]] = {}
    problems: list[str] = []
    for storage, result in zip(targets, results, strict=True):
        if isinstance(result, ProxsightError):
            problems.append(f"{storage.name} on {storage.node}: {result}")
            continue
        if isinstance(result, BaseException):
            raise result
        for item in result:
            if item.get("content", "backup") != "backup" or item.get("vmid") is None:
                continue
            verification = item.get("verification") or {}
            b = Backup(
                vmid=int(item["vmid"]),
                ctime=int(item.get("ctime") or 0),
                size=int(item.get("size") or 0),
                storage=storage.name,
                verify=verification.get("state"),
                protected=bool(item.get("protected")),
            )
            backups.setdefault(b.vmid, []).append(b)

    cutoff = now - max_age_hours * 3600 if max_age_hours is not None else None
    rows: list[str] = []
    for g in guests:
        history = sorted(backups.get(g.vmid, []), key=lambda b: b.ctime, reverse=True)
        last = history[0] if history else None
        if cutoff is not None and last is not None and last.ctime >= cutoff:
            continue
        rows.append(_backup_line(g, history, now))

    name = client.server.name
    if cutoff is not None:
        head = (
            f"{name}: {len(rows)} of {len(guests)} guest(s) have no backup in the last "
            f"{max_age_hours:g}h"
        )
    else:
        never = sum(1 for g in guests if not backups.get(g.vmid))
        head = f"{name}: {len(guests)} guest(s), {never} without any backup"
    head += f" (checked {len(targets)} backup storage(s); times in UTC)"
    lines = [head]
    if skipped:
        lines.append(
            "  WARNING: these backup storages are not available on PVE, so their backups were "
            "NOT checked and 'no backup' below may be wrong:"
        )
        lines += [f"    {st.name} ({st.plugin}) on {st.node}: status {st.status}" for st in skipped]
    if not guests and vmid is None:
        lines.append(nothing_visible("guests"))
    lines += [f"  {r}" for r in rows]
    if problems:
        lines.append("  WARNING: these storages could not be read, results may be incomplete:")
        lines += [f"    {p}" for p in problems]
    return "\n".join(lines)


def _backup_line(g: Guest, history: list[Backup], now: float) -> str:
    if not history:
        return f"{g.label}: NO BACKUP FOUND"
    last = history[0]
    parts = [f"{g.label}: last backup {when(last.ctime, now)} on {last.storage}"]
    if last.size:
        parts.append(human_bytes(last.size))
    if last.verify:
        parts.append(f"verify {last.verify}")
    parts.append(f"{len(history)} backup(s) total")
    protected = sum(1 for b in history if b.protected)
    if protected:
        parts.append(f"{protected} protected")
    return " · ".join(parts)
