"""The design flow end to end through the service, against the real kernel: options, a design, iteration that keeps
every earlier revision, exports, the AI path and print time. The slicer is the repo's fake Orca; the kernel is real."""
import hashlib
import json
from pathlib import Path

import pytest

from printerpilot_hub.cad.service import CadError, CadService
from printerpilot_hub.llm.evals.fake import ScriptedProvider

import cad_helpers as H
from cad_helpers import A1_BED, DESK_BRIEF, SVG, TRAY, png_bytes, part

H.require_kernel(module_level=True)

ENTRY = {"id": "a1", "name": "A1", "family": "bambu", "brand": "bambu", "model": "a1", "shape": "bedslinger"}


@pytest.fixture
async def svc(tmp_path):
    s = CadService(tmp_path / "cad", H.kernel(), bed_lookup=lambda e: (A1_BED, None))
    yield s
    await s.close()


def tree_hashes(root: Path) -> dict[str, str]:
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(root.rglob("*")) if p.is_file()}


# ------------------------------------------------------------------------------------ options
async def test_options_for_the_desk_tidy_brief_come_back_with_real_numbers(svc):
    out = await svc.options({**DESK_BRIEF, "printer": "a1"}, ENTRY)
    assert len(out["options"]) == 3 and out["bed"]["width_mm"] == 256
    for o in out["options"]:
        x, y, z = o["dimensions_mm"]
        assert x <= 256 and y <= 256 and z <= 256 and o["volume_cm3"] > 20
        assert o["ready"] and any(c["check"] == "bed" and c["status"] == "pass" for c in o["checks"])
        pot = next(m for m in o["matches"] if "pen pot" in m)
        assert "(you asked for 8)" in pot and int(__import__("re").search(r"holds about (\d+) pens", pot).group(1)) >= 8
        assert any("A4" in m and "210 mm wide" in m for m in o["matches"])
        assert any("50.8" in m for m in o["matches"])
        assert o["print_time"]["status"] == "unknown" and o["print_time"]["hours"] is None
    assert len({o["title"] for o in out["options"]}) == 3
    assert svc.get_options(out["option_set"])["options"][0]["part"] == out["options"][0]["part"]


async def test_a_design_that_builds_but_fails_a_check_is_never_offered_and_a_replacement_is_picked(svc, monkeypatch):
    """MUTATION: drop the build-and-repick loop in CadService.options. The generator picks from estimates; the variety
    rule favours the odd shape, so a design the checker fails (hex pot beside a tray, 'open edges') was offered as option 2."""
    from printerpilot_hub.cad import checks as C
    from printerpilot_hub.cad import service as SVC
    real = C.evaluate
    calls = {"n": 0}

    def flaky(m, bed, *a, **k):
        ev = real(m, bed, *a, **k)
        calls["n"] += 1
        if calls["n"] == 2:                                   # the second design built "fails"
            ev["checks"] = ev["checks"] + [{"check": "watertight", "status": C.FAIL, "sentence": "4 open edges", "measurement": {}}]
            ev["ready"] = False
        return ev
    monkeypatch.setattr(SVC.checks, "evaluate", flaky)
    out = await svc.options({**DESK_BRIEF, "printer": "a1"}, ENTRY)
    assert len(out["options"]) == 3 and all(o["ready"] for o in out["options"])
    assert not any(c["status"] == "fail" for o in out["options"] for c in o["checks"])
    assert any("dropped 1 design that I built and found would not print" in n for n in out["notes"])
    assert len({o["title"] for o in out["options"]}) == 3


async def test_highlights_are_claimed_only_where_an_option_is_really_the_extreme(svc):
    out = await svc.options(DESK_BRIEF, None)
    claims = [h for o in out["options"] for h in o["highlights"]]
    vols = sorted(o["volume_cm3"] for o in out["options"])
    least = next(o for o in out["options"] if o["volume_cm3"] == vols[0])
    assert any("Uses the least plastic" in h and f"{vols[0]:g}" in h for h in least["highlights"])
    assert sum("least plastic" in h for h in claims) == 1


