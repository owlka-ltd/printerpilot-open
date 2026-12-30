"""What a print is CALLED (rows titled "0.15mm layer, 1 walls, 19% infill"). Each docstring names the
MUTATION that must turn it red.

The Bambu A1 reports a MakerWorld job by its slicer profile name, so eleven different prints share one file name. The
hub reads the real model title out of the job's 3MF (a fake driver stands in for the printer) and keys it by RECORDING.
"""
import asyncio
import io
import zipfile
from pathlib import Path

import pytest

from printerpilot_hub import print_name as pn
from printerpilot_hub import recorder as R
from printerpilot_hub.recorder import Recorder

from test_ledger import Sim, lg, T0  # noqa: F401  (fixtures)

SETTINGS_NAME = "0.2mm layer, 2 walls, 15% infill.3mf"


def a_3mf(dest: Path, title: str | None, name: str = "job.3mf") -> Path:
    meta = f'<metadata name="Title">{title}</metadata>' if title is not None else ""
    p = dest / name
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("3D/3dmodel.model", f'<model><metadata name="Application">BambuStudio-02.00</metadata>{meta}'
                                       f'<metadata name="ProfileTitle">AMS (2 Options)</metadata></model>')
    return p


# ------------------------------------------------------------------------------------------------ the pure rule
@pytest.mark.parametrize("stem,yes", [
    ("0.2mm layer, 2 walls, 15% infill", True), ("0.15mm layer, 1 walls, 19% infill", True),
    ("1_0.15mm layer, 1 walls, 19% infill", True), ("0.2 mm Layer", True), ("2 walls, 15% infill", True),
    ("1 wall 20% infill", True), ("Macaroon_fidget-U1-9up", False), ("Benchy 0.2mm", False),
    ("layer cake", False), ("", False)])
def test_looks_like_settings_matches_the_swift_rule(stem, yes):
    """Same examples as the Swift `PrintName.looksLikeSettings`. MUTANT: drop the `_WALLS_INFILL` alternative."""
    assert pn.looks_like_settings(stem) is yes


def test_a_name_the_customer_chose_is_never_replaced_even_when_a_title_is_known():
    """MUTANT: apply the title whenever one is given, not only for a settings-only name."""
    assert pn.display("Macaroon_fidget-U1-9up.gcode.3mf", "Twisty Narwhal") == ("Macaroon fidget-U1-9up", None)
    assert pn.display("phone_stand.gcode") == ("phone stand", None)
    assert pn.display("a__b   c.3mf") == ("a b c", None)


def test_a_settings_name_becomes_the_title_or_unnamed_and_keeps_the_settings_as_detail():
    assert pn.display(SETTINGS_NAME, "Twisty Narwhal") == ("Twisty Narwhal", "0.2mm layer, 2 walls, 15% infill")
    assert pn.display("1_0.15mm layer, 1 walls, 19% infill.gcode.3mf") == (
        "Unnamed model", "0.15mm layer, 1 walls, 19% infill")


# ------------------------------------------------------------------------------------------------ the recorder
class FakeFetch:
    def __init__(self, titles=None, exc=None):
        self.titles, self.exc, self.calls = list(titles or []), exc, 0

    async def __call__(self, pid, dest):
        self.calls += 1
        if self.exc:
            raise self.exc
        return a_3mf(dest, self.titles.pop(0))


def rec_with(isolated_dirs, lg, fetch):
    from test_recorder import make_store
    store, _ = make_store(isolated_dirs, 1, 10 ** 12)
    sim = Sim()
    sim.p["cameras"] = [{"id": "cam", "name": "c", "live_url": "", "snapshot_url": ""}]

    async def snap(cid):
        return b""
    return sim, Recorder(store, sim.sources, snap, clock=lambda: sim.t, ledger=lg, job_file=fetch), store


async def settle(rec):
    for t in list(rec._title_tasks.values()):
        await t


async def run_print(sim, rec, file, printer_job=None):
    sim.p.update(state="printing", job={"file": file, "layer": 3})
    await rec.tick()
    await settle(rec)
    return rec._tracks["sv08-max"].job_id


