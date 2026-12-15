"""Render docs/assets/demo.svg: an animated terminal showing real proxsight output.

The output is produced by the actual tool functions, run against a mocked Proxmox
API that serves made-up demo data (example.com hosts, documentation IP ranges).
Nothing here talks to a real server.

    uv run python scripts/make_demo.py
"""

from __future__ import annotations

import asyncio
import time
from html import escape
from pathlib import Path
from typing import Any

import httpx
import respx

from proxsight.config import load_config
from proxsight.registry import Registry
from proxsight.tools import common, pbs, pve_cluster, pve_storage

OUT = Path(__file__).resolve().parent.parent / "docs" / "assets" / "demo.svg"

NOW = 1_797_321_600  # 2026-12-15 08:00Z
HOUR, DAY = 3600, 86400
PVE = "https://pve.example.com:8006/api2/json"
PBS = "https://pbs.example.com:8007/api2/json"
ENV = {
    "PROXSIGHT_LAB_URL": "https://pve.example.com:8006",
    "PROXSIGHT_LAB_TOKEN_ID": "proxsight@pve!mcp",
    "PROXSIGHT_LAB_TOKEN_SECRET": "00000000-0000-0000-0000-000000000000",
    "PROXSIGHT_BACKUP_KIND": "pbs",
    "PROXSIGHT_BACKUP_URL": "https://pbs.example.com:8007",
    "PROXSIGHT_BACKUP_TOKEN_ID": "proxsight@pbs!mcp",
    "PROXSIGHT_BACKUP_TOKEN_SECRET": "00000000-0000-0000-0000-000000000000",
}


def guest(vmid: int, name: str, kind: str, node: str, tags: str = "") -> dict[str, Any]:
    return {
        "id": f"{kind}/{vmid}",
        "type": kind,
        "vmid": vmid,
        "name": name,
        "node": node,
        "status": "running",
        "tags": tags,
        "maxcpu": 4,
        "maxmem": 8 * 1024**3,
        "mem": 3 * 1024**3,
        "cpu": 0.05,
        "maxdisk": 64 * 1024**3,
        "uptime": 20 * DAY,
    }


GUESTS = [
    guest(101, "web-01", "qemu", "pve1", "prod;web"),
    guest(102, "web-02", "qemu", "pve2", "prod;web"),
    guest(110, "db-01", "qemu", "pve1", "prod;db"),
    guest(120, "gitlab", "qemu", "pve2"),
    guest(130, "dns-01", "lxc", "pve1", "infra"),
    guest(131, "monitoring", "lxc", "pve2", "infra"),
    guest(140, "build-runner", "lxc", "pve2", "ci"),
]


def storage(name: str, node: str, plugin: str, content: str, shared: int) -> dict[str, Any]:
    return {
        "id": f"storage/{node}/{name}",
        "type": "storage",
        "storage": name,
        "node": node,
        "plugintype": plugin,
        "status": "available",
        "shared": shared,
        "content": content,
        "disk": 400 * 1024**3,
        "maxdisk": 1024**4,
    }


STORAGES = [
    storage("local", "pve1", "dir", "iso,vztmpl,backup", 0),
    storage("local", "pve2", "dir", "iso,vztmpl,backup", 0),
    storage("pbs-main", "pve1", "pbs", "backup", 1),
    storage("pbs-main", "pve2", "pbs", "backup", 1),
]


def backup(vmid: int, age: float, size_gib: float, verify: str | None = "ok") -> dict[str, Any]:
    item: dict[str, Any] = {
        "volid": f"pbs-main:backup/{vmid}/{age}",
        "content": "backup",
        "vmid": vmid,
        "ctime": int(NOW - age),
        "size": int(size_gib * 1024**3),
    }
    if verify:
        item["verification"] = {"state": verify}
    return item


PBS_BACKUPS = [
    *(backup(v, 6 * HOUR + v * 60, 12) for v in (101, 102, 120, 130, 131)),
    *(backup(v, 30 * HOUR + v * 60, 12) for v in (101, 102, 120, 130, 131)),
]
LOCAL_PVE1 = [backup(110, 6 * DAY, 41.5, verify=None)]

TASKS_PVE1 = [
    {
        "upid": "UPID:pve1:1",
        "node": "pve1",
        "type": "vzdump",
        "id": "110",
        "user": "root@pam",
        "starttime": NOW - 7 * HOUR,
        "endtime": NOW - 7 * HOUR + 602,
        "status": "VM 110 - unable to acquire lock: got timeout",
    },
]


