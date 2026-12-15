"""cluster_status, node_network and list_tasks."""

from __future__ import annotations

import httpx
import pytest
import respx

from proxsight.errors import ValidationError
from proxsight.registry import Registry
from proxsight.tools import pve_cluster

from .conftest import HOUR, NODES, NOW, PVE_API, ok

CLUSTER = [
    {"type": "cluster", "id": "cluster", "name": "prod", "nodes": 3, "quorate": 1, "version": 7},
    {"type": "node", "name": "pve1", "nodeid": 1, "online": 1, "local": 1, "ip": "192.0.2.11"},
    {"type": "node", "name": "pve2", "nodeid": 2, "online": 1, "ip": "192.0.2.12"},
    {"type": "node", "name": "pve3", "nodeid": 3, "online": 0, "ip": "192.0.2.13"},
]


def mock_version(api: respx.MockRouter) -> None:
    api.get(f"{PVE_API}/version").respond(json=ok({"version": "8.3.2", "release": "8.3"}))


async def test_cluster_status(api: respx.MockRouter, registry: Registry) -> None:
    api.get(f"{PVE_API}/cluster/status").respond(json=ok(CLUSTER))
    mock_version(api)

    out = await pve_cluster.cluster_status(registry)

    assert out.splitlines()[0] == (
        "lab: cluster 'prod', quorate, 3 node(s) (2 online), config version 7, PVE 8.3.2"
    )
    assert "  pve1  online · id 1 · 192.0.2.11 · (answered this query)" in out
    assert "  pve3  OFFLINE · id 3 · 192.0.2.13" in out


async def test_cluster_without_quorum(api: respx.MockRouter, registry: Registry) -> None:
    entries = [{**CLUSTER[0], "quorate": 0}, *CLUSTER[1:]]
    api.get(f"{PVE_API}/cluster/status").respond(json=ok(entries))
    mock_version(api)

    assert "NOT QUORATE" in await pve_cluster.cluster_status(registry)


async def test_standalone_node(api: respx.MockRouter, registry: Registry) -> None:
    api.get(f"{PVE_API}/cluster/status").respond(json=ok([CLUSTER[1]]))
    mock_version(api)

    out = await pve_cluster.cluster_status(registry)

    assert out.startswith("lab: standalone node (no cluster), PVE 8.3.2")


# --- node_network -----------------------------------------------------------------

NETWORK = [
    {"iface": "eno1", "type": "eth", "active": 1},
    {
        "iface": "vmbr0",
        "type": "bridge",
        "active": 1,
        "cidr": "192.0.2.11/24",
        "gateway": "192.0.2.1",
        "bridge_ports": "bond0",
        "bridge_vlan_aware": 1,
        "comments": "management\n",
    },
    {"iface": "bond0", "type": "bond", "active": 1, "slaves": "eno1 eno2", "bond_mode": "802.3ad"},
    {"iface": "vmbr0.20", "type": "vlan", "active": 0, "vlan-raw-device": "vmbr0", "mtu": 9000},
]


async def test_node_network(api: respx.MockRouter, registry: Registry) -> None:
    api.get(f"{PVE_API}/nodes").respond(json=ok(NODES))
    api.get(f"{PVE_API}/nodes/pve1/network").respond(json=ok(NETWORK))
    api.get(f"{PVE_API}/nodes/pve2/network").respond(json=ok(NETWORK[:1]))

    out = await pve_cluster.node_network(registry)
    lines = out.splitlines()

    assert lines[0] == "lab: 2 online node(s)"
    assert lines[1] == "pve1:"
    # Bridges first, then bonds, VLANs and physical NICs.
    assert lines[2].strip().startswith("vmbr0  bridge  active  192.0.2.11/24  gw 192.0.2.1")
    assert "ports bond0  vlan-aware" in lines[2]
    assert '"management"' in lines[2]
    assert lines[3].strip() == "bond0  bond  active  slaves eno1 eno2  mode 802.3ad"
    assert lines[4].strip() == "vmbr0.20  vlan  inactive  on vmbr0  mtu 9000"
    assert "pve2:" in out
    assert "pve3" not in out  # offline nodes are skipped


async def test_node_network_single_node(api: respx.MockRouter, registry: Registry) -> None:
    api.get(f"{PVE_API}/nodes").respond(json=ok(NODES))
    api.get(f"{PVE_API}/nodes/pve2/network").respond(json=ok(NETWORK[:1]))

    out = await pve_cluster.node_network(registry, node="pve2")

    assert "pve2:" in out
    assert "pve1:" not in out


