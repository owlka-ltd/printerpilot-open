"""The move from OrcaSlicer 2.4.2 to 2.5.1, settings-list side.

PINNED, each with the MUTATION that makes its test fail:
  * the object/range split follows the OrcaSlicer that slices, not "the newest file" (MUTATION: glob and take the last);
  * ``L_CONTEXT("s", "second")`` is read as the unit ``s`` (MUTATION: drop L_CONTEXT from schema._LWRAP);
  * a saved 2.4.2 name is read under its 2.5.1 name, upstream's own table (MUTATION: skip apply_renames in migrate_stored);
  * a saved on/off arc fitting reads as the choice Orca reads (MUTATION: empty schema.LEGACY_VALUES);
  * a saved setting 2.5.1 does not have is left out AND said (MUTATION: drop the note in migrate_stored);
  * the presets file is never rewritten by reading it (MUTATION: _save inside MyPresetStore.list);
  * past prints' settings are read for 2.5.1 before they are compared (MUTATION: ignore ``migrate`` in learned_fixes).
"""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from printerpilot_hub import paths
from printerpilot_hub.adapt import memory
from printerpilot_hub.slicer import intent as intent_mod
from printerpilot_hub.slicer import object_settings as O
from printerpilot_hub.slicer import orca_choice
from printerpilot_hub.slicer import schema as S
from printerpilot_hub.slicer.my_presets import MyPresetStore
from printerpilot_hub.slicer.service import SlicerService

from test_queue import hub  # noqa: F401

DATA = Path(S.__file__).with_name("data")
V251 = S.load_schema(DATA / "orca-schema-v2.5.1.facts.json")
V242 = S.load_schema(DATA / "orca-schema-v2.4.2.facts.json")


# ------------------------------------------------------------------------------------------ which object keys
def test_the_object_split_is_the_one_for_the_orcaslicer_that_slices(isolated_dirs):
    assert O.object_keys_path() == DATA / "orca-object-keys-v2.5.1.json"
    obj, rng = O.object_and_region_keys()
    assert {"extra_brim_width", "leading_brim_length"} <= obj and {"adaptive_infill_mode", "top_layer_direction"} <= rng
    (paths.config_dir() / orca_choice.FLAG_FILE).write_text("")          # the way back to 2.4.2
    assert O.object_keys_path() == DATA / "orca-object-keys-v2.4.2.json"
    obj, rng = O.object_and_region_keys()
    assert "extra_brim_width" not in obj and "adaptive_infill_mode" not in rng and "wall_loops" in obj


def test_an_object_split_can_be_asked_for_by_tag_and_a_missing_one_refuses_everything():
    assert O.object_keys_path("v2.4.2") == O.object_keys_path("2.4.2") == DATA / "orca-object-keys-v2.4.2.json"
    assert O.object_keys_path("v9.9.9") is None and O.object_and_region_keys("v9.9.9") == (frozenset(), frozenset())


def test_the_2_5_1_object_split_only_adds_to_2_4_2s():
    a = json.loads((DATA / "orca-object-keys-v2.4.2.json").read_text())
    b = json.loads((DATA / "orca-object-keys-v2.5.1.json").read_text())
    assert b["orca_tag"] == "v2.5.1" and b["source_sha256"] == "8189a900f455ebeadc0870d56a7a55c080c7d36b643a041c3177b75bc67a3ad7"
    assert set(a["object"]) <= set(b["object"]) and set(a["region"]) <= set(b["region"])
    assert (len(b["object"]), len(b["region"])) == (134, 208)
    # The same three names outside the settings list as on 2.4.2: two upstream commented out (counted, as the 2.4.2 file
    # was made) and two C++ fields whose setting has another name (wall_infill_order; ironing_direction -> ironing_angle).
    stray = {"adaptive_layer_height", "independent_support_layer_height", "ironing_direction", "wall_infill_order"}
    assert set(b["object"]) | set(b["region"]) <= set(V251.keys) | stray


