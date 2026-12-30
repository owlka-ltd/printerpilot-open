"""WAVE 3b: `ams_units[]`, the AMS humidity readings, and the zone merge.

Fixtures: tests/fixtures/bambu_a1.json (captured A1: an AMS lite, whose humidity "5" / humidity_raw "0" is a placeholder, not
a reading) and tests/fixtures/h3c_ams3h_habambulab.json (ha-bambulab's reduced real H3C payload with an AMS 3H, MIT). NOT yet
checked against a Bambu H3C: the AMS 3H rows carry `unverified: true`."""
import copy
import json
from pathlib import Path

import pytest

from printerpilot_hub.drivers import bambu, bambu_mapping

FIX = Path(__file__).parent / "fixtures"


def a1():
    return copy.deepcopy(json.loads((FIX / "bambu_a1.json").read_text())["print"])


def rack():
    st = copy.deepcopy(json.loads((FIX / "h3c_ams3h_habambulab.json").read_text())["print"])
    st["gcode_state"] = "IDLE"
    return st


def units(st, accepted=None):
    return bambu_mapping.ams_units(st, accepted)


def test_the_a1_ams_lite_has_no_sensor_and_every_number_is_null():
    (u,) = units(a1())
    assert u["sensor"] is False and u["kind"] == "ams_lite" and u["label"] == "AMS 1" and u["unit"] == 1
    assert (u["humidity_pct"], u["temp_c"], u["zones"], u["drying"]) == (None, None, None, None)
    assert "unverified" not in u


def test_a_printer_with_no_ams_has_no_key():
    st = a1()
    st["ams"]["ams"] = []
    assert units(st) is None
    assert "ams_units" not in bambu.parse_status(st, printer_id="x", model="A1")


def test_parse_status_carries_ams_units_for_the_a1_and_the_rack():
    assert bambu.parse_status(a1(), printer_id="a1", model="A1")["ams_units"][0]["sensor"] is False
    assert bambu.parse_status(rack(), printer_id="h3c", model="H3C")["ams_units"][0]["kind"] == "ams_3h"


def test_the_ams_3h_reads_per_zone_and_the_unit_shows_the_worse_one():
    (u,) = units(rack())
    assert u["kind"] == "ams_3h" and u["sensor"] is True and u["unverified"] is True and u["label"] == "AMS 1"
    z = {x["zone"]: x for x in u["zones"]}
    assert (z[0]["humidity_pct"], z[0]["temp_c"]) == (24, 28.2)
    assert (z[1]["humidity_pct"], z[1]["temp_c"]) == (33, 27.7)
    assert u["humidity_pct"] == 33 and u["temp_c"] == 27.7           # the higher of the zones, never the flat 0 fields
    assert z[0]["slots"] == [32 * 16 + 5, 32 * 16 + 7]               # in the hub's slot numbering, as materials[] has them
    assert u["drying"] == {"active": False, "remaining_min": None, "temp_c": None, "material": None}


def test_a_zone_that_is_drying_says_so():
    st = rack()
    z0 = st["ams"]["ams"][0]["zone_info"][0]
    z0["dry_time"] = 130
    z0["dry_setting"] = {"dry_temperature": 65, "dry_duration": 8, "dry_filament": "PETG"}
    (u,) = units(st)
    assert u["drying"] == {"active": True, "remaining_min": 130, "temp_c": 65, "material": "PETG"}


def test_a_classic_ams_with_a_sensor_uses_the_flat_fields_only_when_above_zero():
    st = a1()
    unit = st["ams"]["ams"][0]
    unit["info"] = "1003"                                            # kind 3: AMS 2 Pro
    unit["humidity_raw"], unit["temp"], unit["dry_time"] = "41", "29.5", 90
    (u,) = units(st)
    assert (u["sensor"], u["kind"], u["humidity_pct"], u["temp_c"], u["zones"]) == (True, "ams_2_pro", 41, 29.5, None)
    assert u["drying"]["active"] and u["drying"]["remaining_min"] == 90
    unit["humidity_raw"] = "0"
    assert units(st)[0]["humidity_pct"] is None                      # 0 is "no reading", never "0 % humidity"
    unit["humidity_raw"] = "250"
    assert units(st)[0]["humidity_pct"] is None                      # outside 1-100 is null


