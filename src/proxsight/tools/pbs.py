"""Proxmox Backup Server tools: datastores, snapshots and verification."""

from __future__ import annotations

import asyncio
import time
from collections import Counter
from typing import Any, Literal

from ..client import ProxmoxClient
from ..config import ServerKind
from ..errors import ProxsightError, ValidationError
from ..formatting import human_bytes, timestamp, usage, when
from ..paths import (
    api_path,
    validate_backup_id,
    validate_backup_type,
    validate_namespace,
    validate_storage,
)
from ..registry import Registry
from .pve_common import per_server

BackupType = Literal["vm", "ct", "host"]
MAX_SNAPSHOTS = 100
MAX_FAILED_SHOWN = 20


async def _optional(client: ProxmoxClient, template: str) -> list[dict[str, Any]] | None:
    """Endpoints that older PBS versions or narrow tokens may not offer."""
    try:
        data = await client.get(api_path(template))
    except ProxsightError:
        return None
    return list(data) if isinstance(data, list) else None


async def _datastore_names(client: ProxmoxClient, only: str | None) -> list[str]:
    if only is not None:
        return [validate_storage(only)]
    data = await client.get(api_path("pbs_datastores"))
    return sorted(str(d["store"]) for d in data if d.get("store"))


def _state(raw: Any) -> str:
    if raw is None:
        return "never run"
    return "ok" if raw == "ok" else f"FAILED: {str(raw)[:160]}"


# --- pbs_datastores ---------------------------------------------------------------


async def pbs_datastores(
    registry: Registry, server: str | None = None, now: float | None = None
) -> str:
    current = time.time() if now is None else now

    async def run(client: ProxmoxClient) -> str:
        usage_list, gc_jobs, prune_jobs = await asyncio.gather(
            client.get(api_path("pbs_datastore_usage")),
            _optional(client, "pbs_gc_jobs"),
            _optional(client, "pbs_prune_jobs"),
        )
        stores = sorted(usage_list, key=lambda d: str(d.get("store")))
        lines = [f"{client.server.name}: {len(stores)} datastore(s) (times in UTC)"]
        for d in stores:
            lines += _datastore_lines(d, gc_jobs, prune_jobs, current)
        return "\n".join(lines)

    return "\n\n".join(await per_server(registry, server, run, kind=ServerKind.PBS))


def _datastore_lines(
    d: dict[str, Any],
    gc_jobs: list[dict[str, Any]] | None,
    prune_jobs: list[dict[str, Any]] | None,
    now: float,
) -> list[str]:
    store = str(d.get("store", "?"))
    if d.get("error"):
        return [f"  {store}: ERROR - {str(d['error'])[:200]}"]
    head = f"  {store}: {usage(d.get('used'), d.get('total'))}, {human_bytes(d.get('avail'))} free"
    full = d.get("estimated-full-date")
    if isinstance(full, (int, float)) and full > 0:
        head += f", estimated full {timestamp(full)}"
    lines = [head]

    gc = next((g for g in gc_jobs or [] if g.get("store") == store), None)
    if gc is not None:
        gc_line = f"    GC: {_state(gc.get('last-run-state'))}"
        if gc.get("last-run-endtime"):
            gc_line += f", last {when(gc['last-run-endtime'], now)}"
        if gc.get("removed-bytes") is not None:
            gc_line += f", removed {human_bytes(gc['removed-bytes'])}"
        if gc.get("pending-bytes"):
            gc_line += f", pending {human_bytes(gc['pending-bytes'])}"
        gc_line += (
            f"; next {when(gc['next-run'], now)}" if gc.get("next-run") else "; not scheduled"
        )
        lines.append(gc_line)
    elif gc_jobs is not None:
        lines.append("    GC: no status")

    prunes = [p for p in prune_jobs or [] if p.get("store") == store]
    for p in prunes:
        keep = ", ".join(
            f"{k.removeprefix('keep-')} {v}" for k, v in sorted(p.items()) if k.startswith("keep-")
        )
        line = f"    Prune job {p.get('id', '?')}: {_state(p.get('last-run-state'))}"
        if p.get("last-run-endtime"):
            line += f", last {when(p['last-run-endtime'], now)}"
        if p.get("disable"):
            line += ", DISABLED"
        if keep:
            line += f"; keeps {keep}"
        lines.append(line)
    if prune_jobs is not None and not prunes:
        lines.append("    Prune: no prune job for this datastore")
    return lines


# --- pbs_snapshots ----------------------------------------------------------------


async def pbs_snapshots(
    registry: Registry,
    server: str | None = None,
    datastore: str | None = None,
    backup_type: BackupType | None = None,
    backup_id: str | None = None,
    namespace: str | None = None,
    limit: int = 10,
    now: float | None = None,
) -> str:
    """Snapshot groups per datastore; with ``backup_id``, the individual snapshots."""
    params: dict[str, str | int] = {}
    if backup_type is not None:
        params["backup-type"] = validate_backup_type(backup_type)
    if backup_id is not None:
        params["backup-id"] = validate_backup_id(backup_id)
    if namespace is not None:
        params["ns"] = validate_namespace(namespace)
    if not 1 <= limit <= MAX_SNAPSHOTS:
        raise ValidationError(f"limit must be between 1 and {MAX_SNAPSHOTS}")
    current = time.time() if now is None else now

    async def run(client: ProxmoxClient) -> str:
        stores = await _datastore_names(client, datastore)
        results = await asyncio.gather(
            *(_store_snapshots(client, s, params) for s in stores), return_exceptions=True
        )
        lines = [f"{client.server.name}: {len(stores)} datastore(s) (times in UTC)"]
        for store, result in zip(stores, results, strict=True):
            if isinstance(result, ProxsightError):
                lines.append(f"  {store}: ERROR - {result}")
            elif isinstance(result, BaseException):
                raise result
            else:
                lines += _snapshot_lines(store, result, backup_id is not None, limit, current)
        return "\n".join(lines)

    return "\n\n".join(await per_server(registry, server, run, kind=ServerKind.PBS))


