"""PRINT ON A DIFFERENT PRINTER (print_elsewhere.py, GET /v1/print-elsewhere).

The hub's one answer to "where else can this print go": the model to re-slice, and every OTHER printer with the colours it
reports loaded and whether it can take it, and why not. Read-only. Each docstring names the MUTATION that turns it red."""
import asyncio
import hashlib
import time

import pytest
from aiohttp.test_utils import TestClient, TestServer

from printerpilot_hub import print_elsewhere as pe
from printerpilot_hub import print_files as pfm
from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.drivers.base import Driver
from printerpilot_hub.executor import Executor
from printerpilot_hub.filebrowse import FileBrowser
from printerpilot_hub.library import LOC_FOLDER, LibraryStore
from printerpilot_hub.manager import Manager
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import Context, build_app

PRINTERS = [
    {"id": "sv08-max", "name": "SV08 Max", "brand": "Sovol", "model": "SV08 Max", "online": True, "state": "printing",
     "materials": [{"colour_hex": "#2E7D32", "type": "PLA"}]},
    {"id": "u1", "name": "Snapmaker U1", "brand": "Snapmaker", "model": "U1", "online": True, "state": "printing",
     "materials": [{"colour_hex": "#7CB342", "type": "PLA"}, {"colour_hex": "#FFFFFF", "type": "PLA"}]},
    {"id": "voron", "name": "Voron 2.4 (bench)", "brand": "Voron", "model": "Voron 2.4", "online": True, "state": "idle",
     "materials": [{"colour_hex": "#D32F2F", "type": "ABS"}]},
    {"id": "ender", "name": "Ender 3 V3", "brand": "Creality", "model": "Ender-3 V3", "online": True, "state": "error",
     "materials": []},
    {"id": "prusa", "name": "Prusa MK4", "brand": "Prusa", "model": "MK4", "online": False, "state": "offline",
     "materials": [{"colour_hex": "#000000", "type": "PLA"}]},
    {"id": "a1", "name": "Bambu A1", "brand": "Bambu Lab", "model": "A1", "online": True, "state": "idle",
     "materials": [{"colour_hex": "#FFFFFF", "type": "PLA", "tool": None}]},
]
MODEL = {"path": "/m/Borealis_dragon.3mf", "name": "Borealis dragon"}


def by_id(ans):
    return {r["id"]: r for r in ans["printers"]}


# ------------------------------------------------------------------------------------------------ the name match

def test_a_print_file_matches_its_model_with_printer_words_and_a_layer_height_after_it():
    """MUTATION: dropping the printer words or the layer-height filler from `name_matches` makes the dragon unmatched."""
    words = pe.printer_words(PRINTERS)
    assert pe.name_matches("Borealis_dragon_SV08Max_0.2mm.gcode", "Borealis dragon", words)
    assert pe.name_matches("Newt_four_colour_U1_6h12m.gcode", "Newt four colour", words)


def test_a_longer_or_different_name_is_not_the_model():
    """MUTATION: a prefix-only match would call "Dragon egg hinged" the "Dragon egg" model, or "Dragon" the "Dragon wing"."""
    words = pe.printer_words(PRINTERS)
    assert not pe.name_matches("Dragon_egg_hinged_SV08.gcode", "Dragon egg", words)
    assert not pe.name_matches("Dragon.gcode", "Dragon wing", words)
    assert not pe.name_matches("Dragon_wing.gcode", "Dragon", words)


def test_the_hubs_own_link_wins_and_a_gcode_is_never_the_model():
    """MUTATION: preferring the name match over the linked source, or accepting a .gcode as the model."""
    lib = [{"path": "/m/Borealis_dragon.3mf", "name": "Borealis dragon"}]
    got = pe.find_model("Borealis_dragon_SV08Max_0.2mm.gcode", {"path": "/m/Other.3mf", "name": "Other.3mf"}, lib, PRINTERS)
    assert got == {"path": "/m/Other.3mf", "name": "Other"}
    assert pe.find_model("Borealis_dragon_SV08Max_0.2mm.gcode", None, lib, PRINTERS)["path"] == "/m/Borealis_dragon.3mf"
    gcode_only = [{"path": "/m/Spring_newt_SV08Max.gcode", "name": "Spring newt"}]
    assert pe.find_model("Spring_newt_SV08Max.gcode", None, gcode_only, PRINTERS) is None
    assert pe.find_model("x.gcode", {"path": "/k/x.gcode", "name": "x.gcode"}, [], PRINTERS) is None


