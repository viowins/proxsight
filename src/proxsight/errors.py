"""Exception types. Messages are written to be shown to the user and the model as-is,
so they must never contain credentials."""

from __future__ import annotations


class ProxsightError(Exception):
    """Base class for all errors raised by proxsight."""


class ConfigError(ProxsightError):
    """The configuration is missing or invalid."""


class ValidationError(ProxsightError):
    """A tool argument failed validation before any request was made."""


class ApiError(ProxsightError):
    """The Proxmox API could not be reached or returned an error."""

    def __init__(self, server: str, message: str, status: int | None = None) -> None:
        self.server = server
        self.status = status
        prefix = f"[{server}] " if server else ""
        suffix = f" (HTTP {status})" if status is not None else ""
        super().__init__(f"{prefix}{message}{suffix}")


class TlsPinError(ApiError):
    """The server certificate does not match the pinned fingerprint."""
