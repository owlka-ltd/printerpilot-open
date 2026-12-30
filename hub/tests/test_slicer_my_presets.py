"""My slicer presets: named sets of setting changes, per printer.

PINNED, each with the MUTATION that makes its test fail:
  * a damaged file is a 503 and is left untouched (MUTATION: treat a bad file as empty in `_load`);
  * an unknown or unsettable override key is a 422 naming it (MUTATION: skip the `known` check in `_overrides`);
  * a name is unique per printer ignoring case, but may repeat across printers (MUTATION: drop `_taken`);
  * the file is mode 0600 (MUTATION: open with 0o644);
  * the routes exist (MUTATION: remove the add_* lines in server.py).
"""
import json
import os
import stat
from types import SimpleNamespace

import pytest

from printerpilot_hub import slicer
from printerpilot_hub.slicer import my_presets as mp
from printerpilot_hub.slicer.my_presets import MyPresetStore, PresetError

from test_queue import hub  # noqa: F401
from platform_marks import assert_private

KEYS = {"layer_height", "nozzle_temperature", "sparse_infill_density"}


def known(k):
    return k in KEYS


def store(tmp_path):
    return MyPresetStore(tmp_path / "my_slicer_presets.json")


def body(**kw):
    return {"name": "Alex PETG strong", "printer": "u1", "overrides": {"layer_height": 0.2}, **kw}


def test_create_list_update_delete(tmp_path):
    s = store(tmp_path)
    assert s.list() == []
    a = s.create(body(vendor="Snapmaker", filament=["PETG"], note="walls"), known)
    assert a["id"] and a["created_at"] == a["updated_at"] and a["filament"] == ["PETG"]
    b = s.create(body(name="  Fast   draft ", overrides={}), known)
    assert b["name"] == "Fast draft" and b["overrides"] == {}
    assert [p["id"] for p in s.list()] == [b["id"], a["id"]]            # newest-updated first
    up = s.update(a["id"], {"overrides": {"nozzle_temperature": [250, 250]}, "note": None}, known)
    assert up["overrides"] == {"nozzle_temperature": [250, 250]} and "note" not in up and up["name"] == a["name"]
    assert s.list()[0]["id"] == a["id"]                                  # touched, so now newest
    s.delete(b["id"])
    assert [p["id"] for p in s.list()] == [a["id"]]
    with pytest.raises(PresetError) as e:
        s.delete(b["id"])
    assert e.value.status == 404
    with pytest.raises(PresetError) as e:
        s.update("nope", {"note": "x"}, known)
    assert e.value.status == 404


def test_list_filters_by_printer(tmp_path):
    s = store(tmp_path)
    s.create(body(), known)
    s.create(body(printer="sv08-max"), known)
    assert len(s.list()) == 2 and [p["printer"] for p in s.list("u1")] == ["u1"]


def test_duplicate_name_is_409_per_printer_case_insensitive(tmp_path):
    s = store(tmp_path)
    s.create(body(), known)
    with pytest.raises(PresetError) as e:
        s.create(body(name="alex petg STRONG"), known)
    assert e.value.status == 409 and e.value.fix
    s.create(body(printer="sv08-max"), known)                            # another printer: fine
    other = s.create(body(name="Other"), known)
    with pytest.raises(PresetError) as e:
        s.update(other["id"], {"name": "ALEX PETG strong"}, known)
    assert e.value.status == 409
    assert s.update(other["id"], {"name": "OTHER"}, known)["name"] == "OTHER"   # renaming to itself's case is fine


def test_unknown_key_is_422_naming_up_to_five(tmp_path):
    s = store(tmp_path)
    with pytest.raises(PresetError) as e:
        s.create(body(overrides={f"bogus_{i}": 1 for i in range(8)} | {"layer_height": 0.2}), known)
    assert e.value.status == 422
    assert "bogus_0" in e.value.reason and "bogus_4" in e.value.reason and "bogus_5" not in e.value.reason
    assert s.list() == []
    with pytest.raises(PresetError) as e:
        s.create(body(overrides={"layer_height": {"a": 1}}), known)
    assert e.value.status == 422


def test_validation_of_name_printer_note(tmp_path):
    s = store(tmp_path)
    for bad in (body(name="  "), body(name="x" * 61), body(printer=""), body(note="n" * 301), body(overrides=[1])):
        with pytest.raises(PresetError) as e:
            s.create(bad, known)
        assert e.value.status == 422
    no_printer = body()
    del no_printer["printer"]
    with pytest.raises(PresetError):
        s.create(no_printer, known)


