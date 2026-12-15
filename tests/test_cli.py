from __future__ import annotations

from pathlib import Path

import pytest
import respx

from proxsight import cli

from .conftest import BASE_ENV, PBS_API, PVE_API, PVE_SECRET, mock_permission_probes, ok


@pytest.fixture
def configured(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))  # no stray ~/.config/proxsight/config.toml
    for key, value in BASE_ENV.items():
        monkeypatch.setenv(key, value)


def test_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["--version"])
    assert exc.value.code == 0
    assert capsys.readouterr().out.startswith("proxsight ")


def test_config_error_exits_2(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    for key in list(BASE_ENV):
        monkeypatch.delenv(key, raising=False)

    assert cli.main([]) == 2
    assert "No Proxmox servers configured" in capsys.readouterr().err


@pytest.mark.usefixtures("configured")
def test_check_succeeds(api: respx.MockRouter, capsys: pytest.CaptureFixture[str]) -> None:
    api.get(f"{PVE_API}/version").respond(json=ok({"version": "8.3.2"}))
    api.get(f"{PBS_API}/version").respond(json=ok({"version": "3.3"}))
    mock_permission_probes(api)

    assert cli.main(["--check"]) == 0
    out = capsys.readouterr().out
    assert "lab (Proxmox VE)" in out
    assert PVE_SECRET not in out


@pytest.mark.usefixtures("configured")
def test_check_fails_when_a_server_is_unreachable(
    api: respx.MockRouter, capsys: pytest.CaptureFixture[str]
) -> None:
    api.get(f"{PVE_API}/version").respond(json=ok({"version": "8.3.2"}))
    api.get(f"{PBS_API}/version").respond(401)
    mock_permission_probes(api)

    assert cli.main(["--check"]) == 1
    assert "UNREACHABLE" in capsys.readouterr().out


@pytest.mark.usefixtures("configured")
def test_check_fails_when_a_token_lacks_its_role(
    api: respx.MockRouter, capsys: pytest.CaptureFixture[str]
) -> None:
    api.get(f"{PVE_API}/version").respond(json=ok({"version": "8.3.2"}))
    api.get(f"{PBS_API}/version").respond(json=ok({"version": "3.3"}))
    api.get(f"{PVE_API}/cluster/status").respond(403)
    api.get(f"{PBS_API}/admin/datastore").respond(json=ok([{"store": "main"}]))

    assert cli.main(["--check"]) == 1
    assert "LIMITED PERMISSIONS" in capsys.readouterr().out