async def test_the_real_title_is_read_once_and_shown_on_the_print_row(isolated_dirs, lg):
    """MUTANT: delete the `self._title_followup(...)` call in `_tick_printer`."""
    fetch = FakeFetch(["Twisty Narwhal Bun Buns"])
    sim, rec, store = rec_with(isolated_dirs, lg, fetch)
    try:
        await run_print(sim, rec, SETTINGS_NAME)
        await rec.tick(); await settle(rec)
        assert fetch.calls == 1                                       # once per recording, not every tick
        [row] = store.list_prints("sv08-max")
        assert row["display_name"] == "Twisty Narwhal Bun Buns"
        assert row["display_detail"] == "0.2mm layer, 2 walls, 15% infill"
        assert rec.job_title("sv08-max") == "Twisty Narwhal Bun Buns"   # and the live job uses the same title
    finally:
        store.close()


async def test_a_file_name_the_customer_chose_is_never_fetched(isolated_dirs, lg):
    """MUTANT: remove the `looks_like_settings` guard in `_title_followup`."""
    fetch = FakeFetch(["Never Used"])
    sim, rec, store = rec_with(isolated_dirs, lg, fetch)
    try:
        await run_print(sim, rec, "Macaroon_fidget-U1-9up.gcode.3mf")
        assert fetch.calls == 0
        assert store.list_prints("sv08-max")[0]["display_name"] == "Macaroon fidget-U1-9up"
    finally:
        store.close()


async def test_two_prints_with_the_same_settings_file_name_keep_separate_titles(isolated_dirs, lg):
    """Eleven different MakerWorld prints share one file name. MUTANT: key the title by file name instead of recording."""
    fetch = FakeFetch(["Narwhal", "Dragon"])
    sim, rec, store = rec_with(isolated_dirs, lg, fetch)
    try:
        await run_print(sim, rec, SETTINGS_NAME)
        sim.t += 600; sim.p.update(state="complete"); await rec.tick()
        sim.t += 600; sim.p.update(state="idle", job=None); await rec.tick()
        sim.t += 600
        await run_print(sim, rec, SETTINGS_NAME)
        names = sorted(r["display_name"] for r in store.list_prints("sv08-max"))
        assert names == ["Dragon", "Narwhal"] and fetch.calls == 2
    finally:
        store.close()


async def test_a_fetch_that_raises_leaves_unnamed_model_and_is_not_retried_for_ever(isolated_dirs, lg, monkeypatch):
    """MUTANT: let the exception out of `_fetch_title`, or drop the `TITLE_MAX_TRIES` check."""
    monkeypatch.setattr(R, "TITLE_RETRY_GAP_S", 0.0)
    fetch = FakeFetch(exc=RuntimeError("ftp down"))
    sim, rec, store = rec_with(isolated_dirs, lg, fetch)
    try:
        await run_print(sim, rec, SETTINGS_NAME)
        for _ in range(10):
            sim.t += 5
            await rec.tick(); await settle(rec)
        assert fetch.calls == R.TITLE_MAX_TRIES
        row = store.list_prints("sv08-max")[0]
        assert row["display_name"] == "Unnamed model" and row["display_detail"]
    finally:
        store.close()


async def test_a_continuation_segment_finds_the_title_an_earlier_segment_read(isolated_dirs, lg):
    """A new recording of the SAME printer job (a blip, a restart) must not fetch again.
    MUTANT: make `title_of` look only at the recording's own row."""
    fetch = FakeFetch(["Twisty Narwhal", "WRONG"])
    sim, rec, store = rec_with(isolated_dirs, lg, fetch)
    try:
        first = await run_print(sim, rec, SETTINGS_NAME)
        store.stamp_jobs([first], "p:1", None)
        store.end_job(first, "unknown", R.datetime.fromtimestamp(sim.t, R.timezone.utc))
        second = store.start_job("sv08-max", "cam", SETTINGS_NAME, R.datetime.fromtimestamp(sim.t + 60, R.timezone.utc),
                                 printer_job_id="p:1")
        assert store.title_of(second) == "Twisty Narwhal"
        rows = store.list_prints("sv08-max")
        assert len(rows) == 1 and rows[0]["display_name"] == "Twisty Narwhal"
    finally:
        store.close()


