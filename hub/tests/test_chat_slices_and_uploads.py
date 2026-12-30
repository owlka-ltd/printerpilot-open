"""The chat slices in the material asked for and puts the file on the printer itself.

What went wrong: `slice_model(filament="Generic TPU @BBL A1")` on a PLA project answered ok:true with PLA, twice; and there
was no way to upload without starting. MUTATION lines say what to break to see each test fail."""
import asyncio
import json
import zipfile
from types import SimpleNamespace

import pytest

from printerpilot_hub import paths, print_queue
from printerpilot_hub.chat import slice_tool, upload_tool
from printerpilot_hub.chat.tools import ChatToolContext
from printerpilot_hub.drivers.base import DriverError
from printerpilot_hub.print_queue import QueueError, QueueService, QueueStore
from printerpilot_hub.slicer.profiles import ResolvedPreset

FILS = {"Generic PLA @BBL A1": "PLA", "Generic TPU for AMS @BBL A1": "TPU", "Generic TPU @BBL A1": "TPU",
        "Generic TPU @System": "TPU", "Generic PETG @BBL A1": "PETG"}
PROCS = ["0.20mm Standard @BBL A1", "0.12mm Fine @BBL A1"]
A1 = {"id": "a1", "name": "Bambu A1", "family": "bambu", "model": "A1", "online": True}


def folder():
    r = paths.printerpilot_folder()
    r.mkdir(parents=True, exist_ok=True)
    return r


class Store:
    def resolve(self, vendor, kind, name):
        s = {"machine": {"nozzle_diameter": ["0.4"]}, "process": {}, "filament": {"filament_type": [FILS.get(name, "")]}}
        return ResolvedPreset(name=name, kind=kind, vendor=vendor, settings=s[kind], chain=[name])


class Slicer:
    """Stands for SlicerService. `makes` is the material the G-code comes out in; None = whatever preset was sent."""

    def __init__(self, tmp, makes=None):
        self.tmp, self.makes, self.bodies, self.jobs = tmp, makes, [], {}

    def profiles_for(self, printer):
        return Store()

    def presets_for(self, printer):
        def rows(names):
            return [{"vendor": "BBL", "name": n, "compatible": "yes"} for n in names]
        return {"machine": [{"vendor": "BBL", "name": "Bambu Lab A1 0.4 nozzle", "nozzle_diameter": ["0.4"],
                             "printer_variant": "0.4"}], "process": rows(PROCS), "filament": rows(FILS)}

    async def submit(self, body, printer=None, owned=None):
        self.bodies.append(body)
        g = self.tmp / "out.gcode"
        g.write_text(f"; HEADER\nG1 X1\n; filament_type = {self.makes or FILS[body['filament'][0]]}\n")
        res = SimpleNamespace(ok=True, gcode_path=str(g), to_dict=lambda: {"predicted_time_s": 60, "filament_g": 1})
        return SimpleNamespace(id="j", state="done", result=res, summary={}, warnings=[], limit_fixes=[], plan=None, message="")


def project(plates=1):
    """A P1S / Generic PLA project, as the bag was."""
    p = folder() / "bag.3mf"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("Metadata/project_settings.config", json.dumps({
            "printer_model": "Bambu Lab P1S", "printer_settings_id": "Bambu Lab P1S 0.4 nozzle", "nozzle_diameter": ["0.4"],
            "print_settings_id": "0.20mm Standard @BBL X1C", "filament_type": ["PLA"], "filament_colour": ["#FFFFFF"]}))
        z.writestr("Metadata/model_settings.config", "<config>" + "".join(
            f'<plate><metadata key="plater_id" value="{n}"/><model_instance></model_instance></plate>'
            for n in range(1, plates + 1)) + '<plate><metadata key="plater_id" value="9"/></plate></config>')
    return p


def run(slicer, **args):
    c = ChatToolContext(printers=SimpleNamespace(entries={"a1": A1}), executor=None, slicer=slicer)
    return asyncio.run(slice_tool.SLICE_MODEL.run(c, {"model": "bag.3mf", "printer_id": "a1", **args}))


