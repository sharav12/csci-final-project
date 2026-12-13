"""Time source. Services never call datetime.now() directly, so tests can
move time forward (e.g. to expire a record lock) with FixedClock."""
from __future__ import annotations

from datetime import datetime, timedelta


class Clock:
    """Real system time (seconds precision)."""

    def now(self) -> datetime:
        return datetime.now().replace(microsecond=0)


class FixedClock(Clock):
    """A controllable clock for tests and demos."""

    def __init__(self, start: datetime):
        self._now = start.replace(microsecond=0)

    def now(self) -> datetime:
        return self._now

    def advance(self, **kwargs) -> None:
        self._now += timedelta(**kwargs)


def to_iso(value: datetime) -> str:
    return value.replace(microsecond=0).isoformat(sep=" ")


def from_iso(text: str) -> datetime:
    return datetime.fromisoformat(text)
