"""Carry the INTENT, never the settings (docs/SPEC-ADAPT-FLOW.md section 3): classes, tier mapping, departures."""
import json

import pytest

from printerpilot_hub.adapt import classes as C
from printerpilot_hub.adapt import plan as P
from printerpilot_hub.slicer import intent as intent_mod
from printerpilot_hub.slicer.profiles import ProfileStore
from slicer_helpers import make_profiles
from adapt_helpers import add_vendors, a1_settings, U1


@pytest.fixture
def store(tmp_path):
    root = make_profiles(tmp_path / "profiles")
    add_vendors(root)
    return ProfileStore(root, rename_map={"enable_wipe_tower": "enable_prime_tower"})


@pytest.fixture
def cl():
    return C.load()


# ------------------------------------------------------------------------------------------ the classification
def test_the_named_machine_keys_are_machine_and_the_named_intent_keys_are_intent(cl):
    for k in ("machine_start_gcode", "machine_end_gcode", "printable_area", "default_acceleration", "gcode_flavor",
              "nozzle_diameter", "retraction_length", "outer_wall_speed", "machine_max_acceleration_x",
              "travel_speed", "nozzle_temperature", "printer_model", "machine_max_jerk_x"):
        assert cl.classify(k).cls == C.MACHINE, k
    for k in ("layer_height", "wall_loops", "sparse_infill_density", "sparse_infill_pattern", "enable_support",
              "support_type", "brim_type", "top_shell_layers"):
        assert cl.classify(k).cls == C.INTENT, k


def test_a_key_nobody_classified_is_unknown_not_carried(cl):
    assert cl.classify("some_future_orca_option").cls == C.UNKNOWN
    assert cl.split({"some_future_orca_option": "1", "wall_loops": "3"})[C.UNKNOWN] == {"some_future_orca_option": "1"}


def test_no_intent_key_can_also_be_machine(cl):
    assert all(cl.classify(k).cls == C.INTENT for k in cl.intent_keys())


def test_the_loader_refuses_a_file_that_calls_one_key_both(tmp_path):
    doc = json.loads(C.CLASSES_PATH.read_text())
    doc["intent"]["default_acceleration"] = "quality"
    p = tmp_path / "c.json"
    p.write_text(json.dumps(doc))
    with pytest.raises(C.ClassesError, match="default_acceleration"):
        C.load(p)


def test_the_classification_is_versioned_data(cl):
    assert cl.version == json.loads(C.CLASSES_PATH.read_text())["version"] and cl.version


def test_every_key_in_the_ai_intent_map_that_is_a_speed_or_temperature_is_machine_here(cl):
    """The assistant may PROPOSE a speed; a SOURCE FILE may never CARRY one."""
    im = intent_mod.load()
    for k in ("outer_wall_speed", "default_acceleration", "nozzle_temperature", "retraction_length", "travel_speed"):
        assert im.allows(k) and cl.classify(k).cls == C.MACHINE


# ------------------------------------------------------------------------------------------ quality tier
@pytest.mark.parametrize("name,expect", [
    ("0.20mm Standard @Bambu Lab A1 0.4 nozzle", (0.2, "Standard")),
    ("0.20 Standard @Snapmaker U1 (0.4 nozzle)", (0.2, "Standard")),
    ("0.16mm Optimal @BBL X1C", (0.16, "Optimal")),
    ("Generic thing", (None, None)), ("", (None, None)), (None, (None, None))])
def test_quality_ids_parse(name, expect):
    assert P.parse_quality(name) == expect


def presets(store):
    return store.presets_for({"id": "u1", "name": "U1", "family": "moonraker", "brand": "snapmaker", "model": "u1",
                              "shape": "toolchanger"})


def test_the_tier_maps_to_the_targets_own_profile(store):
    v, name, how, note = P.choose_process(presets(store), "Snapmaker U1 (0.4 nozzle)", 0.4, 0.2, "Standard")
    assert (name, how) == ("0.20 Standard @Snapmaker U1 (0.4 nozzle)", "exact")


