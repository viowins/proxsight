"""pbs_datastores, pbs_snapshots and pbs_verify_status."""

from __future__ import annotations

from typing import Any

import pytest
import respx

from proxsight.errors import ConfigError, ValidationError
from proxsight.registry import Registry
from proxsight.tools import pbs

from .conftest import DAY, HOUR, NOW, PBS_API, ok

USAGE: list[dict[str, Any]] = [
    {
        "store": "main",
        "total": 4 * 1024**4,
        "used": 1024**4,
        "avail": 3 * 1024**4,
        "estimated-full-date": NOW + 200 * DAY,
    },
    {"store": "offsite", "error": "datastore is not mounted"},
]
GC_JOBS = [
    {
        "store": "main",
        # PBS reports job states in task-status form: "OK", "WARNINGS: n" or the error.
        "last-run-state": "OK",
        "last-run-endtime": NOW - 10 * HOUR,
        "next-run": NOW + 14 * HOUR,
        "removed-bytes": 12 * 1024**3,
        "pending-bytes": 3 * 1024**3,
    }
]
PRUNE_JOBS = [
    {
        "id": "daily",
        "store": "main",
        "last-run-state": "OK",
        "last-run-endtime": NOW - 9 * HOUR,
        "keep-daily": 7,
        "keep-weekly": 4,
    }
]

SNAPSHOTS = [
    {
        "backup-type": "vm",
        "backup-id": "100",
        "backup-time": NOW - 6 * HOUR,
        "size": 4 * 1024**3,
        "verification": {"state": "ok"},
        "comment": "web-01",
    },
    {
        "backup-type": "vm",
        "backup-id": "100",
        "backup-time": NOW - 30 * HOUR,
        "size": 4 * 1024**3,
        "protected": True,
    },
    {
        "backup-type": "ct",
        "backup-id": "101",
        "backup-time": NOW - 50 * HOUR,
        "size": 512 * 1024**2,
        "verification": {"state": "failed"},
    },
    {
        "backup-type": "vm",
        "backup-id": "20",
        "backup-time": NOW - 2 * DAY,
        "size": 1024**3,
    },
]
VERIFY_JOBS = [
    {
        "id": "weekly",
        "store": "main",
        "schedule": "sat 03:00",
        "last-run-state": "verification failed on 1 snapshot",
        "last-run-endtime": NOW - 3 * DAY,
        "next-run": NOW + 4 * DAY,
    }
]


# --- pbs_datastores ---------------------------------------------------------------


async def test_pbs_datastores(api: respx.MockRouter, registry: Registry) -> None:
    api.get(f"{PBS_API}/status/datastore-usage").respond(json=ok(USAGE))
    api.get(f"{PBS_API}/admin/gc").respond(json=ok(GC_JOBS))
    api.get(f"{PBS_API}/admin/prune").respond(json=ok(PRUNE_JOBS))

    out = await pbs.pbs_datastores(registry, now=NOW)

    assert out.splitlines() == [
        "backup: 2 datastore(s) (times in UTC)",
        "  main: 1.0 TiB / 4.0 TiB (25%), 3.0 TiB free, estimated full 2027-08-03 08:00Z (in 200d)",
        "    GC: OK, last 2027-01-14 22:00Z (10h 0m ago), removed 12.0 GiB, pending 3.0 GiB; "
        "next 2027-01-15 22:00Z (in 14h 0m)",
        "    Prune job daily: OK, last 2027-01-14 23:00Z (9h 0m ago); keeps daily 7, weekly 4",
        "  offsite: ERROR - datastore is not mounted",
    ]


async def test_pbs_datastores_without_job_endpoints(
    api: respx.MockRouter, registry: Registry
) -> None:
    api.get(f"{PBS_API}/status/datastore-usage").respond(json=ok(USAGE[:1]))
    api.get(f"{PBS_API}/admin/gc").respond(404)
    api.get(f"{PBS_API}/admin/prune").respond(403)

    out = await pbs.pbs_datastores(registry, now=NOW)

    assert "main: 1.0 TiB / 4.0 TiB (25%)" in out
    assert "GC" not in out
    assert "Prune" not in out


