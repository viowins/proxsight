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


_VALIDATORS: dict[str, Callable[[str], str]] = {
    "node": validate_node,
    "vmid": validate_vmid,
    "storage": validate_storage,
    "datastore": validate_storage,
}

# Read-only endpoints. Keep this list as small as the tools need.
TEMPLATES: dict[str, str] = {
    # Shared by Proxmox VE and Proxmox Backup Server
    "version": "/version",
    # Proxmox VE
    "nodes": "/nodes",
    "node_status": "/nodes/{node}/status",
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
