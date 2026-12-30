"""READY TO PRINT. An agent queued a 4-colour Bambu H3C file ("Sample+Malta globes H3C 15h42m", a `.gcode.3mf`); on his
phone he could not find it, could not print it and could not choose a tray for each colour. The live hub said: no time, no
weight, ONE of its four colours, and no suggested tray for any of them. His rule.

These pin, each against its own MUTATION:
  A. the plan reads a Bambu project's own slice record: every used colour, with grams and a plain name, the time, the
     weight and the bed;
  B. every colour gets a suggested tray, one-to-one by nearest colour, and what is not loaded is said in words; the
     "a tray is a tool" rule is ONE switch read by both the picker and the start check;
  C. a file queued for one printer goes onto it in the background: never a cold-bed file, a same-name same-size copy is
     adopted rather than sent again, and a Start then skips ONLY the upload (the tray check and the bed floor still run);
  D. a job a printer is already printing is marked `printing_now` and not offered as Ready.

NOTHING HERE TOUCHES A PRINTER: fake drivers, and the real Bambu driver with its wire calls recorded.
"""
from __future__ import annotations

import asyncio
import hashlib
import zipfile
from pathlib import Path

import pytest

from printerpilot_hub import colour_names, print_queue, queue_plan
from printerpilot_hub.audit import AuditLog
from printerpilot_hub.drivers import bambu, bambu_mapping
from printerpilot_hub.print_queue import QueueService, QueueStore, job_stem, printing_now

from fakes import FakeDriver
from test_h3c_queue_start import GOLD, H3C, hub, petg_project, put  # noqa: F401 - `hub` is a fixture

# The globes file's own filament rows, copied from its Metadata/slice_info.config (live hub).
GLOBES_FILAMENTS = """
    <metadata key="prediction" value="56549"/>
    <metadata key="weight" value="353.15"/>
    <filament id="1" tray_info_idx="GFA00" type="PLA" color="#8BD5EE" used_m="79.52" used_g="240.99" group_id="3"/>
    <filament id="2" tray_info_idx="GFA00" type="PLA" color="#39FF14" used_m="21.40" used_g="64.86" group_id="2"/>
    <filament id="3" tray_info_idx="GFA00" type="PLA" color="#E72F1D" used_m="4.56" used_g="13.83" group_id="1"/>
    <filament id="4" tray_info_idx="GFA00" type="PLA" color="#F4C032" used_m="11.04" used_g="33.47" group_id="0"/>
"""
WARM = b"; HEADER\nM140 S60\nM190 S60\nG1 X1 Y1\nM140 S0\n"
COLD = b"; HEADER\nM140 S35\nM190 S35\nG1 X1 Y1\n"


def globes_project(dest: Path, gcode: bytes = WARM) -> Path:
    info = ('<?xml version="1.0" encoding="UTF-8"?>\n<config>\n  <plate>\n    <metadata key="index" value="1"/>\n'
            + GLOBES_FILAMENTS + "  </plate>\n</config>\n")
    with zipfile.ZipFile(dest, "w") as z:
        z.writestr("Metadata/slice_info.config", info)
        z.writestr("Metadata/plate_1.gcode", gcode)
        z.writestr("Metadata/plate_1.gcode.md5", hashlib.md5(gcode).hexdigest().upper())
    return dest


# ================================================================================================ A. the plan
def test_the_plan_reads_every_colour_grams_time_and_weight_from_a_bambu_project(tmp_path):
    """MUTATION: drop the `.3mf` branch of `queue_plan.file_facts_for` -> no time, no weight, no colours."""
    p = globes_project(tmp_path / "Sample_Malta_globes_H3C_15h42m.gcode.3mf")
    f = queue_plan.file_facts_for({"id": "e", "kind": "file"}, p)
    assert f["time_s"] == 56549 and f["grams"] == 353.15
    assert [(c["hex"], c["grams"]) for c in f["colours"]] == [
        ("#8BD5EE", 240.99), ("#39FF14", 64.86), ("#E72F1D", 13.83), ("#F4C032", 33.47)]
    printer = {"id": "h3c", "name": "H3C", "materials": [
        {"slot": 0, "colour_hex": "#8BD5EE", "type": "PLA", "name": "PLA"},
        {"slot": 1, "colour_hex": "#F4C032", "type": "PLA", "name": "PLA"}]}
    rows = queue_plan.colour_check(f["colours"], printer)["rows"]
    assert len(rows) == 4, "one row per used filament, all of them"
    assert rows[0]["need"]["name"] == colour_names.colour_name("#8BD5EE") and rows[0]["need"]["grams"] == 240.99
    assert rows[2]["need"]["name"] == "red"


async def test_the_plan_says_the_files_bed_and_time(tmp_path):
    """MUTATION: leave `bed_c` out of the plan, or drop the project facts -> null bed and time on the row."""
    p = globes_project(tmp_path / "g.gcode.3mf")
    e = {"id": "e1", "kind": "file", "name": "Globes", "queue_id": "q", "prepared_for": {"printer_id": "h3c"}}
    printers = [{"id": "h3c", "name": "H3C", "online": True, "state": "idle", "materials": []}]
    doc = {"entries": [{"id": "e1"}]}
    await queue_plan.build(doc, queues=[{"id": "q", "name": "H3C", "printers": ["h3c"]}], entries=[e],
                           printers=printers, printer_cfg={}, path_of=lambda _e: p,
                           bias_of=lambda _pid: asyncio.sleep(0, result=None), filament_fit=None)
    plan = doc["entries"][0]["plan"]
    assert plan["bed_c"] == 60 and plan["time_s"] == 56549 and plan["grams"] == 353.15
    assert len(plan["colours"]["rows"]) == 4


