"""Latency. Measured on the live hub before the fix, Busy Gecko 3.0 (41 MB):

* inspect ("Checking what this was prepared for...") 47-75 s: the mesh was walked once plus once PER PRINTER;
* fits ("Counting how many fit...") 15.8 s cold, 3.3 s warm: the packing re-ran on every request;
* while either ran, a trivial GET went from ~20 ms to a p90 of 0.84 s and a max of 2.7 s, because the parse held the
  interpreter lock inside the hub, so every other screen stalled too.

These pin the fixes: each measurement is worked out once per file version and kept on disk (it survives a restart);
a big file is measured in a CHILD PROCESS; every model in the folder is measured when it arrives; a fits answer is
kept per exact question; and the printers are asked in parallel. Each test says what reverting it would break."""
import asyncio
import os
import time
from pathlib import Path

import pytest

from printerpilot_hub import fits_cache, measured
from printerpilot_hub.adapt import copies as C
from printerpilot_hub.adapt import fits as F
from printerpilot_hub.adapt import layout, source
from adapt_helpers import make_3mf


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    measured._mem.clear()
    fits_cache._mem.clear()
    for k in measured.measure_counts:
        measured.measure_counts[k] = 0
    fits_cache.computed["n"] = 0
    yield
    measured._mem.clear()
    fits_cache._mem.clear()


def _restart():
    """What a hub restart does to these caches: memory gone, disk kept."""
    measured._mem.clear()
    fits_cache._mem.clear()


# ---------------------------------------------------------------------------------------------- measured once per version
def test_the_extents_are_worked_out_once_and_survive_a_restart(tmp_path):
    """REVERT (read_extents walking the file every call): the count is 4, not 1."""
    p = make_3mf(tmp_path / "m.3mf", size=(20, 30, 40))
    want = source.measure_extents(p)
    for _ in range(3):
        assert source.read_extents(p) == want
    _restart()
    assert source.read_extents(p) == want                       # from disk
    assert measured.measure_counts["extents"] == 1


def test_an_edited_file_is_measured_again(tmp_path):
    """A stale size must never be served for a changed file: the key is path + size + mtime."""
    p = make_3mf(tmp_path / "m.3mf", size=(20, 30, 40))
    assert source.read_extents(p).tallest_mm == 40
    make_3mf(p, size=(20, 30, 55))
    os.utime(p, ns=(time.time_ns(), time.time_ns() + 1_000_000_000))
    assert source.read_extents(p).tallest_mm == 55
    assert measured.measure_counts["extents"] == 2


def test_the_footprints_are_worked_out_once_and_survive_a_restart(tmp_path):
    """REVERT (object_footprints walking the file every call): the count is 3."""
    p = make_3mf(tmp_path / "m.3mf")
    want = layout.measure_footprints(p)
    assert layout.object_footprints(p) == want
    assert layout.object_footprints(p) == want
    _restart()
    assert layout.object_footprints(p) == want
    assert measured.measure_counts["footprints"] == 1


def test_an_unmeasurable_file_is_remembered_as_unmeasurable(tmp_path):
    bad = tmp_path / "bad.3mf"
    bad.write_bytes(b"not a zip")
    assert source.read_extents(bad) is None
    _restart()
    assert source.read_extents(bad) is None
    assert measured.measure_counts["extents"] == 1


def test_a_big_file_is_measured_in_a_child_process_not_in_the_hub(tmp_path, monkeypatch):
    """The stall fix. With the in-process measuring function broken, the answer must still arrive (from the child).
    REVERT (measuring in-process): this raises."""
    p = make_3mf(tmp_path / "m.3mf", size=(20, 30, 40))
    want = source.measure_extents(p)
    monkeypatch.setattr(measured, "CHILD_MIN_BYTES", 0)

    def not_here(_p):
        raise AssertionError("measured inside the hub's process")
    monkeypatch.setitem(measured.KINDS, "extents", (not_here, *measured.KINDS["extents"][1:]))
    assert source.read_extents(p) == want
    assert measured.on_disk("extents", p)


def test_if_the_child_cannot_run_the_file_is_still_measured(tmp_path, monkeypatch):
    """Slower, never wrong."""
    p = make_3mf(tmp_path / "m.3mf", size=(20, 30, 40))
    monkeypatch.setattr(measured, "CHILD_MIN_BYTES", 0)
    monkeypatch.setattr(measured.sys, "executable", str(tmp_path / "no-such-python"))
    assert source.read_extents(p) == source.measure_extents(p)


# ---------------------------------------------------------------------------------------------- measured on arrival
async def test_a_model_that_lands_in_the_folder_is_measured_before_anyone_asks(tmp_path, monkeypatch):
    """REVERT (no arrival pass): nothing is on disk and the first open pays the full read."""
    folder = tmp_path / "PrinterPilot"
    (folder / "sub").mkdir(parents=True)
    a = make_3mf(folder / "a.3mf")
    b = make_3mf(folder / "sub" / "b.3mf", size=(10, 10, 10))
    (folder / "notes.txt").write_text("not a model")
    attempted: set = set()
    assert await measured.prewarm_once(folder, attempted) == 2
    for p in (a, b):
        assert measured.on_disk("extents", p) and measured.on_disk("footprints", p)
    assert await measured.prewarm_once(folder, attempted) == 0       # nothing left to do
    counted = dict(measured.measure_counts)
    assert source.read_extents(a) == source.measure_extents(a)      # the first open is a lookup
    assert measured.measure_counts == counted