@pytest.mark.parametrize("asked", ["Generic TPU @BBL A1", "Generic TPU", "generic tpu", "TPU"])
def test_the_filament_asked_for_is_the_one_sliced_whatever_the_file_was_made_for(tmp_path, asked):
    """MUTATION: look only among the file's own material first (the old `choose_filament` call) -> PLA, red."""
    project()
    s = Slicer(tmp_path)
    r = run(s, filament=asked)
    assert r.ok, r.message
    assert s.bodies[0]["filament"] == ["Generic TPU @BBL A1"] and "TPU" in r.message
    assert (folder() / "Sliced" / "bag - TPU - Bambu A1.gcode").is_file()


@pytest.mark.parametrize("args,near", [({"filament": "Generic Wood"}, "Generic Wood"), ({"process": "0.33mm Rapid"}, "0.33mm Rapid"),
                                       ({"filament": "ZIRO TPU 95A"}, "Generic TPU @BBL A1")])
def test_a_profile_that_does_not_exist_is_refused_and_nothing_is_sliced(tmp_path, args, near):
    """MUTATION: fall back to a default in `_choose_presets` instead of raising `_not_found`."""
    project()
    s = Slicer(tmp_path)
    r = run(s, **args)
    assert not r.ok and near in r.message and s.bodies == []


def test_the_quality_asked_for_is_used(tmp_path):
    project()
    s = Slicer(tmp_path)
    assert run(s, process="0.12mm fine").ok and s.bodies[0]["process"] == "0.12mm Fine @BBL A1"


def test_with_no_filament_asked_the_files_own_material_still_decides(tmp_path):
    project()
    s = Slicer(tmp_path)
    assert run(s).ok and s.bodies[0]["filament"] == ["Generic PLA @BBL A1"]


def test_a_file_that_came_out_in_another_material_is_not_kept(tmp_path):
    """MUTATION: drop the `made_for` comparison in `_finish`."""
    project()
    r = run(Slicer(tmp_path, makes="PLA"), filament="Generic TPU")
    assert not r.ok and "PLA" in r.message and "TPU" in r.message
    assert not (folder() / "Sliced").exists()


def test_a_project_with_two_plates_is_sliced_one_at_a_time(tmp_path):
    """MUTATION: drop the plates check -> the second plate vanishes without a word."""
    project(plates=2)
    s = Slicer(tmp_path)
    r = run(s, filament="TPU")
    assert not r.ok and "2 plates (1, 2)" in r.message and s.bodies == []
    assert not run(s, filament="TPU", plate=3).ok and s.bodies == []
    r = run(s, filament="TPU", plate=2)
    assert r.ok and s.bodies[0]["plate"] == {"plate": 2, "arrange": False}
    assert (folder() / "Sliced" / "bag - plate 2 - TPU - Bambu A1.gcode").is_file()


def test_the_material_is_the_one_the_model_prints_in_not_the_first_listed(tmp_path):
    """MUTATION: go back to `types[0]`, or send one filament for the four slots -> red."""
    from unittest.mock import patch
    s = Slicer(tmp_path)
    with zipfile.ZipFile(folder() / "four.3mf", "w") as z:
        z.writestr("Metadata/project_settings.config", json.dumps({
            "printer_model": "Bambu Lab P1S", "printer_settings_id": "Bambu Lab P1S 0.4 nozzle", "nozzle_diameter": ["0.4"],
            "print_settings_id": "0.20mm Standard @BBL X1C", "filament_type": ["PLA", "PLA", "TPU", "PLA"],
            "filament_colour": ["#111111"] * 4}))
    with patch.object(slice_tool.tower, "used_filaments", return_value={3}):
        r = run(s, model="four.3mf")
    sent = s.bodies[0]["filament"]
    assert len(sent) == 4 and len(set(sent)) == 1 and "TPU" in sent[0], (sent, r.message)


