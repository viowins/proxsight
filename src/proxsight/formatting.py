"""Helpers that turn raw API numbers into short, human-readable text."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

_UNITS = ("B", "KiB", "MiB", "GiB", "TiB", "PiB")


def human_bytes(value: float | int | None) -> str:
    if value is None:
        return "?"
    size = float(value)
    for unit in _UNITS:
        if abs(size) < 1024 or unit == _UNITS[-1]:
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    raise AssertionError("unreachable")  # pragma: no cover


def percent(used: float | int | None, total: float | int | None) -> str:
    if not used or not total:
        return "0%"
    return f"{used / total * 100:.0f}%"


def usage(used: float | int | None, total: float | int | None) -> str:
    """``12.1 GiB / 94.3 GiB (13%)``"""
    return f"{human_bytes(used)} / {human_bytes(total)} ({percent(used, total)})"


def duration(seconds: float | int | None) -> str:
    if seconds is None:
        return "?"
    secs = int(seconds)
    days, rest = divmod(secs, 86_400)
    hours, rest = divmod(rest, 3_600)
    minutes = rest // 60
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes}m"
    if minutes:
        return f"{minutes}m"
    return f"{secs}s"


def cpu_percent(fraction: float | int | None) -> str:
    """Proxmox reports CPU usage as a 0..1 fraction."""
    if fraction is None:
        return "?"
    return f"{float(fraction) * 100:.1f}%"


def as_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def timestamp(epoch: float | int | None) -> str:
    """``2026-12-14 02:00Z`` (always UTC)."""
    if epoch is None:
        return "?"
    return datetime.fromtimestamp(int(epoch), UTC).strftime("%Y-%m-%d %H:%MZ")


def ago(epoch: float | int | None, now: float) -> str:
    if epoch is None:
        return "?"
    delta = now - float(epoch)
    return f"in {duration(-delta)}" if delta < 0 else f"{duration(delta)} ago"


def when(epoch: float | int | None, now: float) -> str:
    """``2026-12-14 02:00Z (6h 0m ago)``"""
    if epoch is None:
        return "never"
    return f"{timestamp(epoch)} ({ago(epoch, now)})"


def split_tags(raw: Any) -> list[str]:
    """Proxmox stores tags as one string separated by ``;`` (older: ``,`` or spaces)."""
    if not isinstance(raw, str):
        return []
    return [t for t in raw.replace(",", ";").replace(" ", ";").split(";") if t]