# ================================================================================================ B. trays
def ams_trays(colours: list[str], tagged: bool = True) -> list[dict]:
    """A classic AMS, one reel per colour, in the order given. `tagged`: Bambu reels the printer read by RFID, so their
    colours are evidence; untagged is a generic spool whose colour is whatever was typed in."""
    state = {"ams": {"ams": [{"id": "0", "info": "1001", "tray": [
        {"id": str(i), "tray_type": "PLA", "tray_color": c.lstrip("#") + "FF",
         "tag_uid": f"A1B2C3D4E5F6070{i}" if tagged else "0000000000000000",
         "tray_uuid": "0" * 32} for i, c in enumerate(colours)]}]}}
    return bambu_mapping.loaded_trays(state)


def fil(i: int, hexv: str, tool=None, grams=10.0) -> dict:
    return {"id": i, "type": "PLA", "colour_hex": hexv, "tool": tool, "used_g": grams, "used_m": 1.0}


def test_every_colour_gets_its_nearest_tray_one_to_one():
    """Wanted: an orange-red and a red. Loaded: red and orange. Each colour's OWN nearest is the red reel, so a
    nearest-per-colour pick puts both on one reel; the one-to-one pick gives red to red and orange to orange-red.
    MUTATION: replace `_assign` with each colour's nearest tray."""
    trays = ams_trays(["#D62828", "#F28C28"])
    red, orange = trays[0]["slot"], trays[1]["slot"]
    out = bambu.tools_view("x.gcode.3mf", [fil(1, "#E04A2A"), fil(2, "#D62828")], {}, trays)
    sug = {r["filament"]: r["suggested_head"] for r in out["tools"]}
    assert sug == {1: orange, 2: red}
    assert all(r["suggestion_basis"] == "colour_match" for r in out["tools"])
    assert out["tools"][1]["suggestion_match"]["band"] == "identical" and out["tools"][1]["missing"] is False


def test_the_globes_file_gets_a_tray_for_every_colour_and_names_what_is_not_loaded():
    """Loaded: light blue and yellow only. MUTATION: drop the sharing fallback (two colours get no tray), or
    `missing_sentence` (no words)."""
    trays = ams_trays(["#F4C032", "#8BD5EE"])
    rows = [fil(1, "#8BD5EE", grams=240.99), fil(2, "#39FF14"), fil(3, "#E72F1D"), fil(4, "#F4C032")]
    out = bambu.tools_view("g.gcode.3mf", rows, {}, trays, {"prediction": "56549", "weight": "353.15"})
    assert all(r["suggested_head"] is not None for r in out["tools"]), "every colour gets a suggestion"
    by = {r["filament"]: r for r in out["tools"]}
    assert by[1]["suggested_head"] == trays[1]["slot"] and by[4]["suggested_head"] == trays[0]["slot"]
    assert by[1]["grams"] == 240.99 and by[1]["needs_colour_name"] == colour_names.colour_name("#8BD5EE")
    assert [by[n]["missing"] for n in (1, 2, 3, 4)] == [False, True, True, False]
    green, red = colour_names.colour_name("#39FF14"), colour_names.colour_name("#E72F1D")
    assert out["missing_colours"] == [green, red]
    assert out["missing_sentence"] == f"{green.capitalize()} and {red} are not loaded. Load them, or pick a tray for each."
    assert out["time_s"] == 56549 and out["grams"] == 353.15


def test_nothing_missing_says_nothing():
    trays = ams_trays(["#F4C032"])
    out = bambu.tools_view("g.gcode.3mf", [fil(1, "#F4C032")], {}, trays)
    assert out["missing_colours"] == [] and out["missing_sentence"] is None


def test_the_slicers_tray_is_kept_only_while_it_is_still_that_colour():
    trays = ams_trays(["#F4C032", "#8BD5EE"])
    kept = bambu.tools_view("g", [fil(1, "#F4C032")], {"1": trays[0]["slot"]}, trays)["tools"][0]
    assert kept["suggestion_basis"] == "chosen_when_sliced" and kept["suggested_head"] == trays[0]["slot"]
    swapped = bambu.tools_view("g", [fil(1, "#8BD5EE")], {"1": trays[0]["slot"]}, trays)["tools"][0]
    assert swapped["suggestion_basis"] == "colour_match" and swapped["suggested_head"] == trays[1]["slot"]


def rack_trays() -> list[dict]:
    """The H3C's AMS 3H (kind 6): slot N feeds PrintTool N. Green in slot 4."""
    tr = [{"id": str(i)} for i in range(9)]
    tr[4] = {"id": "4", "tray_type": "PLA", "tray_color": "39FF14FF", "tag_uid": "A1B2C3D4E5F60704"}
    return bambu_mapping.loaded_trays({"ams": {"ams": [{"id": "32", "info": "240002006", "tray": tr}]}})


def test_a_tray_is_a_tool_is_one_switch_read_by_the_picker_and_the_start_check(monkeypatch):
    """A file sliced for PrintTool 3 (index 2) and the green reel in slot 5 (tool 4). The real H3C took filaments from
    slots other than those sliced for (`print.mapping` [8196, 8197, 8195, 8194] for tools 3, 2, 1, 0), so the rule is
    OFF; turned back on, both places follow. MUTATION: hard-code the tool rule in either place."""
    trays = rack_trays()
    f = fil(1, "#39FF14", tool=2)
    assert bambu_mapping.TRAY_IS_TOOL is False
    assert bambu_mapping.check_and_map([f], {1: trays[0]["slot"]}, trays)["ams_mapping"] == [132]
    row = bambu.tools_view("g", [f], {}, trays)["tools"][0]
    assert row["heads"][0]["tool_ok"] is True and row["suggested_head"] == trays[0]["slot"]
    monkeypatch.setattr(bambu_mapping, "TRAY_IS_TOOL", True)
    with pytest.raises(bambu_mapping.MappingProblem):
        bambu_mapping.check_and_map([f], {1: trays[0]["slot"]}, trays)
    row = bambu.tools_view("g", [f], {}, trays)["tools"][0]
    assert row["heads"][0]["tool_ok"] is False and row["suggested_head"] is None and row["missing"] is True


