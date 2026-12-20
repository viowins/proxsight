"""Certificate handling against a real local TLS server (self-signed, 127.0.0.1).

These exercise the actual TLS handshake, so they prove that a wrong pin stops the
request - and the API token in it - from ever being written to the socket.
"""

from __future__ import annotations

import asyncio
import hashlib
import shutil
import ssl
import subprocess
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from proxsight.client import ProxmoxClient
from proxsight.config import ServerConfig, load_config
from proxsight.errors import ApiError, TlsPinError
from proxsight.paths import api_path

pytestmark = pytest.mark.skipif(shutil.which("openssl") is None, reason="openssl not installed")

BODY = b'{"data":{"version":"8.3.2"}}'


@dataclass
class TlsServer:
    url: str
    fingerprint: str
    requests: list[bytes] = field(default_factory=list)


@pytest.fixture(scope="module")
def certificate(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path, str]:
    d = tmp_path_factory.mktemp("tls")
    cert, key = d / "cert.pem", d / "key.pem"
    subprocess.run(  # noqa: S603 - fixed arguments, test only
        [
            *("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1"),
            *("-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1"),
            *("-keyout", str(key), "-out", str(cert)),
        ],
        check=True,
        capture_output=True,
    )
    der = ssl.PEM_cert_to_DER_cert(cert.read_text())
    return cert, key, hashlib.sha256(der).hexdigest()


@pytest.fixture
async def tls_server(certificate: tuple[Path, Path, str]) -> AsyncIterator[TlsServer]:
    cert, key, fingerprint = certificate
    ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    ctx.load_cert_chain(cert, key)
    state = TlsServer(url="", fingerprint=fingerprint)

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            state.requests.append(await reader.read(4096))
            writer.write(
                b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                b"Content-Length: %d\r\n\r\n%s" % (len(BODY), BODY)
            )
            await writer.drain()
        except (ssl.SSLError, ConnectionError):
            pass  # the client aborted the handshake, which is what some tests expect
        finally:
            writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0, ssl=ctx)
    port = server.sockets[0].getsockname()[1]
    state.url = f"https://127.0.0.1:{port}"
    async with server:
        yield state


@pytest.fixture
async def connect_proxy(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[list[bytes]]:
    """A plain HTTP proxy, set as HTTPS_PROXY. Yields the CONNECT lines it has served."""
    tunnels: list[bytes] = []

    async def pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while data := await reader.read(65536):
                writer.write(data)
                await writer.drain()
        except ConnectionError:
            pass  # either side may drop the tunnel, which is what some tests expect
        finally:
            writer.close()

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        line = (await reader.readuntil(b"\r\n\r\n")).split(b"\r\n")[0]
        tunnels.append(line)
        host, port = line.split()[1].decode().split(":")
        upstream_reader, upstream_writer = await asyncio.open_connection(host, int(port))
        writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
        await asyncio.gather(pipe(reader, upstream_writer), pipe(upstream_reader, writer))

    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.lower(), raising=False)
    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    monkeypatch.setenv("HTTPS_PROXY", f"http://127.0.0.1:{port}")
    async with server:
        yield tunnels


def _config(url: str, **extra: str) -> ServerConfig:
    env = {
        "PROXSIGHT_T_URL": url,
        "PROXSIGHT_T_TOKEN_ID": "auditor@pve!proxsight",
        "PROXSIGHT_T_TOKEN_SECRET": "tls-test-secret",
    }
    env.update({f"PROXSIGHT_T_{k.upper()}": v for k, v in extra.items()})
    return load_config(env=env).get("t")


async def test_self_signed_certificate_is_rejected_by_default(tls_server: TlsServer) -> None:
    async with ProxmoxClient(_config(tls_server.url)) as client:
        with pytest.raises(ApiError, match="TLS certificate verification failed"):
            await client.get(api_path("version"))
    assert tls_server.requests == []


async def test_correct_pin_connects(tls_server: TlsServer) -> None:
    async with ProxmoxClient(_config(tls_server.url, fingerprint=tls_server.fingerprint)) as c:
        assert await c.get(api_path("version")) == {"version": "8.3.2"}
    assert b"Authorization: PVEAPIToken=" in tls_server.requests[0]


async def test_wrong_pin_never_sends_the_token(tls_server: TlsServer) -> None:
    async with ProxmoxClient(_config(tls_server.url, fingerprint="00" * 32)) as client:
        with pytest.raises(TlsPinError):
            await client.get(api_path("version"))
    await asyncio.sleep(0.05)  # let the server side observe the closed connection
    assert all(b"tls-test-secret" not in r for r in tls_server.requests)


async def test_correct_pin_connects_through_a_proxy(
    tls_server: TlsServer, connect_proxy: list[bytes]
) -> None:
    async with ProxmoxClient(_config(tls_server.url, fingerprint=tls_server.fingerprint)) as c:
        assert await c.get(api_path("version")) == {"version": "8.3.2"}
    assert len(connect_proxy) == 1


async def test_wrong_pin_never_sends_the_token_through_a_proxy(
    tls_server: TlsServer, connect_proxy: list[bytes]
) -> None:
    async with ProxmoxClient(_config(tls_server.url, fingerprint="00" * 32)) as client:
        for _ in range(2):  # a failed tunnel must not be reused without its check
            with pytest.raises(TlsPinError):
                await client.get(api_path("version"))
    await asyncio.sleep(0.05)  # let the server side observe the closed connection
    assert connect_proxy  # the requests did go through the proxy
    assert all(b"tls-test-secret" not in r for r in tls_server.requests)


async def test_custom_ca_file_is_trusted(
    tls_server: TlsServer, certificate: tuple[Path, Path, str]
) -> None:
    cert, _, _ = certificate
    async with ProxmoxClient(_config(tls_server.url, ca_file=str(cert))) as client:
        assert await client.get(api_path("version")) == {"version": "8.3.2"}