# ---- a plate of copies ------------------------------------------------------------------------------------------------
def test_a_plate_of_twenty_is_laid_out_sliced_and_kept(tmp_path, monkeypatch):
    """A plate of 20 on the SV08 Max. MUTATION: ignore `copies` -> one is sliced."""
    from test_adapt_copies import stick
    stick(folder() / "bag.3mf")
    real = Store.resolve

    def with_bed(self, vendor, kind, name):
        got = real(self, vendor, kind, name)
        if kind == "machine":
            got.settings["printable_area"] = ["0x0", "500x0", "500x500", "0x500"]
        return got
    monkeypatch.setattr(Store, "resolve", with_bed)
    s = Slicer(tmp_path)
    r = run(s, copies=20)
    assert r.ok, r.message
    sent = s.bodies[0]["model_path"]
    with zipfile.ZipFile(sent) as z:
        assert z.read("3D/3dmodel.model").decode().count("<item ") == 20
    assert "20 copies" in r.message and "cannot reach the next" in r.message
    assert (folder() / "Sliced" / "bag x20 - Bambu A1.gcode").is_file()
    # filling the plate, and refusals in words with nothing sliced
    assert "Filled the plate" in run(s, fill_plate=True).message
    n = len(s.bodies)
    for bad in (0, "20", True, 401, 300):
        assert not run(s, copies=bad).ok
    assert len(s.bodies) == n


# ---- the upload ---------------------------------------------------------------------------------------------------
class Printer:
    """A printer that stores files. `keeps` is how much of a file survives the trip; `wraps` adds the project wrapper."""

    def __init__(self, keeps=1.0, wraps=0, slow=None, error=None):
        self.files, self.keeps, self.wraps, self.slow, self.error, self.sends = {}, keeps, wraps, slow, error, 0

    def can_upload(self):
        return True

    can_list_files = can_upload

    async def uploaded_files(self):
        return [{"name": n, "size": s} for n, s in self.files.items()]

    async def upload_gcode(self, local, name, progress=None):
        self.sends += 1
        if self.slow:
            await self.slow.wait()
        if self.error:
            raise self.error
        size = local.stat().st_size + self.wraps
        progress(size, size)
        name = name.replace(".gcode", ".gcode.3mf") if self.wraps else name
        self.files[name] = int(size * self.keeps)
        return name


class NoStart:
    def __getattr__(self, name):
        raise AssertionError(f"an upload reached the executor ({name})")


def service(drv, tmp_path, *, bed=55, online=True, kill=False, family="bambu"):
    async def printers():
        return [{**A1, "online": online, "family": family}]
    svc = QueueService(QueueStore(tmp_path / "q.json", tmp_path / "files"),
                       SimpleNamespace(printers=printers, get_driver=lambda pid: drv), NoStart(), kill_switch=lambda: kill)
    f = folder() / "bag.gcode"
    f.write_text(f"M190 S{bed}\nM140 S{bed}\nG1 X1 Y1 E1\n")
    return svc, f


@pytest.fixture(autouse=True)
def _no_preflight(monkeypatch):
    async def fine(*_a, **_k):
        return SimpleNamespace(blocked=False, stops=[], looks=[])
    monkeypatch.setattr(print_queue.preflight, "run", fine)


def put(svc, **args):
    c = ChatToolContext(printers=SimpleNamespace(entries={"a1": A1}), executor=NoStart(), sender=lambda: svc)
    return upload_tool.PUT_FILE_ON_PRINTER.run(c, {"file": "bag.gcode", "printer_id": "a1", **args})


async def test_a_file_is_stored_confirmed_and_never_started(tmp_path):
    """The executor (the only way to start) raises if touched."""
    d = Printer(wraps=100)
    svc, f = service(d, tmp_path)
    r = await put(svc)
    assert r.ok and r.data["arrived"] and "Nothing was started" in r.message
    assert d.files == {"bag.gcode.3mf": f.stat().st_size + 100}
    r = await put(svc)                     # MUTATION: drop `before` -> a second copy is sent, red
    assert r.ok and "already" in r.message and d.sends == 1


async def test_a_short_copy_is_never_called_arrived(tmp_path):
    """The A1 once kept 29.6 of 36.6 MB. MUTATION: drop the size comparison after the upload."""
    r = await put(service(Printer(keeps=0.8), tmp_path)[0])
    assert not r.ok and "full size" in r.message


