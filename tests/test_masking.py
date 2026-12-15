from __future__ import annotations

import pytest

from proxsight.masking import MASK, is_sensitive_key, mask_config


@pytest.mark.parametrize(
    "key",
    [
        "cipassword",
        "sshkeys",
        "password",
        "Password",
        "secret",
        "client_secret",
        "api_token",
        "apikey",
        "api-key",
        "private_key",
        "passwd",
    ],
)
def test_sensitive_keys(key: str) -> None:
    assert is_sensitive_key(key)


@pytest.mark.parametrize("key", ["ciuser", "name", "memory", "net0", "ipconfig0", "description"])
def test_ordinary_keys(key: str) -> None:
    assert not is_sensitive_key(key)


def test_mask_config() -> None:
    config = {
        "cipassword": "hash",
        "sshkeys": "ssh-ed25519 AAAA",
        "ciuser": "admin",
        "args": "-device x,password=hunter2,secret=abc;token=t1 apikey=k",
        "empty_password": "",
        "cores": 4,
    }

    masked = mask_config(config)

    assert masked["cipassword"] == MASK
    assert masked["sshkeys"] == MASK
    assert masked["ciuser"] == "admin"
    assert masked["args"] == "-device x,password=***,secret=***;token=*** apikey=***"
    assert masked["empty_password"] == ""  # nothing to hide; shows that it is unset
    assert masked["cores"] == 4
    assert config["cipassword"] == "hash"  # the input is not modified
