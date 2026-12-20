"""A deliberately limited HTTP client for the Proxmox VE and PBS APIs.

* It exposes a single ``get`` method. There is no code path that can send
  POST, PUT or DELETE, and a transport-level guard rejects anything that is not GET.
* Paths must come from :func:`proxsight.paths.api_path`.
* TLS is verified by default. A pinned SHA-256 fingerprint replaces CA validation
  for self-signed certificates; the pin is checked right after the TLS handshake,
  before the request (and its token) is written to the socket.
* Credentials never appear in exceptions, logs or return values.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import ssl
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from . import __version__
from .config import ServerConfig
from .errors import ApiError, TlsPinError
from .paths import ApiPath

log = logging.getLogger(__name__)

TraceHook = Callable[[str, dict[str, Any]], Awaitable[None]]


def build_ssl_context(server: ServerConfig) -> ssl.SSLContext | bool:
    if server.insecure:
        log.warning(
            "TLS verification is DISABLED for server %r. Anyone on the network path can "
            "read or alter its traffic. Prefer a certificate fingerprint pin.",
            server.name,
        )
        return False
    if server.fingerprint:
        # The pin is the trust anchor: CA and hostname checks are replaced by an
        # exact match on the certificate hash (see ``pin_check``).
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx
    if server.ca_file:
        return ssl.create_default_context(cafile=str(server.ca_file))
    return ssl.create_default_context()


def certificate_fingerprint(der: bytes) -> str:
    return hashlib.sha256(der).hexdigest()


def pin_check(server: ServerConfig) -> TraceHook:
    """An httpcore trace hook that enforces the certificate pin after each TLS handshake."""
    expected = server.fingerprint or ""

    async def hook(event: str, info: dict[str, Any]) -> None:
        # The prefix names the kind of connection: "connection", or "proxy" / "socks" when
        # the environment sets a proxy. Every one of them has to pass the check.
        if not event.endswith(".start_tls.complete"):
            return
        stream = info.get("return_value")
        ssl_object = stream.get_extra_info("ssl_object") if stream is not None else None
        der = ssl_object.getpeercert(binary_form=True) if ssl_object is not None else None
        actual = certificate_fingerprint(der) if der else ""
        if not hmac.compare_digest(actual, expected):
            if stream is not None:
                await stream.aclose()
            raise TlsPinError(
                server.name,
                "TLS certificate does not match the pinned fingerprint "
                f"(got sha256 {actual[:16] or 'none'}...). Refusing to send the request.",
            )

    return hook


async def _only_get(request: httpx.Request) -> None:
    if request.method != "GET":  # pragma: no cover - unreachable through ProxmoxClient
        raise ApiError("", f"Refusing non-GET request ({request.method})")


PERMISSION_HELP = (
    "Check the token and its role (PVEAuditor on PVE, DatastoreAudit on PBS); "
    "a privilege-separated token also needs that role on its user"
)


class ProxmoxClient:
    """Read-only client for one configured server."""

    def __init__(
        self,
        server: ServerConfig,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        redact: tuple[str, ...] = (),
    ) -> None:
        self.server = server
        # Every token this process knows, scrubbed from error text as defence in depth.
        self._redact = tuple(s for s in {server.token_secret.reveal(), *redact} if s)
        self._trace = pin_check(server) if server.fingerprint else None
        self._http = httpx.AsyncClient(
            base_url=server.api_base,
            headers={
                "Authorization": server.auth_header(),
                "Accept": "application/json",
                "User-Agent": f"proxsight/{__version__}",
            },
            verify=build_ssl_context(server),
            timeout=server.timeout,
            follow_redirects=False,
            event_hooks={"request": [_only_get]},
            transport=transport,
        )

    async def get(
        self,
        path: ApiPath,
        params: dict[str, str | int] | None = None,
        *,
        min_timeout: float | None = None,
    ) -> Any:
        """GET ``path`` and return the ``data`` member of the JSON response.

        ``min_timeout`` raises the per-request limit for known slow listings; the
        configured timeout still applies when it is longer.
        """
        extensions = {"trace": self._trace} if self._trace else None
        limit = (
            max(min_timeout, self.server.timeout)
            if min_timeout is not None
            else self.server.timeout
        )
        try:
            response = await self._http.get(
                path, params=params, extensions=extensions, timeout=limit
            )
        except TlsPinError:
            raise
        except httpx.TimeoutException:
            raise ApiError(
                self.server.name, f"Timed out requesting {path} after {limit:g}s"
            ) from None
        except httpx.ConnectError as exc:
            raise ApiError(self.server.name, f"Cannot connect: {self._describe(exc)}") from None
        except httpx.HTTPError as exc:
            raise ApiError(self.server.name, f"Request failed: {self._describe(exc)}") from None

        if response.status_code in (401, 403):
            raise ApiError(
                self.server.name,
                f"Permission denied for {path}. {PERMISSION_HELP}",
                response.status_code,
            )
        if response.status_code >= 400:
            raise ApiError(
                self.server.name,
                f"API error for {path}: {_reason(response)}",
                response.status_code,
            )
        try:
            body = response.json()
        except ValueError:
            raise ApiError(self.server.name, f"Invalid JSON from {path}") from None
        if not isinstance(body, dict) or "data" not in body:
            raise ApiError(self.server.name, f"Unexpected response shape from {path}")
        return body["data"]

    async def aclose(self) -> None:
        await self._http.aclose()

    async def __aenter__(self) -> ProxmoxClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    def _describe(self, exc: Exception) -> str:
        """A short, credential-free description of a transport error."""
        text = str(exc).strip() or type(exc).__name__
        if "CERTIFICATE_VERIFY_FAILED" in text:
            return (
                "TLS certificate verification failed. For a self-signed certificate, pin its "
                "SHA-256 fingerprint or point ca_file at your CA"
            )
        # Defence in depth: transport errors should never carry a token, but make sure.
        for secret in self._redact:
            text = text.replace(secret, "***")
        return text[:200]


def _reason(response: httpx.Response) -> str:
    # Proxmox puts a short reason in the HTTP status line; bodies may echo input.
    return (response.reason_phrase or "unknown error")[:200]
