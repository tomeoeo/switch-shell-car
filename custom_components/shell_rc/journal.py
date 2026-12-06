"""A short in-memory history of what the car and the cap did, for the diagnostics download.

Only events (connects, drops, session start and end, errors), never radio data.
"""

from __future__ import annotations

from collections import deque
import logging

from homeassistant.util import dt as dt_util

_LOGGER = logging.getLogger(__name__)

JOURNAL_SIZE = 150


class Journal:
    def __init__(self, size: int = JOURNAL_SIZE) -> None:
        self._items: deque[tuple[str, str, str]] = deque(maxlen=size)

    def note(self, who: str, what: str) -> None:
        self._items.append((dt_util.now().isoformat(timespec="milliseconds"), who, what))
        _LOGGER.debug("%s: %s", who, what)

    def items(self) -> list[str]:
        return [f"{t} {who}: {what}" for t, who, what in self._items]
