"""Does a site model fit HIS printers? The file measure (Printables), the height check, the MakerWorld source-bed
bound, the fit cache and the fits carried on cards. No network: fake transports, generated STL boxes.

Each test names the MUTATION that must turn it red.
"""
import json
import struct
from pathlib import Path

import pytest

from printerpilot_hub.adapt import copies as copies_mod
from printerpilot_hub.sites import fit as fitmod
from printerpilot_hub.sites import makerworld as mw
from printerpilot_hub.sites import service as service_mod

from test_sites_service import Chrome, Net, load, world  # noqa: F401  (the fixture and fakes are shared)


def box_stl(w: float, d: float, h: float) -> bytes:
    """A closed binary STL box w x d x h mm standing on z = 0."""
    v = [(x, y, z) for x in (0, w) for y in (0, d) for z in (0, h)]
    faces = [(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1), (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4),
             (1, 5, 7), (1, 7, 3)]
    out = bytearray(b"\0" * 80) + struct.pack("<I", len(faces))
    for a, b, c in faces:
        out += struct.pack("<3f", 0, 0, 0)
        for i in (a, b, c):
            out += struct.pack("<3f", *v[i])
        out += b"\0\0"
    return bytes(out)


def target(pid, name, w, d, h):
    return {"printer_id": pid, "name": name, "bed": copies_mod.bed_from_size(w, d, name) if w else None, "height_mm": h}


SV08 = target("sv08-max", "SV08 Max", 500, 500, 500)
U1 = target("snapmaker-u1", "Snapmaker U1", 270, 270, 270)
A1 = target("bambu-a1", "Bambu A1", 256, 256, 256)


# ---------------------------------------------------------------------------------------------- measuring a file
def test_a_small_model_fits_every_printer_with_copies(tmp_path):
    p = tmp_path / "cube.stl"
    p.write_bytes(box_stl(20, 20, 20))
    rows = fitmod.file_rows(p, [SV08, U1, A1])
    assert [r["verdict"] for r in rows] == ["fits", "fits", "fits"]
    assert rows[0]["copies"] > rows[2]["copies"] > 1
    assert "20 mm tall against 500 mm" in rows[0]["basis"]
    assert fitmod.headline(rows) == "Fits your SV08 Max · Snapmaker U1 · Bambu A1"


def test_too_wide_for_one_printer_is_too_big_there(tmp_path):
    p = tmp_path / "wide.stl"
    p.write_bytes(box_stl(300, 300, 10))
    rows = {r["printer_id"]: r for r in fitmod.file_rows(p, [SV08, A1])}
    assert rows["sv08-max"]["verdict"] == "fits" and rows["bambu-a1"]["verdict"] == "too_big"
    assert rows["bambu-a1"]["copies"] == 0 and "Not even one fits" in rows["bambu-a1"]["basis"]
    assert fitmod.headline(list(rows.values())) == "Fits your SV08 Max; too big for your Bambu A1"


def test_too_tall_is_too_big_even_when_the_footprint_fits(tmp_path):
    """MUTATION: drop the height check (footprint only) -> red."""
    p = tmp_path / "tall.stl"
    p.write_bytes(box_stl(20, 20, 300))
    rows = {r["printer_id"]: r for r in fitmod.file_rows(p, [SV08, A1])}
    assert rows["sv08-max"]["verdict"] == "fits"
    assert rows["bambu-a1"]["verdict"] == "too_big" and "300 mm tall" in rows["bambu-a1"]["basis"]


def test_an_unknown_printer_height_is_said_never_claimed_as_fits(tmp_path):
    """MUTATION: treat an unknown printable height as "fits" -> red."""
    p = tmp_path / "cube.stl"
    p.write_bytes(box_stl(20, 20, 20))
    rows = fitmod.file_rows(p, [target("x", "Mystery", 250, 250, None), target("y", "No bed", 0, 0, None)])
    assert rows[0]["verdict"] == "unknown" and rows[0]["copies"] > 1 and "does not know how tall" in rows[0]["basis"]
    assert rows[1]["verdict"] == "unknown" and rows[1]["copies"] is None
    assert fitmod.headline(rows) == "PrinterPilot could not tell whether this fits your printers."


def test_an_unreadable_file_is_unknown_with_the_readers_reason(tmp_path):
    p = tmp_path / "junk.stl"
    p.write_bytes(b"not an stl at all")
    rows = fitmod.file_rows(p, [A1])
    assert rows[0]["verdict"] == "unknown" and rows[0]["basis"]


