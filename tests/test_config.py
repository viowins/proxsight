from __future__ import annotations

from pathlib import Path

import pytest

from proxsight.config import Secret, ServerKind, load_config
from proxsight.errors import ConfigError

from .conftest import PBS_SECRET, PVE_SECRET

FINGERPRINT = "AB:" * 31 + "AB"


def test_env_defines_servers(env: dict[str, str]) -> None:
    config = load_config(env=env)

    assert sorted(config.servers) == ["backup", "lab"]
    lab = config.get("lab")
    assert lab.kind is ServerKind.PVE
    assert lab.url == "https://pve.example.com:8006"
    assert lab.api_base == "https://pve.example.com:8006/api2/json"
    assert lab.token_secret.reveal() == PVE_SECRET
    assert config.get("backup").kind is ServerKind.PBS


def test_auth_header_format_differs_between_pve_and_pbs(env: dict[str, str]) -> None:
    config = load_config(env=env)

    assert config.get("lab").auth_header() == f"PVEAPIToken=auditor@pve!proxsight={PVE_SECRET}"
    assert config.get("backup").auth_header() == f"PBSAPIToken=auditor@pbs!proxsight:{PBS_SECRET}"


def test_toml_file_with_env_override(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text(
        """
        [servers.home]
        url = "https://pve.example.org:8006/"
        token_id = "auditor@pve!mcp"
        token_secret_env = "HOME_SECRET"
        fingerprint = "{FINGERPRINT}"
        timeout = 5
        """.replace("{FINGERPRINT}", FINGERPRINT),
        encoding="utf-8",
    )
    env = {"HOME_SECRET": "s3cret", "PROXSIGHT_HOME_URL": "https://pve2.example.org:8006"}

    server = load_config(env=env, config_path=path).get("home")

    assert server.url == "https://pve2.example.org:8006"  # env wins
    assert server.token_secret.reveal() == "s3cret"
    assert server.fingerprint == "ab" * 32
    assert server.timeout == 5


def test_config_path_from_env(tmp_path: Path) -> None:
    path = tmp_path / "c.toml"
    path.write_text(
        '[servers.x]\nurl = "https://h.example.com"\ntoken_id = "a@pve!t"\ntoken_secret = "s"\n',
        encoding="utf-8",
    )

    config = load_config(env={"PROXSIGHT_CONFIG": str(path)})

    assert list(config.servers) == ["x"]


def test_api_suffix_in_url_is_stripped(env: dict[str, str]) -> None:
    env["PROXSIGHT_LAB_URL"] = "https://pve.example.com:8006/api2/json/"
    assert load_config(env=env).get("lab").url == "https://pve.example.com:8006"


@pytest.mark.parametrize(
    ("key", "value", "message"),
    [
        ("PROXSIGHT_LAB_URL", "http://pve.example.com:8006", "https://"),
        ("PROXSIGHT_LAB_URL", "https://user:pw@pve.example.com", "credentials"),
        ("PROXSIGHT_LAB_URL", "https://pve.example.com?x=1", "query"),
        ("PROXSIGHT_LAB_TOKEN_ID", "root", "user@realm!tokenname"),
        ("PROXSIGHT_LAB_KIND", "vmware", "kind"),
        ("PROXSIGHT_LAB_FINGERPRINT", "abc", "SHA-256"),
        ("PROXSIGHT_LAB_TIMEOUT", "0", "timeout"),
        ("PROXSIGHT_LAB_INSECURE", "maybe", "true or false"),
    ],
)
def test_invalid_values_are_rejected(
    env: dict[str, str], key: str, value: str, message: str
) -> None:
    env[key] = value
    with pytest.raises(ConfigError, match=message):
        load_config(env=env)


def test_missing_secret(env: dict[str, str]) -> None:
    del env["PROXSIGHT_LAB_TOKEN_SECRET"]
    with pytest.raises(ConfigError, match="token_secret is missing"):
        load_config(env=env)


def test_insecure_and_fingerprint_are_exclusive(env: dict[str, str]) -> None:
    env["PROXSIGHT_LAB_INSECURE"] = "1"
    env["PROXSIGHT_LAB_FINGERPRINT"] = FINGERPRINT
    with pytest.raises(ConfigError, match="cannot be combined"):
        load_config(env=env)


def test_no_servers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    with pytest.raises(ConfigError, match="No Proxmox servers configured"):
        load_config(env={})


def test_unknown_toml_keys_are_rejected(tmp_path: Path) -> None:
    path = tmp_path / "c.toml"
    path.write_text('[servers.x]\nurl = "https://h.example.com"\npassword = "x"\n', "utf-8")
    with pytest.raises(ConfigError, match="unknown key"):
        load_config(env={}, config_path=path)


def test_unknown_server_lists_known_ones(env: dict[str, str]) -> None:
    with pytest.raises(ConfigError, match="backup, lab"):
        load_config(env=env).get("nope")


def test_secret_is_hidden_from_repr(env: dict[str, str]) -> None:
    config = load_config(env=env)
    assert PVE_SECRET not in repr(config)
    assert PVE_SECRET not in str(config.get("lab"))
    assert repr(Secret("x")) == "Secret('***')"
