"""proxsight: a security-first, read-only MCP server for Proxmox VE and Proxmox Backup Server."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("proxsight")
except PackageNotFoundError:  # pragma: no cover - only when running from a raw checkout
    __version__ = "0.0.0"

__all__ = ["__version__"]