async def test_no_printer_means_the_bed_is_unknown_and_says_so(svc):
    out = await svc.options(DESK_BRIEF, None)
    assert out["bed"] is None and any("No printer was named" in n for n in out["notes"])
    assert all(any(c["check"] == "bed" and c["status"] == "unknown" for c in o["checks"]) for o in out["options"])
    assert not any(o["ready"] for o in out["options"])


async def test_a_bad_brief_is_a_422_with_a_plain_sentence(svc):
    with pytest.raises(CadError) as e:
        await svc.options({"pen_pot": {"pens": 99}}, ENTRY)
    assert e.value.status == 422 and "number of pens" in e.value.reason


# ------------------------------------------------------------------------------------ the user's acceptance test
async def test_pick_an_option_then_emboss_on_the_back_and_the_original_revision_is_untouched(svc, tmp_path):
    out = await svc.options({**DESK_BRIEF, "printer": "a1"}, ENTRY)
    first = await svc.create_design({"option_set": out["option_set"], "option": 1}, ENTRY)
    did, r1 = first["design"], first["revision"]
    assert first["seq"] == 1 and first["parent"] is None and first["source"] == "generator"
    assert set(first["files"]) == {"step", "stl", "3mf", "glb"}
    r1_dir = svc.store.dir(did) / "revisions" / r1
    before = tree_hashes(r1_dir)

    second = await svc.revise(did, {"change": {"type": "add", "ops": [
        {"id": "school", "op": "emboss_text", "text": "Sample Meadow", "size": 5, "face": "back", "depth": 0.8}]},
        "intent": "Put the school name on the back"}, ENTRY)
    assert second["changed"] and second["seq"] == 2 and second["parent"] == r1 and second["previous"] == r1
    assert second["intent"] == "Put the school name on the back" and second["is_head"]
    assert second["volume_cm3"] > first["volume_cm3"]
    assert [o["id"] for o in second["part"]["ops"]][-1] == "school" and len(second["part"]["ops"]) == len(first["part"]["ops"]) + 1

    assert tree_hashes(r1_dir) == before                     # byte for byte: nothing in revision 1 was touched
    old = svc.get_revision(did, r1)
    assert old["revision"] == r1 and not old["is_head"] and old["part"] == first["part"]
    d = svc.get_design(did)
    assert d["head"] == second["revision"] and [r["seq"] for r in d["revisions"]] == [1, 2]
    assert d["revisions"][1]["parent"] == r1
    # branching: building again from revision 1 makes a sibling, it does not overwrite revision 2
    third = await svc.revise(did, {"parent": r1, "change": {"type": "set", "values": {"slot.wall": 3.2}}}, ENTRY)
    assert third["parent"] == r1 and third["seq"] == 3
    assert svc.get_revision(did, second["revision"])["part"] == second["part"]


async def test_a_failed_change_saves_nothing_and_says_why(svc):
    first = await svc.create_design({"part": part(TRAY)}, ENTRY)
    did = first["design"]
    snapshot = tree_hashes(svc.store.dir(did))
    bad = [
        # an op the schema does not have ("loft" was the example until #377, f3e05dd6, made it a real step)
        ({"type": "add", "ops": [{"id": "x", "op": "teleport"}]}, "which I do not know how to build"),
        ({"type": "add", "ops": [{"id": "t", "op": "emboss_text", "text": "A very long line that cannot fit",
                                  "size": 9, "face": "back"}]}, "would sit on the back"),
        ({"type": "set", "values": {"base.wall": 40}}, "wall thickness must be between"),
        ({"type": "set", "values": {"nothing.size": 1}}, "nothing called 'nothing.size'"),
        ({"type": "remove", "ids": ["ghost"]}, "no step called 'ghost'"),
        ({"type": "remove", "ids": ["base"]}, "no steps"),
        ({"type": "warp"}, "must say what it is"),
    ]
    from printerpilot_hub.cad import schema as _schema
    assert "teleport" not in _schema.OPS, "the unknown-op example became a real op: pick another"
    for change, fragment in bad:
        asked = len(svc.kernel.calls)
        with pytest.raises(CadError) as e:
            await svc.revise(did, {"change": change}, ENTRY)
        assert e.value.status == 422 and fragment in e.value.reason, (change, e.value.reason)
        # only a change that is valid on paper but cannot be built (the lettering) may reach the kernel
        assert len(svc.kernel.calls) == asked + (1 if "would sit on the back" in fragment else 0), change
    assert tree_hashes(svc.store.dir(did)) == snapshot        # not a file added, not a head moved
    assert not list((svc.store.dir(did) / "staging").iterdir())


