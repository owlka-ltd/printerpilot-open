"""Helpers for the Windows version read (``orca-slicer.exe --info <model> --logfile <log>``, version from the log's first line)."""
import asyncio
import threading
import time
from pathlib import Path

import pytest

from printerpilot_hub import hostos
from printerpilot_hub.slicer import orca_install

LOG_FIRST_LINE = "cli mode, Current OrcaSlicer Version {v}\nWill start to read model file now, file count :1\n"
SLOW_S = 1.0          # what the fake Orca call takes; a loop that waits for it shows a gap of about this
MAX_GAP_S = 0.5       # the longest the event loop may go without running anything else. Half of SLOW_S, so a real stall (about 1 s)
                      # still fails; 0.2 failed at 0.31 s with NO stall when the Mac was busy with other test runs.


class Done:
    stdout, stderr, returncode = b"", b"", 0


def fake_run(version, calls=None, sleep=0.0, write_log=True):
    """A stand-in for ``hostos.run`` that behaves like Orca: writes the log named by ``--logfile`` (first line carries
    ``version``), after ``sleep`` seconds. ``write_log=False`` is an Orca that prints nothing."""
    def run(argv, **kw):
        if calls is not None:
            calls.append((argv, kw))
        if sleep:
            time.sleep(sleep)
        if write_log and version:
            Path(argv[argv.index("--logfile") + 1]).write_text(LOG_FIRST_LINE.format(v=version), encoding="utf-8")
        return Done()
    return run


class SlowHelp:
    """Windows with a portable Orca whose version call takes SLOW_S: patches the platform, the exe and ``hostos.run``, and records
    on which threads the run happened and whether each had an event loop running."""
    def __init__(self, tmp: Path, monkeypatch):
        self.exe = tmp / "OrcaSlicer" / "orca-slicer.exe"
        self.exe.parent.mkdir(parents=True, exist_ok=True)
        self.exe.write_bytes(b"MZ")
        self.runs: list[bool] = []              # per run: was a loop running on the thread that ran it?
        monkeypatch.setattr(hostos, "platform_name", lambda: "win32")
        monkeypatch.setenv("PRINTERPILOT_ORCA_BIN", str(self.exe))
        monkeypatch.setattr(orca_install, "registry_installs", lambda: [])
        monkeypatch.setattr(orca_install, "_version_cache", {})
        monkeypatch.setattr(orca_install, "_warming", set())

        inner = fake_run("2.4.2", sleep=SLOW_S)

        def slow_run(argv, **kw):
            self.runs.append(orca_install._on_event_loop())
            return inner(argv, **kw)
        monkeypatch.setattr(hostos, "run", slow_run)

    @property
    def folder(self) -> Path:
        return self.exe.parent

    def wait_for_background_reads(self, secs: float = 10.0) -> None:
        end = time.monotonic() + secs
        while time.monotonic() < end:
            with orca_install._warming_lock:
                if not orca_install._warming:
                    return
            time.sleep(0.02)
        raise AssertionError("the background version read never finished")


class Ticker:
    """Runs beside the code under test and records the longest time the event loop went without running it."""
    def __init__(self):
        self.max_gap = 0.0
        self.ticks = 0
        self._task = None

    async def __aenter__(self):
        async def tick():
            last = time.monotonic()
            while True:
                await asyncio.sleep(0.01)
                now = time.monotonic()
                self.max_gap = max(self.max_gap, now - last)
                self.ticks += 1
                last = now
        self._task = asyncio.create_task(tick())
        await asyncio.sleep(0.05)
        return self

    async def __aexit__(self, *a):
        self._task.cancel()
        await asyncio.gather(self._task, return_exceptions=True)

    def assert_never_stalled(self, what: str):
        assert self.ticks > 5, f"{what}: the loop barely ran"
        assert self.max_gap < MAX_GAP_S, f"{what}: the event loop stood still for {self.max_gap:.2f} s"