async def test_the_scratch_download_is_deleted(isolated_dirs, lg):
    """MUTANT: remove the `shutil.rmtree(scratch)` in `_fetch_title`."""
    seen = []

    async def fetch(pid, dest):
        seen.append(dest)
        return a_3mf(dest, "Twisty")
    sim, rec, store = rec_with(isolated_dirs, lg, fetch)
    try:
        await run_print(sim, rec, SETTINGS_NAME)
        assert seen and not seen[0].exists()
    finally:
        store.close()


async def test_the_status_job_carries_the_display_fields(isolated_dirs, lg):
    """The printer screen's live job. MUTANT: delete the display block in `Manager.printer`."""
    from printerpilot_hub.manager import Manager
    from printerpilot_hub.credentials import MemoryStore
    from fakes import FakeDriver, ManagedFake
    mgr = Manager(MemoryStore(), driver_factory=lambda fam: ManagedFake)
    mgr.entries["sv08-max"] = {"id": "sv08-max", "name": "SV08", "colour": "#fff", "family": "moonraker",
                               "host": "x", "brand": "Sovol", "model": "SV08 Max", "shape": "corexy_enclosed"}
    class Printing(FakeDriver):
        async def status(self):
            p = await super().status()
            p["job"] = {"file": SETTINGS_NAME, "started_at": "2026-10-19T10:00:00Z", "progress": 0.5, "layer": 3,
                        "total_layers": 9, "eta_at": None, "eta_confidence": "low", "thumbnail_url": None,
                        "plastic_g": None, "tools_used": []}
            return p
    d = Printing("sv08-max", "printing")
    mgr.drivers["sv08-max"] = d
    mgr.connected.add("sv08-max")
    mgr.job_title = lambda pid: "Twisty Narwhal"
    p = await mgr.printer("sv08-max")
    assert p["job"]["display_name"] == "Twisty Narwhal"
    assert p["job"]["display_detail"] == "0.2mm layer, 2 walls, 15% infill"
    mgr.job_title = None
    assert (await mgr.printer("sv08-max"))["job"]["display_name"] == "Unnamed model"


async def test_a_bambus_job_file_gives_its_plate_picture_from_the_same_download(isolated_dirs, lg):
    """One download, title and picture. MUTANT: delete the `save_plate` call in `_fetch_title`."""
    calls = []

    async def fetch(pid, dest):
        calls.append(1)
        p = dest / "job.3mf"
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("3D/3dmodel.model", '<model><metadata name="Title">Twisty</metadata></model>')
            z.writestr("Metadata/plate_1.png", b"\x89PNG\r\n\x1a\nPLATE")
        return p
    sim, rec, store = rec_with(isolated_dirs, lg, fetch)
    sim.p["family"] = "bambu"
    try:
        jid = await run_print(sim, rec, "Dragon.gcode.3mf")       # a name he chose: fetched only for the PICTURE
        assert store.plate_picture([jid], "large").endswith(b"PLATE")
        sim.t += 500
        await rec.tick(); await settle(rec)                         # and never again for this print
        assert len(calls) == 1
    finally:
        store.close()


async def test_a_job_file_read_that_gave_neither_title_nor_picture_is_asked_again(isolated_dirs, lg):
    """The A1's "robot ams": the file was there but still being written, the read gave nothing, and the old code counted
    that as the LAST read, so the print never got its picture. MUTANT: put `got is not None` back as the `done`
    argument in `_fetch_title`."""
    calls = []

    async def fetch(pid, dest):
        calls.append(1)
        p = dest / "job.3mf"
        with zipfile.ZipFile(p, "w") as z:
            if len(calls) > 1:
                z.writestr("Metadata/plate_1.png", b"\x89PNG\r\n\x1a\nLATE")
            else:
                z.writestr("Metadata/other.txt", b"x")
        return p
    sim, rec, store = rec_with(isolated_dirs, lg, fetch)
    sim.p["family"] = "bambu"
    try:
        jid = await run_print(sim, rec, "robot_ams")
        assert store.plate_picture([jid], "large") is None
        sim.t += 500
        await rec.tick(); await settle(rec)
        assert len(calls) == 2 and store.plate_picture([jid], "large").endswith(b"LATE")
    finally:
        store.close()


