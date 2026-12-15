"""Shared fixtures. All hosts use reserved example names; no test talks to a real server."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from typing import Any

import pytest
import respx

from proxsight.config import Config, load_config
from proxsight.registry import Registry

PVE_URL = "https://pve.example.com:8006"
PBS_URL = "https://pbs.example.com:8007"
PVE_API = f"{PVE_URL}/api2/json"
PBS_API = f"{PBS_URL}/api2/json"

# Obviously fake, but shaped like real Proxmox token secrets so leak checks are meaningful.
PVE_SECRET = "11111111-2222-3333-4444-555555555555"
PBS_SECRET = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"

BASE_ENV: dict[str, str] = {
    "PROXSIGHT_LAB_URL": PVE_URL,
    "PROXSIGHT_LAB_TOKEN_ID": "auditor@pve!proxsight",
    "PROXSIGHT_LAB_TOKEN_SECRET": PVE_SECRET,
    "PROXSIGHT_BACKUP_URL": PBS_URL,
    "PROXSIGHT_BACKUP_KIND": "pbs",
    "PROXSIGHT_BACKUP_TOKEN_ID": "auditor@pbs!proxsight",
    "PROXSIGHT_BACKUP_TOKEN_SECRET": PBS_SECRET,
}


def ok(data: Any) -> dict[str, Any]:
    """Wrap ``data`` the way the Proxmox API does."""
    return {"data": data}


@pytest.fixture
def env() -> dict[str, str]:
    return dict(BASE_ENV)


@pytest.fixture
def config(env: dict[str, str]) -> Config:
    return load_config(env=env)


@pytest.fixture
async def registry(config: Config) -> AsyncIterator[Registry]:
    reg = Registry(config)
    yield reg
    await reg.aclose()


@pytest.fixture
def api() -> Iterator[respx.MockRouter]:
    """Mock every HTTP request; unmatched requests fail the test."""
    with respx.mock(assert_all_called=False, assert_all_mocked=True) as router:
        yield router


# --- Canned API payloads -----------------------------------------------------

NODES = [
    {
        "node": "pve1",
        "status": "online",
        "cpu": 0.125,
        "maxcpu": 16,
        "mem": 25_125_000_000,
        "maxmem": 67_430_000_000,
        "disk": 13_000_000_000,
        "maxdisk": 101_250_000_000,
        "uptime": 1_051_200,
    },
    {
        "node": "pve2",
        "status": "online",
        "cpu": 0.5,
        "maxcpu": 8,
        "mem": 30_000_000_000,
        "maxmem": 33_000_000_000,
        "disk": 90_000_000_000,
        "maxdisk": 100_000_000_000,
        "uptime": 7_200,
    },
    {"node": "pve3", "status": "offline"},
]

NODE_STATUS_PVE1 = {
    "cpu": 0.125,
    "loadavg": ["0.52", "0.61", "0.70"],
    "cpuinfo": {"cpus": 16, "model": "Example CPU", "sockets": 1},
    "memory": {"total": 67_430_000_000, "used": 25_125_000_000, "free": 42_305_000_000},
    "swap": {"total": 8_589_934_592, "used": 0, "free": 8_589_934_592},
    "rootfs": {"total": 101_250_000_000, "used": 13_000_000_000, "avail": 88_250_000_000},
    "uptime": 1_051_200,
    "pveversion": "pve-manager/8.3.2/0000000000000000",
    "kversion": "Linux 6.8.12-4-pve #1 SMP PREEMPT_DYNAMIC PMX 6.8.12-4",
    "current-kernel": {"release": "6.8.12-4-pve", "sysname": "Linux"},
}

NODE_STATUS_PVE2 = {
    "cpu": 0.5,
    "loadavg": ["4.01", "3.80", "3.55"],
    "cpuinfo": {"cpus": 8},
    "memory": {"total": 33_000_000_000, "used": 30_000_000_000},
    "rootfs": {"total": 100_000_000_000, "used": 90_000_000_000},
    "uptime": 7_200,
    "pveversion": "pve-manager/8.3.2/0000000000000000",
}


# --- Guests, storage and backups (Proxmox VE) -------------------------------------

# A fixed "now" so relative times in tool output are deterministic: 2027-01-15 08:00Z.
NOW = 1_800_000_000
HOUR = 3600
DAY = 86_400

GUESTS = [
    {
        "id": "qemu/100",
        "type": "qemu",
        "vmid": 100,
        "name": "web-01",
        "node": "pve1",
        "status": "running",
        "cpu": 0.031,
        "maxcpu": 4,
        "mem": 1_288_490_188,
        "maxmem": 4_294_967_296,
        "disk": 0,
        "maxdisk": 34_359_738_368,
        "uptime": 266_400,
        "tags": "prod;web",
    },
    {
        "id": "lxc/101",
        "type": "lxc",
        "vmid": 101,
        "name": "dns-01",
        "node": "pve2",
        "status": "running",
        "cpu": 0.002,
        "maxcpu": 1,
        "mem": 134_217_728,
        "maxmem": 536_870_912,
        "disk": 1_073_741_824,
        "maxdisk": 8_589_934_592,
        "uptime": 1_000,
        "tags": "infra",
    },
    {
        "id": "qemu/102",
        "type": "qemu",
        "vmid": 102,
        "name": "db-01",
        "node": "pve1",
        "status": "stopped",
        "maxcpu": 8,
        "maxmem": 17_179_869_184,
        "maxdisk": 107_374_182_400,
        "tags": "prod",
        "lock": "backup",
    },
    {
        "id": "qemu/9000",
        "type": "qemu",
        "vmid": 9000,
        "name": "ubuntu-tpl",
        "node": "pve1",
        "status": "stopped",
        "template": 1,
        "maxcpu": 2,
        "maxmem": 2_147_483_648,
        "maxdisk": 3_758_096_384,
    },
]


def _storage(
    name: str,
    node: str,
    plugin: str,
    content: str,
    shared: int,
    used: float,
    total: float,
    status: str = "available",
) -> dict[str, Any]:
    return {
        "id": f"storage/{node}/{name}",
        "type": "storage",
        "storage": name,
        "node": node,
        "plugintype": plugin,
        "content": content,
        "shared": shared,
        "status": status,
        "disk": int(used),
        "maxdisk": int(total),
    }


STORAGES = [
    _storage("local", "pve1", "dir", "iso,vztmpl,backup", 0, 20e9, 100e9),
    _storage("local", "pve2", "dir", "iso,vztmpl,backup", 0, 10e9, 100e9),
    _storage("local-lvm", "pve1", "lvmthin", "images,rootdir", 0, 90e9, 100e9),
    _storage("pbs-main", "pve1", "pbs", "backup", 1, 1.2e12, 4e12),
    _storage("pbs-main", "pve2", "pbs", "backup", 1, 1.2e12, 4e12),
]

BACKUPS_PBS = [
    {
        "volid": "pbs-main:backup/vm/100/a",
        "content": "backup",
        "vmid": 100,
        "ctime": NOW - 6 * HOUR,
        "size": 4_400_000_000,
        "verification": {"state": "ok"},
    },
    {
        "volid": "pbs-main:backup/vm/100/b",
        "content": "backup",
        "vmid": 100,
        "ctime": NOW - 30 * HOUR,
        "size": 4_300_000_000,
        "protected": 1,
    },
    {
        "volid": "pbs-main:backup/ct/101/a",
        "content": "backup",
        "vmid": 101,
        "ctime": NOW - 50 * HOUR,
        "size": 300_000_000,
        "verification": {"state": "failed"},
    },
]
BACKUPS_LOCAL_PVE1 = [
    {
        "volid": "local:backup/vzdump-qemu-102.vma.zst",
        "content": "backup",
        "vmid": 102,
        "ctime": NOW - 10 * DAY,
        "size": 20_000_000_000,
    },
]


def mock_permission_probes(api: respx.MockRouter) -> None:
    """The checks list_servers makes after /version, answered as for a healthy token."""
    api.get(f"{PVE_API}/cluster/status").respond(json=ok([{"type": "node", "name": "pve1"}]))
    api.get(f"{PBS_API}/admin/datastore").respond(json=ok([{"store": "main"}]))