# ---------------------------------------------------------------- the spike filter
def test_a_single_jump_of_more_than_five_points_is_ignored_once():
    mem = {}
    st = rack()
    key = (32, 0)
    first = bambu_mapping.filter_spikes(mem, bambu_mapping.humidity_readings(st))
    assert first[key] == 24
    st["ams"]["ams"][0]["zone_info"][0]["humidity_raw"] = "60"        # a jump of 36
    second = bambu_mapping.filter_spikes(mem, bambu_mapping.humidity_readings(st))
    assert second[key] == 24 and units(st, second)[0]["zones"][0]["humidity_pct"] == 24
    third = bambu_mapping.filter_spikes(mem, bambu_mapping.humidity_readings(st))   # it stayed: it is real
    assert third[key] == 60
    st["ams"]["ams"][0]["zone_info"][0]["humidity_raw"] = "62"        # a small move is taken at once
    assert bambu_mapping.filter_spikes(mem, bambu_mapping.humidity_readings(st))[key] == 62


# ---------------------------------------------------------------- the zone merge
def test_a_partial_zone_delta_with_only_temp_keeps_that_zones_humidity_and_the_other_zone():
    st = rack()
    bambu.merge_delta(st, {"ams": {"ams": [{"id": "32", "zone_info": [{"zone_id": 0, "temp": "30.1"}]}]}})
    zones = {z["zone_id"]: z for z in st["ams"]["ams"][0]["zone_info"]}
    assert zones[0]["temp"] == "30.1" and zones[0]["humidity_raw"] == "24" and zones[0]["zone_slots"] == [5, 7]
    assert zones[1]["humidity_raw"] == "33" and len(zones) == 2
    assert zones[0]["dry_setting"]["dry_temperature"] == -1                  # nested objects survive too


def test_a_delta_can_add_a_zone_and_nested_dry_setting_merges():
    st = rack()
    bambu.merge_delta(st, {"ams": {"ams": [{"id": "32", "zone_info": [
        {"zone_id": 1, "dry_setting": {"dry_temperature": 55}}, {"zone_id": 2, "humidity_raw": "40"}]}]}})
    zones = {z["zone_id"]: z for z in st["ams"]["ams"][0]["zone_info"]}
    assert zones[1]["dry_setting"] == {"dry_duration": -1, "dry_filament": "", "dry_temperature": 55}
    assert zones[2]["humidity_raw"] == "40" and zones[1]["humidity_raw"] == "33"


async def test_the_driver_filters_spikes_per_report_not_per_poll():
    from printerpilot_hub.drivers.bambu import BambuDriver
    import json as _j
    d = BambuDriver({"id": "h3c", "family": "bambu", "model": "H3C"}, "127.0.0.1", {"serial": "X"})

    def feed(delta):
        d._on_message(None, None, type("M", (), {"payload": _j.dumps({"print": delta}).encode()})())
    feed({"gcode_state": "IDLE", **{"ams": rack()["ams"]}})
    spike = {"ams": {"ams": [{"id": "32", "zone_info": [{"zone_id": 0, "humidity_raw": "70"}]}]}}
    feed(spike)
    st = d.snapshot_state()
    shown = bambu.parse_status(st, printer_id="h3c", model="H3C", ams_accepted=d._ams_accepted)["ams_units"][0]
    assert shown["zones"][0]["humidity_pct"] == 24            # the first sight of a jump is ignored
    for _ in range(3):                                         # polling again does not use up the 'once'
        assert bambu.parse_status(d.snapshot_state(), printer_id="h3c", model="H3C",
                                  ams_accepted=d._ams_accepted)["ams_units"][0]["zones"][0]["humidity_pct"] == 24
    feed(spike)                                                # the next REPORT says the same: it is real
    assert bambu.parse_status(d.snapshot_state(), printer_id="h3c", model="H3C",
                              ams_accepted=d._ams_accepted)["ams_units"][0]["zones"][0]["humidity_pct"] == 70


def test_parse_status_sets_the_damp_flag_from_the_reels_loaded_now():
    """Wave 3 (b): `ams_units[].damp` is filled by the hub from ams_dry's one threshold table, so every app colours the
    same AMS amber. MUTANT: leave the flag out (the apps then guess on their own) or compute it from no reels."""
    from printerpilot_hub import ams_dry
    a1_status = bambu.parse_status(a1(), printer_id="a1", model="A1")
    assert a1_status["ams_units"][0]["damp"] is None                      # the AMS lite has no sensor: nothing to say

    out = bambu.parse_status(rack(), printer_id="h3c", model="H3C")
    (u,) = out["ams_units"]
    assert u["damp"] is ams_dry.unit_damp(u, out["materials"])
    assert isinstance(u["damp"], bool)

    wet = rack()
    for ams in wet["ams"]["ams"]:
        for z in ams.get("zone_info") or []:
            z["humidity_raw"] = 90
    assert bambu.parse_status(wet, printer_id="h3c", model="H3C")["ams_units"][0]["damp"] is True
    dry = rack()
    for ams in dry["ams"]["ams"]:
        for z in ams.get("zone_info") or []:
            z["humidity_raw"] = 10
    assert bambu.parse_status(dry, printer_id="h3c", model="H3C")["ams_units"][0]["damp"] is False
