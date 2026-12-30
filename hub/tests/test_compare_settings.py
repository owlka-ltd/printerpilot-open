"""COMPARE SETTINGS, back on the normal slicer (bring "Compare settings" back).

Compare used to slice a file on the normal OrcaSlicer and on the 2.5 PREVIEW and list what differs; it went with the preview.
The hub keeps two real OrcaSlicers side by side (2.5.1, and 2.4.2 for the way-back flag), so Compare is now the same request
on the one the hub slices with and on THE OTHER ONE (orca_choice.other), each with its own program, presets, settings list
and --datadir. The apps gate the button on ``can_compare`` from GET /v1/slicer/version, as "Mix a colour" is gated on
``can_mix``. A printer only Bambu Studio slices (the H3C) has no second slicer, and says so.

Every Orca here is a FAKE in a fake app bundle whose Info.plist says its version; nothing real is sliced.
"""
import asyncio
from pathlib import Path

import pytest

from printerpilot_hub import paths
from printerpilot_hub.server import CTX
from printerpilot_hub.slicer import compare as compare_mod
from printerpilot_hub.slicer import orca_choice, runner
from printerpilot_hub.slicer import service as service_mod

from slicer_helpers import make_profiles
from test_h3c_colour_mixing import H3C
from test_orca_version_guard import bundle
from test_slicer_server import BODY, add_sovol, hub, wait_job  # noqa: F401  (hub is the fixture these tests reuse)


def body(hub, **kw):
    return {**BODY, "model_path": str(hub.model), **kw}


@pytest.fixture
def other_orca(hub, monkeypatch):
    """The other installed OrcaSlicer, made up: a fake 2.4.2 app with its own Sovol presets, standing where 2.4.2 lives.
    -> a function that re-makes it reporting another version (to test the version guard)."""
    def make(version="2.4.2", sovol=True):
        name = f"Orca-{version}-{sovol}.app"
        binary = bundle(hub.tmp, version, name)
        root = make_profiles(hub.tmp / name / "Contents" / "Resources" / "profiles")
        if sovol:
            add_sovol(root)
        rel = orca_choice.Release("2.4.2", str(hub.tmp / name), orca_choice.PREVIOUS.schema_file,
                                  orca_choice.PREVIOUS.datadir_name, False)
        monkeypatch.setattr(orca_choice, "PREVIOUS", rel)
        return str(binary)
    make()
    return make


async def finish(hub, cid):
    for _ in range(400):
        j = await (await hub.get(f"/v1/slicer/compare/{cid}", headers=hub.h)).json()
        if j["state"] != "running":
            return j
        await asyncio.sleep(0.05)
    return j


async def test_version_offers_compare_with_the_other_orcaslicer(hub, other_orca):
    v = await (await hub.get("/v1/slicer/version", headers=hub.h)).json()
    assert v["can_compare"] is True and v["can_compare_reason"] is None
    assert v["compare_with"] == "2.4.2" and v["compare_name"] == "OrcaSlicer 2.4.2"
    v = await (await hub.get("/v1/slicer/version?printer=sv08-max", headers=hub.h)).json()
    assert v["can_compare"] is True and v["compare_engine"] == "orcaslicer"


async def test_compare_slices_on_both_orcaslicers_and_says_what_differs(hub, other_orca, monkeypatch):
    other_bin = orca_choice.PREVIOUS.binary
    r = await hub.post("/v1/slicer/compare", json=body(hub), headers=hub.h)
    assert r.status == 202, await r.text()
    j = await finish(hub, (await r.json())["compare_id"])
    assert j["state"] == "done", j
    assert j["with"] == "other" and j["compare_with"] == "2.4.2" and j["used_for_normal_slicing"] is False
    s = j["summary"]
    assert s["normal_orca"] == "2.5.1" and s["preview_orca"] == "2.4.2"
    assert set(s["settings"]) == {"changed", "same_value_new_form", "only_in_preview", "only_in_normal", "counts"}
    assert any("2.4.2" in x for x in s["sentences"])
    a, b = hub.svc.jobs[j["normal_job"]], hub.svc.jobs[j["preview_job"]]
    # the normal slice is exactly an ordinary one
    assert a.engine is None and a.result.command[0] == hub.svc.orca_path
    assert Path(a.result.command[a.result.command.index("--datadir") + 1]) == runner.orca_datadir()
    # the second is the other OrcaSlicer, with ITS presets and ITS --datadir, and is marked as a comparison
    assert b.result.command[0] == other_bin and b.engine.kind == "other"
    assert Path(b.result.command[b.result.command.index("--datadir") + 1]) == orca_choice.PREVIOUS.datadir()
    assert b.engine.store is not hub.svc.profiles()
    assert b.engine.store.root == Path(orca_choice.PREVIOUS.app) / "Contents" / "Resources" / "profiles"
    jb = b.to_dict()
    assert jb["request"]["orca"] == "other" and jb["request"]["orca_version"] == "2.4.2"
    assert any("to compare with the normal slice" in w for w in jb["warnings"])
    # nothing about the hub's own slicing changed
    assert hub.svc.profiles().scopes_from != "v2.4.2"