async def test_a_cold_bed_file_and_an_unreachable_printer_get_nothing(tmp_path):
    """MUTATION: drop the `cold_bed` call in `_put_on_printer`."""
    for kw in ({"bed": 45}, {"online": False}, {"kill": True}):
        d = Printer()
        r = await put(service(d, tmp_path, **kw)[0])
        assert not r.ok and d.sends == 0, kw


async def test_the_printers_own_refusal_is_said_in_words(tmp_path):
    r = await put(service(Printer(error=DriverError("the card is full", "Free some space.")), tmp_path)[0])
    assert not r.ok and "the card is full" in r.message and "Nothing was started" in r.message


async def test_a_long_send_carries_on_and_is_not_sent_twice(tmp_path, monkeypatch):
    monkeypatch.setattr(upload_tool, "WAIT_S", 0.01)
    gate = asyncio.Event()
    d = Printer(slow=gate)
    svc, _f = service(d, tmp_path)
    r = await put(svc)
    assert r.ok and r.data["arrived"] is False and "still being sent" in r.message
    gate.set()
    monkeypatch.setattr(upload_tool, "WAIT_S", 5)
    r = await put(svc)
    assert r.ok and r.data["arrived"] and d.sends == 1


async def test_a_send_that_ended_unasked_is_checked_again_not_replayed(tmp_path, monkeypatch):
    """MUTATION: hand back a finished task's old result -> "it is on the A1" after it was deleted there, red."""
    d = Printer(wraps=100)
    svc, f = service(d, tmp_path)
    assert await svc.put_on_printer("a1", f, wait_s=0) is None
    await svc.wait_idle()
    assert d.sends == 1
    r = await put(svc)
    assert r.ok and "already" in r.message and d.sends == 1
    assert await svc.put_on_printer("a1", f, wait_s=0) is None
    await svc.wait_idle()
    d.files.clear()
    r = await put(svc)
    assert r.ok and d.sends == 2 and d.files, "it was gone, so it was sent again"


async def test_a_busy_printer_that_will_not_list_is_asked_again_and_never_sent_two_copies(tmp_path, monkeypatch):
    """MUTATION: remember the send only after the proof -> the retry sends "(2)", red."""
    monkeypatch.setattr(print_queue, "LIST_AGAIN_S", 0)
    d = Printer(wraps=100)
    svc, _f = service(d, tmp_path)
    real, refuse = d.uploaded_files, [0]

    async def listing():
        if d.sends and refuse[0]:
            refuse[0] -= 1
            raise DriverError("it refused the sign-in", "Wait a minute.")
        return await real()
    d.uploaded_files = listing
    refuse[0] = print_queue.LIST_TRIES
    r = await put(svc)
    assert not r.ok and "was sent" in r.message and "cannot say it arrived" in r.message and "could not be put" not in r.message
    r = await put(svc)
    assert r.ok and "already" in r.message and d.sends == 1
    d.files.clear()
    d.sends = 0
    refuse[0] = 1
    r = await put(svc)
    assert r.ok and r.data["arrived"], "one refusal straight after the send is only waited out"


async def test_a_bambu_refusing_the_sign_in_is_a_refusal_in_words(monkeypatch):
    """MUTATION: drop FTPError from `BambuDriver.list_files` -> a raw ftplib error, which nothing retries, red."""
    from ftplib import error_perm, error_temp

    from printerpilot_hub.drivers.bambu import BambuDriver
    for err in (error_perm("530 Login incorrect."), error_temp("421 Too many connections.")):
        d = BambuDriver.__new__(BambuDriver)

        def refuse(err=err):
            raise err
        monkeypatch.setattr(d, "_ftp", refuse, raising=False)
        with pytest.raises(DriverError):
            await d.list_files()


async def test_an_empty_list_straight_after_a_send_is_asked_again(tmp_path, monkeypatch):
    """MUTATION: accept the first list whatever is in it -> "do not print it" about a good file, red."""
    monkeypatch.setattr(print_queue, "LIST_AGAIN_S", 0)
    d = Printer()
    svc, _f = service(d, tmp_path)
    real, blanks = d.uploaded_files, [2]

    async def listing():
        if d.sends and blanks[0]:
            blanks[0] -= 1
            return []
        return await real()
    d.uploaded_files = listing
    r = await put(svc)
    assert r.ok and r.data["arrived"] and d.sends == 1