# ------------------------------------------------------------------------------------------ the generator
def test_l_context_gives_the_unit_and_the_label():
    src = '''
void PrintConfigDef::init_fff_params()
{
    def = this->add("slow_down_layer_time", coFloats);
    def->label = L("Layer time");
    def->sidetext = L_CONTEXT("s", "second");	// seconds
    def->mode = comAdvanced;
    def->set_default_value(new ConfigOptionFloats{ 5. });

    def           = this->add("input_shaping_freq_x", coFloat);
    def->label    = L_CONTEXT("X", "Axis");
    def->sidetext = L("Hz");
    def->mode     = comExpert;
    def->set_default_value(new ConfigOptionFloat(0));
}
'''
    k = S.build_schema(src, "v0.0.1").keys
    assert k["slow_down_layer_time"].unit == "s" and k["slow_down_layer_time"].sidetext == "s"
    assert k["input_shaping_freq_x"].label == "X" and k["input_shaping_freq_x"].confidence == "high"


def test_the_bundled_2_5_1_list_keeps_the_units_and_names_2_4_2_had():
    for key in ("slow_down_layer_time", "fan_cooling_layer_time", "machine_tool_change_time"):
        assert V251.keys[key].unit == "s", key
    for key in ("input_shaping_freq_x", "input_shaping_damp_y"):
        assert V251.keys[key].confident, key


# ------------------------------------------------------------------------------------------ settings saved under 2.4.2
def test_a_saved_2_4_2_name_is_read_under_its_2_5_1_name():
    saved = {"tpms_adaptive": "lobes", "is_ixex": "0", "layer_height": "0.2"}
    m = S.migrate_stored(saved, V251)
    assert m.settings == {"adaptive_infill_mode": "lobes", "is_imex": "0", "layer_height": "0.2"}
    assert m.renamed == {"tpms_adaptive": "adaptive_infill_mode", "is_ixex": "is_imex"} and not m.notes
    assert saved == {"tpms_adaptive": "lobes", "is_ixex": "0", "layer_height": "0.2"}       # never mutated


def test_a_saved_on_off_arc_fitting_reads_as_the_choice_orca_reads():
    assert S.migrate_stored({"enable_arc_fitting": "1"}, V251).settings == {"enable_arc_fitting": "enabled"}
    assert S.migrate_stored({"enable_arc_fitting": ["0"]}, V251).settings == {"enable_arc_fitting": ["disabled"]}
    assert S.migrate_stored({"enable_arc_fitting": True}, V251).settings == {"enable_arc_fitting": "enabled"}
    m = S.migrate_stored({"enable_arc_fitting": "sparse_infill"}, V251)
    assert m.settings == {"enable_arc_fitting": "sparse_infill"} and not m.values_fixed
    # 2.4.2 (the way back) still has it as on/off: the stored value is left alone.
    assert S.migrate_stored({"enable_arc_fitting": "1"}, V242).settings == {"enable_arc_fitting": "1"}


def test_a_saved_setting_2_5_1_does_not_have_is_left_out_and_said():
    m = S.migrate_stored({"silent_mode": "0", "wall_loops": "3"}, V251)
    assert m.settings == {"wall_loops": "3"} and m.removed == ["silent_mode"]
    assert m.notes == ["OrcaSlicer 2.5.1 has no setting called Silent mode, so that saved change is not used."]
    assert S.migrate_stored({"silent_mode": "0"}, V251, {"silent_mode": "Quiet mode"}).notes[0].startswith(
        "OrcaSlicer 2.5.1 has no setting called Quiet mode,")                    # the app's own name when it has one
    # And the other way: a 2.5.1 setting read while set back to 2.4.2.
    back = S.migrate_stored({"adaptive_infill_mode": "lobes"}, V242)
    assert back.settings == {} and back.notes[0].startswith("OrcaSlicer 2.4.2 has no setting called Adaptive infill mode")


