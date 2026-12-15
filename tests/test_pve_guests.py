"""list_vms, find_vm, vm_status and vm_config."""

from __future__ import annotations

import pytest
import respx

from proxsight.config import load_config
from proxsight.errors import ValidationError
from proxsight.registry import Registry
from proxsight.tools import pve_guests

from .conftest import GUESTS, PVE_API, ok


def mock_guests(api: respx.MockRouter) -> respx.Route:
    return api.get(f"{PVE_API}/cluster/resources").respond(json=ok(GUESTS))


# --- list_vms ---------------------------------------------------------------------


async def test_list_vms(api: respx.MockRouter, registry: Registry) -> None:
    route = mock_guests(api)

    out = await pve_guests.list_vms(registry)
    lines = out.splitlines()

    assert route.calls.last.request.url.params["type"] == "vm"
    assert lines[0] == "lab: 3 guest(s), 2 running"
    assert lines[1].strip() == (
        "100 web-01 [qemu, pve1] running · CPU 3.1% of 4 · RAM 1.2 GiB / 4.0 GiB (30%) · "
        "disk 32.0 GiB · up 3d 2h · tags prod, web"
    )
    assert "101 dns-01 [lxc, pve2] running" in lines[2]
    assert "disk 1.0 GiB / 8.0 GiB (12%)" in lines[2]
    assert lines[3].strip() == (
        "102 db-01 [qemu, pve1] stopped · 8 vCPU, 16.0 GiB RAM · disk 100.0 GiB · "
        "tags prod · LOCKED (backup)"
    )
    assert "ubuntu-tpl" not in out  # templates are hidden by default


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({"status": "stopped"}, ["102"]),
        ({"node": "pve2"}, ["101"]),
        ({"tag": "PROD"}, ["100", "102"]),
        ({"guest_type": "lxc"}, ["101"]),
        ({"include_templates": True}, ["100", "101", "102", "9000"]),
        ({"tag": "prod", "status": "running"}, ["100"]),
    ],
)
async def test_list_vms_filters(
    api: respx.MockRouter, registry: Registry, kwargs: dict[str, object], expected: list[str]
) -> None:
    mock_guests(api)

    out = await pve_guests.list_vms(registry, **kwargs)  # type: ignore[arg-type]

    vmids = [line.split()[0] for line in out.splitlines()[1:]]
    assert vmids == expected


async def test_list_vms_no_match(api: respx.MockRouter, registry: Registry) -> None:
    mock_guests(api)
    out = await pve_guests.list_vms(registry, tag="nothing")
    assert "(no guests match the filters)" in out


async def test_list_vms_none_visible(api: respx.MockRouter, registry: Registry) -> None:
    api.get(f"{PVE_API}/cluster/resources").respond(json=ok([]))
    out = await pve_guests.list_vms(registry)
    assert "no guests visible" in out
    assert "also needs that role on its user" in out


async def test_list_vms_guest_on_a_node_that_does_not_report(
    api: respx.MockRouter, registry: Registry
) -> None:
    # Guests of an offline or removed node come back with no sizes at all.
    ghost = {"id": "qemu/104", "type": "qemu", "vmid": 104, "node": "pve3", "status": "unknown"}
    api.get(f"{PVE_API}/cluster/resources").respond(json=ok([ghost]))

    out = await pve_guests.list_vms(registry)

    assert out.splitlines()[1] == (
        "  104 vm104 [qemu, pve3] unknown · node not reporting (offline or removed from the "
        "cluster?)"
    )


@pytest.mark.parametrize("kwargs", [{"tag": "bad tag;"}, {"node": "a/b"}, {"guest_type": "vm"}])
async def test_list_vms_rejects_bad_filters(
    api: respx.MockRouter, registry: Registry, kwargs: dict[str, str]
) -> None:
    with pytest.raises(ValidationError):
        await pve_guests.list_vms(registry, **kwargs)  # type: ignore[arg-type]
    assert not api.calls


# --- find_vm ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("100", "100 web-01 [qemu, pve1] running - VMID"),
        ("db-01", "102 db-01 [qemu, pve1] stopped - name"),
        ("WEB-0", "100 web-01 [qemu, pve1] running - name contains query"),
        ("infra", "101 dns-01 [lxc, pve2] running - tag infra"),
    ],
)
async def test_find_vm_by_text(
    api: respx.MockRouter, registry: Registry, query: str, expected: str
) -> None:
    mock_guests(api)

    out = await pve_guests.find_vm(registry, query)

    assert expected in out