async def test_the_arrival_pass_hands_every_model_to_the_per_printer_pass_only_when_something_changed(tmp_path, monkeypatch):
    """The per-printer pass asks each printer for its nozzle, so it must not run every few seconds for nothing."""
    folder = tmp_path / "PrinterPilot"
    folder.mkdir()
    make_3mf(folder / "a.3mf")
    seen: list[list[Path]] = []

    async def after(paths):
        seen.append(paths)
    task = asyncio.create_task(measured.prewarm_loop(lambda: folder, every_s=0.05, first_delay_s=0, after=after))
    try:
        for _ in range(200):
            await asyncio.sleep(0.05)
            if seen:
                break
        await asyncio.sleep(0.3)
        assert len(seen) == 1 and [p.name for p in seen[0]] == ["a.3mf"]
        make_3mf(folder / "b.3mf")
        for _ in range(200):
            await asyncio.sleep(0.05)
            if len(seen) == 2:
                break
        assert sorted(p.name for p in seen[1]) == ["a.3mf", "b.3mf"]
    finally:
        task.cancel()


# ---------------------------------------------------------------------------------------------- fits, kept per question
def _targets():
    return [F.Target("max", "SV08 Max", C.bed_from_size(500, 500, "the SV08 Max")),
            F.Target("a1", "Bambu A1", C.bed_from_size(256, 256, "the A1"))]


def test_a_fits_answer_is_worked_out_once_per_question_and_survives_a_restart(tmp_path):
    """REVERT (the route calling fits.answer directly): the packing re-runs on every open."""
    p = make_3mf(tmp_path / "m.3mf")
    want = F.answer(p, _targets())
    assert fits_cache.answer(p, _targets(), child=False) == want
    assert fits_cache.answer(p, _targets(), child=False) == want
    _restart()
    assert fits_cache.answer(p, _targets(), child=False) == want
    assert fits_cache.computed["n"] == 1


def test_a_different_question_is_never_answered_from_another(tmp_path):
    p = make_3mf(tmp_path / "m.3mf")
    a = fits_cache.answer(p, _targets(), child=False)
    b = fits_cache.answer(p, _targets(), gap_mm=20, child=False)
    c = fits_cache.answer(p, _targets()[:1], child=False)
    d = fits_cache.answer(p, [F.Target("max", "SV08 Max", C.bed_from_size(300, 300, "the SV08 Max"))], child=False)
    assert fits_cache.computed["n"] == 4
    assert b == F.answer(p, _targets(), gap_mm=20) and c == F.answer(p, _targets()[:1])
    assert a["printers"][0]["fits"] != d["printers"][0]["fits"]


def test_a_fits_answer_worked_out_in_the_child_is_the_same_answer(tmp_path):
    p = make_3mf(tmp_path / "m.3mf")
    assert fits_cache.answer(p, _targets(), child=True) == F.answer(p, _targets())


def test_a_refusal_is_kept_and_raised_again_identically(tmp_path, monkeypatch):
    p = make_3mf(tmp_path / "m.3mf")
    monkeypatch.setattr(layout, "measure_footprints", lambda _p: ([[(0, 0), (10, 0), (10, 10)]], 3))
    for _ in range(2):
        with pytest.raises(C.CopiesError) as e:
            fits_cache.answer(p, _targets(), child=False)
        assert "3 build plates" in e.value.reason
    assert fits_cache.computed["n"] == 1


# ---------------------------------------------------------------------------------------------- printers asked in parallel
async def test_every_printer_is_asked_at_once_for_inspect(monkeypatch):
    """REVERT (one printer after another): three 0.4 s nozzle answers take 1.2 s, not 0.4 s."""
    from printerpilot_hub import server

    class Drv:
        async def nozzles(self):
            await asyncio.sleep(0.4)
            return [0.4]

    class Manager:
        entries = {pid: {"name": pid} for pid in ("one", "two", "three")}

        async def printer(self, pid):
            return {"online": True, "materials": []}

        def get_driver(self, pid):
            return Drv()

    class Ctx:
        manager = Manager()
    t = time.monotonic()
    got = await server._targets(Ctx())
    assert time.monotonic() - t < 0.9
    assert [g.id for g in got] == ["one", "two", "three"] and all(g.nozzles == [0.4] for g in got)


def test_a_hub_update_that_changes_the_measuring_code_never_serves_the_old_answers(tmp_path, monkeypatch):
    """REVERT (the code fingerprint left out of the keys): the old answers are served after the update."""
    p = make_3mf(tmp_path / "m.3mf")
    source.read_extents(p)
    fits_cache.answer(p, _targets(), child=False)
    assert measured.measure_counts["extents"] == 1 and fits_cache.computed["n"] == 1
    _restart()
    monkeypatch.setattr(measured, "_fingerprints", {k: "a-newer-hub" for k in measured._fingerprints})
    source.read_extents(p)
    fits_cache.answer(p, _targets(), child=False)
    assert measured.measure_counts["extents"] == 2 and fits_cache.computed["n"] == 2