# ---- untagged reels: their colour is not evidence (live H3C) --------------------------------------
def test_a_reel_without_a_tag_is_proposed_by_its_reported_colour_but_never_called_a_match_or_missing():
    """A Bambu H3C: 7 of 8 reels are untagged generic spools, and slot 4 said pink while printing light blue, so their colour is
    not evidence. But six red "Choose a tray" rows were worse: each colour is PROPOSED from the reported colour, marked uncertain,
    and he confirms or changes it.
    MUTATION: treat an untagged tray's colour as evidence -> a colour verdict and "missing"; or restore the block that suggested
    nothing -> `suggested_head` None."""
    trays = ams_trays(["#E8AFCF", "#F4C032", "#8BD5EE"], tagged=False)
    assert [t["colour_confirmed"] for t in trays] == [False, False, False]
    out = bambu.tools_view("g", [fil(1, "#8BD5EE"), fil(2, "#39FF14")], {}, trays)
    assert out["colours_confirmed"] is False and all(h["colour_confirmed"] is False for h in out["heads"])
    sug = {r["filament"]: r["suggested_head"] for r in out["tools"]}
    assert sug[1] == trays[2]["slot"], "light blue is proposed on the reel the printer reports as light blue"
    assert sug[2] is not None and sug[2] != sug[1], "one reel each"
    for r in out["tools"]:
        assert r["uncertain"] is True and r["missing"] is False and r["suggestion_basis"] == "reported_colour"
        assert r["suggestion_match"] is None
    assert out["missing_colours"] == []
    assert out["missing_sentence"] == "Check slots 1, 2, 3 on the printer."


def test_the_slicers_choice_of_an_untagged_tray_is_kept_but_marked_uncertain():
    trays = ams_trays(["#E8AFCF", "#F4C032"], tagged=False)
    (r,) = bambu.tools_view("g", [fil(1, "#8BD5EE")], {"1": trays[0]["slot"]}, trays)["tools"]
    assert r["suggested_head"] == trays[0]["slot"] and r["suggestion_basis"] == "chosen_when_sliced"
    assert r["uncertain"] is True and r["suggestion_match"] is None


def test_an_untagged_trays_colour_never_refuses_a_start_but_its_material_still_does():
    trays = ams_trays(["#E8AFCF"], tagged=False)
    out = bambu_mapping.check_and_map([fil(1, "#8BD5EE")], {1: trays[0]["slot"]}, trays)
    assert out["ams_mapping"] == [0]
    with pytest.raises(bambu_mapping.MappingProblem):
        bambu_mapping.check_and_map([{**fil(1, "#8BD5EE"), "type": "PETG"}], {1: trays[0]["slot"]}, trays)
    tagged = ams_trays(["#E8AFCF"])
    with pytest.raises(bambu_mapping.MappingProblem) as e:
        bambu_mapping.check_and_map([fil(1, "#8BD5EE")], {1: tagged[0]["slot"]}, tagged)
    assert e.value.extra.get("colour_mismatch") is True


def test_the_plan_never_shows_a_confident_match_against_an_untagged_reel():
    printer = {"id": "h3c", "name": "H3C", "materials": [
        {"slot": 516, "label": "AMS 1, slot 5", "colour_hex": "#E8AFCF", "type": "PLA", "colour_confirmed": False},
        {"slot": 514, "label": "AMS 1, slot 3", "colour_hex": "#F4C032", "type": "PLA", "colour_confirmed": True}]}
    cc = queue_plan.colour_check([{"hex": "#8BD5EE", "type": "PLA"}, {"hex": "#F4C032", "type": "PLA"}], printer)
    a, b = cc["rows"]
    assert a["uncertain"] is True and a["match"] is None and a["loaded"]["colour_confirmed"] is False
    assert b["uncertain"] is False and b["match"]["band"] == "identical"
    assert cc["note"] == "Check slot 5 on the printer."
    assert cc["note"] in cc["warning"] and "not close" not in cc["warning"]


def test_a_parsed_tray_says_whether_its_colour_was_read_from_a_tag():
    st = {"ams": {"ams": [{"id": "32", "info": "240002006", "tray": [
        {"id": "2", "tray_type": "PLA", "tray_color": "FFFFFFFF", "tag_uid": "5A8B1C2D00000000"},
        {"id": "4", "tray_type": "PLA", "tray_color": "E8AFCFFF", "tag_uid": "0000000000000000",
         "tray_uuid": "00000000000000000000000000000000"}]}]}}
    assert [t["colour_confirmed"] for t in bambu_mapping.loaded_trays(st)] == [True, False]
    mats = bambu.parse_status({**st, "gcode_state": "IDLE"}, printer_id="h3c")["materials"]
    assert [m["colour_confirmed"] for m in mats] == [True, False]


def test_the_running_jobs_own_tray_map_is_decoded():
    """The live H3C's report for the globes print: `mapping` [8196, 8197, 8195, 8194] = rack 32, slots 4, 5, 3, 2."""
    st = {"ams": {"ams": [{"id": "32", "info": "240002006", "tray": [{"id": str(i)} for i in range(9)]}]},
          "mapping": [8196, 8197, 8195, 8194, 65535]}
    got = bambu_mapping.job_tray_mapping(st)
    assert [(r["filament"], r["label"]) for r in got] == [
        (1, "AMS 1, slot 5"), (2, "AMS 1, slot 6"), (3, "AMS 1, slot 4"), (4, "AMS 1, slot 3")]
    assert got[0]["slot"] == 32 * 16 + 4
    assert bambu_mapping.job_tray_mapping({}) is None
    job = bambu.parse_status({**st, "gcode_state": "RUNNING", "subtask_name": "Sample_Malta_globes_H3C_15h42m",
                              "mc_percent": 10, "mc_remaining_time": 600}, printer_id="h3c")["job"]
    assert job["tray_mapping"] == got


# ================================================================================================ C. ready means loaded
class Mgr:
    def __init__(self, printers: list[dict], drivers: dict):
        self.ps, self.drivers = printers, drivers

    async def printers(self):
        return [dict(p) for p in self.ps]

    def get_driver(self, pid):
        return self.drivers.get(pid)


