"""The schema that ships with the hub, and the names the app shows for settings.

Orca is AGPL-3.0: the bundled file must carry Orca's FACTS (names, types, ranges, scope) and none of its WORDING.
"""
import json
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from printerpilot_hub import paths
from printerpilot_hub.slicer import schema as S
from printerpilot_hub.slicer import service as svc
from printerpilot_hub.slicer import text
from printerpilot_hub.slicer.service import SlicerService, bundled_schema_path, newest_schema_path

from test_slicer_schema import MINI
from test_slicer_server import hub  # noqa: F401  (the real-app fixture)

DATA = Path(svc.__file__).with_name("data")
BUNDLED = DATA / "orca-schema-v2.5.1.facts.json"           # the list the hub serves (orca_choice.CURRENT)
BUNDLED_242 = DATA / "orca-schema-v2.4.2.facts.json"       # kept for the 2.4.2 way-back flag (orca_choice.PREVIOUS)
EVERY_BUNDLED = pytest.mark.parametrize("bundled", [BUNDLED, BUNDLED_242], ids=["v2.5.1", "v2.4.2"])
PROSE = ("label", "tooltip", "sidetext", "enum_labels", "full_label")


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    monkeypatch.delenv("PRINTERPILOT_ORCA_SCHEMA", raising=False)


def _facts(path: Path = BUNDLED):
    return json.loads(path.read_text(encoding="utf-8"))


# ------------------------------------------------------------------------------------ the fallback order
def test_the_bundled_file_is_found_when_the_data_dir_is_empty(isolated_dirs):
    assert newest_schema_path() == bundled_schema_path() == BUNDLED


def test_a_schema_in_the_data_dir_wins_over_the_bundled_one(isolated_dirs):
    out = S.write_schema(S.build_schema(MINI, "v2.5.1"), paths.data_dir() / "slicer")   # for the OrcaSlicer that slices
    assert newest_schema_path() == out


def test_the_env_var_wins_over_both(isolated_dirs, monkeypatch, tmp_path):
    S.write_schema(S.build_schema(MINI, "v0.0.1"), paths.data_dir() / "slicer")
    mine = tmp_path / "mine.json"
    monkeypatch.setenv("PRINTERPILOT_ORCA_SCHEMA", str(mine))
    assert newest_schema_path() == mine


def test_the_service_loads_the_bundled_file_with_nothing_else_present(isolated_dirs):
    s = SlicerService().schema()
    assert s is not None and s.tag == "v2.5.1" and len(s.keys) == 1000 and s.keys["layer_height"].scope == "process"


# ------------------------------------------------------------------------------------ the licence guarantee
@EVERY_BUNDLED
def test_the_bundled_file_carries_none_of_orcas_wording_for_any_key(bundled):
    doc = _facts(bundled)
    assert doc["facts_only"] is True and len(doc["keys"]) == {BUNDLED: 1000, BUNDLED_242: 858}[bundled]
    for key, d in doc["keys"].items():                     # EVERY key, not a sample
        for f in PROSE:
            assert f not in d, f"{key} carries {f}"
    for c in ("with_label", "with_tooltip", "with_enum_labels"):
        assert c not in doc["coverage"]                    # no count of text that is not there


@EVERY_BUNDLED
def test_no_orca_sentence_is_anywhere_in_the_bundled_file(bundled):
    raw = bundled.read_text(encoding="utf-8")
    assert "Slicing height for each layer" not in raw       # the layer_height tooltip, as a spot check of the raw text


def test_the_bundled_file_keeps_its_provenance_and_the_facts():
    doc = _facts()
    assert doc["orca_tag"] == "v2.5.1" and doc["schema_format"] == S.SCHEMA_FORMAT
    assert doc["generator_version"] == S.GENERATOR_VERSION
    assert doc["source_sha256"] == "de92ce7a2a42dce5f50ef552725fa83c3bece87852de0955a2ca353742270973"
    lh = doc["keys"]["layer_height"]
    assert lh["type"] == "coFloat" and lh["scope"] == "process" and lh["min"] == 0.0
    assert len(doc["rename_map"]) == 44 and len(doc["obsolete_keys"]) == 56
    assert doc["rename_map"]["tpms_adaptive"] == "adaptive_infill_mode" and "silent_mode" not in doc["keys"]


