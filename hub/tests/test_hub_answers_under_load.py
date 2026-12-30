"""The hub keeps answering while something heavy runs beside it.

The Mac sweeps once caught it answering nothing for up to 17 seconds. Two things together did it: after a start,
one thread per printer decoded every slicer preset on the Mac at the same time, and the event loop, which did hundreds of
small file operations a second, waited behind all of them after each one. These pin both.
"""
from __future__ import annotations

import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from printerpilot_hub.auth import TokenStore
from printerpilot_hub.kept_text import KeptText
from printerpilot_hub.pause_forecast import PauseForecaster
from printerpilot_hub.slicer import orca_opc
from printerpilot_hub.slicer.profiles import ProfileStore
from printerpilot_hub.state import HubState

PRINTERS = [{"id": f"p{i}", "brand": "Acme", "model": f"Model {i}"} for i in range(7)]


def _all_at_once(store: ProfileStore) -> None:
    ready = threading.Barrier(len(PRINTERS))

    def ask(p):
        ready.wait()
        store.presets_for(p)
    with ThreadPoolExecutor(len(PRINTERS)) as pool:
        list(pool.map(ask, PRINTERS))


def test_every_printer_asking_at_once_reads_each_vendor_once(tmp_path, monkeypatch):
    for v in ("Acme", "Other", "OrcaFilamentLibrary"):
        (tmp_path / f"{v}.opc").write_bytes(b"")
    reads = []

    def read(path, vendor=""):
        reads.append(vendor)
        time.sleep(0.02)                    # long enough for the other six to arrive
        return orca_opc.OpcVendor(name=vendor, version="1", index={"name": vendor})
    monkeypatch.setattr(orca_opc, "read", read)
    _all_at_once(ProfileStore(tmp_path))
    assert sorted(reads) == ["Acme", "OrcaFilamentLibrary", "Other"]


def test_the_same_for_a_slicer_that_ships_json(tmp_path, monkeypatch):
    (tmp_path / "Acme").mkdir()
    (tmp_path / "Acme.json").write_text('{"name": "Acme"}')
    reads, real = [], type(tmp_path).read_text

    def read_text(self, *a, **k):
        if self.name == "Acme.json":
            reads.append(self.name)
            time.sleep(0.02)
        return real(self, *a, **k)
    monkeypatch.setattr(type(tmp_path), "read_text", read_text)
    _all_at_once(ProfileStore(tmp_path))
    assert reads == ["Acme.json"]


def _count_reads(monkeypatch, name: str) -> list[str]:
    from pathlib import Path
    seen, real = [], Path.read_text

    def read_text(self, *a, **k):
        if self.name == name:
            seen.append(self.name)
        return real(self, *a, **k)
    monkeypatch.setattr(Path, "read_text", read_text)
    return seen


def test_the_state_file_is_not_read_again_until_it_changes(tmp_path, monkeypatch):
    state, other = HubState(tmp_path / "hub_state.json"), HubState(tmp_path / "hub_state.json")
    state._save({"devices": []})
    reads = _count_reads(monkeypatch, "hub_state.json")
    for _ in range(50):
        state.alert_history("sv08-max")
    assert len(reads) <= 1
    doc = other._load()
    doc["devices"] = [{"token": "written elsewhere"}]
    other._save(doc)
    assert state.devices() == [{"token": "written elsewhere"}], "a change is seen at the next look"


def test_what_a_caller_does_to_the_state_it_was_given_is_not_kept(tmp_path):
    state = HubState(tmp_path / "hub_state.json")
    state._save({"devices": []})
    state._load()["devices"].append("not saved")
    assert state._load() == {"devices": []}


def test_a_token_revoked_by_another_program_stops_working_at_once(tmp_path, monkeypatch):
    hub, tool = TokenStore(tmp_path / "tokens.json"), TokenStore(tmp_path / "tokens.json")
    assert not hub.verify("pp_nothing_yet")
    token = tool.create("phone")
    assert hub.verify(token)
    reads = _count_reads(monkeypatch, "tokens.json")
    assert all(hub.verify(token) for _ in range(50)) and len(reads) <= 1
    tool._save([])
    assert not hub.verify(token)


def test_a_file_changed_in_place_to_the_same_length_is_seen(tmp_path):
    f, kept = tmp_path / "x", KeptText()
    f.write_text("one")
    assert kept.read(f) == "one"
    f.write_text("two")
    os.utime(f, ns=(1, 1))
    assert kept.read(f) == "two"


def _disk_calls(monkeypatch) -> list[str]:
    calls: list[str] = []
    for name in ("unlink", "mkdir", "stat"):
        real = getattr(os, name)
        monkeypatch.setattr(os, name, lambda *a, _n=name, _r=real, **k: (calls.append(_n), _r(*a, **k))[1])
    return calls


def test_a_printer_that_is_not_printing_costs_the_pause_forecast_no_disk_work(tmp_path, monkeypatch):
    f = PauseForecaster(lambda pid: None, cache_dir=tmp_path / "pf")
    f.observe("p1", {"state": "ready"})
    calls = _disk_calls(monkeypatch)
    for _ in range(20):
        f.observe("p1", {"state": "ready"})
    assert calls == []


def test_and_what_a_scan_left_is_still_deleted(tmp_path, monkeypatch):
    f = PauseForecaster(lambda pid: None, cache_dir=tmp_path / "pf")
    f.observe("p1", {"state": "ready"})
    f._kept_files.add("p1")
    (tmp_path / "pf" / "p1.gcode").write_text("G1")
    f.observe("p1", {"state": "ready"})
    (tmp_path / "pf" / "p1.cut.gcode").write_text("G1")          # a cancelled run's thread finished late
    f.observe("p1", {"state": "ready"})
    f.observe("p1", {"state": "ready"})
    assert list((tmp_path / "pf").iterdir()) == []
    calls = _disk_calls(monkeypatch)
    f.observe("p1", {"state": "ready"})
    assert calls == []


async def test_finding_a_printers_plate_does_not_list_its_process_and_filament_presets(monkeypatch):
    from types import SimpleNamespace

    from printerpilot_hub import server
    asked = []

    class Store:
        def machines_for(self, printer):
            asked.append("machines")
            return [{"name": "Acme 0.4", "vendor": "Acme", "nozzle_diameter": ["0.4"]}]

        def presets_for(self, printer):
            asked.append("everything")
            return {"machine": self.machines_for(printer)}

        def resolve(self, vendor, kind, name):
            return SimpleNamespace(settings={"printable_area": ["0x0", "200x0", "200x200", "0x200"], "printable_height": "250"})

    async def fitted(_ctx, _pid):
        return [0.4]
    monkeypatch.setattr(server, "_fitted_nozzles", fitted)
    ctx = SimpleNamespace(manager=SimpleNamespace(entries={"p1": {"name": "Acme"}}), slicer=SimpleNamespace(profiles=Store))
    bed, height = await server._printer_bed(ctx, "p1")
    assert bed is not None and height == 250 and asked == ["machines"]
