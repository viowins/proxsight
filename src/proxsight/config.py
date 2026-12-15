"""Configuration: environment variables and an optional TOML file.

A server is described by a short name plus its connection settings. Names are
lower-case identifiers such as ``lab`` or ``backup``.

Environment variables (highest precedence)::

    PROXSIGHT_<NAME>_URL            https://pve.example.com:8006
    PROXSIGHT_<NAME>_TOKEN_ID       auditor@pve!proxsight
    PROXSIGHT_<NAME>_TOKEN_SECRET   <uuid>
    PROXSIGHT_<NAME>_KIND           pve (default) or pbs
    PROXSIGHT_<NAME>_FINGERPRINT    SHA-256 of the server certificate (pins it)
    PROXSIGHT_<NAME>_CA_FILE        path to a CA bundle
    PROXSIGHT_<NAME>_INSECURE       1 to disable TLS verification (not recommended)
    PROXSIGHT_<NAME>_TIMEOUT        request timeout in seconds (default 15)

TOML file (``$PROXSIGHT_CONFIG`` or ``~/.config/proxsight/config.toml``)::

    [servers.lab]
    url = "https://pve.example.com:8006"
    token_id = "auditor@pve!proxsight"
    token_secret_env = "LAB_TOKEN_SECRET"   # or token_secret = "..."
    fingerprint = "AB:CD:..."
"""

from __future__ import annotations

import os
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .errors import ConfigError

ENV_PREFIX = "PROXSIGHT_"
CONFIG_ENV = "PROXSIGHT_CONFIG"
DEFAULT_CONFIG_PATH = Path("~/.config/proxsight/config.toml")
DEFAULT_TIMEOUT = 15.0

_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
_ENV_URL_RE = re.compile(rf"^{ENV_PREFIX}([A-Z][A-Z0-9_]{{0,31}})_URL$")
# user@realm!tokenname - see "API Tokens" in the Proxmox VE admin guide.
_TOKEN_ID_RE = re.compile(r"^[A-Za-z0-9._-]+@[A-Za-z0-9._-]+![A-Za-z][A-Za-z0-9._-]*$")
_FINGERPRINT_RE = re.compile(r"^[0-9a-f]{64}$")
_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off", ""}

_FILE_KEYS = {
    "url",
    "kind",
    "token_id",
    "token_secret",
    "token_secret_env",
    "fingerprint",
    "ca_file",
    "insecure",
    "timeout",
}


class ServerKind(StrEnum):
    PVE = "pve"
    PBS = "pbs"


class Secret:
    """A string that never shows up in ``repr``, ``str``, logs or tracebacks."""

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        self._value = value

    def reveal(self) -> str:
        return self._value

    def __repr__(self) -> str:
        return "Secret('***')"

    __str__ = __repr__

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Secret) and other._value == self._value

    def __hash__(self) -> int:
        return hash(self._value)


@dataclass(frozen=True)
class ServerConfig:
    name: str
    kind: ServerKind
    url: str
    token_id: str
    token_secret: Secret = field(repr=False)
    fingerprint: str | None = None
    ca_file: Path | None = None
    insecure: bool = False
    timeout: float = DEFAULT_TIMEOUT

    @property
    def api_base(self) -> str:
        return f"{self.url}/api2/json"

    @property
    def display_host(self) -> str:
        return urlsplit(self.url).netloc

    def auth_header(self) -> str:
        """The ``Authorization`` header value. PVE and PBS use different separators."""
        secret = self.token_secret.reveal()
        if self.kind is ServerKind.PBS:
            return f"PBSAPIToken={self.token_id}:{secret}"
        return f"PVEAPIToken={self.token_id}={secret}"


@dataclass(frozen=True)
class Config:
    servers: dict[str, ServerConfig]

    def get(self, name: str) -> ServerConfig:
        try:
            return self.servers[name]
        except KeyError:
            known = ", ".join(sorted(self.servers)) or "none"
            raise ConfigError(f"Unknown server {name!r}. Configured servers: {known}.") from None

    def of_kind(self, kind: ServerKind) -> list[ServerConfig]:
        return [s for s in self.servers.values() if s.kind is kind]


def load_config(
    env: Mapping[str, str] | None = None,
    config_path: Path | None = None,
) -> Config:
    """Build the configuration from a TOML file (optional) and the environment.

    Environment variables override values from the file, field by field.
    """
    env = os.environ if env is None else env
    raw: dict[str, dict[str, Any]] = {}

    path = config_path or _config_path_from_env(env)
    if path is not None:
        raw.update(_read_toml(path))
    elif DEFAULT_CONFIG_PATH.expanduser().is_file():
        raw.update(_read_toml(DEFAULT_CONFIG_PATH.expanduser()))

    for name, values in _read_env(env).items():
        raw.setdefault(name, {}).update(values)

    servers = {name: _build_server(name, values, env) for name, values in sorted(raw.items())}
    if not servers:
        raise ConfigError(
            "No Proxmox servers configured. Set PROXSIGHT_<NAME>_URL, _TOKEN_ID and "
            "_TOKEN_SECRET, or create ~/.config/proxsight/config.toml."
        )
    return Config(servers=servers)


def _config_path_from_env(env: Mapping[str, str]) -> Path | None:
    value = env.get(CONFIG_ENV)
    return Path(value).expanduser() if value else None