async def test_pbs_tools_reject_pve_servers(registry: Registry) -> None:
    with pytest.raises(ConfigError, match="needs a Proxmox Backup Server"):
        await pbs.pbs_datastores(registry, server="lab")


async def test_pbs_datastores_flags_a_datastore_filling_up(
    api: respx.MockRouter, registry: Registry
) -> None:
    usage = [USAGE[0].copy()]
    usage[0]["estimated-full-date"] = NOW + 12 * DAY
    api.get(f"{PBS_API}/status/datastore-usage").respond(json=ok(usage))
    api.get(f"{PBS_API}/admin/gc").respond(
        json=ok([{"store": "main", "last-run-state": "WARNINGS: 2", "removed-bytes": 0}])
    )
    api.get(f"{PBS_API}/admin/prune").respond(json=ok([]))

    out = await pbs.pbs_datastores(registry, now=NOW)

    assert "estimated full 2027-01-27 08:00Z (in 12d) - FILLING UP SOON" in out
    assert "GC: WARNINGS: 2," in out
    assert "FAILED" not in out


async def test_pbs_datastores_none_visible(api: respx.MockRouter, registry: Registry) -> None:
    api.get(f"{PBS_API}/status/datastore-usage").respond(json=ok([]))
    api.get(f"{PBS_API}/admin/gc").respond(json=ok([]))
    api.get(f"{PBS_API}/admin/prune").respond(json=ok([]))

    out = await pbs.pbs_datastores(registry, now=NOW)

    assert "no datastores visible" in out
    assert "also needs that role on its user" in out


# --- pbs_snapshots ----------------------------------------------------------------

GROUPS = [
    {
        "backup-type": "vm",
        "backup-id": "100",
        "backup-count": 2,
        "last-backup": NOW - 6 * HOUR,
        "comment": "web-01",
        "owner": "root@pam",
    },
    {"backup-type": "ct", "backup-id": "101", "backup-count": 1, "last-backup": NOW - 50 * HOUR},
    {"backup-type": "vm", "backup-id": "20", "backup-count": 1, "last-backup": NOW - 2 * DAY},
]


def mock_snapshots(api: respx.MockRouter) -> respx.Route:
    api.get(f"{PBS_API}/admin/datastore").respond(json=ok([{"store": "main"}]))
    return api.get(f"{PBS_API}/admin/datastore/main/snapshots").respond(json=ok(SNAPSHOTS))


async def test_pbs_snapshot_groups(api: respx.MockRouter, registry: Registry) -> None:
    snapshots = mock_snapshots(api)
    api.get(f"{PBS_API}/admin/datastore/main/groups").respond(json=ok(GROUPS))

    out = await pbs.pbs_snapshots(registry, now=NOW)

    assert out.splitlines() == [
        "backup: 1 datastore(s) (times in UTC)",
        "  main: 3 group(s), 4 snapshot(s); 2 backed up in the last 48h, 1 older",
        "    ct/101: 1 snapshot(s), newest 2027-01-13 06:00Z (2d 2h ago)",
        "    vm/20: 1 snapshot(s), newest 2027-01-13 08:00Z (2d 0h ago)",
        '    vm/100 "web-01": 2 snapshot(s), newest 2027-01-15 02:00Z (6h 0m ago)',
        "  (pass backup_id for one group's snapshots with sizes and verify state)",
    ]
    # The full snapshot listing can take minutes on a large datastore.
    assert not snapshots.called


async def test_pbs_snapshot_groups_are_capped_stalest_first(
    api: respx.MockRouter, registry: Registry
) -> None:
    # Large datastores hold hundreds of groups; the overview must stay short.
    many = [
        {
            "backup-type": "vm",
            "backup-id": str(1000 + i),
            "backup-count": 3,
            "last-backup": NOW - i * HOUR,
        }
        for i in range(pbs.MAX_GROUPS_SHOWN + 5)
    ]
    api.get(f"{PBS_API}/admin/datastore/main/groups").respond(json=ok(many))

    out = await pbs.pbs_snapshots(registry, datastore="main", now=NOW)
    lines = out.splitlines()

    oldest = 1000 + pbs.MAX_GROUPS_SHOWN + 4
    assert lines[2].startswith(f"    vm/{oldest}:")
    assert "vm/1000:" not in out
    assert "    ... 5 more recent group(s) not shown (filter with backup_type or backup_id)" in out
    assert len(lines) == pbs.MAX_GROUPS_SHOWN + 4