def test_damaged_file_is_503_and_left_untouched(tmp_path):
    s = store(tmp_path)
    s.path.write_text("{not json", encoding="utf-8")
    for call in (s.list, lambda: s.create(body(), known), lambda: s.update("x", {}, known), lambda: s.delete("x")):
        with pytest.raises(PresetError) as e:
            call()
        assert e.value.status == 503
    assert s.path.read_text(encoding="utf-8") == "{not json"
    s.path.write_text(json.dumps({"presets": [{"id": "a"}]}), encoding="utf-8")   # wrong shape too
    with pytest.raises(PresetError) as e:
        s.list()
    assert e.value.status == 503


def test_file_is_mode_0600(tmp_path):
    s = store(tmp_path)
    old = os.umask(0)                      # a permissive umask, so only the code's own mode can make it 0600
    try:
        s.create(body(), known)
    finally:
        os.umask(old)
    assert_private(s.path)


def test_limits(tmp_path, monkeypatch):
    s = store(tmp_path)
    monkeypatch.setattr(mp, "MAX_PRESETS", 2)
    s.create(body(name="a"), known)
    s.create(body(name="b"), known)
    with pytest.raises(PresetError) as e:
        s.create(body(name="c"), known)
    assert e.value.status == 422 and len(s.list()) == 2
    monkeypatch.setattr(mp, "MAX_OVERRIDES", 1)
    with pytest.raises(PresetError) as e:
        s.update(s.list()[0]["id"], {"overrides": {"layer_height": 1, "nozzle_temperature": 2}}, known)
    assert e.value.status == 422


# ---- routes ---------------------------------------------------------------------------------------------
@pytest.fixture
def routed(hub, tmp_path):
    keys = {k: SimpleNamespace(settable=(k != "readonly_key")) for k in KEYS | {"readonly_key"}}
    hub.ctx.slicer = SimpleNamespace(schema=lambda: SimpleNamespace(keys=keys))
    hub.ctx.my_presets = store(tmp_path)
    return hub


async def test_routes_round_trip(routed):
    h = routed
    r = await h.post("/v1/slicer/my-presets", json=body(), headers=h.h)
    assert r.status == 201, await r.text()
    p = await r.json()
    assert p["name"] == "Alex PETG strong" and p["overrides"] == {"layer_height": 0.2}
    r = await h.post("/v1/slicer/my-presets", json=body(printer="sv08-max"), headers=h.h)
    assert r.status == 201
    assert len((await (await h.get("/v1/slicer/my-presets", headers=h.h)).json())["presets"]) == 2
    got = (await (await h.get("/v1/slicer/my-presets?printer=u1", headers=h.h)).json())["presets"]
    assert [x["id"] for x in got] == [p["id"]]
    r = await h.put(f"/v1/slicer/my-presets/{p['id']}", json={"name": "Renamed"}, headers=h.h)
    assert r.status == 200 and (await r.json())["name"] == "Renamed"
    assert (await h.put("/v1/slicer/my-presets/nope", json={"name": "x"}, headers=h.h)).status == 404
    r = await h.delete(f"/v1/slicer/my-presets/{p['id']}", headers=h.h)
    assert r.status == 200 and await r.json() == {"deleted": p["id"]}
    assert (await h.delete(f"/v1/slicer/my-presets/{p['id']}", headers=h.h)).status == 404


async def test_routes_refuse_unsettable_duplicate_and_bad_json(routed):
    h = routed
    r = await h.post("/v1/slicer/my-presets", json=body(overrides={"readonly_key": 1}), headers=h.h)
    assert r.status == 422 and "readonly_key" in (await r.json())["reason"]
    r = await h.post("/v1/slicer/my-presets", json=body(overrides={"nope": 1}), headers=h.h)
    assert r.status == 422
    assert (await h.post("/v1/slicer/my-presets", json=body(), headers=h.h)).status == 201
    r = await h.post("/v1/slicer/my-presets", json=body(), headers=h.h)
    assert r.status == 409 and (await r.json())["fix"]
    r = await h.post("/v1/slicer/my-presets", data="[1]", headers=h.h)
    assert r.status == 400
    assert (await h.get("/v1/slicer/my-presets")).status in (401, 403)


async def test_route_damaged_file_is_503(routed):
    routed.ctx.my_presets.path.write_text("garbage")
    assert (await routed.get("/v1/slicer/my-presets", headers=routed.h)).status == 503
    assert routed.ctx.my_presets.path.read_text() == "garbage"