async def test_a_missing_other_orcaslicer_is_said_and_refused(hub, monkeypatch):
    gone = orca_choice.Release("2.4.2", str(hub.tmp / "Nowhere.app"), orca_choice.PREVIOUS.schema_file,
                               orca_choice.PREVIOUS.datadir_name, False)
    monkeypatch.setattr(orca_choice, "PREVIOUS", gone)
    v = await (await hub.get("/v1/slicer/version", headers=hub.h)).json()
    assert v["can_compare"] is False and "OrcaSlicer 2.4.2 is not installed" in v["can_compare_reason"]
    assert "Install OrcaSlicer 2.4.2" in v["can_compare_fix"]
    r = await hub.post("/v1/slicer/compare", json=body(hub), headers=hub.h)
    assert r.status == 409 and "Nothing was sliced" in (await r.json())["reason"]


async def test_an_other_orcaslicer_of_the_wrong_version_is_not_offered(hub, other_orca):
    other_orca("2.4.1")                              # standing where 2.4.2 should be
    v = await (await hub.get("/v1/slicer/version", headers=hub.h)).json()
    assert v["can_compare"] is False and "2.4.1" in v["can_compare_reason"]
    r = await hub.post("/v1/slicer/compare", json=body(hub), headers=hub.h)
    assert r.status == 409


async def test_set_back_to_242_compares_with_251(hub, other_orca, monkeypatch):
    (paths.config_dir() / orca_choice.FLAG_FILE).write_text("")
    assert orca_choice.other().version == "2.5.1"
    cap = orca_choice.compare_capability()
    assert cap["compare_with"] == "2.5.1" and cap["compare_name"] == "OrcaSlicer 2.5.1"


async def test_the_h3c_has_nothing_to_compare_with(hub, other_orca):
    hub.server.app[CTX].manager.entries["h3c"] = dict(H3C)
    v = await (await hub.get("/v1/slicer/version?printer=h3c", headers=hub.h)).json()
    assert v["can_compare"] is False and v["compare_engine"] == "bambu_studio"
    assert "sliced only by Bambu Studio" in v["can_compare_reason"]
    r = await hub.post("/v1/slicer/compare", json={**body(hub), "printer": "h3c"}, headers=hub.h)
    assert r.status == 409 and "sliced only by Bambu Studio" in (await r.json())["reason"]


async def test_a_mix_is_not_compared(hub, other_orca):
    r = await hub.post("/v1/slicer/compare", json=body(hub, mix=[{"components": [1, 2]}]), headers=hub.h)
    assert r.status == 422 and "cannot mix" in (await r.json())["reason"]


def test_on_windows_compare_is_not_offered():
    cap = orca_choice.compare_capability(windows=True)
    assert cap["can_compare"] is False and "Windows" in cap["can_compare_reason"]


def test_a_value_written_once_per_extruder_is_the_same_either_way_round():
    """2.5.1 is now the FIRST slice and 2.4.2 the second, so the per-extruder form can be on either side."""
    assert compare_mod.same_meaning("50,50,50,50", "50") and compare_mod.same_meaning("50", "50,50,50,50")
    assert compare_mod.same_meaning("enabled", "1") and compare_mod.same_meaning("1", "enabled")
    assert not compare_mod.same_meaning("50,60", "50")


def test_the_other_engine_is_never_the_hubs_own():
    assert orca_choice.other() is not orca_choice.active()
    assert service_mod.OTHER_NOT_FOR_PRINTING.format(version="2.4.2", normal="2.5.1").startswith(
        "This slice was made with OrcaSlicer 2.4.2")


