"""Contract filters -> each site's own parameters, "works on my printers" mapping, and the absent-filter rule.

Each test names the MUTATION that must turn it red.
"""
import json
from pathlib import Path

from printerpilot_hub.sites import filters
from printerpilot_hub.sites import printables as pr

F = Path(__file__).parent / "fixtures" / "sites"
SITE_PRINTERS = pr.printers_from(json.loads((F / "printables_printers.json").read_text()))
LICENCES = pr.licences_from(json.loads((F / "printables_licenses.json").read_text()))
MATERIALS = pr.materials_from(json.loads((F / "printables_materials.json").read_text()))

HIS = [{"id": "sv08-max", "name": "SV08 Max", "brand": "Sovol", "model": "SV08 Max", "nozzle_mm": 0.4},
       {"id": "snapmaker-u1", "name": "Snapmaker U1", "brand": "Snapmaker", "model": "U1", "nozzle_mm": 0.4},
       {"id": "bambu-a1", "name": "Bambu A1", "brand": "Bambu Lab", "model": "A1", "nozzle_mm": 0.4}]


def mine(entries=HIS):
    return filters.my_printers(entries, printables_printers=SITE_PRINTERS)


def test_his_printers_map_to_each_sites_own_ids():
    """MUTATION: match by substring instead of exactly (A1 would also hit "A1 mini") -> red."""
    m = {p["id"]: p for p in mine(HIS + [{"id": "mini", "name": "Mini", "brand": "Bambu Lab", "model": "A1 mini", "nozzle_mm": 0.4},
                                         {"id": "sv08", "name": "SV08", "brand": "Sovol", "model": "SV08", "nozzle_mm": 0.4}])}
    assert (m["sv08-max"]["printables"], m["sv08-max"]["makerworld"]) == ("790", None)
    assert (m["snapmaker-u1"]["printables"], m["snapmaker-u1"]["makerworld"]) == ("787", None)
    assert (m["bambu-a1"]["printables"], m["bambu-a1"]["makerworld"]) == ("711", "N2S")
    assert (m["mini"]["printables"], m["mini"]["makerworld"]) == ("682", "N1")
    assert m["sv08"]["printables"] == "746"                                   # SV08, not SV08 Max


def test_unknown_printables_list_leaves_the_id_unknown_not_absent():
    m = filters.my_printers(HIS, printables_printers=None)
    assert all(p["printables"] is None for p in m)
    assert m[2]["makerworld"] == "N2S"


def test_makerworld_bambu_printer_uses_the_sites_own_printer_filter():
    params, notes = filters.makerworld_params({"printers": "bambu-a1"}, mine())
    assert params == {"devModelNames": "N2S"} and notes == []


def test_makerworld_non_bambu_printer_becomes_has_a_profile_with_his_nozzle_and_says_so():
    """MUTATION: keep devModelNames alongside isPrintable (MakerWorld ANDs them) or drop the note -> red."""
    params, notes = filters.makerworld_params({"printers": "sv08-max,bambu-a1"}, mine())
    assert params == {"isPrintable": "true", "nozzleDiameters": "0.4"}
    assert notes == ["MakerWorld has no SV08 Max profiles; showing models with a print profile PrinterPilot can adapt."]
    params, notes = filters.makerworld_params({"printers": "sv08-max,snapmaker-u1"}, mine())
    assert "SV08 Max or Snapmaker U1" in notes[0]


def test_makerworld_ranges_colour_licence_tag():
    params, notes = filters.makerworld_params({"time_min": "60", "weight_max": "250", "colour": "multi",
                                               "licence": "CC0,BY-NC,Standard Digital File License", "tag": "featured,bogus",
                                               "nozzle": "0.6,9"}, mine())
    assert params == {"print_duration": "60,-", "total_weight": "-,250", "multiColor": "true", "nozzleDiameters": "0.6",
                      "licenses": "CC0,BY-NC,Standard Digital File License", "model_tag": "featured"}
    assert notes == []


def test_a_filter_the_site_cannot_do_is_not_sent_and_is_named():
    """THE ABSENT-FILTER RULE. MUTATION: pass `free`/`my_filament` through to MakerWorld, or `colour` to Printables -> red."""
    params, notes = filters.makerworld_params({"free": "1", "my_filament": "both"}, mine())
    assert params == {} and len(notes) == 2
    v, notes = filters.printables_vars({"colour": "multi"}, mine(), licences=LICENCES, materials=MATERIALS, my_filaments=[])
    assert v == {} and notes == ["Printables has no single/multi-colour filter, so it was not applied."]
    mw_schema = {f["id"] for f in filters.schema("makerworld", printers=mine())}
    pr_schema = {f["id"] for f in filters.schema("printables", printers=mine(), licences=LICENCES)}
    assert "free" not in mw_schema and "my_filament" not in mw_schema and "colour" in mw_schema
    assert "colour" not in pr_schema and {"free", "my_filament", "licence", "ready_file"} <= pr_schema


def test_printables_time_weight_licence_free():
    """MUTATION: send minutes instead of hours, or omit GCODE alongside them -> red."""
    v, notes = filters.printables_vars({"time_min": "30", "time_max": "120",
                                        "weight_min": "10", "licence": "BY-NC,GPL", "free": "1", "tag": "featured"},
                                       mine(), licences=LICENCES, materials=MATERIALS, my_filaments=[])
    assert v["printDuration"] == {"intervalFrom": 0.5, "intervalTo": 2.0}
    assert v["weight"] == {"intervalFrom": 10, "intervalTo": None}
    assert v["filesType"] == ["GCODE"]
    assert sorted(v["licenses"]) == ["12", "3", "9"]                          # both GPL versions
    assert v["paid"] == "free" and v["featured"] is True
    assert notes == []


def test_printables_has_no_printer_filter_and_offers_ready_made_files_instead():
    """Printables' printer filter only matches models with a G-code for that exact printer ("vase" + SV08 Max = 0), so
    it is not offered. MUTATION: map `printers` to `printerIds` again, or drop the ready_file mapping -> red."""
    v, notes = filters.printables_vars({"printers": "sv08-max,bambu-a1"}, mine(), licences=LICENCES, materials=MATERIALS,
                                       my_filaments=[])
    assert v == {} and notes == ["Printables cannot filter by your printers; each model's page shows whether it fits them."]
    v, notes = filters.printables_vars({"ready_file": "1"}, mine(), licences=LICENCES, materials=MATERIALS, my_filaments=[])
    assert v == {"filesType": ["GCODE"]} and notes == []
    sch = {f["id"]: f for f in filters.schema("printables", printers=mine(), licences=LICENCES)}
    assert "printers" not in sch and sch["ready_file"]["kind"] == "toggle"     # what the iPhone client reads
    assert "printers" in [f["id"] for f in filters.schema("makerworld", printers=mine())]     # MakerWorld keeps it


def test_printables_my_filament_maps_loaded_materials_to_site_ids():
    fil = [{"material": "PLA", "colour": "#fff", "printer_id": "sv08-max"}, {"material": "PETG", "printer_id": "bambu-a1"},
           {"material": "Unobtainium", "printer_id": "bambu-a1"}]
    v, notes = filters.printables_vars({"my_filament": "both"}, mine(), licences=LICENCES, materials=MATERIALS, my_filaments=fil)
    assert v["materialIds"] == [1, 8]
    assert notes == ["Printables cannot filter by colour; only the filament type was used."]


def test_a_printer_that_is_not_his_is_not_applied():
    params, notes = filters.makerworld_params({"printers": "someone-elses"}, mine())
    assert params == {} and "someone-elses" in notes[0]