class Shelf(FakeDriver):
    """A printer that lists its files and can be sent one. `files` is its storage; `uploads` every real send."""

    def __init__(self, pid="h3c", files=None):
        super().__init__(pid, state="idle")
        self.files: list[dict] = list(files or [])
        self.uploads: list[str] = []

    async def free_space_bytes(self) -> int:
        return 50 << 30

    async def list_files(self):
        return list(self.files)

    async def _upload_gcode(self, local, remote_name, size, progress):
        name = remote_name if remote_name not in {f["name"] for f in self.files} else "copy (2) " + remote_name
        if progress:
            progress(size, size)
        self.uploads.append(name)
        self.files.append({"path": name, "name": name, "size": size, "modified": "2025-02-24T00:14:00Z"})
        return name


PRINTER = {"id": "h3c", "name": "H3C", "online": True, "state": "idle", "family": "moonraker", "brand": "Fake",
           "model": "F1", "capabilities": ["start"], "materials": []}


def service(tmp_path, drv, printers=None) -> tuple[QueueService, QueueStore, str]:
    store = QueueStore(tmp_path / "q.json", tmp_path / "files")
    qid = store.create_queue("H3C", ["h3c"])["id"]
    svc = QueueService(store, Mgr(printers or [PRINTER], {"h3c": drv}), executor=None,
                       audit=AuditLog(tmp_path / "audit.log"), kill_switch=lambda: False)
    return svc, store, qid


def gcode_file(tmp_path, name="Owl.gcode", body=WARM) -> Path:
    p = tmp_path / "src" / name
    p.parent.mkdir(exist_ok=True)
    p.write_bytes(body * 50)
    return p


async def test_a_queued_file_goes_onto_its_one_printer(tmp_path, isolated_dirs):
    drv = Shelf()
    svc, store, qid = service(tmp_path, drv)
    e = store.add(gcode_file(tmp_path), name=None, queue_id=qid, prepared_for={"printer_id": "h3c"})
    assert svc.request_preload(e["id"])
    await svc.wait_idle()
    assert drv.uploads == ["Owl.gcode"]
    ld = svc.public(store.get(e["id"]), store.queues())["loaded"]
    assert ld["state"] == "on_printer" and ld["path"] == "Owl.gcode" and ld["sentence"] == "On the H3C, ready to print."
    assert "preload_sent" in (tmp_path / "audit.log").read_text()


async def test_a_cold_bed_file_is_never_put_on_a_printer(tmp_path, isolated_dirs):
    """An entry queued before the floor existed, whose file heats the bed to 35 C. MUTATION: drop the bed-floor check
    from `_preload`."""
    drv = Shelf()
    svc, store, qid = service(tmp_path, drv)
    e = store.add(gcode_file(tmp_path), name="Paddle", queue_id=qid, prepared_for={"printer_id": "h3c"})
    store.file_path(e).write_bytes(COLD * 50)          # the hub's copy, as an old cold-bed entry would hold it
    svc.request_preload(e["id"])
    await svc.wait_idle()
    assert drv.uploads == [] and drv.files == []
    got = store.get(e["id"])
    assert "only 35°C" in got["problem"]["reason"] and got.get("loaded") is None


async def test_a_copy_already_on_the_printer_with_the_same_name_and_size_is_adopted(tmp_path, isolated_dirs):
    """The globes file reached the H3C by hand (FTPS) before it was queued. MUTATION: drop the adopt step -> a second
    copy is uploaded beside it."""
    src = gcode_file(tmp_path)
    size = src.stat().st_size
    drv = Shelf(files=[{"path": "/Owl.gcode", "name": "Owl.gcode", "size": size, "modified": "x"}])
    svc, store, qid = service(tmp_path, drv)
    e = store.add(src, name=None, queue_id=qid, prepared_for={"printer_id": "h3c"})
    svc.request_preload(e["id"])
    await svc.wait_idle()
    assert drv.uploads == []
    ld = store.get(e["id"])["loaded"]
    assert ld["state"] == "on_printer" and ld["path"] == "/Owl.gcode" and ld["size_bytes"] == size
    assert "preload_adopted" in (tmp_path / "audit.log").read_text()


async def test_same_name_different_size_is_sent_under_a_new_name_and_nothing_is_overwritten(tmp_path, isolated_dirs):
    drv = Shelf(files=[{"path": "Owl.gcode", "name": "Owl.gcode", "size": 7, "modified": "x"}])
    svc, store, qid = service(tmp_path, drv)
    e = store.add(gcode_file(tmp_path), name=None, queue_id=qid, prepared_for={"printer_id": "h3c"})
    svc.request_preload(e["id"])
    await svc.wait_idle()
    assert drv.uploads == ["copy (2) Owl.gcode"] and drv.files[0]["size"] == 7
    assert store.get(e["id"])["loaded"]["path"] == "copy (2) Owl.gcode"


async def test_a_queue_on_several_printers_is_not_preloaded(tmp_path, isolated_dirs):
    drv = Shelf()
    svc, store, _ = service(tmp_path, drv)
    allq = store.create_queue("All", "all")["id"]
    e = store.add(gcode_file(tmp_path), name=None, queue_id=allq, prepared_for={"printer_id": "h3c"})
    with pytest.raises(print_queue.QueueError) as err:
        await svc.preload_target(store.get(e["id"]))
    assert err.value.status == 422 and "more than one printer" in err.value.reason
    svc.request_preload(e["id"])
    await svc.wait_idle()
    assert drv.uploads == []


async def test_after_a_restart_queued_files_are_sent_one_at_a_time(tmp_path, isolated_dirs):
    drv = Shelf()
    svc, store, qid = service(tmp_path, drv)
    for n in ("A.gcode", "B.gcode"):
        store.add(gcode_file(tmp_path, n), name=None, queue_id=qid, prepared_for={"printer_id": "h3c"})
    assert await svc.backfill_preloads() == 2
    assert drv.uploads == ["A.gcode", "B.gcode"]
    assert await svc.backfill_preloads() == 0, "already on the printer: nothing sent twice"


