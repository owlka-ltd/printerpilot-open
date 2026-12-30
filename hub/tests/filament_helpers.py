"""Shared rig for the filament tests: a fake printer that keeps a job history, and a service wired to it. No test here
talks to a real printer. The history numbers follow a capture from a U1, with names, ids and times changed
(tests/fixtures/moonraker_u1_filament_history.json)."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

from printerpilot_hub.drivers.base import Unsupported
from printerpilot_hub.filament import FilamentService, FilamentStore

from fakes import FakeDriver

# filament_used (mm) of the three completed prints on the U1: 000198, 000199, 00019A
USED_MM = [78216.06409991567, 80532.76412001626, 78216.06410012218]
T0 = 1750869776.0                       # when 000198 started
BEFORE = "2025-03-01T00:00:00Z"         # a reel set up before any of the prints


def iso_at(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class HistDriver(FakeDriver):
    """A Moonraker-shaped printer: it keeps finished jobs and answers file estimates."""

    def __init__(self, pid="u1", history=True):
        super().__init__(pid, "idle")
        self.jobs: list[dict[str, Any]] = []
        self.estimates: dict[str, dict[str, Any]] = {}
        self.has_history = history
        self.history_calls = 0
        self.live_materials: list[dict[str, Any]] = []
        # None = this printer has no Spoolman, which is the case on all three of the printers tried (404 on
        # /server/spoolman/status, measured). A list = Spoolman is set up and holds those spools.
        self.spoolman: list[dict[str, Any]] | None = None
        self.spoolman_calls = 0

    async def status(self):
        p = await super().status()
        p["materials"] = list(self.live_materials)
        return p

    async def filament_history(self, limit: int = 30):
        if not self.has_history:
            raise Unsupported("filament history", "no")
        self.history_calls += 1
        return list(reversed(self.jobs))        # Moonraker answers newest first

    async def filament_estimate(self, path: str):
        if path not in self.estimates:
            raise Unsupported("filament estimate", "no")
        return self.estimates[path]

    async def spoolman_spools(self):
        if self.spoolman is None:
            raise Unsupported("Spoolman", "This printer does not use Spoolman.")
        self.spoolman_calls += 1
        return [dict(s) for s in self.spoolman]     # copies: a test can prove Spoolman's own data is not edited


def spool(sid=3, *, material="PLA", name="Galaxy Black", brand="Prusament", colour="#1A1A1A", remaining_g=412.5,
          nominal_g=1000.0, spool_g=190.0, density=1.24, diameter=1.75, archived=False) -> dict[str, Any]:
    """One spool in the shape `moonraker.map_spoolman_spools` produces. Spoolman's own field names are mapped
    there; this is what the service sees."""
    return {"id": sid, "material": material, "name": name, "brand": brand, "colour_hex": colour,
            "remaining_g": remaining_g, "remaining_mm": None, "nominal_weight_g": nominal_g,
            "spool_weight_g": spool_g, "density_g_cm3": density, "diameter_mm": diameter, "archived": archived}


def job(job_id: str, start: float, used_mm: float | None, *, status="completed", file="owl.gcode",
        plan=None, total=None, dur=3600.0) -> dict[str, Any]:
    return {"job_id": job_id, "file": file, "status": status, "started_at": iso_at(start),
            "ended_at": iso_at(start + dur), "filament_used_mm": used_mm, "plan_mm": plan, "total_mm": total}


class Rig:
    def __init__(self, tmp_path, pid="u1", history=True):
        self.pid = pid
        self.drv = HistDriver(pid, history)
        self.materials: list[dict[str, Any]] = [self.mat(0)]
        self.store = FilamentStore(tmp_path / "filament.json")
        self.now = BEFORE               # the hub's clock; a test moves it to say "later"
        self.svc = FilamentService(self.store, lambda p: self.drv if p == pid else None, self._live,
                                   clock=lambda: self.now)

    @staticmethod
    def mat(slot=0, type_="PETG", colour="#FCEF01", **kw):
        return {"slot": slot, "tool": slot, "type": type_, "colour_hex": colour, "name": type_, "brand": None,
                "spool_id": None, "remaining_pct": None, "active": False, **kw}

    async def _live(self, pid):
        return {"id": pid, "materials": self.materials}

    def status(self, state="printing", file="owl.gcode", started=T0, tools=(0,), alerts=None, mats=None):
        return {"id": self.pid, "state": state, "online": True, "alerts": alerts or [],
                "materials": self.materials if mats is None else mats,
                "job": {"file": file, "started_at": iso_at(started), "tools_used": list(tools)}
                if state in ("printing", "paused") else None}

    async def drain(self):
        while self.svc._tasks:
            await asyncio.gather(*list(self.svc._tasks))

    async def print_job(self, j: dict[str, Any], tools=(0,), end="complete", alerts=None):
        """The hub watches a print start, the printer records the finished job, the hub watches it end."""
        start = datetime.fromisoformat(j["started_at"].replace("Z", "+00:00")).timestamp()
        await self.svc.observe(self.status("printing", j["file"], start, tools, alerts))
        self.drv.jobs.append(j)
        await self.svc.observe(self.status(end, j["file"], start, tools))
        await self.drain()