async def test_unknown_keys_in_the_document_survive_revisions(svc):
    first = await svc.create_design({"part": {**part(TRAY), "x_from_newer_build": {"keep": [1, 2]}}}, ENTRY)
    second = await svc.revise(first["design"], {"change": {"type": "set", "values": {"base.wall": 3.0}}}, ENTRY)
    assert second["part"]["x_from_newer_build"] == {"keep": [1, 2]}


async def test_a_design_with_steps_this_build_does_not_know_can_be_read_but_not_changed(svc):
    first = await svc.create_design({"part": part(TRAY)}, ENTRY)
    did = first["design"]
    rdir = svc.store.dir(did) / "revisions" / first["revision"]
    f = rdir / "features.json"
    f.chmod(0o644)
    doc = json.loads(f.read_text())
    doc["ops"].append({"id": "thread", "op": "b123d:thread", "pitch": 1})
    f.write_text(json.dumps(doc))
    assert svc.get_revision(did, first["revision"])["part"]["ops"][-1]["op"] == "b123d:thread"
    with pytest.raises(CadError) as e:
        await svc.revise(did, {"change": {"type": "set", "values": {"base.wall": 3}}}, ENTRY)
    assert e.value.status == 409 and "does not know" in e.value.reason


async def test_set_and_remove_changes_make_new_revisions(svc):
    first = await svc.create_design({"part": part(TRAY, {"id": "d", "op": "divider", "length": 50, "thickness": 2,
                                                         "height": 20, "at": [0, 0, 2]})}, ENTRY)
    thick = await svc.revise(first["design"], {"change": {"type": "set", "values": {"base.size.2": 40}}}, ENTRY)
    assert thick["dimensions_mm"][2] == 40 and thick["intent"] == "Changed base.size.2."
    gone = await svc.revise(first["design"], {"change": {"type": "remove", "ids": ["d"]}}, ENTRY)
    assert [o["id"] for o in gone["part"]["ops"]] == ["base"] and gone["volume_cm3"] < thick["volume_cm3"]


# ------------------------------------------------------------------------------------ pictures
async def test_a_logo_is_stored_as_an_original_and_embossed_from_it(svc):
    first = await svc.create_design({"part": part({"id": "plate", "op": "box", "size": [60, 8, 40]})}, ENTRY)
    did = first["design"]
    png = png_bytes()
    a = await svc.add_asset(did, png)
    assert a["kind"] == "png" and a["asset"] == hashlib.sha256(png).hexdigest()
    assert (svc.store.assets_dir(did) / a["asset"]).read_bytes() == png          # byte for byte (invariant 2.2)
    rev = await svc.revise(did, {"change": {"type": "add", "ops": [
        {"id": "logo", "op": "emboss_image", "asset": a["asset"], "width": 24, "face": "back", "depth": 0.6}]}}, ENTRY)
    assert rev["volume_cm3"] > first["volume_cm3"] and rev["dimensions_mm"][1] == pytest.approx(8 + 0.6, abs=0.05)
    again = await svc.add_asset(did, png)
    assert again["asset"] == a["asset"] and len(list(svc.store.assets_dir(did).iterdir())) == 1
    sv = await svc.add_asset(did, SVG)
    assert sv["kind"] == "svg"


