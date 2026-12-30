"""A quiet but healthy Bambu is asked for its state soon enough to stay inside the apps' 20 s "not connecting" line."""
from __future__ import annotations

import asyncio
import json
import time

import pytest

from printerpilot_hub.drivers import bambu
from printerpilot_hub.overview import THRESHOLDS
from printerpilot_hub.relay_client import HEARTBEAT_S


class Client:
    def __init__(self) -> None:
        self.published: list[dict] = []

    def publish(self, topic: str, payload: str) -> None:
        self.published.append(json.loads(payload))


def quiet(silent_s: float, asked_s_ago: float = 1000) -> bambu.BambuDriver:
    d = bambu.BambuDriver({"id": "a1", "name": "A1", "model": "A1", "family": "bambu"}, "192.0.2.1")
    d._client, d._connected, d.serial = Client(), True, "X"
    d._last_msg, d._last_pushall = time.monotonic() - silent_s, time.monotonic() - asked_s_ago
    return d


def test_the_quiet_spell_plus_delivery_stays_inside_the_line():
    """MUTATION: SILENCE_PUSHALL_S back to 60, or a 15 s watch tick."""
    assert bambu.SILENCE_PUSHALL_S + bambu.BambuDriver.WATCH_TICK_S + HEARTBEAT_S < THRESHOLDS["stale_s"]


def test_only_a_quiet_connected_printer_is_asked_and_not_twice_over():
    d = quiet(11)
    d._ask_if_quiet()
    d._ask_if_quiet()
    assert [m["pushing"]["command"] for m in d._client.published] == ["pushall"]
    for d in (quiet(5), quiet(11, asked_s_ago=5)):
        d._ask_if_quiet()
        assert d._client.published == []
    d = quiet(11)
    d._connected = False
    d._ask_if_quiet()
    assert d._client.published == []


@pytest.mark.asyncio
async def test_the_watch_loop_asks_with_nobody_reading(monkeypatch):
    """MUTATION: only `status()` asks, so an app opening finds an old `heard_at`."""
    monkeypatch.setattr(bambu.BambuDriver, "WATCH_TICK_S", 0.01)
    d = quiet(11)
    task = asyncio.create_task(d._repush_loop())
    await asyncio.sleep(0.05)
    task.cancel()
    assert len(d._client.published) == 1