# ---- through the hub, on the real Bambu driver ------------------------------------------------------------
async def queue_on_h3c(hub, tmp_path):
    drv = H3C()
    put(hub, drv)
    proj = petg_project(tmp_path / "spacer blocks.gcode.3mf")
    r = await hub.post("/v1/queue", json={"path": str(proj), "prepared_for": "bambu-h3c", "printer": "bambu-h3c"},
                       headers=hub.h)
    assert r.status == 201, await r.text()
    eid = (await r.json())["id"]
    await hub.ctx.queue_service.wait_idle()
    return drv, eid


async def test_queued_on_the_h3c_it_goes_there_and_print_skips_only_the_upload(hub, tmp_path):
    """MUTATION: ignore `loaded` at Start -> the file goes over the wire a second time."""
    drv, eid = await queue_on_h3c(hub, tmp_path)
    assert len(drv.stored) == 1, "put on the printer when it was queued"
    row = next(e for e in (await (await hub.get("/v1/queue", headers=hub.h)).json())["entries"] if e["id"] == eid)
    assert row["loaded"]["state"] == "on_printer" and row["loaded"]["printer_id"] == "bambu-h3c"
    # The tray check still runs on a file that is already there.
    r = await hub.post(f"/v1/queue/{eid}/start", headers=hub.h, json={"printer": "bambu-h3c"})
    assert r.status == 422 and (await r.json()).get("needs_tray_confirmation") is True
    drv._sent_projects.clear()                     # "the hub restarted": the driver no longer remembers what it sent
    r = await hub.post(f"/v1/queue/{eid}/start", headers=hub.h,
                       json={"printer": "bambu-h3c", "mapping_confirmed": True, "trays": {"1": 512}})
    assert r.status == 202, await r.text()
    await hub.ctx.queue_service.wait_idle()
    t = await (await hub.get(f"/v1/queue/{eid}/transfer", headers=hub.h)).json()
    assert t["state"] == "started" and t["sent_before"] is True, t
    assert len(drv.stored) == 1, "nothing sent at Start"
    (p,) = [x["print"] for x in drv.published]
    assert p["ams_mapping"] == [128] and p["url"] == "ftp:///spacer blocks.gcode.3mf"


async def test_print_now_straight_after_queueing_sends_the_file_once(hub, tmp_path):
    """The Mac's "Print now" adds the file and starts it at once, before the background send has said "sending". The Start
    must wait for that send and use its copy (Mac sweep: "the file was uploaded 2 times, not once").
    MUTATION: drop `self._preload_running(entry_id)` from the wait check in `start` -> two copies sent."""
    drv = H3C()
    put(hub, drv)
    proj = petg_project(tmp_path / "spacer blocks.gcode.3mf")
    r = await hub.post("/v1/queue", json={"path": str(proj), "prepared_for": "bambu-h3c", "printer": "bambu-h3c"},
                       headers=hub.h)
    eid = (await r.json())["id"]
    r = await hub.post(f"/v1/queue/{eid}/start", headers=hub.h,
                       json={"printer": "bambu-h3c", "mapping_confirmed": True, "trays": {"1": 512}})
    assert r.status == 202, await r.text()
    await hub.ctx.queue_service.wait_idle()
    t = await (await hub.get(f"/v1/queue/{eid}/transfer", headers=hub.h)).json()
    assert t["state"] == "started", t
    assert len(drv.stored) == 1, f"sent {len(drv.stored)} times"


async def test_print_still_runs_the_bed_floor_on_a_file_already_on_the_printer(hub, tmp_path, monkeypatch):
    """MUTATION: skip the floor when the copy is on the printer."""
    drv, eid = await queue_on_h3c(hub, tmp_path)
    monkeypatch.setattr(print_queue, "cold_bed", lambda _p, _n: ("It heats the bed to only 35°C.", "Slice it again."))
    r = await hub.post(f"/v1/queue/{eid}/start", headers=hub.h,
                       json={"printer": "bambu-h3c", "mapping_confirmed": True, "trays": {"1": 512}})
    assert r.status == 422 and "35°C" in (await r.json())["reason"]
    await hub.ctx.queue_service.wait_idle()
    assert drv.published == []


async def test_a_printer_copy_that_has_gone_is_sent_again(hub, tmp_path):
    drv, eid = await queue_on_h3c(hub, tmp_path)
    drv.stored.clear()                             # deleted on the printer since
    r = await hub.post(f"/v1/queue/{eid}/start", headers=hub.h,
                       json={"printer": "bambu-h3c", "mapping_confirmed": True, "trays": {"1": 512}})
    assert r.status == 202, await r.text()
    await hub.ctx.queue_service.wait_idle()
    t = await (await hub.get(f"/v1/queue/{eid}/transfer", headers=hub.h)).json()
    assert t["state"] == "started" and t["sent_before"] is False and len(drv.stored) == 1


async def test_the_load_route_and_the_remove_answer(hub, tmp_path):
    drv, eid = await queue_on_h3c(hub, tmp_path)
    r = await hub.post(f"/v1/queue/{eid}/load", headers=hub.h)
    assert r.status == 202 and (await r.json())["loaded"]["state"] == "on_printer"
    await hub.ctx.queue_service.wait_idle()
    assert len(drv.stored) == 1, "already there: not sent again"
    r = await hub.delete(f"/v1/queue/{eid}", headers=hub.h)
    body = await r.json()
    assert r.status == 200 and "left there" in body["printer_copy"]["sentence"] and len(drv.stored) == 1
    r = await hub.post(f"/v1/queue/{eid}/load", headers=hub.h)
    assert r.status == 404


async def test_the_queue_tools_answer_carries_bed_time_and_weight(hub, tmp_path):
    drv, eid = await queue_on_h3c(hub, tmp_path)
    out = await (await hub.get(f"/v1/queue/{eid}/tools?printer=bambu-h3c", headers=hub.h)).json()
    assert out["bed_c"] and out["time_s"] == 4926 and out["grams"] == 29.11
    (row,) = out["tools"]
    # The fixture's PETG reel has no tag: it is PROPOSED, marked uncertain, never called a match.
    assert row["suggested_head"] == 512 and row["uncertain"] is True and row["needs_colour_name"]
    assert row["suggestion_match"] is None
    assert row["missing"] is False and out["colours_confirmed"] is False
    assert out["missing_sentence"] == "Check slot 1 on the printer."