# ---------------------------------------------------------------------------------------------- MakerWorld bound
def test_makerworld_profile_bed_bound_fits_bigger_beds_and_never_says_too_big():
    """MUTATION: compare only X/Y (ignore Z), or turn "bigger source bed" into too_big -> red."""
    page = {"profiles": [{"id": "1", "printer": "P1S"}]}
    mini = target("mini", "A1 mini", 180, 180, 180)
    short = target("short", "Short", 300, 300, 200)
    rows = {r["printer_id"]: r for r in fitmod.makerworld_rows(page, [SV08, U1, A1, mini, short])}
    assert rows["sv08-max"]["verdict"] == "fits"
    assert rows["sv08-max"]["basis"] == "Made for a 256 x 256 mm bed, no bigger than your SV08 Max's."
    assert rows["snapmaker-u1"]["verdict"] == "fits" and rows["bambu-a1"]["verdict"] == "fits"
    assert rows["mini"]["verdict"] == "unknown" and rows["short"]["verdict"] == "unknown"     # Z 256 > 200
    assert all(r["verdict"] != "too_big" for r in rows.values())
    assert fitmod.profile_fits({"printer": "A1 mini"}, [mini]) == ["mini"]
    assert fitmod.profile_fits({"printer": "Anycubic Kobra 2"}, [SV08]) == []                 # no size known
    assert fitmod.profile_fits({"printer": "P1S"}, [target("h", "No height", 500, 500, None)]) == []


def test_makerworld_page_profiles_carry_fits_for_his_printers():
    page = mw.model_page(load("makerworld_design_148368.json"))
    assert fitmod.profile_fits(page["profiles"][0], [SV08, U1, A1]) == ["sv08-max", "snapmaker-u1", "bambu-a1"]


# ---------------------------------------------------------------------------------------------- the service
@pytest.fixture
def fitworld(world):
    svc, net, clock, sleeps, c = world

    async def beds():
        return [SV08, U1, A1]
    svc._beds_src = beds
    net.file_bytes = box_stl(30, 30, 40)
    return svc, net


async def test_printables_fits_downloads_the_primary_file_once_and_caches_the_answer(fitworld, monkeypatch):
    """MUTATION: drop the result cache (a second measure) or the file cache (a second download) -> red."""
    svc, net = fitworld
    measured = []
    real = fitmod.file_rows
    monkeypatch.setattr(fitmod, "file_rows", lambda path, targets: measured.append(path) or real(path, targets))
    ans = await svc.fits("printables", "2435")
    assert ans["headline"] == "Fits your SV08 Max · Snapmaker U1 · Bambu A1"
    assert ans["source"]["file_id"] == "stl:49068"                     # the largest STL
    assert [r["verdict"] for r in ans["printers"]] == ["fits"] * 3
    assert sum(x.startswith("download:https://files.printables.com/") for x in net.calls) == 1
    again = await svc.fits("printables", "2435")
    assert again == ans and sum(x.startswith("download:") for x in net.calls) == 1
    assert len(measured) == 1                                           # the answer came from the result cache
    svc._fits_path.unlink()                                             # result cache gone: the FILE cache still holds
    await svc.fits("printables", "2435")
    assert sum(x.startswith("download:") for x in net.calls) == 1


async def test_cards_carry_fits_only_once_known(fitworld):
    """MUTATION: measure on a list call, or never attach the known answer -> red."""
    svc, net = fitworld
    before = await svc.models("printables", {"q": "planter"})
    assert all(c["fits"] is None for c in before["items"])
    await svc.fits("printables", "104815")
    after = await svc.models("printables", {"q": "planter"})
    hit = next(c for c in after["items"] if c["id"] == "104815")
    assert hit["fits"] == ["sv08-max", "snapmaker-u1", "bambu-a1"]
    assert sum(x.startswith("download:") for x in net.calls) == 1       # the listings downloaded nothing


async def test_a_model_file_over_60_mb_is_not_downloaded_to_measure(fitworld, monkeypatch):
    """MUTATION: drop the 60 MB measure cap -> red."""
    svc, net = fitworld
    monkeypatch.setattr(service_mod, "FIT_FILE_MAX_BYTES", 5 * 1024 * 1024)       # the Benchy STL is 11 MB
    ans = await svc.fits("printables", "2435")
    assert {r["verdict"] for r in ans["printers"]} == {"unknown"} and "MB" in ans["printers"][0]["basis"]
    assert not any(x.startswith("download:") for x in net.calls)


async def test_a_measure_link_off_printables_file_host_is_refused(fitworld):
    svc, net = fitworld
    net.download_link = "https://evil.example/x.stl"
    with pytest.raises(service_mod.SiteRefused) as e:
        await svc.fits("printables", "2435")
    assert e.value.status == 422 and not any(x.startswith("download:") for x in net.calls)


async def test_the_measured_file_cache_is_kept_small(fitworld, monkeypatch):
    """MUTATION: never prune -> red."""
    svc, net = fitworld
    monkeypatch.setattr(service_mod, "FIT_CACHE_FILES", 2)
    svc.files_dir.mkdir(parents=True, exist_ok=True)
    for i in range(4):
        (svc.files_dir / f"printables-old{i}.stl").write_bytes(b"x")
    await svc.fits("printables", "2435")
    names = sorted(p.name for p in svc.files_dir.iterdir())
    assert len(names) == 2 and "printables-stl49068.stl" in names


async def test_makerworld_fits_needs_no_download_and_marks_the_profiles(fitworld):
    svc, net = fitworld
    page = await svc.model("makerworld", "148368")
    assert page["profiles"][0]["matches"]["fits"] == ["sv08-max", "snapmaker-u1", "bambu-a1"]
    ans = await svc.fits("makerworld", "148368")
    assert ans["source"] == "profiles" and ans["headline"].startswith("Fits your SV08 Max")
    assert not any(x.startswith("download:") for x in net.calls)