async def test_pictures_that_are_not_pictures_are_refused_up_front(svc):
    did = (await svc.create_design({"part": part(TRAY)}, ENTRY))["design"]
    for data, frag in ((b"hello", "none of those"), (b"\x89PNG\r\n\x1a\ngarbage", "damaged"), (b"", "empty")):
        with pytest.raises(CadError) as e:
            await svc.add_asset(did, data)
        assert frag in e.value.reason
    assert list(svc.store.assets_dir(did).iterdir()) == []


async def test_a_step_naming_a_picture_that_was_never_uploaded_is_refused(svc):
    did = (await svc.create_design({"part": part(TRAY)}, ENTRY))["design"]
    with pytest.raises(CadError) as e:
        await svc.revise(did, {"change": {"type": "add", "ops": [
            {"id": "logo", "op": "emboss_image", "asset": "b" * 64, "width": 20, "face": "back"}]}}, ENTRY)
    assert "not stored with this design" in e.value.reason


# ------------------------------------------------------------------------------------ the printer checks
async def test_a_part_too_big_for_the_bed_is_saved_but_not_ready_and_says_why(svc):
    big = await svc.create_design({"part": part({"id": "b", "op": "box", "size": [300, 100, 20]})}, ENTRY)
    assert not big["ready"] and "300 x 100 mm across and the A1's bed is 256 x 256 mm" in big["summary"]
    other = {"id": "tiny", "name": "T", "family": "bambu"}
    again = svc.get_revision(big["design"], big["revision"], other)          # re-checked for another printer
    assert again["printer"] == "tiny" and not again["ready"]


async def test_a_bed_that_cannot_be_read_is_reported_not_assumed(tmp_path):
    s = CadService(tmp_path / "cad", H.kernel(), bed_lookup=lambda e: (None, "I do not have slicing profiles for the Zed yet."))
    out = await s.create_design({"part": part(TRAY)}, {"id": "z", "name": "Zed"})
    assert not out["ready"] and any(c["status"] == "unknown" for c in out["checks"])
    assert "slicing profiles" in svc_note(s, out)


def svc_note(s, out):
    return json.dumps(s.store.revision(out["design"], out["revision"])["checks"])


# ------------------------------------------------------------------------------------ exports
async def test_exports_are_stored_with_the_revision_and_match_what_was_checked(svc):
    first = await svc.create_design({"part": part(TRAY)}, ENTRY)
    for fmt in ("step", "stl", "3mf", "glb"):
        p, name = svc.export_file(first["design"], first["revision"], fmt)
        assert p.is_file() and p.stat().st_size > 500 and name.endswith(f"-r1.{fmt}")
    rec = svc.store.revision(first["design"], first["revision"])
    assert rec["stamp"]["kernel_version"] == "0.13.0" and rec["stamp"]["font"]["sha256"]
    with pytest.raises(CadError) as e:
        svc.export_file(first["design"], first["revision"], "dwg")
    assert e.value.status == 422


async def test_the_same_part_exports_the_same_bytes_in_two_different_designs(svc):
    a = await svc.create_design({"part": part(TRAY)}, ENTRY)
    b = await svc.create_design({"part": part(TRAY)}, ENTRY)
    for fmt in ("step", "stl", "3mf", "glb"):
        pa, _ = svc.export_file(a["design"], a["revision"], fmt)
        pb, _ = svc.export_file(b["design"], b["revision"], fmt)
        assert pa.read_bytes() == pb.read_bytes(), fmt


# ------------------------------------------------------------------------------------ the AI path
def edits(*pairs):
    return {"edits": [{"key": k, "value": v, "why": "asked"} for k, v in pairs], "rationale": "Made it so.",
            "confidence": 0.8, "refused": None}