# ================================================================================================ D. printing now
def test_job_stem_ignores_endings_copies_and_bambus_own_stripping():
    assert job_stem("Sample_Malta_globes_H3C_15h42m.gcode.3mf") == job_stem("Sample_Malta_globes_H3C_15h42m")
    assert job_stem("/cache/Owl (2).gcode") == job_stem("Owl.gcode") == job_stem("owl")
    assert job_stem("Owl.gcode") != job_stem("Owl2.gcode")


async def test_a_job_a_printer_is_already_printing_is_not_offered_as_ready(tmp_path, isolated_dirs):
    """The H3C prints the globes file (started outside the queue) while the queue holds it. A second, idle printer of
    the same model could take it, so without `printing_now` it would be offered there: printed twice. MUTATION: leave
    `printing_now` out of the `busy` set in `view_with_ready`."""
    store = QueueStore(tmp_path / "q.json", tmp_path / "files")
    allq = store.create_queue("All", "all")["id"]
    e = store.add(gcode_file(tmp_path, "Sample_Malta_globes_H3C_15h42m.gcode"), name="Globes", queue_id=allq,
                  prepared_for={"brand": "Bambu Lab", "model": "H3C"})
    printing = {**PRINTER, "id": "h3c", "brand": "Bambu Lab", "model": "H3C", "state": "printing",
                "job": {"file": "Sample_Malta_globes_H3C_15h42m"}}
    idle = {**PRINTER, "id": "h3c-2", "name": "H3C two", "brand": "Bambu Lab", "model": "H3C"}
    assert printing_now(store.entries(), [printing, idle], store.queues()) == {e["id"]: "h3c"}
    svc = QueueService(store, Mgr([printing, idle], {}), executor=None, audit=AuditLog(tmp_path / "a.log"),
                       kill_switch=lambda: False, preload=False)
    doc = await svc.view_with_ready()
    (row,) = doc["entries"]
    assert row["printing_now"] == "h3c" and doc["ready"] == []
    assert row["blocked_reason"] == "Printing now on the H3C."
    printing["state"] = "idle"
    doc = await svc.view_with_ready()
    assert doc["entries"][0]["printing_now"] is None and doc["ready"], "finished: offered again"


def test_a_copy_queued_after_the_print_started_is_not_that_print(tmp_path):
    """"Print another one" of what is printing now: queued AFTER the print started, so it is another copy, never hidden
    as the running print. MUTATION: drop the `added > started` skip in `printing_now` -> red."""
    store = QueueStore(tmp_path / "q.json", tmp_path / "files")
    allq = store.create_queue("All", "all")["id"]
    e = store.add(gcode_file(tmp_path, "Owl.gcode"), name="Owl", queue_id=allq, prepared_for={"brand": "Bambu Lab", "model": "H3C"})
    p = {**PRINTER, "id": "h3c", "brand": "Bambu Lab", "model": "H3C", "state": "printing",
         "job": {"file": "Owl", "started_at": "2020-01-01T00:00:00Z"}}
    assert printing_now(store.entries(), [p], store.queues()) == {}
    p["job"]["started_at"] = "2999-01-01T00:00:00Z"
    assert printing_now(store.entries(), [p], store.queues()) == {e["id"]: "h3c"}


def test_one_untagged_reel_makes_every_row_a_proposal_ranked_over_every_reel():
    """Live H3C: 6 of 8 reels untagged. Pairing the colours over the TAGGED reels alone put green on the glow-yellow reel, which was not
    where the user had loaded it. Every reel is ranked by its reported colour, and with any reel untagged every row is a proposal
    (uncertain, never "missing"), not a verdict.
    MUTATION: rank untagged reels as unknown (`_UNKNOWN_COLOUR`) while guessing -> the blue need lands on a tagged reel;
    or drop the `if guessing` block -> tagged rows read as confident."""
    from printerpilot_hub.drivers.bambu_mapping import suggest_trays
    fil = [{"id": 1, "type": "PLA", "colour_hex": "#39FF14", "used_g": 5}, {"id": 2, "type": "PLA", "colour_hex": "#F4C032", "used_g": 5}]
    trays = [{"slot": 514, "type": "PLA", "colour_hex": "#F8FF80", "colour_confirmed": True, "tool": 2, "mapping_id": 130},
             {"slot": 518, "type": "PLA", "colour_hex": "#FF9D5B", "colour_confirmed": True, "tool": 6, "mapping_id": 134},
             {"slot": 517, "type": "PLA", "colour_hex": "#56B7E6", "colour_confirmed": False, "tool": 5, "mapping_id": 133}]
    fil[1] = {"id": 2, "type": "PLA", "colour_hex": "#56B7E6", "used_g": 5}
    out = suggest_trays(fil, trays)
    assert out[2]["head"] == 517, "blue goes on the reel reported blue, untagged or not"
    assert all(o["head"] is not None and o["uncertain"] is True and o["missing"] is False for o in out.values()), out
    for t in trays:
        t["colour_confirmed"] = True
    assert all(o["head"] is not None and o["uncertain"] is False for o in suggest_trays(fil, trays).values())