async def test_find_vm_no_match(api: respx.MockRouter, registry: Registry) -> None:
    mock_guests(api)
    assert await pve_guests.find_vm(registry, "mail") == "lab: no match"


def mock_ip_sources(api: respx.MockRouter) -> None:
    mock_guests(api)
    api.get(f"{PVE_API}/nodes/pve1/qemu/100/config").respond(
        json=ok({"name": "web-01", "ipconfig0": "ip=dhcp", "net0": "virtio=AA:BB,bridge=vmbr0"})
    )
    api.get(f"{PVE_API}/nodes/pve1/qemu/100/agent/network-get-interfaces").respond(
        json=ok(
            {
                "result": [
                    {"name": "lo", "ip-addresses": [{"ip-address": "127.0.0.1"}]},
                    {
                        "name": "eth0",
                        "ip-addresses": [
                            {"ip-address": "198.51.100.10", "prefix": 24},
                            {"ip-address": "fe80::1", "prefix": 64},
                        ],
                    },
                ]
            }
        )
    )
    api.get(f"{PVE_API}/nodes/pve2/lxc/101/config").respond(
        json=ok({"hostname": "dns-01", "net0": "name=eth0,bridge=vmbr0,ip=192.0.2.53/24,gw=x"})
    )
    api.get(f"{PVE_API}/nodes/pve2/lxc/101/interfaces").respond(
        json=ok([{"name": "eth0", "inet": "192.0.2.53/24"}])
    )
    api.get(f"{PVE_API}/nodes/pve1/qemu/102/config").respond(
        json=ok({"ipconfig0": "ip=203.0.113.5/24,gw=203.0.113.1"})
    )


@pytest.mark.parametrize(
    ("ip", "expected"),
    [
        ("192.0.2.53", "101 dns-01 [lxc, pve2] running - static IP 192.0.2.53 in config"),
        ("198.51.100.10", "100 web-01 [qemu, pve1] running - IP 198.51.100.10 reported by guest"),
        ("203.0.113.5", "102 db-01 [qemu, pve1] stopped - static IP 203.0.113.5 in config"),
    ],
)
async def test_find_vm_by_ip(
    api: respx.MockRouter, registry: Registry, ip: str, expected: str
) -> None:
    mock_ip_sources(api)

    out = await pve_guests.find_vm(registry, ip)

    assert expected in out
    assert out.startswith("lab: 1 match(es)")


async def test_find_vm_by_ip_without_agent_permission(
    api: respx.MockRouter, registry: Registry
) -> None:
    mock_ip_sources(api)
    api.get(f"{PVE_API}/nodes/pve1/qemu/100/agent/network-get-interfaces").respond(403)

    assert await pve_guests.find_vm(registry, "198.51.100.10") == "lab: no match"


async def test_find_vm_skips_templates_and_stopped_live_lookups(
    api: respx.MockRouter, registry: Registry
) -> None:
    mock_ip_sources(api)

    await pve_guests.find_vm(registry, "192.0.2.200")

    urls = [str(c.request.url) for c in api.calls]
    assert not any("/9000/" in u for u in urls)  # template
    assert not any("/102/agent" in u for u in urls)  # stopped guest


@pytest.mark.parametrize("query", ["", "   ", "x" * 129])
async def test_find_vm_rejects_bad_queries(registry: Registry, query: str) -> None:
    with pytest.raises(ValidationError):
        await pve_guests.find_vm(registry, query)


# --- vm_status --------------------------------------------------------------------

QEMU_STATUS = {
    "status": "running",
    "qmpstatus": "running",
    "name": "web-01",
    "cpu": 0.031,
    "cpus": 4,
    "mem": 1_288_490_188,
    "maxmem": 4_294_967_296,
    "maxdisk": 34_359_738_368,
    "uptime": 266_400,
    "diskread": 12 * 1024**3,
    "diskwrite": 3 * 1024**3,
    "netin": 1024**3,
    "netout": 400 * 1024**2,
    "ha": {"managed": 1, "state": "started"},
    "agent": 1,
}


async def test_vm_status(api: respx.MockRouter, registry: Registry) -> None:
    mock_ip_sources(api)
    api.get(f"{PVE_API}/nodes/pve1/qemu/100/status/current").respond(json=ok(QEMU_STATUS))

    out = await pve_guests.vm_status(registry, 100)

    assert out.splitlines() == [
        "100 web-01 (qemu) on pve1 [lab]: running, up 3d 2h",
        "  CPU 3.1% of 4 vCPU · RAM 1.2 GiB / 4.0 GiB (30%)",
        "  Boot disk size 32.0 GiB",
        "  Since start: disk read 12.0 GiB, write 3.0 GiB · net in 1.0 GiB, out 400.0 MiB",
        "  HA managed (started) · guest agent enabled · tags prod, web",
        "  IPs: 198.51.100.10",
    ]