async def test_the_ai_changes_numbers_inside_their_ranges_and_the_change_is_recorded_as_the_ais(svc):
    first = await svc.create_design({"part": part(TRAY)}, ENTRY)
    prov = ScriptedProvider(json_out=edits(("base.size.2", 45), ("base.wall", 3.0), ("base.id", "hack"), ("base.size.0", 9999)))
    out = await svc.revise(first["design"], {"instruction": "make it taller with thicker walls"}, ENTRY, prov)
    assert out["changed"] and out["source"] == "ai" and out["dimensions_mm"][2] == 45
    assert out["ai"]["rationale"] == "Made it so." and {d["key"] for d in out["ai"]["dropped"]} == {"base.id", "base.size.0"}
    op = out["part"]["ops"][0]
    assert op["wall"] == 3.0 and op["size"] == [120.0, 60.0, 45] and op["id"] == "base"
    sent = json.loads(prov.calls[0][1])
    assert "base.size.2" in sent["context"]["allowed"] and "base.text" not in sent["context"]["allowed"]
    assert "make it taller" in sent["goal"]


async def test_the_ai_cannot_flip_a_step_between_adding_and_cutting_or_touch_words(svc):
    """MUTATION: drop the `mode` exclusion in ai.allowed_specs. A model that could turn the finger scoop from a cut
    into an add would be changing WHAT the part is, not how big."""
    doc = part(TRAY, {"id": "scoop", "op": "box", "mode": "cut", "size": [20, 6, 10], "at": [0, -29, 10]},
               {"id": "words", "op": "emboss_text", "text": "Mine", "size": 6, "face": "back"})
    first = await svc.create_design({"part": doc}, ENTRY)
    prov = ScriptedProvider(json_out=edits(("scoop.mode", "add"), ("words.text", "Hacked"), ("words.size", 5)))
    out = await svc.revise(first["design"], {"instruction": "tidy it"}, ENTRY, prov)
    allowed = json.loads(prov.calls[0][1])["context"]["allowed"]
    assert "scoop.mode" not in allowed and "words.text" not in allowed and "words.size" in allowed
    assert {d["key"] for d in out["ai"]["dropped"]} == {"scoop.mode", "words.text"}
    ops = {o["id"]: o for o in out["part"]["ops"]}
    assert ops["scoop"]["mode"] == "cut" and ops["words"]["text"] == "Mine" and ops["words"]["size"] == 5


async def test_an_ai_change_that_breaks_the_part_as_a_whole_is_refused_with_the_schemas_own_sentence(svc):
    first = await svc.create_design({"part": part(TRAY)}, ENTRY)
    prov = ScriptedProvider(json_out=edits(("base.wall", 30)))      # in range alone, but leaves no room inside
    asked = len(svc.kernel.calls)
    with pytest.raises(CadError) as e:
        await svc.revise(first["design"], {"instruction": "much thicker walls"}, ENTRY, prov)
    assert e.value.status == 422 and "leave no room inside" in e.value.reason
    assert len(svc.kernel.calls) == asked, "an invalid part must be refused before the kernel is ever asked to build it"
    assert len(svc.store.revisions(first["design"])) == 1


async def test_an_ai_refusal_or_empty_answer_changes_nothing(svc):
    first = await svc.create_design({"part": part(TRAY)}, ENTRY)
    refuse = ScriptedProvider(json_out={"edits": [], "rationale": "", "confidence": 0.2,
                                        "refused": "That needs a new feature, not a new size."})
    out = await svc.revise(first["design"], {"instruction": "add a lid"}, ENTRY, refuse)
    assert out["changed"] is False and "new feature" in out["message"] and "Nothing was changed" in out["message"]
    assert len(svc.store.revisions(first["design"])) == 1


async def test_no_provider_and_a_failing_provider_are_plain_errors_and_the_typed_route_still_works(svc):
    first = await svc.create_design({"part": part(TRAY)}, ENTRY)
    with pytest.raises(CadError) as e:
        await svc.revise(first["design"], {"instruction": "taller"}, ENTRY, None)
    assert e.value.status == 422 and "No AI is set up" in e.value.reason
    with pytest.raises(CadError) as e:
        await svc.revise(first["design"], {"instruction": "taller"}, ENTRY, ScriptedProvider(error=RuntimeError("down")))
    assert e.value.status == 502 and "did not answer" in e.value.reason
    ok = await svc.revise(first["design"], {"change": {"type": "set", "values": {"base.size.2": 31}}}, ENTRY)
    assert ok["changed"]


