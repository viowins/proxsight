"""MCP wiring: tools are registered, read-only, documented and callable."""

from __future__ import annotations

import pytest
import respx
from mcp.server.mcpserver.exceptions import ToolError

from proxsight.config import Config
from proxsight.server import create_server

from .conftest import NODE_STATUS_PVE1, NODES, PVE_API, ok

EXPECTED_TOOLS = {
    "list_servers",
    "cluster_status",
    "node_status",
    "list_vms",
    "find_vm",
    "vm_status",
    "vm_config",
    "list_storage",
    "node_network",
    "list_tasks",
    "list_backups",
    "pbs_datastores",
    "pbs_snapshots",
    "pbs_verify_status",
}


async def test_expected_tools_are_registered(config: Config) -> None:
    tools = await create_server(config).list_tools()
    assert {t.name for t in tools} == EXPECTED_TOOLS


async def test_every_tool_is_annotated_read_only_and_documented(config: Config) -> None:
    for tool in await create_server(config).list_tools():
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is True, tool.name
        assert tool.annotations.destructive_hint is False, tool.name
        assert tool.description, tool.name
        assert len(tool.description) > 40, tool.name


async def test_node_status_schema(config: Config) -> None:
    tools = {t.name: t for t in await create_server(config).list_tools()}
    props = tools["node_status"].input_schema["properties"]
    assert set(props) == {"server", "node"}
    assert "description" in props["server"]


async def test_call_tool_returns_text(api: respx.MockRouter, config: Config) -> None:
    api.get(f"{PVE_API}/nodes").respond(json=ok(NODES[:1]))
    api.get(f"{PVE_API}/nodes/pve1/status").respond(json=ok(NODE_STATUS_PVE1))

    result = await create_server(config).call_tool("node_status", {"node": "pve1"})

    assert "pve1  online" in str(result)


async def test_expected_failures_become_readable_tool_errors(config: Config) -> None:
    with pytest.raises(ToolError, match=r"Unknown server 'nope'\. Configured servers: backup, lab"):
        await create_server(config).call_tool("node_status", {"server": "nope"})


async def test_invalid_node_is_a_tool_error(config: Config) -> None:
    with pytest.raises(ToolError, match="Invalid node name"):
        await create_server(config).call_tool("node_status", {"node": "../x"})


async def test_vmid_schema_rejects_out_of_range_values(config: Config) -> None:
    with pytest.raises(ToolError):
        await create_server(config).call_tool("vm_status", {"vmid": 5})


async def test_every_tool_argument_is_described(config: Config) -> None:
    for tool in await create_server(config).list_tools():
        for name, prop in tool.input_schema.get("properties", {}).items():
            assert prop.get("description"), f"{tool.name}.{name} has no description"