# ---- never a dead end; a reel printer's colour mismatch is said ----------------------------------
async def test_a_printer_printerpilot_cannot_start_says_what_to_tap(tmp_path, isolated_dirs):
    """"Can't start yet: Bambu H3C cannot start a print from here" was a dead end beside a printer reading Ready.
    MUTATION: drop `start_on_printer` from `view_with_ready` -> the row says nothing about the printer's screen."""
    store = QueueStore(tmp_path / "q.json", tmp_path / "files")
    qid = store.create_queue("H3C", ["h3c"])["id"]
    e = store.add(gcode_file(tmp_path, "Sample_globes.gcode"), name="Globes", queue_id=qid,
                  prepared_for={"printer_id": "h3c"})
    store.set_loaded(e["id"], {"state": "on_printer", "printer_id": "h3c", "path": "Sample_globes.gcode"})
    no_start = {**PRINTER, "name": "Bambu H3C", "capabilities": ["status", "files"]}
    svc = QueueService(store, Mgr([no_start], {"h3c": FakeDriver("h3c", state="idle")}), executor=None,
                       audit=AuditLog(tmp_path / "a.log"), kill_switch=lambda: False, preload=False)
    row = (await svc.view_with_ready())["entries"][0]
    assert "open Files, choose Sample_globes, then tap Print" in row["start_on_printer"], row
    assert row["start_on_printer_steps"] == "On the printer's screen: open Files, choose Sample_globes, then tap Print."
    assert row["blocked_reason"] == row["start_on_printer"]
    with_start = {**PRINTER, "name": "Bambu H3C"}
    svc2 = QueueService(store, Mgr([with_start], {"h3c": FakeDriver("h3c", state="idle")}), executor=None,
                        audit=AuditLog(tmp_path / "b.log"), kill_switch=lambda: False, preload=False)
    assert (await svc2.view_with_ready())["entries"][0]["start_on_printer"] is None


def test_a_reel_printer_says_a_clear_colour_mismatch_with_the_fix():
    """Borealis on the H3C: needs purple, the closest reel is black, and nothing was said.
    MUTATION: restore `len(colours) > 1` as the only condition -> no warning for a one-colour job."""
    from printerpilot_hub.queue_plan import colour_check
    need = [{"hex": "#594177", "type": "PLA"}]
    reels = [{"slot": 520, "label": "AMS 1, slot 9", "colour_hex": "#000000", "type": "PLA", "name": "PLA"},
             {"slot": 513, "label": "AMS 1, slot 2", "colour_hex": "#FFFFFF", "type": "PLA", "name": "PLA"}]
    out = colour_check(need, {"id": "h3c", "name": "Bambu H3C", "materials": reels})
    assert out["warning"] and "Load" in out["warning"] and "AMS 1, slot" in out["warning"], out
    # One reel: the slicer's colour is a default there, so nothing is said about colour.
    one = colour_check(need, {"id": "a", "name": "A", "materials": reels[:1]})
    assert one["warning"] is None
    # An untagged reel is not evidence: "check the printer", never "load purple".
    for r in reels:
        r["colour_confirmed"] = False
    unsure = colour_check(need, {"id": "h3c", "name": "Bambu H3C", "materials": reels})
    assert "Load" not in (unsure["warning"] or "") and "Check slot" in (unsure["warning"] or ""), unsure


def test_a_colour_that_could_not_be_compared_is_never_called_different(monkeypatch):
    """No band (an unreadable colour) is not "a different colour". MUTATION: drop the `p.get("match")` guard -> red."""
    from printerpilot_hub import queue_plan
    monkeypatch.setattr(queue_plan.colour_match, "propose", lambda *a, **k: [{"head": 0, "match": None}])
    reels = [{"slot": 1, "colour_hex": "#000000", "type": "PLA"}, {"slot": 2, "colour_hex": "#FFFFFF", "type": "PLA"}]
    out = queue_plan.colour_check([{"hex": "not-a-colour", "type": "PLA"}], {"id": "h", "name": "H", "materials": reels})
    assert out["warning"] is None, out


# ---- a failed background send: plain words, never a dead end, tried again ------------
class Flaky(Shelf):
    """Fails its first `fail` sends the way the real H3C's did before the driver learnt to ask the printer."""

    def __init__(self, fail=1, **k):
        super().__init__(**k)
        self.fail = fail

    async def _upload_gcode(self, local, remote_name, size, progress):
        if self.fail:
            self.fail -= 1
            raise RuntimeError("boom")
        return await super()._upload_gcode(local, remote_name, size, progress)


async def test_a_failed_send_never_says_something_unexpected_or_promises_a_print_button_it_has_not(tmp_path,
                                                                                                    isolated_dirs):
    """The H3C row read "something unexpected went wrong while sending it. It will be sent when you press Print." on a
    printer whose Print cannot send. MUTATION: restore either sentence -> red."""
    drv = Flaky()
    no_start = {**PRINTER, "capabilities": ["status", "files"]}
    svc, store, qid = service(tmp_path, drv, printers=[no_start])
    e = store.add(gcode_file(tmp_path), name=None, queue_id=qid, prepared_for={"printer_id": "h3c"})
    svc.request_preload(e["id"])
    await svc.wait_idle()
    ld = store.get(e["id"])["loaded"]
    assert ld["state"] == "failed" and "unexpected" not in ld["sentence"], ld
    assert "press Print" not in ld["sentence"] and "tries again in a few minutes" in ld["sentence"], ld
    assert ld["retry_after"] > 0


async def test_a_failed_send_is_tried_again_once_it_is_due_and_not_before(tmp_path, isolated_dirs):
    """MUTATION: drop `retry_failed_preloads` from the queue read -> a failed file stays off the printer for ever."""
    drv = Flaky()
    svc, store, qid = service(tmp_path, drv)
    e = store.add(gcode_file(tmp_path), name=None, queue_id=qid, prepared_for={"printer_id": "h3c"})
    svc.request_preload(e["id"])
    await svc.wait_idle()
    due = store.get(e["id"])["loaded"]["retry_after"]
    assert svc.retry_failed_preloads(store.entries(), now=due - 1) == 0
    assert svc.retry_failed_preloads(store.entries(), now=due + 1) == 1
    await svc.wait_idle()
    assert store.get(e["id"])["loaded"]["state"] == "on_printer" and drv.uploads == ["Owl.gcode"]
    assert svc.retry_failed_preloads(store.entries(), now=due + 10_000) == 0, "on the printer: nothing to retry"


