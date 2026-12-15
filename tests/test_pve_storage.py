"""list_storage and list_backups."""

from __future__ import annotations

import httpx
import pytest
import respx

from proxsight.errors import ValidationError
from proxsight.registry import Registry
from proxsight.tools import pve_storage

from .conftest import BACKUPS_LOCAL_PVE1, BACKUPS_PBS, GUESTS, NOW, PVE_API, STORAGES, ok

RESOURCES = f"{PVE_API}/cluster/resources"


def mock_resources(api: respx.MockRouter) -> None:
    api.get(RESOURCES, params={"type": "vm"}).respond(json=ok(GUESTS))
    api.get(RESOURCES, params={"type": "storage"}).respond(json=ok(STORAGES))


def mock_backups(api: respx.MockRouter) -> dict[str, respx.Route]:
    mock_resources(api)
    return {
        "pbs": api.get(f"{PVE_API}/nodes/pve1/storage/pbs-main/content").respond(
            json=ok(BACKUPS_PBS)
        ),
        "local1": api.get(f"{PVE_API}/nodes/pve1/storage/local/content").respond(
            json=ok(BACKUPS_LOCAL_PVE1)
        ),
        "local2": api.get(f"{PVE_API}/nodes/pve2/storage/local/content").respond(json=ok([])),
    }


# --- list_storage -----------------------------------------------------------------


async def test_list_storage(api: respx.MockRouter, registry: Registry) -> None:
    mock_resources(api)

    out = await pve_storage.list_storage(registry)

    assert out.splitlines() == [
        "lab: 4 storage(s)",
        "  local (dir) on pve1 · 18.6 GiB / 93.1 GiB (20%) · 74.5 GiB free · "
        "content iso,vztmpl,backup",
        "  local (dir) on pve2 · 9.3 GiB / 93.1 GiB (10%) · 83.8 GiB free · "
        "content iso,vztmpl,backup",
        "  local-lvm (lvmthin) on pve1 · 83.8 GiB / 93.1 GiB (90%) · 9.3 GiB free · "
        "content images,rootdir",
        "  pbs-main (pbs) shared (pve1, pve2) · 1.1 TiB / 3.6 TiB (30%) · 2.5 TiB free · "
        "content backup",
    ]


async def test_list_storage_for_one_node(api: respx.MockRouter, registry: Registry) -> None:
    mock_resources(api)

    out = await pve_storage.list_storage(registry, node="pve2")

    assert "lab: 2 storage(s)" in out
    assert "on pve1" not in out


async def test_unavailable_storage_is_flagged(api: respx.MockRouter, registry: Registry) -> None:
    storages = [{**STORAGES[0], "status": "unknown"}]
    api.get(RESOURCES, params={"type": "storage"}).respond(json=ok(storages))

    out = await pve_storage.list_storage(registry)

    assert "local (dir) on pve1 · UNKNOWN" in out


# --- list_backups -----------------------------------------------------------------


async def test_list_backups(api: respx.MockRouter, registry: Registry) -> None:
    routes = mock_backups(api)

    out = await pve_storage.list_backups(registry, now=NOW)
    lines = out.splitlines()

    assert lines[0] == (
        "lab: 3 guest(s), 0 without any backup (checked 3 backup storage(s); times in UTC)"
    )
    assert lines[1].strip() == (
        "100 web-01 [qemu, pve1]: last backup 2027-01-15 02:00Z (6h 0m ago) on pbs-main · "
        "4.1 GiB · verify ok · 2 backup(s) total · 1 protected"
    )
    assert "101 dns-01 [lxc, pve2]: last backup 2027-01-13 06:00Z (2d 2h ago) on pbs-main" in out
    assert "verify failed" in lines[2]
    assert "102 db-01 [qemu, pve1]: last backup 2027-01-05 08:00Z (10d 0h ago) on local" in out
    # The shared PBS storage is read once, not once per node.
    assert routes["pbs"].call_count == 1
    assert routes["pbs"].calls.last.request.url.params["content"] == "backup"


async def test_guests_without_recent_backup(api: respx.MockRouter, registry: Registry) -> None:
    mock_backups(api)

    out = await pve_storage.list_backups(registry, max_age_hours=24, now=NOW)
    lines = out.splitlines()

    assert lines[0].startswith("lab: 2 of 3 guest(s) have no backup in the last 24h")
    assert [line.split()[0] for line in lines[1:]] == ["101", "102"]