def test_a_tier_the_target_has_at_another_layer_height_is_used_and_explained(store):
    _v, name, how, note = P.choose_process(presets(store), "Snapmaker U1 (0.4 nozzle)", 0.4, 0.18, "Optimal")
    assert (name, how) == ("0.16 Optimal @Snapmaker U1 (0.4 nozzle)", "tier-nearest-layer") and "0.16" in note


def test_a_tier_the_target_lacks_falls_back_to_standard_and_says_so(store):
    _v, name, how, note = P.choose_process(presets(store), "Snapmaker U1 (0.4 nozzle)", 0.4, 0.2, "Strength")
    assert name.startswith("0.20 Standard") and how == "layer-standard" and "Strength" in note


def test_a_file_with_no_tier_starts_from_the_targets_standard(store):
    _v, name, how, note = P.choose_process(presets(store), "Snapmaker U1 (0.4 nozzle)", 0.4, None, None)
    assert name.startswith("0.20 Standard") and how == "default" and "standard" in note


def test_no_profiles_is_a_plain_sentence():
    with pytest.raises(P.PlanError, match="do not have slicing profiles"):
        P.choose_machine({"machine": []}, 0.4)


# ------------------------------------------------------------------------------------------ departures
def deps(store, cl, cfg, **kw):
    t = P.resolve_target(store, presets(store), None)
    keys = set(t.process.settings) | set(t.machine.settings) | {"brim_type", "enable_support", "wall_loops"}
    return P.author_departures(cfg, cl, store, t.process, "toolchanger", "PLA", intent_mod.load(), keys | kw.get("extra", set()))


def test_declared_intent_departures_are_carried(store, cl):
    d = deps(store, cl, a1_settings())
    assert d.values == {"wall_loops": "4", "sparse_infill_density": "25%", "sparse_infill_pattern": "gyroid",
                        "enable_support": "1", "brim_type": "outer_only"}
    assert "lists which settings its author changed" in d.basis


def test_a_declared_MACHINE_key_is_never_carried_even_though_the_file_names_it(store, cl):
    """a1_settings() declares outer_wall_speed among the author's changes. It is a property of the A1."""
    assert "outer_wall_speed" in P.declared_departures(a1_settings())
    d = deps(store, cl, a1_settings())
    assert "outer_wall_speed" not in d.values and not any(k in d.values for k in ("machine_start_gcode", "default_acceleration"))


def test_without_a_declared_list_the_targets_own_profile_is_the_baseline(store, cl):
    cfg = a1_settings(different_settings_to_system=None, wall_loops="3", sparse_infill_density="15%",
                      sparse_infill_pattern="grid", enable_support="0", brim_type="auto_brim", layer_height="0.2",
                      top_shell_layers="5")
    cfg.pop("different_settings_to_system")
    d = deps(store, cl, cfg)
    assert "compared it with your printer's own profile" in d.basis
    assert d.values == {}                                  # everything equals the target default: nothing deliberate


def test_a_departure_outside_the_clamps_is_pulled_in_and_reported(store, cl):
    d = deps(store, cl, a1_settings(wall_loops="40"))
    assert d.values["wall_loops"] == "10"
    assert d.clamped and d.clamped[0]["key"] == "wall_loops" and d.clamped[0]["from_value"] == "40"


def test_a_bad_enum_is_dropped_and_reported_not_carried(store, cl):
    d = deps(store, cl, a1_settings(sparse_infill_pattern="zigzag-9000"))
    assert "sparse_infill_pattern" not in d.values
    assert any(x["key"] == "sparse_infill_pattern" for x in d.dropped)


def test_a_key_the_target_profile_lacks_is_dropped_with_a_reason(store, cl):
    cfg = a1_settings(different_settings_to_system=["top_shell_layers;wall_loops", "", ""])
    d = deps(store, cl, cfg)            # the synthetic U1 process profile has wall_loops but no top_shell_layers
    assert d.values == {"wall_loops": "4"}
    assert d.dropped == [{"key": "top_shell_layers", "reason": "your printer's profile has no such setting"}]


def test_values_compare_as_numbers_not_strings():
    assert P.same_value("0.2", "0.20") and P.same_value(["15%"], "15%") and not P.same_value("15%", "20%")
    assert P.same_value("10", ["10"])
