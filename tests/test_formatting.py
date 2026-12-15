from __future__ import annotations

import pytest

from proxsight.formatting import cpu_percent, duration, human_bytes, percent, usage


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, "?"),
        (0, "0 B"),
        (512, "512 B"),
        (1536, "1.5 KiB"),
        (8 * 1024**3, "8.0 GiB"),
        (3 * 1024**4, "3.0 TiB"),
    ],
)
def test_human_bytes(value: int | None, expected: str) -> None:
    assert human_bytes(value) == expected


def test_percent_and_usage() -> None:
    assert percent(85, 100) == "85%"
    assert percent(0, 100) == "0%"
    assert percent(5, 0) == "0%"
    assert usage(1024**3, 4 * 1024**3) == "1.0 GiB / 4.0 GiB (25%)"


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [(None, "?"), (59, "59s"), (60, "1m"), (3_660, "1h 1m"), (90_000, "1d 1h")],
)
def test_duration(seconds: int | None, expected: str) -> None:
    assert duration(seconds) == expected


def test_cpu_percent() -> None:
    assert cpu_percent(0.125) == "12.5%"
    assert cpu_percent(None) == "?"