def test_two_equally_good_models_is_no_model():
    """MUTATION: picking the first of two equal matches would re-slice a model he may not mean."""
    lib = [{"path": "/a/Dragon.3mf", "name": "Dragon"}, {"path": "/b/Dragon.stl", "name": "Dragon"}]
    assert pe.find_model("Dragon_SV08Max.gcode", None, lib, PRINTERS) is None


# ------------------------------------------------------------------------------------------------ the answer

def test_every_other_printer_is_listed_and_the_one_it_printed_on_is_not():
    """MUTATION: listing the printer it printed on (that is "Print again", one tap) or dropping an offline printer."""
    ans = pe.answer("sv08-max", PRINTERS, model=MODEL, fits={}, need=2)
    ids = [r["id"] for r in ans["printers"]]
    assert "sv08-max" not in ids
    assert set(ids) == {"u1", "voron", "ender", "prusa", "a1"}
    assert ans["printed_on"] == {"id": "sv08-max", "name": "SV08 Max"}


def test_free_printers_come_first_then_busy_ones_then_those_that_cannot():
    """MUTATION: dropping the sort puts the offline Prusa above the free Voron."""
    ans = pe.answer("sv08-max", PRINTERS, model=MODEL, fits={}, need=1)
    whens = [r["when"] for r in ans["printers"]]
    assert whens == sorted(whens, key=lambda w: {"now": 0, "queue": 1, None: 2}[w])
    assert ans["printers"][0]["when"] == "now"
    assert ans["printers"][-1]["can"] is False


def test_each_row_says_why_it_cannot_in_words():
    """MUTATION: a `can: True` for an offline or faulted printer, or a printer the model does not fit, or a missing `why`."""
    fits = {"voron": {"status": "cannot", "reason": "It is 120 mm too tall for the Voron 2.4's plate."}}
    r = by_id(pe.answer("sv08-max", PRINTERS, model=MODEL, fits=fits, need=1))
    assert r["prusa"]["can"] is False and r["prusa"]["why"] == pe.OFFLINE
    assert r["ender"]["can"] is False and r["ender"]["why"] == pe.NEEDS_YOU
    assert r["voron"]["can"] is False and "too tall" in r["voron"]["why"]
    assert r["a1"]["can"] is True and r["a1"]["when"] == "now" and r["a1"]["why"] is None
    assert r["u1"]["can"] is True and r["u1"]["when"] == "queue" and r["u1"]["note"].startswith("Printing now")


def test_without_a_model_nothing_can_be_chosen_and_it_says_why():
    """MUTATION: offering a printer when there is only the G-code (a file made for one printer can damage another)."""
    ans = pe.answer("sv08-max", PRINTERS, model=None, fits=None, need=None)
    assert ans["model"] is None and "SV08 Max" in ans["no_model"]
    assert not ans["any"] and all(not r["can"] for r in ans["printers"])


def test_the_colours_are_what_each_printer_reports_and_an_offline_one_reports_none():
    """MUTATION: showing a remembered colour for an offline printer, or dropping the material."""
    r = by_id(pe.answer("sv08-max", PRINTERS, model=MODEL, fits={}, need=1, name_of=lambda h: {"#7CB342": "green", "#FFFFFF": "white"}.get(h, "red")))
    assert [c["hex"] for c in r["u1"]["colours"]] == ["#7CB342", "#FFFFFF"]
    assert r["u1"]["colours_text"] == "Green PLA, White PLA"
    assert r["prusa"]["colours"] == [] and r["prusa"]["colours_text"] == ""   # its row already says Offline
    assert r["ender"]["colours_text"] == "Nothing reported loaded"
    assert r["a1"]["colours"][0]["tool"] == 0   # a Bambu slot with tool None is still head 1


def test_a_printer_with_fewer_colours_than_the_model_says_so():
    """MUTATION: dropping the FEWER_COLOURS note leaves a two-colour dragon on a one-colour A1 unexplained."""
    r = by_id(pe.answer("sv08-max", PRINTERS, model=MODEL, fits={}, need=2))
    assert "1 colour loaded and this model uses 2" in r["a1"]["note"]
    assert r["u1"]["note"].startswith("Printing now") and "colour" not in r["u1"]["note"].split(".")[1]
    # A printer that reports nothing loaded is not told it has "0 colours".
    blank = [{**PRINTERS[2], "materials": []}]
    assert by_id(pe.answer("sv08-max", blank, model=MODEL, fits={}, need=2))["voron"]["note"] is None


# ------------------------------------------------------------------------------------------------ the route