def mock_api(router: respx.MockRouter) -> None:
    def ok(data: Any) -> httpx.Response:
        return httpx.Response(200, json={"data": data})

    router.get(f"{PVE}/version").mock(return_value=ok({"version": "8.4.1", "release": "8.4"}))
    router.get(f"{PVE}/cluster/status").mock(return_value=ok([]))
    nodes = [{"node": n, "status": "online"} for n in ("pve1", "pve2")]
    router.get(f"{PVE}/nodes").mock(return_value=ok(nodes))
    router.get(f"{PVE}/cluster/resources", params={"type": "vm"}).mock(return_value=ok(GUESTS))
    router.get(f"{PVE}/cluster/resources", params={"type": "storage"}).mock(
        return_value=ok(STORAGES)
    )
    router.get(f"{PVE}/nodes/pve1/storage/pbs-main/content").mock(return_value=ok(PBS_BACKUPS))
    router.get(f"{PVE}/nodes/pve1/storage/local/content").mock(return_value=ok(LOCAL_PVE1))
    router.get(f"{PVE}/nodes/pve2/storage/local/content").mock(return_value=ok([]))
    router.get(f"{PVE}/nodes/pve1/tasks").mock(return_value=ok(TASKS_PVE1))
    router.get(f"{PVE}/nodes/pve2/tasks").mock(return_value=ok([]))

    router.get(f"{PBS}/version").mock(return_value=ok({"version": "3.4.1", "release": "3.4"}))
    router.get(f"{PBS}/admin/datastore").mock(return_value=ok([{"store": "main"}]))
    router.get(f"{PBS}/status/datastore-usage").mock(
        return_value=ok(
            [
                {
                    "store": "main",
                    "total": 4 * 1024**4,
                    "used": int(3.1 * 1024**4),
                    "avail": int(0.9 * 1024**4),
                    "estimated-full-date": NOW + 36 * DAY,
                }
            ]
        )
    )
    router.get(f"{PBS}/admin/gc").mock(
        return_value=ok(
            [
                {
                    "store": "main",
                    "last-run-state": "OK",
                    "last-run-endtime": NOW - 10 * HOUR,
                    "next-run": NOW + 14 * HOUR,
                    "removed-bytes": 12 * 1024**3,
                }
            ]
        )
    )
    router.get(f"{PBS}/admin/prune").mock(
        return_value=ok(
            [
                {
                    "id": "daily",
                    "store": "main",
                    "last-run-state": "OK",
                    "last-run-endtime": NOW - 9 * HOUR,
                    "keep-daily": 7,
                    "keep-weekly": 4,
                }
            ]
        )
    )


# (prompt, shown command, coroutine factory)
Scene = tuple[str, str, Any]


async def collect() -> list[tuple[str, str, str]]:
    registry = Registry(load_config(env=ENV))
    scenes: list[Scene] = [
        ("Is everything reachable?", "list_servers()", lambda: common.list_servers(registry)),
        (
            "Which guests missed last night's backup?",
            "list_backups(max_age_hours=24)",
            lambda: pve_storage.list_backups(registry, max_age_hours=24, now=NOW),
        ),
        (
            "Why did db-01 fail?",
            "list_tasks(errors_only=True, since_hours=24)",
            lambda: pve_cluster.list_tasks(registry, errors_only=True, since_hours=24, now=NOW),
        ),
        (
            "Is the backup server healthy?",
            "pbs_datastores()",
            lambda: pbs.pbs_datastores(registry, now=NOW),
        ),
    ]
    results = []
    try:
        with respx.mock(assert_all_mocked=True, assert_all_called=False) as router:
            mock_api(router)
            for prompt, command, make in scenes:
                results.append((prompt, command, await make()))
    finally:
        await registry.aclose()
    return results


# --- rendering --------------------------------------------------------------------

FONT = 13
LINE = 19
CHAR = 7.83  # advance width of a 13px monospace glyph
PAD_X, TOP = 20, 52
COLS = 136
ROWS = 8
WIDTH = int(PAD_X * 2 + COLS * CHAR)
HEIGHT = TOP + ROWS * LINE + 18
TYPE_SPEED = 0.035  # seconds per typed character
LINE_GAP = 0.09  # seconds between output lines
HOLD = 3.2  # seconds a finished scene stays on screen


def clip(text: str) -> str:
    return text if len(text) <= COLS else text[: COLS - 1] + "…"