async def test_node_network_offline_node(api: respx.MockRouter, registry: Registry) -> None:
    api.get(f"{PVE_API}/nodes").respond(json=ok(NODES))
    with pytest.raises(ValidationError, match="not online"):
        await pve_cluster.node_network(registry, node="pve3")


# --- list_tasks -------------------------------------------------------------------

TASKS_PVE1 = [
    {
        "upid": "UPID:pve1:1",
        "node": "pve1",
        "type": "vzdump",
        "id": "100",
        "user": "root@pam",
        "starttime": NOW - 6 * HOUR,
        "endtime": NOW - 6 * HOUR + 720,
        "status": "OK",
    },
    {
        "upid": "UPID:pve1:2",
        "node": "pve1",
        "type": "vzdump",
        "id": "102",
        "user": "root@pam",
        "starttime": NOW - 5 * HOUR,
        "endtime": NOW - 5 * HOUR + 30,
        "status": "job errors",
    },
]
TASKS_PVE2 = [
    {
        "upid": "UPID:pve2:3",
        "node": "pve2",
        "type": "qmigrate",
        "id": "101",
        "user": "admin@pve",
        "starttime": NOW - 600,
    },
]


def mock_tasks(api: respx.MockRouter) -> tuple[respx.Route, respx.Route]:
    api.get(f"{PVE_API}/nodes").respond(json=ok(NODES))
    r1 = api.get(f"{PVE_API}/nodes/pve1/tasks").respond(json=ok(TASKS_PVE1))
    r2 = api.get(f"{PVE_API}/nodes/pve2/tasks").respond(json=ok(TASKS_PVE2))
    return r1, r2


async def test_list_tasks_merges_nodes_newest_first(
    api: respx.MockRouter, registry: Registry
) -> None:
    mock_tasks(api)

    out = await pve_cluster.list_tasks(registry, now=NOW)
    lines = out.splitlines()

    assert lines[0] == "lab: 3 task(s), 1 failed (times in UTC)"
    assert lines[1].strip().startswith("2027-01-15 07:50Z (10m ago) · pve2 · qmigrate · 101")
    assert "RUNNING" in lines[1]
    assert "pve1 · vzdump · 102 · FAILED: job errors · took 30s · root@pam" in lines[2]
    assert "pve1 · vzdump · 100 · OK · took 12m · root@pam" in lines[3]


async def test_list_tasks_passes_filters_to_the_api(
    api: respx.MockRouter, registry: Registry
) -> None:
    r1, _ = mock_tasks(api)

    await pve_cluster.list_tasks(
        registry, node="pve1", limit=5, errors_only=True, vmid=102, since_hours=24, now=NOW
    )

    params = r1.calls.last.request.url.params
    assert params["limit"] == "5"
    assert params["errors"] == "1"
    assert params["vmid"] == "102"
    assert params["since"] == str(NOW - 24 * HOUR)
    assert params["source"] == "all"


async def test_list_tasks_limit_applies_after_merge(
    api: respx.MockRouter, registry: Registry
) -> None:
    mock_tasks(api)

    out = await pve_cluster.list_tasks(registry, limit=1, now=NOW)

    assert out.splitlines()[0].startswith("lab: 1 task(s)")


async def test_list_tasks_reports_unreadable_nodes(
    api: respx.MockRouter, registry: Registry
) -> None:
    api.get(f"{PVE_API}/nodes").respond(json=ok(NODES))
    api.get(f"{PVE_API}/nodes/pve1/tasks").respond(json=ok(TASKS_PVE1))
    api.get(f"{PVE_API}/nodes/pve2/tasks").mock(side_effect=httpx.ConnectError("down"))

    out = await pve_cluster.list_tasks(registry, now=NOW)

    assert "pve2: ERROR - [lab] Cannot connect: down" in out


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"limit": 0}, "limit"),
        ({"limit": 201}, "limit"),
        ({"since_hours": 0}, "since_hours"),
        ({"vmid": 5}, "VMID"),
        ({"node": "../x"}, "node"),
    ],
)
async def test_list_tasks_validates_arguments(
    api: respx.MockRouter, registry: Registry, kwargs: dict[str, object], message: str
) -> None:
    with pytest.raises(ValidationError, match=message):
        await pve_cluster.list_tasks(registry, **kwargs)  # type: ignore[arg-type]
    assert not api.calls