async def test_an_other_orcaslicer_without_the_printers_presets_is_lent_the_hubs_and_says_so_before(hub, other_orca):
    """OrcaSlicer 2.4.2 ships no Snapmaker U1 presets (2.5.1 does): the first real sweep failed AFTER the click with "No
    filament preset named 'Generic PLA @U1 0.4 nozzle'". Now the row says so before the click, and the 2.4.2 slice is
    made with the hub's presets read through 2.4.2's own settings list (measured: 2.4.2 slices the U1 that way)."""
    other_orca(sovol=False)                          # the other version's library has no Sovol at all
    v = await (await hub.get("/v1/slicer/version?printer=sv08-max", headers=hub.h)).json()
    assert v["can_compare"] is True and "has no presets for this printer" in v["compare_note"]
    plain = await (await hub.get("/v1/slicer/version", headers=hub.h)).json()
    assert plain["compare_note"] is None
    r = await hub.post("/v1/slicer/compare", json=body(hub), headers=hub.h)
    assert r.status == 202, await r.text()
    j = await finish(hub, (await r.json())["compare_id"])
    assert j["state"] == "done", j
    assert j["presets_lent"] is True and "used the OrcaSlicer 2.5.1 presets" in j["profiles_note"]
    b = hub.svc.jobs[j["preview_job"]]
    assert b.engine.borrowed and b.result.command[0] == orca_choice.PREVIOUS.binary
    assert b.engine.store.root == hub.svc.profiles().root and b.engine.store is not hub.svc.profiles()
    assert b.engine.store.scopes_from == "v2.4.2"            # read through 2.4.2's own list, not 2.5.1's


async def test_own_presets_are_used_when_the_other_version_has_them(hub, other_orca):
    v = await (await hub.get("/v1/slicer/version?printer=sv08-max", headers=hub.h)).json()
    assert v["compare_note"] is None
    r = await hub.post("/v1/slicer/compare", json=body(hub), headers=hub.h)
    j = await finish(hub, (await r.json())["compare_id"])
    assert j["presets_lent"] is False and not hub.svc.jobs[j["preview_job"]].engine.borrowed


# ------------------------------------------------------------------ found by the Mac sweep on the workshop's U1
WORKSHOP_U1 = {"id": "snapmaker-u1", "name": "Snapmaker U1", "family": "moonraker", "brand": "Snapmaker", "model": "U1"}


def add_snapmaker(root, *, u1_filament=True):
    """The Snapmaker U1 as both OrcaSlicers ship it, in miniature: 2.4.2 has the U1 MACHINE and process but none of the
    U1 filaments 2.5.1 adds (measured against the real bundles)."""
    from slicer_helpers import write_json
    write_json(root / "Snapmaker.json", {
        "name": "Snapmaker", "version": "02.04.00.00",
        "machine_model_list": [{"name": "Snapmaker U1", "sub_path": "machine/m.json"}],
        "machine_list": [{"name": "Snapmaker U1 (0.4 nozzle)", "sub_path": "machine/Snapmaker U1 (0.4 nozzle).json"}],
        "process_list": [{"name": "0.20 Std @U1", "sub_path": "process/0.20 Std @U1.json"}],
        "filament_list": ([{"name": "Generic PLA @U1 0.4 nozzle", "sub_path": "filament/Generic PLA @U1 0.4 nozzle.json"}]
                          if u1_filament else [])})
    write_json(root / "Snapmaker" / "machine" / "Snapmaker U1 (0.4 nozzle).json", {
        "type": "machine", "name": "Snapmaker U1 (0.4 nozzle)", "from": "system", "instantiation": "true",
        "printer_model": "Snapmaker U1", "printer_variant": "0.4", "gcode_flavor": "klipper"})
    write_json(root / "Snapmaker" / "process" / "0.20 Std @U1.json", {
        "type": "process", "name": "0.20 Std @U1", "from": "system", "instantiation": "true", "layer_height": "0.2",
        "compatible_printers": ["Snapmaker U1 (0.4 nozzle)"]})
    if u1_filament:
        write_json(root / "Snapmaker" / "filament" / "Generic PLA @U1 0.4 nozzle.json", {
            "type": "filament", "name": "Generic PLA @U1 0.4 nozzle", "from": "system", "instantiation": "true",
            "inherits": "Generic PLA", "compatible_printers": ["Snapmaker U1 (0.4 nozzle)"]})