async def test_a_queue_read_sends_a_due_failed_file_again(tmp_path, isolated_dirs):
    """Through the queue read itself, not the helper (independent review, #541). MUTATION: drop the
    `self.retry_failed_preloads(entries)` call in `view_with_ready` -> the file stays off the printer -> red."""
    drv = Shelf()
    svc, store, qid = service(tmp_path, drv)
    e = store.add(gcode_file(tmp_path), name=None, queue_id=qid, prepared_for={"printer_id": "h3c"})
    store.set_loaded(e["id"], {"state": "failed", "printer_id": "h3c", "printer_name": "H3C", "path": None,
                               "size_bytes": None, "at": "2025-02-25T20:33:14Z", "sentence": "x", "retry_after": 1.0})
    await svc.view_with_ready()
    await svc.wait_idle()
    assert store.get(e["id"])["loaded"]["state"] == "on_printer" and drv.uploads == ["Owl.gcode"]


async def test_a_send_the_hub_stopped_in_the_middle_of_is_sent_again_and_says_so(tmp_path, isolated_dirs):
    """A restart mid-send left "sending" on the row, shown as "sent when you press Print", false on the H3C.
    MUTATION: drop the `orphaned` clause -> nothing re-sends it -> red."""
    drv = Shelf()
    svc, store, qid = service(tmp_path, drv)
    e = store.add(gcode_file(tmp_path), name=None, queue_id=qid, prepared_for={"printer_id": "h3c"})
    store.set_loaded(e["id"], {"state": "sending", "printer_id": "h3c", "printer_name": "H3C", "path": None,
                               "size_bytes": None, "at": "2025-02-25T20:33:14Z", "sentence": "Sending"})
    shown = svc.public(store.get(e["id"]), store.queues())["loaded"]
    assert "press Print" not in shown["sentence"] and "sending it again" in shown["sentence"]
    await svc.view_with_ready()
    await svc.wait_idle()
    assert store.get(e["id"])["loaded"]["state"] == "on_printer"


async def test_a_retry_that_no_longer_has_a_target_is_disarmed(tmp_path, isolated_dirs):
    """Review #541: a stale `retry_after` on a job with no single printer spawned a no-op task on every queue read."""
    drv = Shelf()
    svc, store, _ = service(tmp_path, drv)
    allq = store.create_queue("All", "all")["id"]
    e = store.add(gcode_file(tmp_path), name=None, queue_id=allq, prepared_for={"printer_id": "h3c"})
    store.set_loaded(e["id"], {"state": "failed", "printer_id": "h3c", "sentence": "x", "retry_after": 1.0})
    assert svc.retry_failed_preloads(store.entries()) == 1
    await svc.wait_idle()
    assert "retry_after" not in store.get(e["id"])["loaded"]
    assert svc.retry_failed_preloads(store.entries()) == 0 and drv.uploads == []


# ================================================================================================ E. a record that went stale
async def test_a_queue_entry_whose_file_has_left_the_printer_stops_saying_it_is_ready(tmp_path, isolated_dirs):
    """"Borealis dragon light" and "Sample+Malta globes" said "On the Bambu H3C, ready to print" eight days after both
    files had been deleted from it. MUTATION: drop the `reconcile_loaded` call from `view_with_ready` -> the row still
    says on_printer."""
    src = gcode_file(tmp_path)
    size = src.stat().st_size
    drv = Shelf(files=[{"path": "/Owl.gcode", "name": "Owl.gcode", "size": size, "modified": "x"}])
    svc, store, qid = service(tmp_path, drv)
    e = store.add(src, name=None, queue_id=qid, prepared_for={"printer_id": "h3c"})
    store.set_loaded(e["id"], {"state": "on_printer", "printer_id": "h3c", "printer_name": "H3C", "path": "/Owl.gcode",
                               "size_bytes": size})
    row = (await svc.view_with_ready())["entries"][0]
    assert row["loaded"]["state"] == "on_printer"          # still there: untouched
    drv.files.clear()                                       # deleted on the printer since
    svc._loaded_checked.clear()                             # a minute later
    row = (await svc.view_with_ready())["entries"][0]
    assert row["loaded"]["state"] == "missing" and "No longer on the H3C" in row["loaded"]["sentence"], row["loaded"]
    assert row["start_on_printer"] is None, "nothing to tap on a printer that no longer has the file"
    assert drv.uploads == [], "reading the list never sends anything"
    assert "loaded_record_missing" in (tmp_path / "audit.log").read_text()


async def test_a_printer_that_will_not_list_its_files_changes_nothing(tmp_path, isolated_dirs):
    """A failed listing proves nothing. MUTATION: treat a failed listing as an empty one -> the record is wrongly marked."""
    attempts: list[int] = []

    class Broken(Shelf):
        async def list_files(self):
            attempts.append(1)
            raise RuntimeError("ftps timed out")
    src = gcode_file(tmp_path)
    drv = Broken()
    svc, store, qid = service(tmp_path, drv)
    e = store.add(src, name=None, queue_id=qid, prepared_for={"printer_id": "h3c"})
    store.set_loaded(e["id"], {"state": "on_printer", "printer_id": "h3c", "path": "/Owl.gcode",
                               "size_bytes": src.stat().st_size})
    assert (await svc.view_with_ready())["entries"][0]["loaded"]["state"] == "on_printer"
    assert (await svc.view_with_ready())["entries"][0]["loaded"]["state"] == "on_printer"
    assert len(attempts) == 1, "a failing listing is not retried on every read (MUTATION: stamp only after success)"


async def test_the_printer_is_listed_at_most_once_a_minute(tmp_path, isolated_dirs):
    calls = []
    class Counting(Shelf):
        async def list_files(self):
            calls.append(1)
            return []
    src = gcode_file(tmp_path)
    drv = Counting()
    svc, store, qid = service(tmp_path, drv)
    e = store.add(src, name=None, queue_id=qid, prepared_for={"printer_id": "h3c"})
    store.set_loaded(e["id"], {"state": "on_printer", "printer_id": "h3c", "path": "/Owl.gcode",
                               "size_bytes": src.stat().st_size})
    await svc.view_with_ready()
    await svc.view_with_ready()
    assert len(calls) == 1
