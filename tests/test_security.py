"""Security properties: path allow-list, GET-only client, TLS handling, no credential leaks."""

from __future__ import annotations

import logging
import ssl
from typing import Any

import httpx
import pytest
import respx

from proxsight import client as client_module
from proxsight.client import ProxmoxClient, build_ssl_context, certificate_fingerprint, pin_check
from proxsight.config import Config, load_config
from proxsight.errors import ApiError, TlsPinError, ValidationError
from proxsight.paths import TEMPLATES, api_path, validate_node, validate_vmid
from proxsight.registry import Registry
from proxsight.server import create_server
from proxsight.tools import common, pve

from .conftest import PBS_API, PBS_SECRET, PVE_API, PVE_SECRET, mock_permission_probes, ok

# --- Path allow-list --------------------------------------------------------


@pytest.mark.parametrize(
    "node",
    [
        "../access/users",
        "pve1/../../access",
        "pve1/qemu",
        "pve1?x=1",
        "pve1#x",
        "pve1%2F..",
        "-pve",
        "",
        " pve1",
        "a" * 64,
    ],
)
def test_node_names_that_could_alter_the_path_are_rejected(node: str) -> None:
    with pytest.raises(ValidationError):
        validate_node(node)
    with pytest.raises(ValidationError):
        api_path("node_status", node=node)


@pytest.mark.parametrize("vmid", ["99", "1000000000", "1e3", "-100", "100/../1", "abc", ""])
def test_invalid_vmids_are_rejected(vmid: str) -> None:
    with pytest.raises(ValidationError):
        validate_vmid(vmid)


def test_valid_parts_are_accepted() -> None:
    assert api_path("node_status", node="pve-01") == "/nodes/pve-01/status"
    assert validate_vmid("0100") == "100"


def test_unknown_templates_and_extra_parts_are_rejected() -> None:
    with pytest.raises(ValidationError, match="Unknown API path"):
        api_path("access_users")
    with pytest.raises(ValidationError, match="needs"):
        api_path("version", node="pve1")
    with pytest.raises(ValidationError, match="needs"):
        api_path("node_status")


def test_allow_list_contains_no_sensitive_endpoints() -> None:
    forbidden = ("/access", "exec", "file-", "proxy", "/vncwebsocket", "/termproxy", "/firewall")
    for template in TEMPLATES.values():
        for word in forbidden:
            assert word not in template, template
        if "/agent/" in template:  # only the read-only network query is allowed
            assert template.endswith("/agent/network-get-interfaces"), template


async def test_node_argument_is_validated_before_any_request(
    api: respx.MockRouter, registry: Registry
) -> None:
    with pytest.raises(ValidationError):
        await pve.node_status(registry, node="../../access/users")
    assert not api.calls


# --- GET-only client --------------------------------------------------------


def test_client_exposes_no_write_methods() -> None:
    public = {name for name in dir(ProxmoxClient) if not name.startswith("_")}
    assert public == {"get", "aclose"}
    for verb in ("post", "put", "delete", "patch", "request", "send"):
        assert not hasattr(ProxmoxClient, verb)


async def test_only_get_requests_are_ever_sent(api: respx.MockRouter, registry: Registry) -> None:
    api.get(f"{PVE_API}/version").respond(json=ok({"version": "8.3.2"}))
    api.get(f"{PBS_API}/version").respond(json=ok({"version": "3.3"}))
    mock_permission_probes(api)
    api.get(f"{PVE_API}/nodes").respond(json=ok([]))

    await common.list_servers(registry)
    await pve.node_status(registry)

    assert api.calls
    assert {call.request.method for call in api.calls} == {"GET"}


async def test_redirects_are_not_followed(api: respx.MockRouter, registry: Registry) -> None:
    api.get(f"{PVE_API}/nodes").respond(302, headers={"Location": "https://evil.example.net/"})
    out = await pve.node_status(registry)
    assert "ERROR" in out
    assert len(api.calls) == 1


# --- Credentials never leak -------------------------------------------------


async def test_token_is_sent_only_in_the_authorization_header(
    api: respx.MockRouter, registry: Registry
) -> None:
    route = api.get(f"{PVE_API}/version").respond(json=ok({"version": "8.3.2"}))
    api.get(f"{PBS_API}/version").respond(json=ok({"version": "3.3"}))
    mock_permission_probes(api)

    await common.list_servers(registry)

    request = route.calls.last.request
    assert request.headers["Authorization"].endswith(PVE_SECRET)
    assert PVE_SECRET not in str(request.url)