# ------------------------------------------------------------------------------------ print time
class FakeSlicer:
    """Just enough of SlicerService for the job: records what it was asked and answers with a chosen time."""
    def __init__(self, seconds=3723, state="done", orca=True, tmp=None, header=None):
        self.seconds, self.state, self.submitted, self.header, self.tmp = seconds, state, [], header, tmp
        self.orca_path = str(tmp / "orca") if tmp and orca else "/nonexistent/orca"
        if tmp and orca:
            (tmp / "orca").write_text("x")

    def presets_for(self, entry):
        return {"machine": [{"name": "Bambu Lab A1 0.4 nozzle", "vendor": "BBL", "printer_variant": "0.4"}],
                "process": [{"name": "0.12mm Fine @BBL A1", "compatible": "yes"},
                            {"name": "0.20mm Standard @BBL A1", "compatible": "yes"}],
                "filament": [{"name": "Bambu PETG @BBL A1", "compatible": "yes"},
                             {"name": "Generic PLA @BBL A1", "compatible": "yes"}]}

    async def submit(self, body, printer=None):
        self.submitted.append(body)
        gcode = None
        if self.header is not None:
            gcode = str(self.tmp / "plate_1.gcode")
            Path(gcode).write_text(self.header)
        res = type("R", (), {"predicted_time_s": self.seconds, "filament_g": 41.5, "error": None, "gcode_path": gcode})()
        return type("J", (), {"id": "sj1", "state": self.state, "result": res, "message": "boom" if self.state == "failed" else ""})()


async def wait(job, svc):
    for _ in range(200):
        if job.state in ("done", "failed"):
            return job
        await __import__("asyncio").sleep(0.01)
    raise AssertionError("job did not finish")


async def test_print_time_is_the_slicers_number_for_the_chosen_profile_and_compared_with_the_limit(svc, tmp_path):
    fs = FakeSlicer(seconds=23 * 3600 + 30 * 60, tmp=tmp_path)
    svc._slicer = lambda: fs
    first = await svc.create_design({"part": part(TRAY)}, ENTRY)
    job = await wait(await svc.print_time_for_revision(first["design"], first["revision"], ENTRY, 24), svc)
    t = job.items[0]["print_time"]
    assert t["seconds"] == 84600 and t["hours"] == 23.5 and t["within_limit"] is True and t["filament_g"] == 41.5
    assert "23 h 30 min" in t["sentence"] and "inside your 24 hour limit" in t["sentence"]
    assert job.items[0]["profile"] == {"machine": "Bambu Lab A1 0.4 nozzle", "process": "0.20mm Standard @BBL A1",
                                       "filament": "Generic PLA @BBL A1"}
    sent = fs.submitted[0]
    assert sent["model_path"].endswith("geometry.stl") and sent["vendor"] == "BBL"
    over = FakeSlicer(seconds=25 * 3600, tmp=tmp_path)
    svc._slicer = lambda: over
    job = await wait(await svc.print_time_for_revision(first["design"], first["revision"], ENTRY, 24), svc)
    assert job.items[0]["print_time"]["within_limit"] is False and "over your 24 hour limit" in job.items[0]["print_time"]["sentence"]


REAL_ORCA_HEADER = ("; HEADER_BLOCK_START\n; generated by OrcaSlicer 2.4.2 on 2026-10-02 at 20:33:43\n"
                    "; model printing time: 6h 29m 54s; total estimated time: 6h 36m 11s\n"
                    "; estimated first layer printing time (normal mode) = 6m 16s\n; total layer number: 625\n")