async def _store_snapshots(
    client: ProxmoxClient, store: str, params: dict[str, str | int]
) -> list[dict[str, Any]]:
    data = await client.get(api_path("pbs_snapshots", datastore=store), params=params or None)
    return list(data)


def _group_key(s: dict[str, Any]) -> tuple[str, int, str]:
    backup_id = str(s.get("backup-id", "?"))
    numeric = int(backup_id) if backup_id.isdigit() else 0
    return (str(s.get("backup-type", "?")), numeric, backup_id)


def _snapshot_lines(
    store: str, snapshots: list[dict[str, Any]], detailed: bool, limit: int, now: float
) -> list[str]:
    if not snapshots:
        return [f"  {store}: no snapshots"]
    groups: dict[tuple[str, int, str], list[dict[str, Any]]] = {}
    for s in snapshots:
        groups.setdefault(_group_key(s), []).append(s)

    lines = [f"  {store}: {len(snapshots)} snapshot(s) in {len(groups)} group(s)"]
    for key in sorted(groups):
        items = sorted(groups[key], key=lambda s: s.get("backup-time", 0), reverse=True)
        newest, oldest = items[0], items[-1]
        size = sum(int(s.get("size") or 0) for s in items)
        verify = (newest.get("verification") or {}).get("state", "not verified")
        comment = f' "{newest["comment"]}"' if newest.get("comment") else ""
        lines.append(
            f"    {key[0]}/{key[2]}{comment}: {len(items)} snapshot(s), newest "
            f"{when(newest.get('backup-time'), now)}, oldest {timestamp(oldest.get('backup-time'))}"
            f", {human_bytes(size)} total, newest verify {verify}"
        )
        if detailed:
            for s in items[:limit]:
                state = (s.get("verification") or {}).get("state", "not verified")
                extra = " · protected" if s.get("protected") else ""
                lines.append(
                    f"      {when(s.get('backup-time'), now)} · "
                    f"{human_bytes(s.get('size'))} · verify {state}{extra}"
                )
            if len(items) > limit:
                lines.append(f"      ... {len(items) - limit} older snapshot(s) not shown")
    return lines


# --- pbs_verify_status ------------------------------------------------------------


async def pbs_verify_status(
    registry: Registry,
    server: str | None = None,
    datastore: str | None = None,
    now: float | None = None,
) -> str:
    current = time.time() if now is None else now

    async def run(client: ProxmoxClient) -> str:
        stores = await _datastore_names(client, datastore)
        jobs, snapshot_results = await asyncio.gather(
            _optional(client, "pbs_verify_jobs"),
            asyncio.gather(
                *(_store_snapshots(client, s, {}) for s in stores), return_exceptions=True
            ),
        )
        lines = [f"{client.server.name}: verification status (times in UTC)"]
        for store, result in zip(stores, snapshot_results, strict=True):
            store_jobs = [j for j in jobs or [] if j.get("store") == store]
            lines += _verify_lines(store, store_jobs, jobs is not None, result, current)
        return "\n".join(lines)

    return "\n\n".join(await per_server(registry, server, run, kind=ServerKind.PBS))


def _verify_lines(
    store: str,
    jobs: list[dict[str, Any]],
    jobs_known: bool,
    snapshots: list[dict[str, Any]] | BaseException,
    now: float,
) -> list[str]:
    lines = [f"  {store}:"]
    for j in jobs:
        line = f"    Verify job {j.get('id', '?')}: {_state(j.get('last-run-state'))}"
        if j.get("last-run-endtime"):
            line += f", last {when(j['last-run-endtime'], now)}"
        if j.get("next-run"):
            line += f", next {when(j['next-run'], now)}"
        if j.get("schedule"):
            line += f" (schedule {j['schedule']})"
        lines.append(line)
    if jobs_known and not jobs:
        lines.append("    No verify job configured for this datastore")

    if isinstance(snapshots, ProxsightError):
        lines.append(f"    Snapshots: ERROR - {snapshots}")
        return lines
    if isinstance(snapshots, BaseException):
        raise snapshots

    states = Counter((s.get("verification") or {}).get("state", "not verified") for s in snapshots)
    summary = ", ".join(f"{n} {state}" for state, n in sorted(states.items()))
    lines.append(f"    Snapshots: {len(snapshots)} total ({summary or 'none'})")
    failed = [s for s in snapshots if (s.get("verification") or {}).get("state") == "failed"]
    failed.sort(key=lambda s: s.get("backup-time", 0), reverse=True)
    for s in failed[:MAX_FAILED_SHOWN]:
        lines.append(
            f"    FAILED {s.get('backup-type')}/{s.get('backup-id')} "
            f"{when(s.get('backup-time'), now)}"
        )
    if len(failed) > MAX_FAILED_SHOWN:
        lines.append(f"    ... {len(failed) - MAX_FAILED_SHOWN} more failed snapshot(s)")
    return lines