# ---------------------------------------------------------------------------------------------- sized variants
def _two_sizes(svc, net, monkeypatch, extra=()):
    """A page with a 300 mm and a 200 mm pegboard STL; the net serves a box of the matching size for each file id."""
    real_model = svc.model

    async def model(site, mid):
        page = dict(await real_model(site, mid))
        page["files"] = [{"id": "big", "name": "pegboard-300.stl", "kind": "stl", "size": 3000},
                         {"id": "small", "name": "pegboard-200.stl", "kind": "stl", "size": 2000}, *extra]
        return page
    svc.model = model

    async def link(page, file_id, fallback):
        return f"https://files.printables.com/media/prints/2435/stls/{file_id}.stl"
    svc._printables_link = link
    real_dl = net.download

    async def download(url, dest, cap):
        net.file_bytes = box_stl(300, 300, 10) if "/big." in url else box_stl(200, 200, 10)
        return await real_dl(url, dest, cap)
    net.download = svc._download = download


async def test_a_too_big_default_file_names_the_smaller_one_that_fits(fitworld, monkeypatch):
    """MUTATION: drop the smaller-file measure (the `_smallest_readable` call in `fits`) -> the U1 reads a flat too big -> red."""
    svc, net = fitworld
    _two_sizes(svc, net, monkeypatch)
    ans = await svc.fits("printables", "2435")
    rows = {r["printer_id"]: r for r in ans["printers"]}
    assert ans["source"]["file_id"] == "stl:big" or ans["source"]["file_id"] == "big"
    assert rows["sv08-max"]["verdict"] == "fits" and "smaller" not in rows["sv08-max"]
    u1 = rows["snapmaker-u1"]
    assert u1["verdict"] == "too_big"                      # the default file is still the big one; nothing picks for him
    assert u1["smaller"]["name"] == "pegboard-200.stl" and u1["smaller"]["copies"] >= 1
    assert "largest of this model's 2 files" in u1["basis"] and "pegboard-200.stl, fits your Snapmaker U1" in u1["basis"]


async def test_a_too_big_file_that_is_the_only_file_is_not_dressed_up(fitworld):
    """MUTATION: add the variants sentence whatever the file count -> red."""
    svc, net = fitworld
    net.file_bytes = box_stl(300, 300, 10)
    ans = await svc.fits("printables", "2435")
    u1 = next(r for r in ans["printers"] if r["printer_id"] == "snapmaker-u1")
    assert u1["verdict"] == "too_big" and "smaller" not in u1 and "largest of" not in u1["basis"]


def test_note_variants_says_the_smallest_is_also_too_big_or_unread():
    """MUTATION: claim a smaller fit without checking its verdict -> red."""
    big = lambda: [{"printer_id": "u", "name": "U1", "verdict": "too_big", "copies": 0, "basis": "Not even one fits."}]
    rows = big()
    fitmod.note_variants(rows, measured="a.stl", files=3, small={"name": "b.stl", "rows": [
        {"printer_id": "u", "verdict": "too_big"}]})
    assert "smaller" not in rows[0] and "the smallest, b.stl, does not fit either" in rows[0]["basis"]
    rows = big()
    fitmod.note_variants(rows, measured="a.stl", files=3, small=None)
    assert "smaller" not in rows[0] and "no other file of the same kind" in rows[0]["basis"]


async def test_a_small_accessory_of_another_kind_is_not_called_a_smaller_version(fitworld, monkeypatch):
    """MUTATION: drop the same-kind filter in `_smallest_readable` -> the 3MF bolt is offered as 'a smaller one' -> red.
    Seen live (Printables 73926): the smallest file of a pegboard page was a bolt-and-nut 3MF."""
    svc, net = fitworld
    only_one_stl = [{"id": "bolt", "name": "BoltNut.3mf", "kind": "3mf", "size": 100}]
    _two_sizes(svc, net, monkeypatch, extra=only_one_stl)
    real = svc.model

    async def model(site, mid):
        page = dict(await real(site, mid))
        page["files"] = [f for f in page["files"] if f["id"] != "small"]      # the big STL and the bolt 3MF only
        return page
    svc.model = model
    real_measure = svc.measure_file

    async def measure_file(site, mid, *, file_id="", **kw):
        if file_id == "bolt":                       # a readable little part: it WOULD fit if it were offered
            p = svc.files_dir / "bolt.stl"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(box_stl(20, 20, 20))
            return {"path": str(p), "name": "BoltNut.3mf", "file_id": "bolt"}
        return await real_measure(site, mid, file_id=file_id, **kw)
    svc.measure_file = measure_file
    ans = await svc.fits("printables", "2435")
    u1 = next(r for r in ans["printers"] if r["printer_id"] == "snapmaker-u1")
    assert u1["verdict"] == "too_big" and "smaller" not in u1
    assert "BoltNut" not in u1["basis"] and "no other file of the same kind" in u1["basis"]
