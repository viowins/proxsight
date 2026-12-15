"""Optional tests against a real Proxmox VE server.

They are skipped unless run with ``pytest -m integration`` and these are set::

    PROXSIGHT_IT_URL, PROXSIGHT_IT_TOKEN_ID, PROXSIGHT_IT_TOKEN_SECRET
    PROXSIGHT_IT_FINGERPRINT (optional)

Use a token with the PVEAuditor role only.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator

import pytest

from proxsight.config import load_config
from proxsight.registry import Registry
from proxsight.tools import common, pve

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.environ.get("PROXSIGHT_IT_URL"), reason="PROXSIGHT_IT_* not configured"
    ),
]


@pytest.fixture
async def live() -> AsyncIterator[Registry]:
    env = {k: v for k, v in os.environ.items() if k.startswith("PROXSIGHT_IT_")}
    registry = Registry(load_config(env=env))
    yield registry
    await registry.aclose()


async def test_live_list_servers(live: Registry) -> None:
    out = await common.list_servers(live)
    assert ": OK, version" in out


async def test_live_node_status(live: Registry) -> None:
    out = await pve.node_status(live)
    assert "online" in out


async def test_live_cluster_status(live: Registry) -> None:
    from proxsight.tools import pve_cluster

    out = await pve_cluster.cluster_status(live)
    assert "PVE" in out


async def test_live_list_vms_and_backups(live: Registry) -> None:
    from proxsight.tools import pve_guests, pve_storage

    assert "guest(s)" in await pve_guests.list_vms(live)
    assert "backup storage(s)" in await pve_storage.list_backups(live)