def test_the_2_4_2_file_is_kept_unchanged_for_the_way_back():
    doc = _facts(BUNDLED_242)
    assert doc["orca_tag"] == "v2.4.2" and doc["schema_format"] == S.SCHEMA_FORMAT
    assert doc["generator_version"] == S.GENERATOR_VERSION
    assert doc["source_sha256"] == "f635101adb6da3ee657656c6fcaa9449871b7c17446b5e2eb59b560a0eb836aa"
    lh = doc["keys"]["layer_height"]
    assert lh["type"] == "coFloat" and lh["scope"] == "process" and lh["min"] == 0.0
    assert len(doc["rename_map"]) == 40 and len(doc["obsolete_keys"]) == 44


def test_facts_only_flag_omits_exactly_the_prose_fields():
    sch = S.build_schema(MINI, "v0.0.1")
    full, facts = sch.to_dict()["keys"], sch.to_dict(facts_only=True)["keys"]
    assert any(f in d for d in full.values() for f in PROSE)          # the fixture does have prose to strip
    for k in full:
        assert facts[k] == {n: v for n, v in full[k].items() if n not in PROSE}


def test_the_cli_flag_writes_a_facts_only_file(tmp_path):
    src = tmp_path / "PrintConfig.cpp"
    src.write_text(MINI)
    assert S.main(["--source", str(src), "--out", str(tmp_path / "o.json"), "--tag", "v0.0.1", "--facts-only"]) == 0
    doc = json.loads((tmp_path / "o.json").read_text())
    assert all(f not in d for d in doc["keys"].values() for f in PROSE)


# ------------------------------------------------------------------------------------ names, and no invented explanations
def test_a_label_is_derived_from_the_key_when_there_is_no_orca_text(isolated_dirs):
    s = SlicerService().schema()
    assert s.keys["layer_height"].label == "Layer height"
    assert s.keys["ironing_pattern"].label == "Ironing pattern"
    assert s.keys["wall_loops"].label == "Wall count"            # the intent map's own hand-written name comes first
    assert s.keys["gcode_flavor"].label == "G-code flavor"       # acronym table
    assert s.keys["datadir"].label == "Data directory"           # override table
    assert all(d.label for d in s.keys.values())                 # nothing is left without a name


def test_a_tooltip_is_null_not_invented_when_there_is_none(isolated_dirs):
    s = SlicerService().schema()
    assert all(d.tooltip is None for d in s.keys.values())
    assert all("tooltip" not in d.to_dict() for d in s.keys.values())


def test_a_label_the_customers_own_generation_carries_is_not_overwritten():
    sch = S.build_schema(MINI, "v0.0.1")
    had = sch.keys["layer_height"].label
    assert had and text.apply_labels(sch).keys["layer_height"].label == had


@EVERY_BUNDLED
def test_the_override_tables_only_name_real_keys(bundled):
    keys = set(_facts(bundled)["keys"])
    assert set(text._OVERRIDES) <= keys


# ------------------------------------------------------------------------------------ the route
async def test_the_route_returns_200_with_an_empty_data_dir_and_names_but_no_tooltips(hub):
    r = await hub.get("/v1/slicer/schema", headers=hub.h)
    j = await r.json()
    assert r.status == 200 and j["keys"]["layer_height"]["label"] == "Layer height"
    assert all("tooltip" not in d for d in j["keys"].values())


async def test_a_damaged_install_404s_without_telling_the_customer_to_run_a_generator(hub, monkeypatch, tmp_path):
    monkeypatch.setattr(svc, "BUNDLED_SCHEMA_DIR", tmp_path / "gone")
    r = await hub.get("/v1/slicer/schema", headers=hub.h)
    j = await r.json()
    assert r.status == 404
    assert "python" not in (j["reason"] + j["fix"]).lower() and "PrintConfig" not in j["reason"] + j["fix"]


# ------------------------------------------------------------------------------------ units and choice names
@EVERY_BUNDLED
def test_units_are_symbols_from_the_closed_list_and_never_orcas_raw_text(bundled):
    doc = _facts(bundled)
    units = {d["unit"] for d in doc["keys"].values() if "unit" in d}
    assert units and units <= set(S.UNIT_SYMBOLS.values())
    assert doc["keys"]["layer_height"]["unit"] == "mm"
    assert doc["keys"]["outer_wall_speed"]["unit"] == "mm/s"
    assert doc["keys"]["nozzle_temperature"]["unit"] == "°C"         # Orca writes ℃; we ship the symbol °C
    assert S.unit_symbol("parsecs per fortnight") is None             # unknown text gives NO unit, never the text
    assert S.unit_symbol(None) is None and S.unit_symbol(" mm/s ") == "mm/s"