async def test_pbs_snapshot_groups_filtered_by_type(
    api: respx.MockRouter, registry: Registry
) -> None:
    route = api.get(f"{PBS_API}/admin/datastore/main/groups").respond(json=ok(GROUPS))

    out = await pbs.pbs_snapshots(
        registry, datastore="main", backup_type="ct", namespace="prod", now=NOW
    )

    assert route.calls.last.request.url.params["ns"] == "prod"
    assert "ct/101" in out
    assert "vm/100" not in out


async def test_pbs_snapshots_for_one_guest(api: respx.MockRouter, registry: Registry) -> None:
    route = mock_snapshots(api)
    route.respond(json=ok(SNAPSHOTS[:2]))
    groups = api.get(f"{PBS_API}/admin/datastore/main/groups")

    out = await pbs.pbs_snapshots(
        registry,
        datastore="main",
        backup_type="vm",
        backup_id="100",
        namespace="prod/web",
        limit=1,
        now=NOW,
    )

    params = route.calls.last.request.url.params
    assert params["backup-type"] == "vm"
    assert params["backup-id"] == "100"
    assert params["ns"] == "prod/web"
    assert "      2027-01-15 02:00Z (6h 0m ago) · 4.0 GiB · verify ok" in out
    assert "      ... 1 older snapshot(s) not shown" in out
    assert '    vm/100 "web-01": 2 snapshot(s), newest 2027-01-15 02:00Z (6h 0m ago), ' in out
    assert not groups.called


async def test_pbs_snapshots_datastore_error(api: respx.MockRouter, registry: Registry) -> None:
    api.get(f"{PBS_API}/admin/datastore/main/groups").respond(403)

    out = await pbs.pbs_snapshots(registry, datastore="main", now=NOW)

    assert "main: ERROR - [backup] Permission denied" in out
    assert "DatastoreAudit" in out


@pytest.mark.parametrize(
    "kwargs",
    [
        {"datastore": "../etc"},
        {"backup_id": "100/../x"},
        {"backup_type": "vmware"},
        {"namespace": "a//b"},
        {"limit": 0},
    ],
)
async def test_pbs_snapshots_validates_arguments(
    api: respx.MockRouter, registry: Registry, kwargs: dict[str, object]
) -> None:
    with pytest.raises(ValidationError):
        await pbs.pbs_snapshots(registry, **kwargs)  # type: ignore[arg-type]
    assert not api.calls


# --- pbs_verify_status ------------------------------------------------------------


async def test_pbs_verify_status(api: respx.MockRouter, registry: Registry) -> None:
    mock_snapshots(api)
    api.get(f"{PBS_API}/admin/verify").respond(json=ok(VERIFY_JOBS))

    out = await pbs.pbs_verify_status(registry, now=NOW)

    assert out.splitlines() == [
        "backup: verification status (times in UTC)",
        "  main:",
        "    Verify job weekly: FAILED: verification failed on 1 snapshot, "
        "last 2027-01-12 08:00Z (3d 0h ago), next 2027-01-19 08:00Z (in 4d 0h) "
        "(schedule sat 03:00)",
        "    Snapshots: 4 total (1 failed, 2 not verified, 1 ok)",
        "    FAILED ct/101 2027-01-13 06:00Z (2d 2h ago)",
    ]


async def test_pbs_verify_status_allows_a_slow_full_listing(
    api: respx.MockRouter, registry: Registry
) -> None:
    route = mock_snapshots(api)
    api.get(f"{PBS_API}/admin/verify").respond(json=ok([]))

    await pbs.pbs_verify_status(registry, now=NOW)

    timeouts = route.calls.last.request.extensions["timeout"]
    assert timeouts["read"] == pbs.FULL_LISTING_TIMEOUT


async def test_pbs_verify_status_without_jobs(api: respx.MockRouter, registry: Registry) -> None:
    mock_snapshots(api)
    api.get(f"{PBS_API}/admin/verify").respond(json=ok([]))

    out = await pbs.pbs_verify_status(registry, now=NOW)

    assert "No verify job configured for this datastore" in out