async def test_the_real_orca_writes_its_total_in_the_header_and_that_is_the_slicers_number_we_read(svc, tmp_path):
    """MUTATION: delete the header fallback. Against the real OrcaSlicer 2.4.2 `predicted_time_s` is always None (the
    runner reads only a footer line that Orca does not write), so every answer would be 'unknown'."""
    svc._slicer = lambda: FakeSlicer(seconds=None, tmp=tmp_path, header=REAL_ORCA_HEADER)
    first = await svc.create_design({"part": part(TRAY)}, ENTRY)
    job = await wait(await svc.print_time_for_revision(first["design"], first["revision"], ENTRY, 24), svc)
    t = job.items[0]["print_time"]
    assert t["seconds"] == 6 * 3600 + 36 * 60 + 11 and t["source"] == "gcode_header" and t["within_limit"] is True
    assert "6 h 36 min" in t["sentence"]
    svc._slicer = lambda: FakeSlicer(seconds=None, tmp=tmp_path, header="; HEADER_BLOCK_START\n; no time here\n")
    job = await wait(await svc.print_time_for_revision(first["design"], first["revision"], ENTRY, 24), svc)
    t = job.items[0]["print_time"]
    assert t["status"] == "unknown" and t["hours"] is None and "did not report a time" in t["sentence"]
    svc._slicer = lambda: FakeSlicer(seconds=3600, tmp=tmp_path, header=REAL_ORCA_HEADER)       # the slicer's own wins
    job = await wait(await svc.print_time_for_revision(first["design"], first["revision"], ENTRY, 24), svc)
    assert job.items[0]["print_time"]["seconds"] == 3600 and job.items[0]["print_time"]["source"] == "slicer"


async def test_without_a_slicer_the_print_time_is_unknown_in_the_words_the_brief_asked_for(svc):
    first = await svc.create_design({"part": part(TRAY)}, ENTRY)
    job = await wait(await svc.print_time_for_revision(first["design"], first["revision"], ENTRY, 24), svc)
    t = job.items[0]["print_time"]
    assert t["status"] == "unknown" and t["hours"] is None and t["sentence"] == "I cannot tell you the print time without the slicer."


async def test_a_slicer_with_no_binary_or_a_failed_slice_or_no_profile_is_unknown_with_the_reason(svc, tmp_path):
    first = await svc.create_design({"part": part(TRAY)}, ENTRY)
    for fs, frag in ((FakeSlicer(orca=False, tmp=tmp_path), "OrcaSlicer is not installed"),
                     (FakeSlicer(state="failed", tmp=tmp_path), "could not give a time"),
                     (FakeSlicer(seconds=None, tmp=tmp_path), "did not report a time")):
        svc._slicer = lambda fs=fs: fs
        job = await wait(await svc.print_time_for_revision(first["design"], first["revision"], ENTRY, 24), svc)
        t = job.items[0]["print_time"]
        assert t["status"] == "unknown" and t["hours"] is None and frag in t["sentence"], t
    nope = FakeSlicer(tmp=tmp_path)
    nope.presets_for = lambda e: {"machine": [], "process": [], "filament": []}
    svc._slicer = lambda: nope
    job = await wait(await svc.print_time_for_revision(first["design"], first["revision"], ENTRY, 24), svc)
    assert "do not have slicing profiles for the A1" in job.items[0]["print_time"]["sentence"] and not nope.submitted


async def test_print_time_for_every_option_in_a_set(svc, tmp_path):
    svc._slicer = lambda: FakeSlicer(seconds=7200, tmp=tmp_path)
    out = await svc.options({**DESK_BRIEF, "printer": "a1"}, ENTRY)
    job = await wait(await svc.print_time_for_options(out["option_set"], ENTRY, None), svc)
    assert [i["n"] for i in job.items] == [1, 2, 3]
    assert all(i["print_time"]["hours"] == 2.0 and i["print_time"]["within_limit"] is True for i in job.items)   # brief says 24
    assert len(list((svc._option_dir() / out["option_set"]).glob("option-*.stl"))) == 3
    with pytest.raises(CadError):
        await svc.print_time_for_revision("nope", None, ENTRY, None)
    with pytest.raises(CadError) as e:
        await svc.start_print_time([], None, 24)
    assert e.value.status == 422
