"""Masking of secrets in guest configurations before they reach the model."""

from __future__ import annotations

import re
from typing import Any

MASK = "***"

# Keys whose whole value is secret: cloud-init password and SSH keys, plus anything
# that looks like a password, secret, token or private key.
_SENSITIVE_KEY_RE = re.compile(
    r"^(cipassword|sshkeys)$|pass(word|wd)?|secret|token|api[_-]?key|private[_-]?key",
    re.IGNORECASE,
)
# ``password=...`` style options embedded inside a property string.
_INLINE_RE = re.compile(
    r"((?:pass(?:word|wd)?|secret|token|api[_-]?key)=)([^,;\s]+)",
    re.IGNORECASE,
)


def is_sensitive_key(key: str) -> bool:
    return bool(_SENSITIVE_KEY_RE.search(key))


def mask_value(value: Any) -> Any:
    if isinstance(value, str):
        return _INLINE_RE.sub(rf"\g<1>{MASK}", value)
    return value


def mask_config(config: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of ``config`` with secret values replaced by ``***``."""
    masked: dict[str, Any] = {}
    for key, value in config.items():
        if is_sensitive_key(key) and value not in (None, ""):
            masked[key] = MASK
        else:
            masked[key] = mask_value(value)
    return masked