async def test_a_file_made_for_another_printer_is_said(tmp_path, monkeypatch):
    """MUTATION: use only `report.blocked` -> a clean arrival is claimed, red."""
    async def look(*_a, **_k):
        f = SimpleNamespace(sentence="This file was prepared for the SV08 Max.", fix="Slice it for this printer.")
        return SimpleNamespace(blocked=False, stops=[], looks=[f])
    monkeypatch.setattr(print_queue.preflight, "run", look)
    r = await put(service(Printer(), tmp_path)[0])
    assert r.ok and "prepared for the SV08 Max" in r.message


@pytest.mark.parametrize("want, gets", [("Elegoo PLA+", "Elegoo PLA+ @System"), ("Elegoo PLA", "Elegoo PLA @System"),
                                        ("Generic PLA+", None)])
def test_a_plus_filament_is_not_the_plain_one(want, gets):
    """MUTATION: strip "+" in `_plain` -> red."""
    from printerpilot_hub.chat.slice_tool import _named
    rows = [{"name": n, "compatible": "yes"} for n in ("Generic PLA @BBL A1", "Elegoo PLA @System", "Elegoo PLA+ @System")]
    assert _named(rows, want) == gets


async def test_only_sliced_files_in_the_folder_can_be_sent(tmp_path):
    d = Printer()
    svc, _f = service(d, tmp_path)
    (folder() / "m.stl").write_text("solid")
    (tmp_path / "x.gcode").write_text("G1")
    for bad in ("m.stl", str(tmp_path / "x.gcode"), "../x.gcode", "none.gcode"):
        assert not (await put(svc, file=bad)).ok, bad
    assert d.sends == 0


async def test_a_bambu_project_is_not_sent_to_another_make(tmp_path):
    svc, _f = service(Printer(), tmp_path, family="moonraker")
    p = folder() / "b.gcode.3mf"
    p.write_bytes(b"PK")
    with pytest.raises(QueueError):
        await svc.put_on_printer("a1", p)


async def test_raising_a_cold_presets_bed_is_not_failed_by_its_own_before_slice(tmp_path, monkeypatch):
    """A real TPU bag: the TPU preset's bed is 45 C, the slice raised it to 50, and the before-and-after
    comparison slice (at 45) failed the whole job. The real slice still meets the floor by itself.
    MUTATION: drop the `bed_too_cold` branch in `SlicerService._run` -> failed, red."""
    from slicer_helpers import make_cube, make_profiles
    from printerpilot_hub.slicer import runner
    from printerpilot_hub.slicer.profiles import ProfileStore
    from printerpilot_hub.slicer.service import Job, SlicerService
    store = ProfileStore(make_profiles(tmp_path / "profiles"))
    svc = SlicerService()

    def result(ok):
        err = None if ok else runner.SliceError("bed_too_cold", "This slice heats the bed to only 45°C.")
        return runner.SliceResult(ok=ok, error=err)

    async def run(cold_after):
        async def fake(what, machine, process, fils, ov, plate, **kw):
            return result(ov.get("hot_plate_temp") == "50" and not cold_after)
        monkeypatch.setattr(svc, "_slice", fake)
        job = Job(id="x", created=0, summary={})
        await svc._run(job, make_cube(tmp_path / "c.stl"), store.resolve("Acme", "machine", "Acme A1 (0.4 nozzle)"),
                       store.resolve("Acme", "process", "0.20 Standard @A1"), [store.resolve("Acme", "filament", "Acme PLA")],
                       {"hot_plate_temp": "50"}, [], set(), {}, True)
        return job
    job = await run(cold_after=False)
    assert job.state == "done" and job.baseline is None and any("under 50" in w for w in job.warnings), job.message
    job = await run(cold_after=True)
    assert job.state == "failed" and "45" in job.message