@pytest.mark.parametrize(
    "failure",
    [
        httpx.Response(401),
        httpx.Response(500),
        httpx.Response(200, text="not json"),
        httpx.ConnectError(f"refused, token={PVE_SECRET}"),
        httpx.ReadTimeout("timed out"),
        httpx.RemoteProtocolError(f"bad header Authorization: PVEAPIToken=x={PVE_SECRET}"),
    ],
)
async def test_errors_and_tool_output_never_contain_secrets(
    api: respx.MockRouter,
    registry: Registry,
    caplog: pytest.LogCaptureFixture,
    failure: Any,
) -> None:
    caplog.set_level(logging.DEBUG)
    for base in (PVE_API, PBS_API):
        route = api.get(f"{base}/version")
        if isinstance(failure, httpx.Response):
            route.respond(failure.status_code, content=failure.content)
        else:
            route.mock(side_effect=failure)

    out = await common.list_servers(registry)

    for secret in (PVE_SECRET, PBS_SECRET):
        assert secret not in out
        assert secret not in caplog.text


async def test_tool_errors_via_mcp_never_contain_secrets(
    api: respx.MockRouter, config: Config
) -> None:
    api.get(f"{PVE_API}/nodes").mock(side_effect=httpx.ConnectError(f"x {PVE_SECRET}"))
    app = create_server(config)

    result = await app.call_tool("node_status", {"server": "lab"})

    assert PVE_SECRET not in str(result)
    assert "Cannot connect" in str(result)


# --- TLS ---------------------------------------------------------------------


def _server(env: dict[str, str], **extra: str) -> Any:
    env = dict(env)
    for key, value in extra.items():
        env[f"PROXSIGHT_LAB_{key.upper()}"] = value
    return load_config(env=env).get("lab")


def test_tls_is_verified_by_default(env: dict[str, str]) -> None:
    ctx = build_ssl_context(_server(env))
    assert isinstance(ctx, ssl.SSLContext)
    assert ctx.verify_mode is ssl.CERT_REQUIRED
    assert ctx.check_hostname is True


def test_insecure_mode_disables_verification_and_warns(
    env: dict[str, str], caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger=client_module.__name__):
        assert build_ssl_context(_server(env, insecure="1")) is False
    assert "TLS verification is DISABLED" in caplog.text


class _FakeSSLObject:
    def __init__(self, der: bytes) -> None:
        self._der = der

    def getpeercert(self, binary_form: bool = False) -> bytes:
        assert binary_form
        return self._der


class _FakeStream:
    def __init__(self, der: bytes) -> None:
        self._ssl = _FakeSSLObject(der)
        self.closed = False

    def get_extra_info(self, name: str) -> Any:
        return self._ssl if name == "ssl_object" else None

    async def aclose(self) -> None:
        self.closed = True


CERT = b"fake DER certificate"


async def test_pinned_certificate_is_accepted(env: dict[str, str]) -> None:
    server = _server(env, fingerprint=certificate_fingerprint(CERT))
    stream = _FakeStream(CERT)

    await pin_check(server)("connection.start_tls.complete", {"return_value": stream})

    assert not stream.closed


# httpcore names the handshake after the kind of connection: direct, HTTP proxy or SOCKS proxy.
@pytest.mark.parametrize("connection", ["connection", "proxy", "socks"])
async def test_wrong_certificate_is_refused_before_the_request_is_sent(
    env: dict[str, str], connection: str
) -> None:
    server = _server(env, fingerprint=certificate_fingerprint(b"the expected cert"))
    stream = _FakeStream(CERT)

    with pytest.raises(TlsPinError, match="does not match the pinned fingerprint"):
        await pin_check(server)(f"{connection}.start_tls.complete", {"return_value": stream})
    assert stream.closed


async def test_pin_hook_ignores_other_events(env: dict[str, str]) -> None:
    server = _server(env, fingerprint=certificate_fingerprint(CERT))
    await pin_check(server)("connection.connect_tcp.complete", {"return_value": None})


def test_pinning_context_relies_on_the_pin(env: dict[str, str]) -> None:
    ctx = build_ssl_context(_server(env, fingerprint=certificate_fingerprint(CERT)))
    assert isinstance(ctx, ssl.SSLContext)
    assert ctx.verify_mode is ssl.CERT_NONE  # replaced by the exact-match pin


async def test_pinned_client_attaches_trace_hook(env: dict[str, str]) -> None:
    server = _server(env, fingerprint=certificate_fingerprint(CERT))
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(request.extensions)
        return httpx.Response(200, json=ok({"version": "8"}))

    async with ProxmoxClient(server, transport=httpx.MockTransport(handler)) as client:
        await client.get(api_path("version"))

    assert callable(seen.get("trace"))


async def test_tls_pin_errors_propagate_as_api_errors(env: dict[str, str]) -> None:
    server = _server(env, fingerprint=certificate_fingerprint(CERT))

    def handler(request: httpx.Request) -> httpx.Response:
        raise TlsPinError("lab", "pin mismatch")

    async with ProxmoxClient(server, transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ApiError, match="pin mismatch"):
            await client.get(api_path("version"))