class Idle(Driver):
    family = "moonraker"

    def __init__(self, pid, state="idle", materials=None):
        super().__init__({"id": pid, "family": "moonraker", "name": pid}, "x")
        self.state, self.materials, self.sent = state, materials or [], []

    async def connect(self, creds=None): ...
    async def close(self): ...
    @property
    def capabilities(self): return []
    async def current_state(self): return self.state

    async def status(self):
        p = self._blank()
        p["state"], p["online"] = self.state, True
        p["materials"] = self.materials
        return p

    async def list_files(self):
        return []

    async def send(self, action, args):
        self.sent.append(action)
        raise AssertionError("print elsewhere must never send a printer anything")


@pytest.fixture
async def hub(tmp_path, monkeypatch):
    home = tmp_path.resolve() / "home"
    folder = home / "Documents" / "PrinterPilot"
    folder.mkdir(parents=True)
    monkeypatch.setenv("PRINTERPILOT_FOLDER_DIR", str(folder))
    store = RecordingStore(min_free_bytes=1)
    mgr = Manager(MemoryStore(), store=store)
    for pid, name, brand, model in (("sv08", "SV08 Max", "Sovol", "SV08 Max"), ("voron", "Voron 2.4", "Voron", "Voron 2.4")):
        mgr.entries[pid] = {"id": pid, "name": name, "brand": brand, "model": model, "family": "moonraker", "host": pid}
    drivers = {"sv08": Idle("sv08", "printing", [{"colour_hex": "#2E7D32", "type": "PLA"}]),
               "voron": Idle("voron", "idle", [{"colour_hex": "#D32F2F", "type": "ABS"}])}
    for pid, d in drivers.items():
        mgr.drivers[pid] = d
        mgr.connected.add(pid)
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=store, tokens=TokenStore(), started=time.time(), library=LibraryStore(),
                  files=FileBrowser(home=home, volumes=tmp_path / "Volumes", extra=[]))
    ctx.print_files = pfm.PrintFiles(ctx.library, drivers=mgr.get_driver, printers=mgr.printers,
                                     entries=lambda: mgr.entries, prints=store.list_prints, previews=None,
                                     search_dirs=[folder], min_free_bytes=0, slice_dirs=[])
    token = ctx.tokens.create("test")
    c = TestClient(TestServer(build_app(ctx)))
    await c.start_server()
    c.h = {"Authorization": f"Bearer {token}"}
    c.ctx, c.folder, c.drivers = ctx, folder, drivers
    yield c
    await ctx.cameras.close()
    await c.close()
    store.close()


def register(hub, name, data, title):
    p = hub.folder / name
    p.write_bytes(data)
    hub.ctx.library.register(hashlib.sha256(data).hexdigest(), p, LOC_FOLDER, title)
    return p


async def test_the_route_answers_with_the_model_and_the_other_printer_and_sends_nothing(hub, monkeypatch):
    """MUTATION: unregistering the route (404), listing the printer it printed on, or losing the Library model by name."""
    model = register(hub, "Borealis_dragon.3mf", b"PK not really a 3mf", "Borealis dragon")
    # The fit is the adapt engine's; here it answers "fits" without slicing anything.
    import printerpilot_hub.server as srv
    monkeypatch.setattr(srv.AdaptEngine, "inspect", lambda self, path, targets: {
        "origin": {"filament_colours": ["#2E7D32", "#C62828"]},
        "printers": [{"id": t.id, "status": "ready_to_adapt", "reason": None} for t in targets]})
    r = await hub.get("/v1/print-elsewhere?printer=sv08&file=Borealis_dragon_SV08Max_0.2mm.gcode", headers=hub.h)
    assert r.status == 200, await r.text()
    ans = await r.json()
    assert ans["model"] == {"path": str(model), "name": "Borealis dragon"}
    assert [p["id"] for p in ans["printers"]] == ["voron"]
    v = ans["printers"][0]
    assert v["can"] and v["when"] == "now" and v["colours"][0]["hex"] == "#D32F2F" and v["colours"][0]["material"] == "ABS"
    assert ans["colours_needed"] == 2 and "1 colour loaded" in v["note"]
    assert all(not d.sent for d in hub.drivers.values())


async def test_the_route_refuses_an_unknown_printer_and_a_missing_file(hub):
    """MUTATION: dropping either check answers 200 for a question that names nothing."""
    assert (await hub.get("/v1/print-elsewhere?printer=nope&file=x.gcode", headers=hub.h)).status == 404
    assert (await hub.get("/v1/print-elsewhere?printer=sv08", headers=hub.h)).status == 422


async def test_with_only_the_gcode_the_route_offers_no_printer(hub):
    """MUTATION: a printer with `can` when the hub has no model to re-slice."""
    r = await hub.get("/v1/print-elsewhere?printer=sv08&file=Spring_newt_SV08Max.gcode", headers=hub.h)
    ans = await r.json()
    assert ans["model"] is None and ans["no_model"] and not ans["any"]
