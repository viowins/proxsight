"""Tool behaviour against a mocked Proxmox API."""

from __future__ import annotations

import re

import httpx
import pytest
import respx

from proxsight.errors import ConfigError, ValidationError
from proxsight.registry import Registry
from proxsight.tools import common, pve

from .conftest import (
    NODE_STATUS_PVE1,
    NODE_STATUS_PVE2,
    NODES,
    PBS_API,
    PVE_API,
    mock_permission_probes,
    ok,
)


def mock_nodes(api: respx.MockRouter) -> None:
    api.get(f"{PVE_API}/nodes").respond(json=ok(NODES))
    api.get(f"{PVE_API}/nodes/pve1/status").respond(json=ok(NODE_STATUS_PVE1))
    api.get(f"{PVE_API}/nodes/pve2/status").respond(json=ok(NODE_STATUS_PVE2))


# --- list_servers -----------------------------------------------------------


async def test_list_servers_reports_each_server(api: respx.MockRouter, registry: Registry) -> None:
    api.get(f"{PVE_API}/version").respond(
        json=ok({"version": "8.3.2", "release": "8.3", "repoid": "0000"})
    )
    api.get(f"{PBS_API}/version").respond(json=ok({"version": "3.3", "release": "2"}))
    mock_permission_probes(api)

    out = await common.list_servers(registry)

    assert out.startswith("2 servers configured:")
    assert "- lab (Proxmox VE) pve.example.com:8006, TLS verified: OK, version 8.3.2," in out
    assert "- backup (Proxmox Backup Server) pbs.example.com:8007" in out
    assert "version 3.3 (release 2)" in out


async def test_list_servers_shows_unreachable_server_without_failing(
    api: respx.MockRouter, registry: Registry
) -> None:
    api.get(f"{PVE_API}/version").respond(401)
    api.get(f"{PBS_API}/version").mock(side_effect=httpx.ConnectError("connection refused"))

    out = await common.list_servers(registry)

    assert "lab (Proxmox VE)" in out
    assert "UNREACHABLE - [lab] Permission denied for /version" in out
    assert "UNREACHABLE - [backup] Cannot connect: connection refused" in out


async def test_list_servers_flags_a_token_without_its_role(
    api: respx.MockRouter, registry: Registry
) -> None:
    # Both servers authenticate, but Proxmox hides everything the token may not see.
    api.get(f"{PVE_API}/version").respond(json=ok({"version": "8.3.2"}))
    api.get(f"{PBS_API}/version").respond(json=ok({"version": "3.3"}))
    api.get(f"{PVE_API}/cluster/status").respond(403)
    api.get(f"{PBS_API}/admin/datastore").respond(json=ok([]))

    out = await common.list_servers(registry)

    assert "LIMITED PERMISSIONS: the token cannot read cluster status." in out
    assert "LIMITED PERMISSIONS: no datastore is visible to this token." in out
    assert "a privilege-separated token also needs that role on its user" in out


async def test_list_servers_ignores_probe_errors_other_than_access(
    api: respx.MockRouter, registry: Registry
) -> None:
    api.get(f"{PVE_API}/version").respond(json=ok({"version": "8.3.2"}))
    api.get(f"{PBS_API}/version").respond(json=ok({"version": "3.3"}))
    api.get(f"{PVE_API}/cluster/status").respond(500)
    api.get(f"{PBS_API}/admin/datastore").respond(json=ok([{"store": "main"}]))

    out = await common.list_servers(registry)

    assert "LIMITED PERMISSIONS" not in out


async def test_node_status_fallback_skips_fields_it_does_not_have(
    api: respx.MockRouter, registry: Registry
) -> None:
    api.get(f"{PVE_API}/nodes").respond(json=ok([{"node": "pve1", "status": "online"}]))
    api.get(f"{PVE_API}/nodes/pve1/status").respond(403)

    out = await pve.node_status(registry)

    assert "pve1  online (details unavailable:" in out
    assert "?" not in out
    assert "CPU" not in out


# --- node_status ------------------------------------------------------------


async def test_node_status_all_nodes(api: respx.MockRouter, registry: Registry) -> None:
    mock_nodes(api)

    out = await pve.node_status(registry)

    assert out.splitlines()[0] == "lab: 3 node(s), 2 online"
    assert "pve1  online" in out
    assert "CPU 12.5% of 16 cores · load 0.52 / 0.61 / 0.70" in out
    assert "RAM 23.4 GiB / 62.8 GiB (37%)" in out
    assert "Swap 0 B / 8.0 GiB (0%)" in out
    assert "Root disk 12.1 GiB / 94.3 GiB (13%)" in out
    assert "Uptime 12d 4h · pve-manager 8.3.2 · kernel 6.8.12-4-pve" in out
    assert "Root disk 83.8 GiB / 93.1 GiB (90%)" in out  # pve2
    assert "pve3  offline" in out
    # The offline node is never queried for details.
    assert all("pve3" not in str(call.request.url) for call in api.calls)


async def test_node_status_single_node(api: respx.MockRouter, registry: Registry) -> None:
    mock_nodes(api)

    out = await pve.node_status(registry, server="lab", node="pve2")

    assert "pve2  online" in out
    assert "pve1" not in out
    assert "lab: 1 node(s), 1 online" in out


async def test_node_status_falls_back_to_summary(api: respx.MockRouter, registry: Registry) -> None:
    api.get(f"{PVE_API}/nodes").respond(json=ok(NODES[:1]))
    api.get(f"{PVE_API}/nodes/pve1/status").respond(500)

    out = await pve.node_status(registry)

    assert "pve1  online (details unavailable:" in out
    assert "CPU 12.5% of 16 cores" in out
    assert "RAM 23.4 GiB / 62.8 GiB (37%)" in out


async def test_node_status_unknown_node(api: respx.MockRouter, registry: Registry) -> None:
    mock_nodes(api)
    with pytest.raises(ValidationError, match="not found"):
        await pve.node_status(registry, node="pve9")


async def test_node_status_rejects_pbs_server(registry: Registry) -> None:
    with pytest.raises(ConfigError, match="needs a Proxmox VE"):
        await pve.node_status(registry, server="backup")


async def test_node_status_reports_api_errors_per_server(
    api: respx.MockRouter, registry: Registry
) -> None:
    api.get(f"{PVE_API}/nodes").respond(403)

    out = await pve.node_status(registry)

    assert out.startswith("lab: ERROR - [lab] Permission denied for /nodes")
    assert "PVEAuditor" in out


async def test_timeout_message_names_the_limit(api: respx.MockRouter, registry: Registry) -> None:
    api.get(f"{PVE_API}/version").mock(side_effect=httpx.ReadTimeout("slow"))
    api.get(f"{PBS_API}/version").respond(json=ok({"version": "3.3"}))
    mock_permission_probes(api)

    out = await common.list_servers(registry)

    assert re.search(r"UNREACHABLE - \[lab\] Timed out requesting /version after \d+s", out)
