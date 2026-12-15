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
