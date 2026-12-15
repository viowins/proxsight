"""The fixed allow-list of API paths proxsight may request.

Every request path is built here from a named template. User input can only fill
template placeholders, and only after it passes a strict validator, so a model can
never steer a request to an endpoint that is not on this list (for example by
passing ``"../access/users"`` as a node name).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import NewType

from .errors import ValidationError

ApiPath = NewType("ApiPath", str)

# Hostname label rules (RFC 1123), which is what Proxmox enforces for node names.
_NODE_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")
# Proxmox storage and PBS datastore identifiers.
_STORAGE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9._-]{0,63}$")
_VMID_MIN, _VMID_MAX = 100, 999_999_999
# Proxmox VE guest tags (lower-cased before matching).
_TAG_RE = re.compile(r"^[a-z0-9_][a-z0-9_+.-]{0,63}$")
# PBS backup IDs (a VMID or a host name) and namespaces (up to 7 levels).
_BACKUP_ID_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]{0,127}$")
_NS_PART = r"[A-Za-z0-9_][A-Za-z0-9._-]{0,31}"
_NAMESPACE_RE = re.compile(rf"^{_NS_PART}(?:/{_NS_PART}){{0,6}}$")
GUEST_TYPES = ("qemu", "lxc")
BACKUP_TYPES = ("vm", "ct", "host")


def validate_node(value: str) -> str:
    if not isinstance(value, str) or not _NODE_RE.match(value):
        raise ValidationError(f"Invalid node name {value!r}")
    return value


def validate_vmid(value: int | str) -> str:
    text = str(value).strip()
    if not text.isdigit() or not _VMID_MIN <= int(text) <= _VMID_MAX:
        raise ValidationError(f"Invalid VMID {value!r}: expected an integer from 100 to 999999999")
    return str(int(text))


def validate_storage(value: str) -> str:
    if not isinstance(value, str) or not _STORAGE_RE.match(value):
        raise ValidationError(f"Invalid storage or datastore name {value!r}")
    return value


def validate_guest_type(value: str) -> str:
    if value not in GUEST_TYPES:
        raise ValidationError(f"Invalid guest type {value!r}: expected 'qemu' or 'lxc'")
    return value


def validate_tag(value: str) -> str:
    tag = value.strip().lower() if isinstance(value, str) else ""
    if not _TAG_RE.match(tag):
        raise ValidationError(f"Invalid tag {value!r}")
    return tag


def validate_backup_id(value: str) -> str:
    if not isinstance(value, str) or not _BACKUP_ID_RE.match(value):
        raise ValidationError(f"Invalid backup ID {value!r}")
    return value


def validate_backup_type(value: str) -> str:
    if value not in BACKUP_TYPES:
        raise ValidationError(f"Invalid backup type {value!r}: expected vm, ct or host")
    return value


def validate_namespace(value: str) -> str:
    if not isinstance(value, str) or not _NAMESPACE_RE.match(value):
        raise ValidationError(f"Invalid namespace {value!r}")
    return value


_VALIDATORS: dict[str, Callable[[str], str]] = {
    "node": validate_node,
    "vmid": validate_vmid,
    "storage": validate_storage,
    "datastore": validate_storage,
    "guest_type": validate_guest_type,
}

# Read-only endpoints. Keep this list as small as the tools need. Nothing here may
# expose credentials (/access), consoles (*proxy) or guest command/file access.
TEMPLATES: dict[str, str] = {
    # Shared by Proxmox VE and Proxmox Backup Server
    "version": "/version",
    # Proxmox VE: cluster and nodes
    "cluster_status": "/cluster/status",
    "cluster_resources": "/cluster/resources",
    "nodes": "/nodes",
    "node_status": "/nodes/{node}/status",
    "node_network": "/nodes/{node}/network",
    "node_tasks": "/nodes/{node}/tasks",
    # Proxmox VE: guests
    "guest_status": "/nodes/{node}/{guest_type}/{vmid}/status/current",
    "guest_config": "/nodes/{node}/{guest_type}/{vmid}/config",
    "lxc_interfaces": "/nodes/{node}/lxc/{vmid}/interfaces",
    # Read-only guest agent query; needs VM.GuestAgent.Audit (PVE 9) or VM.Monitor (PVE 8).
    "qemu_agent_network": "/nodes/{node}/qemu/{vmid}/agent/network-get-interfaces",
    # Proxmox VE: storage
    "storage_content": "/nodes/{node}/storage/{storage}/content",
    # Proxmox Backup Server
    "pbs_datastores": "/admin/datastore",
    "pbs_datastore_usage": "/status/datastore-usage",
    "pbs_gc_jobs": "/admin/gc",
    "pbs_prune_jobs": "/admin/prune",
    "pbs_verify_jobs": "/admin/verify",
    "pbs_groups": "/admin/datastore/{datastore}/groups",
    "pbs_snapshots": "/admin/datastore/{datastore}/snapshots",
}

_PLACEHOLDER_RE = re.compile(r"\{(\w+)\}")


def api_path(template: str, **parts: int | str) -> ApiPath:
    """Return the path for ``template`` with validated ``parts`` filled in."""
    try:
        pattern = TEMPLATES[template]
    except KeyError:
        raise ValidationError(f"Unknown API path template {template!r}") from None

    expected = set(_PLACEHOLDER_RE.findall(pattern))
    if set(parts) != expected:
        raise ValidationError(
            f"Template {template!r} needs {sorted(expected)}, got {sorted(parts)}"
        )

    values = {key: _VALIDATORS[key](value) for key, value in parts.items()}  # type: ignore[arg-type]
    return ApiPath(pattern.format(**values))