async def test_vm_status_paused_and_locked(api: respx.MockRouter, registry: Registry) -> None:
    mock_guests(api)
    status = {**QEMU_STATUS, "qmpstatus": "paused", "lock": "snapshot", "agent": 0}
    api.get(f"{PVE_API}/nodes/pve1/qemu/100/status/current").respond(json=ok(status))
    api.get(f"{PVE_API}/nodes/pve1/qemu/100/agent/network-get-interfaces").respond(500)

    out = await pve_guests.vm_status(registry, 100)

    assert "running (paused)" in out
    assert "LOCKED (snapshot)" in out
    assert "guest agent not enabled" in out
    assert "IPs" not in out


async def test_vm_status_container(api: respx.MockRouter, registry: Registry) -> None:
    mock_ip_sources(api)
    api.get(f"{PVE_API}/nodes/pve2/lxc/101/status/current").respond(
        json=ok({"status": "running", "cpus": 1, "disk": 1024**3, "maxdisk": 8 * 1024**3})
    )

    out = await pve_guests.vm_status(registry, 101)

    assert "101 dns-01 (lxc) on pve2 [lab]: running" in out
    assert "Root disk 1.0 GiB / 8.0 GiB (12%)" in out
    assert "IPs: 192.0.2.53" in out


async def test_vm_status_unknown_vmid(api: respx.MockRouter, registry: Registry) -> None:
    mock_guests(api)
    with pytest.raises(ValidationError, match="VMID 555 was not found"):
        await pve_guests.vm_status(registry, 555)


async def test_vmid_on_two_servers_needs_server_argument(
    api: respx.MockRouter, env: dict[str, str]
) -> None:
    env.update(
        {
            "PROXSIGHT_EDGE_URL": "https://edge.example.com:8006",
            "PROXSIGHT_EDGE_TOKEN_ID": "auditor@pve!proxsight",
            "PROXSIGHT_EDGE_TOKEN_SECRET": "edge-secret",
        }
    )
    registry = Registry(load_config(env=env))
    mock_guests(api)
    api.get("https://edge.example.com:8006/api2/json/cluster/resources").respond(json=ok(GUESTS))
    try:
        with pytest.raises(ValidationError, match="several servers"):
            await pve_guests.vm_status(registry, 100)
    finally:
        await registry.aclose()


# --- vm_config --------------------------------------------------------------------

CONFIG = {
    "name": "web-01",
    "cores": 4,
    "memory": "4096",
    "net0": "virtio=AA:BB:CC:DD:EE:FF,bridge=vmbr0",
    "ipconfig0": "ip=192.0.2.10/24,gw=192.0.2.1",
    "cipassword": "$5$hashed-password",
    "ciuser": "admin",
    "sshkeys": "ssh-ed25519%20AAAAexample%20admin%40example.com",
    "args": "-device foo,password=hunter2",
    "description": "line one\nline two",
    "digest": "0123456789abcdef",
}


async def test_vm_config_masks_secrets(api: respx.MockRouter, registry: Registry) -> None:
    mock_guests(api)
    api.get(f"{PVE_API}/nodes/pve1/qemu/100/config").respond(json=ok(CONFIG))

    out = await pve_guests.vm_config(registry, 100)
    lines = out.splitlines()

    assert lines[0] == "100 web-01 (qemu) on pve1 [lab] configuration:"
    assert lines[1] == "  name: web-01"
    assert lines[2] == "  description: line one line two"
    assert "  cipassword: ***" in lines
    assert "  sshkeys: ***" in lines
    assert "  args: -device foo,password=***" in lines
    assert "  ciuser: admin" in lines
    assert "hunter2" not in out
    assert "hashed-password" not in out
    assert "AAAAexample" not in out
    assert "digest" not in out
    assert lines[-1].startswith("(secrets")


async def test_vm_config_truncates_long_values(api: respx.MockRouter, registry: Registry) -> None:
    mock_guests(api)
    api.get(f"{PVE_API}/nodes/pve1/qemu/100/config").respond(json=ok({"description": "x" * 1000}))
    out = await pve_guests.vm_config(registry, 100)
    assert "x" * 300 + "..." in out
    assert "x" * 301 not in out
