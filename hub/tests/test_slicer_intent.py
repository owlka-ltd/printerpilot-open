"""The intent map: the only settings an LLM may touch, and their hard limits."""
import json
import os
from pathlib import Path

import pytest

from printerpilot_hub.slicer import intent as I
from printerpilot_hub.slicer import schema as S

from fixture_paths import fixture

UPSTREAM = fixture("PC.cpp", env="PRINTERPILOT_PRINTCONFIG_CPP")


@pytest.fixture(scope="module")
def imap():
    return I.load()


def test_map_is_about_thirty_keys_and_versioned(imap):
    assert 28 <= len(imap.keys()) <= 40 and imap.version
    for k in imap.keys():
        e = imap.entry(k)
        assert e["label"] and len(e["meaning"]) > 20, k           # a plain-English meaning for every key


def test_unknown_keys_are_refused_never_passed_through(imap):
    v = imap.check("machine_start_gcode", "M104 S300")
    assert not v.ok and "not a setting the assistant may change" in v.reason
    assert not imap.allows("filament_start_gcode") and not imap.allows("bed_shape")
    assert not any("gcode" in k or "bed_shape" in k or "printable" in k for k in imap.keys())


def test_numbers_are_checked_against_the_class_ranges(imap):
    assert imap.check("nozzle_temperature", 215, None, "PLA").ok
    v = imap.check("nozzle_temperature", 260, None, "PLA")
    assert not v.ok and "190 to 230" in v.reason
    assert imap.check("nozzle_temperature", 260, None, "PETG").ok                   # same value, another filament
    assert imap.check("outer_wall_speed", 250, "corexy_enclosed", "PLA").ok
    assert not imap.check("outer_wall_speed", 250, "bedslinger", "PLA").ok           # printer shape narrows it
    assert not imap.check("outer_wall_speed", 60, "bedslinger", "TPU").ok           # 60 > TPU 40 -> refused
    assert not imap.check("wall_loops", 0).ok and imap.check("wall_loops", 4).value == "4"
    assert not imap.check("wall_loops", 2.5).ok and "whole number" in imap.check("wall_loops", 2.5).reason


def test_clamp_pulls_into_range_and_says_so(imap):
    v = imap.check("nozzle_temperature", 400, None, "PLA", clamp=True)
    assert v.ok and v.clamped and v.value == "230"
    v = imap.check("layer_height", 0.01, clamp=True)
    assert v.ok and v.clamped and v.value == "0.08"
    assert not imap.check("layer_height", 0.01).ok                                   # without clamp it is a refusal
    assert imap.check("layer_height", 0.2).clamped is False


def test_percent_bool_enum_and_vector_inputs(imap):
    assert imap.check("sparse_infill_density", "15%").value == "15%"
    assert imap.check("sparse_infill_density", 15).value == "15%"
    assert not imap.check("sparse_infill_density", "150%").ok
    assert not imap.check("wall_loops", "3%").ok
    assert imap.check("enable_support", True).value == "1" and imap.check("enable_support", "off").value == "0"
    assert not imap.check("enable_support", "maybe").ok
    assert imap.check("sparse_infill_pattern", "gyroid").ok
    bad = imap.check("sparse_infill_pattern", "lava")
    assert not bad.ok and "gyroid" in bad.reason
    assert imap.check("nozzle_temperature", ["210"], None, "PLA").value == "210"      # one-element list unwrapped
    assert not imap.check("wall_loops", True).ok                                       # a bool is not a number


def test_describe_gives_the_llm_limits_for_this_printer_and_filament(imap):
    d = {e["key"]: e for e in imap.describe("bedslinger", "TPU")}
    assert d["outer_wall_speed"]["allowed"] == {"min": 10, "max": 40}
    assert d["sparse_infill_pattern"]["allowed"]["values"][0] == "grid"
    assert all(e["meaning"] for e in d.values())


def test_filament_class():
    assert [I.filament_class(x) for x in ("PLA", "PLA-CF", "PETG", "PET", "ABS", "ASA", "TPU", "TPE", "PA", None)] == \
        ["PLA", "PLA", "PETG", "PETG", "ABS", "ABS", "TPU", "TPU", "OTHER", "OTHER"]


def test_a_bad_map_fails_at_load_not_mid_slice(tmp_path, imap):
    def broken(mutate):
        doc = imap.to_dict()
        mutate(doc)
        p = tmp_path / "m.json"
        p.write_text(json.dumps(doc))
        return p
    with pytest.raises(I.IntentMapError, match="not inside base"):
        I.load(broken(lambda d: d["keys"]["wall_loops"].__setitem__("filaments", {"PLA": {"min": 0, "max": 99}})))
    with pytest.raises(I.IntentMapError, match="unknown filament class"):
        I.load(broken(lambda d: d["keys"]["wall_loops"].__setitem__("filaments", {"UNOBTAINIUM": {"min": 2, "max": 3}})))
    with pytest.raises(I.IntentMapError, match="empty range"):
        I.load(broken(lambda d: d["keys"]["layer_height"].update(
            printers={"bedslinger": {"min": 0.3, "max": 0.4}}, filaments={"TPU": {"min": 0.12, "max": 0.2}})))
    with pytest.raises(I.IntentMapError, match="missing meaning"):
        I.load(broken(lambda d: d["keys"]["wall_loops"].__setitem__("meaning", " ")))
    with pytest.raises(I.IntentMapError, match="unknown type"):
        I.load(broken(lambda d: d["keys"]["wall_loops"].__setitem__("type", "magic")))
    with pytest.raises(I.IntentMapError, match="cannot read"):
        I.load(tmp_path / "absent.json")


@pytest.mark.skipif(not UPSTREAM.is_file(), reason="upstream PrintConfig.cpp not available")
def test_every_intent_key_is_a_real_understood_setting_and_ranges_agree_with_upstream(imap):
    sch = S.generate(UPSTREAM, "v2.4.2")
    stale = set(sch.rename_map)
    for k in imap.keys():
        assert k in sch.keys, f"{k} is not an Orca setting"
        d = sch.keys[k]
        assert d.confidence != "low", f"{k}: {d.reasons}"          # never LLM-editable if we do not understand it
        assert k not in stale
        e = imap.entry(k)
        if e["type"] == "enum":
            assert d.type in ("coEnum",) and set(e["values"]) <= set(d.enum_values), k
        elif e["type"] in ("int", "float", "percent"):
            if d.min is not None:
                assert e["range"]["min"] >= d.min, k
            if d.max is not None:
                assert e["range"]["max"] <= d.max, k