@EVERY_BUNDLED
def test_every_choice_in_the_schema_has_a_name_of_ours(bundled):
    from printerpilot_hub.slicer import text as X
    doc = _facts(bundled)
    missing = []
    for key, d in doc["keys"].items():
        if not d.get("enum_values") or key in X._NUMERIC_CHOICES:
            continue
        for v in d["enum_values"]:
            named = v in X.ENUM_NAMES.get(key, {})
            acronym = v.replace("_", "").isupper() or v.replace("_", "").isalnum() and v.upper() == v
            if not named and not acronym:
                missing.append(f"{key}={v}")
    assert not missing, missing


def test_the_served_schema_shows_our_names_and_units_in_the_fields_the_app_reads(isolated_dirs):
    s = SlicerService().schema()
    st = s.keys["support_type"]
    assert st.enum_labels[st.enum_values.index("tree(auto)")] == "Tree, placed automatically"
    bt = s.keys["brim_type"]
    assert bt.enum_labels[bt.enum_values.index("no_brim")] == "No brim"
    assert s.keys["outer_wall_speed"].sidetext == "mm/s" and s.keys["nozzle_temperature"].sidetext == "°C"
    assert len(bt.enum_labels) == len(bt.enum_values)


# ------------------------------------------------------------------------------------ Orca's dialog layout
TAB = r'''
void TabPrint::build()
{
    auto page = add_options_page(L("Quality"), "q");
        auto optgroup = page->new_optgroup(L("Layer height"), L"x");
        optgroup->append_single_option_line("layer_height","q");
        optgroup = page->new_optgroup(L("Top/bottom shells"), L"x");
        optgroup->append_single_option_line("top_shell_layers");
    page = add_options_page(L("Speed"), "s");
        optgroup = page->new_optgroup(L("Travel speed"), L"x");
        optgroup->append_single_option_line("layer_height");     // placed twice: keeps the first
}
void TabPrinter::build_fff()
{
}
PageShp TabPrinter::build_kinematics_page()
{
    auto page = add_options_page(L("Motion ability"), "m", true);
    const std::vector<std::string> speed_axes{ "machine_max_speed_x", "machine_max_speed_y" };
    auto optgroup = page->new_optgroup(L("Speed limitation"), "p");
        for (const std::string &speed_axis : speed_axes) {
            append_option_line(optgroup, speed_axis, "x");
        }
    const std::vector<std::string> axes{ "x", "y" };
    optgroup = page->new_optgroup(L("Jerk limitation"), "p");
        for (const std::string &axis : axes) {
            append_option_line(optgroup, "machine_max_jerk_" + axis, "x");
        }
    return page;
}
'''


def test_the_layout_is_read_from_tab_cpp_in_every_form_it_uses():
    L = S.parse_layout(TAB)
    assert L["layer_height"][:2] == ("process.quality", "layer-height")
    assert L["top_shell_layers"][:2] == ("process.quality", "top-bottom-shells")
    assert L["machine_max_speed_y"][:2] == ("machine.motion-ability", "speed-limitation")
    assert L["machine_max_jerk_x"][:2] == ("machine.motion-ability", "jerk-limitation")
    assert L["layer_height"][2] < L["top_shell_layers"][2]          # Orca's order is kept


@EVERY_BUNDLED
def test_most_settable_settings_have_orcas_place_in_the_bundled_file(bundled):
    keys = _facts(bundled)["keys"]
    settable = [k for k, d in keys.items() if d["settable"]]
    placed = [k for k in settable if "page" in keys[k]]
    assert len(placed) >= 560, len(placed)                        # 564 of 637 on v2.4.2, 615 of 761 on v2.5.1
    assert keys["wall_loops"]["page"] == "process.strength" and keys["wall_loops"]["group"] == "walls"


@EVERY_BUNDLED
def test_every_page_and_group_has_a_title_of_ours(bundled):
    from printerpilot_hub.slicer import text as X
    keys = _facts(bundled)["keys"]
    assert not sorted({d["page"] for d in keys.values() if "page" in d} - set(X.PAGE_TITLES))
    assert not sorted({d["group"] for d in keys.values() if d.get("group")} - set(X.GROUP_TITLES))


def test_the_served_schema_groups_by_orcas_page_in_the_field_the_app_reads(isolated_dirs):
    s = SlicerService().schema()
    assert s.keys["wall_loops"].category == "Print: Strength" and s.keys["wall_loops"].group_title == "Walls"
    assert s.keys["seam_position"].category == "Print: Quality"
    assert s.keys["nozzle_temperature"].category.startswith("Filament: ")
