"""MCP server wiring: registers the read-only tools on an ``MCPServer``."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from . import __version__
from .config import Config
from .errors import ProxsightError
from .registry import Registry, TransportFactory
from .tools import common, pbs, pve, pve_cluster, pve_guests, pve_storage

INSTRUCTIONS = """\
proxsight gives read-only access to Proxmox VE (PVE) and Proxmox Backup Server (PBS).
No tool can change anything on the servers. Call list_servers first to see which
servers are configured. When a tool takes an optional `server`, leaving it out
queries every server of the matching kind. All times are UTC.

For backup health, combine list_backups (what Proxmox VE sees, including PBS storages)
with pbs_verify_status and pbs_datastores (the Backup Server's own view).
"""

READ_ONLY = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=True,
)

ServerArg = Annotated[
    str | None,
    Field(description="Configured server name from list_servers. Omit to query all PVE servers."),
]
PbsServerArg = Annotated[
    str | None,
    Field(description="Configured PBS server name from list_servers. Omit for all PBS servers."),
]
NodeArg = Annotated[
    str | None,
    Field(description="Node name, e.g. 'pve1'. Omit for every node."),
]
VmidArg = Annotated[int, Field(description="Guest VMID, e.g. 100.", ge=100, le=999_999_999)]
DatastoreArg = Annotated[
    str | None, Field(description="PBS datastore name. Omit for every datastore.")
]


async def _run(call: Awaitable[str]) -> str:
    """Turn expected failures into tool errors the model can read and act on."""
    try:
        return await call
    except ProxsightError as exc:
        raise ToolError(str(exc)) from exc


def create_server(config: Config, transport_factory: TransportFactory | None = None) -> MCPServer:
    registry = Registry(config, transport_factory)

    @asynccontextmanager
    async def lifespan(_: MCPServer[Any]) -> AsyncIterator[None]:
        try:
            yield None
        finally:
            await registry.aclose()

    app: MCPServer[Any] = MCPServer(
        name="proxsight",
        version=__version__,
        instructions=INSTRUCTIONS,
        lifespan=lifespan,
    )

    def tool(
        title: str,
    ) -> Callable[[Callable[..., Awaitable[str]]], Callable[..., Awaitable[str]]]:
        return app.tool(title=title, annotations=READ_ONLY, structured_output=False)

    @tool("List servers")
    async def list_servers() -> str:
        """List the configured Proxmox VE and Backup servers and check that each one is
        reachable: API version, round-trip time and how TLS is verified."""
        return await _run(common.list_servers(registry))

    @tool("Node status")
    async def node_status(server: ServerArg = None, node: NodeArg = None) -> str:
        """Health of Proxmox VE nodes: online state, CPU usage and core count, load
        average, RAM, swap and root disk usage with percentages, uptime, PVE and kernel
        versions."""
        return await _run(pve.node_status(registry, server, node))

    @tool("Cluster status")
    async def cluster_status(server: ServerArg = None) -> str:
        """Proxmox VE cluster overview: cluster name, quorum, node membership and online
        state, node IPs, config version and PVE version."""
        return await _run(pve_cluster.cluster_status(registry, server))

    @tool("List VMs and containers")
    async def list_vms(
        server: ServerArg = None,
        node: NodeArg = None,
        status: Annotated[
            Literal["running", "stopped"] | None, Field(description="Only guests in this state.")
        ] = None,
        tag: Annotated[str | None, Field(description="Only guests with this tag.")] = None,
        guest_type: Annotated[
            Literal["qemu", "lxc"] | None,
            Field(description="'qemu' for virtual machines, 'lxc' for containers."),
        ] = None,
        include_templates: Annotated[bool, Field(description="Also list VM templates.")] = False,
    ) -> str:
        """List QEMU virtual machines and LXC containers with state, node, CPU and RAM
        usage, disk, uptime, tags and locks. Filter by node, state, tag or type."""
        return await _run(
            pve_guests.list_vms(registry, server, node, status, tag, guest_type, include_templates)
        )

    @tool("Find a VM")
    async def find_vm(
        query: Annotated[
            str,
            Field(description="A VMID, a name (or part of one), a tag, or an IP address."),
        ],
        server: ServerArg = None,
    ) -> str:
        """Find guests by VMID, name, tag or IP address. IPs are matched against static
        cloud-init/container config and, for running guests, addresses reported by the
        container or QEMU guest agent (if the token may read them)."""
        return await _run(pve_guests.find_vm(registry, query, server))

    @tool("VM status")
    async def vm_status(vmid: VmidArg, server: ServerArg = None) -> str:
        """Live status of one VM or container: state, uptime, CPU, RAM, disk and network
        I/O since start, HA state, locks, guest agent and current IP addresses."""
        return await _run(pve_guests.vm_status(registry, vmid, server))

    @tool("VM configuration")
    async def vm_config(vmid: VmidArg, server: ServerArg = None) -> str:
        """Configuration of one VM or container (CPU, memory, disks, network, boot
        order, cloud-init, ...). Passwords, SSH keys, tokens and secrets are masked."""
        return await _run(pve_guests.vm_config(registry, vmid, server))

    @tool("List storage")
    async def list_storage(server: ServerArg = None, node: NodeArg = None) -> str:
        """Proxmox VE storages with type, shared/local, status, used/total space with
        percentage, free space and allowed content types."""
        return await _run(pve_storage.list_storage(registry, server, node))

    @tool("Node network")
    async def node_network(server: ServerArg = None, node: NodeArg = None) -> str:
        """Network configuration of Proxmox VE nodes: bridges, bonds, VLANs and physical
        interfaces with addresses, gateways, ports, MTU and state."""
        return await _run(pve_cluster.node_network(registry, server, node))

    @tool("List tasks")
    async def list_tasks(
        server: ServerArg = None,
        node: NodeArg = None,
        limit: Annotated[int, Field(description="Maximum tasks per server.", ge=1, le=200)] = 20,
        errors_only: Annotated[bool, Field(description="Only failed tasks.")] = False,
        vmid: Annotated[int | None, Field(description="Only tasks for this VMID.", ge=100)] = None,
        since_hours: Annotated[
            float | None, Field(description="Only tasks started in the last N hours.", gt=0)
        ] = None,
    ) -> str:
        """Recent Proxmox VE tasks (backups, migrations, starts, ...) newest first, with
        result, duration and user. Use errors_only to find failures."""
        return await _run(
            pve_cluster.list_tasks(registry, server, node, limit, errors_only, vmid, since_hours)
        )

    @tool("List backups")
    async def list_backups(
        server: ServerArg = None,
        vmid: Annotated[int | None, Field(description="Only this VMID.", ge=100)] = None,
        max_age_hours: Annotated[
            float | None,
            Field(
                description="Only list guests WITHOUT a backup newer than this many hours, "
                "e.g. 24 for 'no backup in the last day'.",
                gt=0,
            ),
        ] = None,
        include_templates: Annotated[bool, Field(description="Also check templates.")] = False,
    ) -> str:
        """Latest backup per guest across all backup storages (vzdump files and PBS
        storages): when, where, size, verify state and count. Guests with no backup are
        flagged. Use max_age_hours to find guests that missed their backups."""
        return await _run(
            pve_storage.list_backups(registry, server, vmid, max_age_hours, include_templates)
        )

    @tool("PBS datastores")
    async def pbs_datastores(server: PbsServerArg = None) -> str:
        """Proxmox Backup Server datastores: used/total space, free space, estimated
        full date, last garbage collection and prune job results and schedules."""
        return await _run(pbs.pbs_datastores(registry, server))

    @tool("PBS snapshots")
    async def pbs_snapshots(
        server: PbsServerArg = None,
        datastore: DatastoreArg = None,
        backup_type: Annotated[
            Literal["vm", "ct", "host"] | None, Field(description="vm, ct or host.")
        ] = None,
        backup_id: Annotated[
            str | None,
            Field(description="Backup ID, usually the VMID. Lists individual snapshots."),
        ] = None,
        namespace: Annotated[str | None, Field(description="PBS namespace, e.g. 'prod'.")] = None,
        limit: Annotated[
            int, Field(description="Snapshots shown per group with backup_id.", ge=1, le=100)
        ] = 10,
    ) -> str:
        """Backup groups on a Proxmox Backup Server: how many groups were backed up in
        the last 48 hours, then the stalest groups first with snapshot count and newest
        backup. Pass backup_id to list one guest's snapshots with size and verify state."""
        return await _run(
            pbs.pbs_snapshots(registry, server, datastore, backup_type, backup_id, namespace, limit)
        )

    @tool("PBS verification status")
    async def pbs_verify_status(server: PbsServerArg = None, datastore: DatastoreArg = None) -> str:
        """Verification on a Proxmox Backup Server: verify jobs with last result and
        schedule, counts of ok / failed / unverified snapshots, and the failed ones."""
        return await _run(pbs.pbs_verify_status(registry, server, datastore))

    return app