async def test_guest_with_no_backup_at_all(api: respx.MockRouter, registry: Registry) -> None:
    mock_resources(api)
    api.get(f"{PVE_API}/nodes/pve1/storage/pbs-main/content").respond(json=ok([]))
    api.get(f"{PVE_API}/nodes/pve1/storage/local/content").respond(json=ok([]))
    api.get(f"{PVE_API}/nodes/pve2/storage/local/content").respond(json=ok([]))

    out = await pve_storage.list_backups(registry, max_age_hours=24, now=NOW)

    assert "100 web-01 [qemu, pve1]: NO BACKUP FOUND" in out
    assert out.startswith("lab: 3 of 3 guest(s)")


async def test_single_vmid(api: respx.MockRouter, registry: Registry) -> None:
    routes = mock_backups(api)

    out = await pve_storage.list_backups(registry, vmid=102, now=NOW)

    assert out.startswith("lab: 1 guest(s), 0 without any backup")
    assert routes["local1"].calls.last.request.url.params["vmid"] == "102"


async def test_templates_can_be_included(api: respx.MockRouter, registry: Registry) -> None:
    mock_backups(api)

    out = await pve_storage.list_backups(registry, include_templates=True, now=NOW)

    assert "9000 ubuntu-tpl [qemu, pve1]: NO BACKUP FOUND" in out


async def test_unreadable_storage_produces_a_warning(
    api: respx.MockRouter, registry: Registry
) -> None:
    mock_backups(api)
    api.get(f"{PVE_API}/nodes/pve1/storage/pbs-main/content").mock(
        side_effect=httpx.ConnectError("pbs unreachable")
    )

    out = await pve_storage.list_backups(registry, max_age_hours=24, now=NOW)

    assert "WARNING: these storages could not be read, results may be incomplete:" in out
    assert "pbs-main on pve1: [lab] Cannot connect: pbs unreachable" in out


async def test_unknown_vmid(api: respx.MockRouter, registry: Registry) -> None:
    mock_backups(api)
    with pytest.raises(ValidationError, match="VMID 555 was not found"):
        await pve_storage.list_backups(registry, vmid=555)


@pytest.mark.parametrize("hours", [0, -1, 10_000])
async def test_max_age_is_validated(registry: Registry, hours: float) -> None:
    with pytest.raises(ValidationError, match="max_age_hours"):
        await pve_storage.list_backups(registry, max_age_hours=hours)


# --- found on a real server: access and availability gaps -------------------------


async def test_list_storage_none_visible(api: respx.MockRouter, registry: Registry) -> None:
    api.get(RESOURCES, params={"type": "storage"}).respond(json=ok([]))

    out = await pve_storage.list_storage(registry)

    assert "no storages visible" in out
    assert "PVEAuditor" in out


async def test_list_backups_warns_about_an_unavailable_backup_storage(
    api: respx.MockRouter, registry: Registry
) -> None:
    # PVE cannot reach its PBS: the storage shows as "unknown" and is not listed, but
    # the backups on it still exist. Guests must not silently read as unprotected.
    storages = [
        {**s, "status": "unknown", "disk": 0, "maxdisk": 0} if s["storage"] == "pbs-main" else s
        for s in STORAGES
    ]
    api.get(RESOURCES, params={"type": "vm"}).respond(json=ok(GUESTS))
    api.get(RESOURCES, params={"type": "storage"}).respond(json=ok(storages))
    api.get(f"{PVE_API}/nodes/pve1/storage/local/content").respond(json=ok([]))
    api.get(f"{PVE_API}/nodes/pve2/storage/local/content").respond(json=ok([]))
    pbs = api.get(f"{PVE_API}/nodes/pve1/storage/pbs-main/content")

    out = await pve_storage.list_backups(registry, now=NOW)
    lines = out.splitlines()

    assert not pbs.called
    assert lines[1].startswith("  WARNING: these backup storages are not available on PVE")
    assert lines[2] == "    pbs-main (pbs) on pve1: status unknown"
    assert "NO BACKUP FOUND" in out


async def test_list_backups_none_visible(api: respx.MockRouter, registry: Registry) -> None:
    api.get(RESOURCES, params={"type": "vm"}).respond(json=ok([]))
    api.get(RESOURCES, params={"type": "storage"}).respond(json=ok([]))

    out = await pve_storage.list_backups(registry, now=NOW)

    assert "0 guest(s), 0 without any backup" in out
    assert "no guests visible" in out