def _read_toml(path: Path) -> dict[str, dict[str, Any]]:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(f"Config file not found: {path}") from None
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"Invalid TOML in {path}: {exc}") from None

    servers = data.get("servers", {})
    if not isinstance(servers, dict):
        raise ConfigError(f"{path}: [servers] must be a table")
    result: dict[str, dict[str, Any]] = {}
    for name, values in servers.items():
        if not isinstance(values, dict):
            raise ConfigError(f"{path}: [servers.{name}] must be a table")
        unknown = set(values) - _FILE_KEYS
        if unknown:
            raise ConfigError(f"{path}: unknown key(s) in [servers.{name}]: {sorted(unknown)}")
        result[str(name)] = dict(values)
    return result


def _read_env(env: Mapping[str, str]) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for key in env:
        match = _ENV_URL_RE.match(key)
        if not match:
            continue
        upper = match.group(1)
        prefix = f"{ENV_PREFIX}{upper}_"
        values: dict[str, Any] = {}
        for suffix in (
            "URL",
            "KIND",
            "TOKEN_ID",
            "TOKEN_SECRET",
            "FINGERPRINT",
            "CA_FILE",
            "INSECURE",
            "TIMEOUT",
        ):
            if (value := env.get(prefix + suffix)) is not None:
                values[suffix.lower()] = value
        result[upper.lower()] = values
    return result


def _build_server(name: str, values: dict[str, Any], env: Mapping[str, str]) -> ServerConfig:
    where = f"server {name!r}"
    if not _NAME_RE.match(name):
        raise ConfigError(
            f"Invalid server name {name!r}: use lower-case letters, digits and underscores."
        )

    kind_raw = str(values.get("kind", "pve")).strip().lower()
    try:
        kind = ServerKind(kind_raw)
    except ValueError:
        raise ConfigError(f"{where}: kind must be 'pve' or 'pbs', got {kind_raw!r}") from None

    url = _normalize_url(str(values.get("url") or ""), where)

    token_id = str(values.get("token_id") or "").strip()
    if not token_id:
        raise ConfigError(f"{where}: token_id is missing")
    if not _TOKEN_ID_RE.match(token_id):
        raise ConfigError(f"{where}: token_id must look like 'user@realm!tokenname'")

    secret = _resolve_secret(values, env, where)

    fingerprint = values.get("fingerprint")
    fingerprint = _normalize_fingerprint(str(fingerprint), where) if fingerprint else None

    ca_raw = values.get("ca_file")
    ca_file = Path(str(ca_raw)).expanduser() if ca_raw else None
    if ca_file is not None and not ca_file.is_file():
        raise ConfigError(f"{where}: ca_file not found: {ca_file}")

    insecure = _parse_bool(values.get("insecure", False), f"{where}: insecure")
    if insecure and fingerprint:
        raise ConfigError(f"{where}: 'insecure' and 'fingerprint' cannot be combined")

    timeout = _parse_timeout(values.get("timeout", DEFAULT_TIMEOUT), where)

    return ServerConfig(
        name=name,
        kind=kind,
        url=url,
        token_id=token_id,
        token_secret=secret,
        fingerprint=fingerprint,
        ca_file=ca_file,
        insecure=insecure,
        timeout=timeout,
    )


def _normalize_url(url: str, where: str) -> str:
    url = url.strip().rstrip("/")
    if not url:
        raise ConfigError(f"{where}: url is missing")
    parts = urlsplit(url)
    if parts.scheme != "https":
        raise ConfigError(f"{where}: url must start with https:// (got scheme {parts.scheme!r})")
    if not parts.hostname:
        raise ConfigError(f"{where}: url has no host")
    if parts.username or parts.password:
        raise ConfigError(f"{where}: url must not contain credentials")
    if parts.query or parts.fragment:
        raise ConfigError(f"{where}: url must not contain a query or fragment")
    path = parts.path.rstrip("/")
    if path.endswith("/api2/json"):
        path = path[: -len("/api2/json")]
    return f"https://{parts.netloc}{path}"


def _resolve_secret(values: dict[str, Any], env: Mapping[str, str], where: str) -> Secret:
    direct = values.get("token_secret")
    env_name = values.get("token_secret_env")
    if direct and env_name:
        raise ConfigError(f"{where}: set token_secret or token_secret_env, not both")
    if env_name:
        value = env.get(str(env_name))
        if not value:
            raise ConfigError(f"{where}: environment variable {env_name} is not set")
        return Secret(value.strip())
    if direct:
        return Secret(str(direct).strip())
    raise ConfigError(f"{where}: token_secret is missing")


def _normalize_fingerprint(value: str, where: str) -> str:
    cleaned = value.strip().lower().replace(":", "")
    if cleaned.startswith("sha256/"):
        cleaned = cleaned[len("sha256/") :]
    if not _FINGERPRINT_RE.match(cleaned):
        raise ConfigError(f"{where}: fingerprint must be a SHA-256 hash (64 hex digits)")
    return cleaned


def _parse_bool(value: Any, where: str) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in _TRUE:
        return True
    if text in _FALSE:
        return False
    raise ConfigError(f"{where} must be true or false, got {value!r}")


def _parse_timeout(value: Any, where: str) -> float:
    try:
        timeout = float(value)
    except (TypeError, ValueError):
        raise ConfigError(f"{where}: timeout must be a number") from None
    if not 1 <= timeout <= 300:
        raise ConfigError(f"{where}: timeout must be between 1 and 300 seconds")
    return timeout