def render(scenes: list[tuple[str, str, str]]) -> str:
    timeline: list[tuple[float, float, list[tuple[str, str, float, float]]]] = []
    t = 0.4
    for prompt, command, output in scenes:
        start = t
        rows: list[tuple[str, str, float, float]] = []  # (css class, text, show at, type secs)
        q = f"# {prompt}"
        rows.append(("q", q, t, len(q) * TYPE_SPEED))
        t += len(q) * TYPE_SPEED + 0.35
        c = f"> {command}"
        rows.append(("c", c, t, len(c) * TYPE_SPEED))
        t += len(c) * TYPE_SPEED + 0.5
        for line in output.splitlines()[: ROWS - 3]:
            rows.append((classify(line), clip(line), t, 0.0))
            t += LINE_GAP
        t += HOLD
        timeline.append((start, t, rows))
    total = t + 0.4

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" '
        f'viewBox="0 0 {WIDTH} {HEIGHT}" role="img" aria-label="proxsight demo: real tool '
        'output against demo data">',
        "<style>",
        "text{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,'Liberation Mono',"
        f"monospace;font-size:{FONT}px;white-space:pre}}",
        ".o{fill:#CBD5E1}.q{fill:#64748B}.c{fill:#2DD4BF;font-weight:600}"
        ".w{fill:#FBBF24}.e{fill:#F87171}.h{fill:#F1F5F9;font-weight:600}",
        ".s,.r{opacity:0}",
    ]
    body: list[str] = []
    for i, (start, end, rows) in enumerate(timeline):
        a, b = 100 * start / total, 100 * end / total
        parts.append(
            f"@keyframes s{i}{{0%,{a:.3f}%{{opacity:0}}{a + 0.01:.3f}%,{b:.3f}%{{opacity:1}}"
            f"{b + 0.01:.3f}%,100%{{opacity:0}}}}.s{i}{{animation:s{i} {total:.2f}s infinite}}"
        )
        body.append(f'<g class="s s{i}">')
        for j, (cls, text, at, typing) in enumerate(rows):
            y = TOP + j * LINE
            key = f"r{i}_{j}"
            p = 100 * at / total
            if typing:
                done_at = 100 * (at + typing) / total
                width = len(text) * CHAR + 2
                parts.append(
                    f"@keyframes {key}{{0%,{p:.3f}%{{width:0}}"
                    f"{done_at:.3f}%,100%{{width:{width:.0f}px}}}}"
                    f"#{key}{{animation:{key} {total:.2f}s steps({len(text)}) infinite}}"
                )
                body.append(
                    f'<clipPath id="c{key}"><rect id="{key}" x="{PAD_X}" y="{y - 14}" '
                    f'width="0" height="{LINE}"/></clipPath>'
                    f'<text class="{cls}" x="{PAD_X}" y="{y}" clip-path="url(#c{key})">'
                    f"{escape(text)}</text>"
                )
            else:
                parts.append(
                    f"@keyframes {key}{{0%,{p:.3f}%{{opacity:0}}{p + 0.01:.3f}%,100%{{opacity:1}}}}"
                    f".{key}{{animation:{key} {total:.2f}s infinite}}"
                )
                body.append(
                    f'<text class="r {cls} {key}" x="{PAD_X}" y="{y}">{escape(text)}</text>'
                )
        body.append("</g>")
    parts.append("</style>")
    parts += [
        f'<rect width="{WIDTH}" height="{HEIGHT}" rx="10" fill="#0B1324"/>',
        f'<rect width="{WIDTH}" height="32" rx="10" fill="#111C33"/>',
        f'<rect y="22" width="{WIDTH}" height="10" fill="#111C33"/>',
        '<circle cx="20" cy="16" r="5.5" fill="#F87171"/>'
        '<circle cx="38" cy="16" r="5.5" fill="#FBBF24"/>'
        '<circle cx="56" cy="16" r="5.5" fill="#34D399"/>',
        f'<text x="{WIDTH / 2:.0f}" y="20" text-anchor="middle" style="fill:#64748B;'
        'font-size:12px">proxsight · demo data, real output</text>',
        *body,
        "</svg>",
    ]
    return "\n".join(parts) + "\n"


def classify(line: str) -> str:
    if "NO BACKUP" in line or "FAILED" in line or "ERROR" in line:
        return "e"
    if "WARNING" in line or "SOON" in line or "have no backup" in line or "last backup" in line:
        return "w"
    if not line.startswith(" "):
        return "h"
    return "o"


def main() -> None:
    started = time.perf_counter()
    scenes = asyncio.run(collect())
    for prompt, command, output in scenes:
        print(f"# {prompt}\n> {command}\n{output}\n")
    OUT.write_text(render(scenes), encoding="utf-8")
    print(f"wrote {OUT} ({OUT.stat().st_size} bytes, {time.perf_counter() - started:.1f}s)")


if __name__ == "__main__":
    main()