async def test_the_workshop_u1_is_lent_presets_and_the_row_says_so_before_the_click(hub, other_orca):
    """The machine-only check said "own presets" for the U1 (2.4.2 HAS the U1 machine), so no note showed and the 2.4.2
    slice failed after the click: "No filament preset named 'Generic PLA @U1 0.4 nozzle'"."""
    add_snapmaker(hub.svc.profiles().root)
    add_snapmaker(Path(orca_choice.PREVIOUS.app) / "Contents" / "Resources" / "profiles", u1_filament=False)
    hub.server.app[CTX].manager.entries["snapmaker-u1"] = dict(WORKSHOP_U1)
    assert hub.svc.lends_presets_for(dict(WORKSHOP_U1)) is True
    v = await (await hub.get("/v1/slicer/version?printer=snapmaker-u1", headers=hub.h)).json()
    assert v["can_compare"] is True and "has no presets for this printer" in v["compare_note"]
    eng = hub.svc.other_engine({"machine": "Snapmaker U1 (0.4 nozzle)", "process": "0.20 Std @U1",
                                "filament": "Generic PLA @U1 0.4 nozzle", "model_path": str(hub.model)},
                               dict(WORKSHOP_U1))
    assert eng.borrowed and eng.store.root == hub.svc.profiles().root


def two_colour_project(path):
    import json
    import zipfile
    from printerpilot_hub.slicer import object_settings, paint
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(object_settings.SETTINGS, "<config/>")
        z.writestr(paint.PROJECT_SETTINGS, json.dumps({"filament_colour": ["#2E7D32", "#C62828"]}))
    return path


async def test_the_other_orcaslicer_gets_one_filament_per_colour_and_the_hubs_slice_is_unchanged(hub, other_orca,
                                                                                                tmp_path, monkeypatch):
    """The two-colour dragon: the app sends one filament, 2.5.1 fills the second from the project, 2.4.2 exits 251
    ("filament_is_support's count 1 not equal to filament_colour's size 2"; measured, and with two it slices)."""
    import json
    import zipfile
    from printerpilot_hub.slicer import paint
    model = two_colour_project(tmp_path / "dragon.3mf")
    b = {**BODY, "model_path": str(model)}
    padded = hub.svc._one_filament_per_colour(b)
    assert padded["filament"] == ["Sov PLA", "Sov PLA"] and b["filament"] == "Sov PLA"
    assert hub.svc._one_filament_per_colour({**b, "filament": ["Sov PLA", "Sov PLA"]})["filament"] == ["Sov PLA"] * 2
    assert hub.svc._one_filament_per_colour(body(hub)) == body(hub)         # not a project: unchanged
    # Colours but no per-object settings file (the made-up workshop's egg): 2.4.2 counts the colours all the same.
    bare = tmp_path / "egg.3mf"
    with zipfile.ZipFile(bare, "w") as z:
        z.writestr(paint.PROJECT_SETTINGS, json.dumps({"filament_colour": ["#6A1B9A", "#FDD835"]}))
    assert hub.svc._one_filament_per_colour({**b, "model_path": str(bare)})["filament"] == ["Sov PLA", "Sov PLA"]
    sent = []

    async def record_then_stub(bd, printer=None, **kw):
        sent.append((bd, kw.get("other")))
        return type("J", (), {"id": f"j{len(sent)}"})()
    monkeypatch.setattr(hub.svc, "submit", record_then_stub)
    await hub.svc.compare(b, None)
    assert sent[0][1] is None and sent[0][0]["filament"] == "Sov PLA"                 # the hub's own slice: as sent
    assert sent[1][1] is not None and sent[1][0]["filament"] == ["Sov PLA", "Sov PLA"]  # 2.4.2: one per colour


@pytest.mark.skipif(not Path("/Applications/OrcaSlicer.app/Contents/Resources/profiles").is_dir()
                    or not Path("/Applications/OrcaSlicer-2.5.1.app/Contents/Resources/profiles").is_dir(),
                    reason="needs the real OrcaSlicer 2.4.2 and 2.5.1 installed side by side (the Mac mini)")
def test_on_the_real_bundles_the_u1_is_lent_presets():
    """Reads preset LISTS only; nothing is sliced."""
    svc = service_mod.SlicerService()
    assert svc.lends_presets_for(dict(WORKSHOP_U1)) is True
