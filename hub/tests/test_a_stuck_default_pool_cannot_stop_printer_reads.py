"""the hub's default thread pool stopped completing work and no printer read finished for nine hours.

Whatever stops that pool, a printer read must not be waiting on it. This uses only what the hub had before the fix, so it
fails there for the reason the hub did: the read waits on the default pool.
"""
from __future__ import annotations

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager

from printerpilot_hub.analytics import DaemonSource
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.eta_history import EtaHistory
from printerpilot_hub.manager import Manager
from printerpilot_hub.models import blank_printer
from printerpilot_hub.tune_history import TuneHistory


@asynccontextmanager
async def stuck_default_pool():
    """Every default-pool thread is held, as on the day."""
    loop = asyncio.get_running_loop()
    release = threading.Event()
    pool = ThreadPoolExecutor(max_workers=1)
    loop.set_default_executor(pool)
    loop.run_in_executor(None, release.wait)
    try:
        yield
    finally:
        release.set()


class _Printer:
    identity: dict = {}

    def __init__(self, entry):
        self.entry = entry

    async def status(self):
        p = blank_printer(self.entry)
        p.update(online=True, state="printing", job={"file": "a.gcode", "progress": 0.5})
        return p

    def heard_monotonic(self):
        return None

    def cameras(self):
        return []


def _manager(tmp_path):
    mgr = Manager(MemoryStore(), config_path=tmp_path / "printers.json", analytics=DaemonSource(),
                  eta_history=EtaHistory(tmp_path / "eta.sqlite"), tune_history=TuneHistory(tmp_path / "tune.sqlite"))
    entry = {"id": "u1", "name": "U1", "family": "moonraker", "brand": "Snapmaker", "model": "U1", "host": "192.0.2.1",
             "shape": "corexy_enclosed", "colour": "#000000", "options": {}}
    mgr.entries["u1"] = entry
    mgr.drivers["u1"] = _Printer(entry)
    mgr.connected.add("u1")
    return mgr


async def test_a_printer_read_finishes_while_the_default_pool_is_stuck(tmp_path, monkeypatch):
    monkeypatch.setenv("PRINTERPILOT_DAEMON_URL", "http://127.0.0.1:9/printer-status")     # nothing answers
    monkeypatch.setenv("PRINTERPILOT_DAEMON_FILE", str(tmp_path / "status.json"))
    mgr = _manager(tmp_path)
    async with stuck_default_pool():
        got = await asyncio.wait_for(mgr.printers(), 8)
    assert [p["id"] for p in got] == ["u1"]