def test_reading_saved_presets_for_2_5_1_never_rewrites_the_file(tmp_path):
    p = tmp_path / "my_slicer_presets.json"
    saved = {"version": 1, "presets": [{"id": "A", "name": "Old", "printer": "u1", "updated_at": "2026-10-01T00:00:00Z",
                                        "overrides": {"tpms_adaptive": "lobes", "silent_mode": "1", "wall_loops": "4"}}]}
    p.write_text(json.dumps(saved))
    before = p.read_bytes()
    s = MyPresetStore(p)

    def migrate(ov):
        m = S.migrate_stored(ov, V251)
        return m.settings, m.notes
    got = s.list("u1", migrate)[0]
    assert got["overrides"] == {"adaptive_infill_mode": "lobes", "wall_loops": "4"}
    assert got["setting_notes"] == ["OrcaSlicer 2.5.1 has no setting called Silent mode, so that saved change is not used."]
    assert p.read_bytes() == before
    assert s.list("u1")[0]["overrides"] == saved["presets"][0]["overrides"] and "setting_notes" not in s.list()[0]


async def test_the_presets_route_reads_saved_presets_for_the_orcaslicer_that_slices(hub, tmp_path):
    hub.ctx.slicer = SlicerService()
    hub.ctx.my_presets = MyPresetStore(tmp_path / "my_slicer_presets.json")
    hub.ctx.my_presets.path.write_text(json.dumps({"version": 1, "presets": [
        {"id": "A", "name": "Old", "printer": "u1", "overrides": {"tpms_interior_density": "20%", "silent_mode": "0"}}]}))
    j = await (await hub.get("/v1/slicer/my-presets", headers=hub.h)).json()
    p = j["presets"][0]
    assert p["overrides"] == {"adaptive_infill_interior_density": "20%"}
    assert p["setting_notes"] == ["OrcaSlicer 2.5.1 has no setting called Silent mode, so that saved change is not used."]


# ------------------------------------------------------------------------------------------ past prints (print memory)
class _Ledger:
    def __init__(self, good, bad):
        self.blobs = {"g": good, "b": bad}

    def memory_for(self, **_):
        return [{"attempt_id": "G", "settings_sha256": "g", "usable_objects": 22, "attempted_objects": 24, "started_at": "2"},
                {"attempt_id": "B", "settings_sha256": "b", "usable_objects": 6, "attempted_objects": 24, "started_at": "1"}]

    def settings_blob(self, sha):
        return self.blobs[sha]


def test_past_prints_are_read_for_2_5_1_before_they_are_compared():
    im = intent_mod.load()
    good = {"outer_wall_speed": "100", "silent_mode": "1", "enable_arc_fitting": "1"}
    bad = {"outer_wall_speed": "200", "silent_mode": "0", "enable_arc_fitting": "1"}
    lf = memory.learned_fixes(_Ledger(good, bad), "mw:1", "u1", im,
                              migrate=lambda d: S.migrate_stored(d, V251))
    assert lf.overrides == {"outer_wall_speed": "100"}
    assert {"key": "silent_mode",
            "reason": "OrcaSlicer 2.5.1 has no setting called Silent mode, so that saved change is not used."} in lf.dropped
    # Without a list to read them for, nothing changes from before.
    assert memory.learned_fixes(_Ledger(good, bad), "mw:1", "u1", im).overrides == {"outer_wall_speed": "100"}


# ------------------------------------------------------------------------------------------ our names for 2.5.1's choices
def test_every_new_2_5_1_choice_reads_as_words_of_ours():
    from printerpilot_hub.slicer import text as X
    assert X.choice_name("enable_arc_fitting", "sparse_infill") == "Infill only"
    assert X.choice_name("brim_type", "leading_edge_only") == "Leading edge only"
    assert X.choice_name("top_surface_pattern", "spiralinset") == "Spiral inwards"
    assert X.group_title("idex-iqex-configuration") == "Independent print heads"