# ------------------------------------------------------------------------- the title fallback chain
def a_full_3mf(dest: Path, meta: dict, plates: list[str] = (), name="full.3mf") -> Path:
    tags = "".join(f'<metadata name="{k}">{v}</metadata>' for k, v in meta.items())
    cfg = "<config>" + "".join(f'<plate><metadata key="plater_name" value="{n}"/></plate>' for n in plates) + "</config>"
    p = dest / name
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("3D/3dmodel.model", f"<model>{tags}</model>")
        z.writestr("Metadata/model_settings.config", cfg)
    return p


def test_title_beats_profile_title_beats_plate_name_beats_nothing():
    """MUTANT: reorder the keys in `choose_title`, or drop the plate-name step, or return a guess instead of None."""
    assert pn.choose_title({"Title": "Narwhal", "ProfileTitle": "Prof"}, ["Plate"]) == "Narwhal"
    assert pn.choose_title({"Title": "  ", "ProfileTitle": "Prof"}, ["Plate"]) == "Plate"
    assert pn.choose_title({"ProfileTitle": "Prof"}, []) is None      # a profile's name is not a model's
    assert pn.choose_title({}, ["Plate"]) == "Plate"
    assert pn.choose_title({}, []) is None and pn.choose_title(None) is None


def test_settings_words_are_never_a_title_and_two_plates_are_not_guessed():
    """MUTANT: remove the `looks_like_settings` test in `_usable`, or take the first plate name of several."""
    assert pn.choose_title({"Title": "0.2mm layer, 2 walls, 15% infill"}, []) is None
    assert pn.choose_title({"Title": "0.2mm layer, 2 walls, 15% infill", "ProfileTitle": "Real"}, ["Real Plate"]) == "Real Plate"
    assert pn.choose_title({}, ["A", "B"]) is None
    assert pn.choose_title({}, ["A", "A", ""]) == "A"
    assert pn.choose_title({"Title": "Unnamed model"}, []) is None


def test_read_title_reads_the_plate_name_only_from_a_whole_file(tmp_path):
    """The front-of-file read has no model_settings.config, and must never be treated as if it had one.
    MUTANT: read the plate name when `whole` is False."""
    p = a_full_3mf(tmp_path, {}, ["Bun Buns"])
    assert pn.read_title(p, whole=True) == "Bun Buns"
    assert pn.read_title(p, whole=False) is None
    assert pn.read_title(tmp_path / "missing.3mf", whole=True) is None


async def test_the_recorder_reads_the_title_not_the_profile_name_and_a_chosen_name_is_never_replaced(isolated_dirs, lg):
    """MUTANT: make `choose_title` accept ProfileTitle again (a slicer profile's name is not the model's)."""
    class Fetch:
        async def __call__(self, pid, dest):
            p = dest / "j.3mf"
            with zipfile.ZipFile(p, "w") as z:
                z.writestr("3D/3dmodel.model", '<model><metadata name="Title">Bun Buns</metadata>'
                           '<metadata name="ProfileTitle">AMS (2 Options)</metadata></model>')
            return p
    sim, rec, store = rec_with(isolated_dirs, lg, Fetch())
    try:
        await run_print(sim, rec, SETTINGS_NAME)
        assert store.list_prints("sv08-max")[0]["display_name"] == "Bun Buns"
    finally:
        store.close()
    assert pn.display("Macaroon_fidget-U1.gcode.3mf", "Bun Buns")[0] == "Macaroon fidget-U1"      # chosen name wins
    assert pn.display(SETTINGS_NAME, None)[0] == pn.UNNAMED
