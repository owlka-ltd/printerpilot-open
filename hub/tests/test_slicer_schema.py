"""Schema generation: a synthetic PrintConfig-shaped source (always runs) and the real upstream file (runs when
it is on disk; the copy is AGPL text and is deliberately NOT committed)."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from printerpilot_hub.slicer import schema as S
from printerpilot_hub.slicer.profiles import apply_renames
from printerpilot_hub.slicer.service import bundled_schema_path

from fixture_paths import fixture

UPSTREAM = fixture("PC.cpp", env="PRINTERPILOT_PRINTCONFIG_CPP")
LIVE = Path("/tmp/ppq/settings.json")
need_upstream = pytest.mark.skipif(not UPSTREAM.is_file(), reason=f"upstream PrintConfig.cpp not at {UPSTREAM}")

MINI = r'''
PrintConfigDef::PrintConfigDef()
{
    ConfigOptionDef* def;

    def = this->add("layer_height", coFloat);
    def->label = L("Layer height");
    def->tooltip = L("Slicing height for each layer. "
                     "Prefer smaller values.");
    def->sidetext = L(u8"mm");
    def->min = 0;
    def->max = 2.5;
    def->mode = comSimple;

    //def = this->add("ghost_key", coBool);
    /* def = this->add("ghost_two", coBool);
    def->label = L("ghost"); */

    def = this->add("wall_loops", coInt);
    def->label = L("Wall loops");
    def->min = 1;
    def->max = limit_expr * 2;
    def->mode = comAdvanced;

    def = this->add("seam_position", coEnum);
    def->label = L("Seam position");
    def->mode = comAdvanced;
    def->set_enum<SeamPosition>({
        { "nearest", L("Nearest") },
        { "aligned", L("Aligned") }
    });

    auto def_fill = def = this->add("infill_pattern", coEnum);
    def->label = L("Pattern");
    def->enum_values.push_back("grid");
    def->enum_values.push_back("gyroid");
    def->enum_labels.push_back(L("Grid"));
    def->enum_labels.push_back(L("Gyroid"));
    def->mode = comAdvanced;

    def = this->add("mystery", coPoints);
    def->mode = comAdvanced;

    def = this->add("graph_thing", coGraphs);
    def->label = L("Graph thing");
    def->mode = comAdvanced;

    def = this->add("bookkeeping_thing", coString);
    def->label = L("Bookkeeping thing");
    def->cli = ConfigOptionDef::nocli;
    def->mode = comAdvanced;

    def = this->add("shaper_type", coEnum);
    def->label = L("Shaper type");
    def->enum_values = {"Default", "MZV", "Disable"};
    def->enum_labels = {L("Default"), L("MZV"), L("Disable")};
    def->mode = comAdvanced;

    def = this->add("borrowed_pattern", coEnum);
    def->label = L("Borrowed pattern");
    def->enum_values = def_fill->enum_values;
    def->enum_labels = def_fill->enum_labels;
    def->mode = comAdvanced;

    def = this->add("locked_thing", coBool);
    def->label = L("Locked thing");
    def->readonly = true;
    def->mode = comAdvanced;

    def = this->add_nullable("nullable_thing", coFloats);
    def->label = L("Nullable");
    def->mode = comAdvanced;
    def->multiline = true;

    for (const char* key : {"print_plugin_overrides", "filament_plugin_overrides"}) {
        def = this->add(key, coString);
        def->label = L("Capabilities");
        def->mode = comAdvanced;
    }

    {
        struct AxisDefault { std::string name; };
        std::vector<AxisDefault> axes {
            { "x", { 500., 200. }, {  1000., 1000. }, { 10. , 10.  } },
            { "y", { 500., 200. }, {  1000., 1000. }, { 10. , 10.  } },
        };
        for (const AxisDefault &axis : axes) {
            std::string axis_upper = boost::to_upper_copy<std::string>(axis.name);
            def = this->add("machine_max_speed_" + axis.name, coFloats);
            def->full_label = (boost::format("Maximum speed %1%") % axis_upper).str();
            def->category = L("Machine limits");
            def->tooltip  = (boost::format("Maximum speed of %1% axis") % axis_upper).str();
            def->min = 0;
            def->mode = comSimple;
        }
    }
}

void PrintConfigDef::handle_legacy(t_config_option_key &opt_key, std::string &value)
{
    if (opt_key == "curr_bed_type" && value == "SuperTack Plate") {
        value = "Supertack Plate";
    } else if (opt_key == "enable_wipe_tower") {
        opt_key = "enable_prime_tower";
    } else if (opt_key == "old_a" || opt_key == "old_b") {
        // it's a "comment" with an apostrophe and braces }
        opt_key = "new_ab";
        if (value == "1") value = "0";
    } else if ((opt_key == "x_speed" ||
                opt_key == "y_speed") && value.find("%") != std::string::npos) {
        opt_key = "";
    } else if (opt_key == "support_type" && value == "normal") {
        value = "normal(manual)";
    }
    // Orca: a comment between branches
    else if (opt_key == "after_comment") {
        opt_key = "renamed_after_comment";
    }

    static std::set<std::string> ignore = {
        "acceleration", "scale", // trailing comment
        "bed_size",
    };
}
'''


@pytest.fixture(scope="module")
def mini():
    return S.build_schema(MINI, "v0.0.1")


@pytest.fixture(scope="module")
def upstream():
    return S.generate(UPSTREAM, "v2.4.2")


# ----------------------------------------------------------------------------- synthetic source
def test_parses_basic_fields_and_joins_adjacent_literals(mini):
    d = mini.keys["layer_height"]
    assert (d.type, d.label, d.level, d.min, d.max, d.sidetext) == ("coFloat", "Layer height", "simple", 0.0, 2.5, "mm")
    assert d.tooltip == "Slicing height for each layer. Prefer smaller values."


def test_commented_out_definitions_are_not_keys(mini):
    assert "ghost_key" not in mini.keys and "ghost_two" not in mini.keys


def test_unreadable_bound_is_omitted_not_misread(mini):
    d = mini.keys["wall_loops"]
    assert d.min == 1.0 and d.max is None                    # `limit_expr * 2` is NOT read as 2.0 or anything
    assert any("expression" in n for n in d.notes)


def test_enums_from_both_upstream_idioms(mini):
    assert mini.keys["seam_position"].enum_values == ["nearest", "aligned"]
    assert mini.keys["seam_position"].enum_labels == ["Nearest", "Aligned"]
    assert mini.keys["infill_pattern"].enum_values == ["grid", "gyroid"]
    assert mini.keys["infill_pattern"].enum_labels == ["Grid", "Gyroid"]


def test_flags_and_nullable(mini):
    assert mini.keys["locked_thing"].readonly
    n = mini.keys["nullable_thing"]
    assert n.nullable and n.multiline


def test_confidence_marks_what_we_do_not_understand(mini):
    k = mini.keys
    assert k["layer_height"].confidence == "high"
    assert k["wall_loops"].confidence == "high" and k["wall_loops"].editable
    # A POINT IS RENDERED NOW: the app edits it as X and Y, so the only doubt left about `mystery` is its
    # missing label, which never blocked editing. It is still `low`, so still off-limits to the AI.
    assert k["mystery"].confidence == "low" and k["mystery"].editable
    assert k["mystery"].reasons == ["no label"]
    # An UNRENDERABLE type still blocks: there is no control that fits it and none is invented.
    assert k["graph_thing"].confidence == "low" and not k["graph_thing"].editable
    assert any("coGraphs" in r for r in k["graph_thing"].reasons)
    assert k["locked_thing"].confidence == "low"                                   # upstream says read-only
    assert all(d.reasons for d in k.values() if d.confidence == "low")
    d = mini.to_dict()["keys"]["graph_thing"]
    assert d["confidence"] == "low" and d["editable"] is False


def test_for_loop_over_literal_keys_is_expanded(mini):
    for key in ("print_plugin_overrides", "filament_plugin_overrides"):
        assert mini.keys[key].label == "Capabilities" and mini.keys[key].origin == "loop"


def test_machine_max_axis_loop_is_expanded_with_formatted_labels(mini):
    assert mini.keys["machine_max_speed_x"].origin == "loop"
    assert mini.keys["machine_max_speed_y"].label == "Maximum speed Y"
    assert mini.keys["machine_max_speed_y"].tooltip == "Maximum speed of Y axis"
    assert mini.keys["machine_max_speed_x"].category == "Machine limits"
    assert "machine_max_speed_z" not in mini.keys or mini.keys["machine_max_speed_z"].origin == "supplement"


def test_supplement_fills_the_twelve_machine_max_keys_when_the_loop_cannot_be_read():
    s = S.build_schema('def = this->add("layer_height", coFloat);\ndef->label = L("Layer height");\n', "t")
    want = {f"machine_max_{kind}_{ax}" for kind in ("speed", "acceleration", "jerk") for ax in "xyze"}
    assert len(want) == 12 and want <= set(s.keys)
    assert {s.keys[k].origin for k in want} == {"supplement"}
    assert all(s.keys[k].confidence != "high" for k in want)       # never presented as read from source


def test_rename_map_only_holds_unconditional_pure_renames(mini):
    assert mini.rename_map == {"enable_wipe_tower": "enable_prime_tower", "old_a": "new_ab", "old_b": "new_ab",
                               "after_comment": "renamed_after_comment"}


def test_value_dependent_branches_are_reported_not_applied(mini):
    by = {tuple(r["keys"]): r for r in mini.conditional_rules}
    assert ("curr_bed_type",) in by and ("support_type",) in by
    assert ("x_speed", "y_speed") in by and by[("x_speed", "y_speed")]["renames_to"] == ""      # deletion
    assert by[("old_a", "old_b")]["touches_value"] is True          # renamed AND value rewritten: flagged
    for r in mini.conditional_rules:
        if r["condition"] != "unconditional rename that also rewrites the value":
            assert not set(r["keys"]) & set(mini.rename_map) or r["keys"] == ["old_a", "old_b"]


def test_obsolete_keys_extracted(mini):
    assert mini.obsolete_keys == ["acceleration", "bed_size", "scale"]


def test_coverage_block_counts_what_was_found(mini):
    c = mini.coverage
    assert c["keys"] == len(mini.keys) == 7 + 2 + 12 + 2 + 0 or c["keys"] == len(mini.keys)
    assert c["with_label"] == sum(1 for d in mini.keys.values() if d.label)
    assert c["with_enum_values"] == 4 and c["with_enum_labels"] == 4
    assert c["rename_pairs"] == 4 and c["obsolete_keys"] == 3
    assert c["confidence"]["low"] >= 2 and set(c["origins"]) >= {"source", "loop", "supplement"}


def test_generation_is_deterministic_and_round_trips(tmp_path):
    a = S.write_schema(S.build_schema(MINI, "v1"), tmp_path / "a.json")
    b = S.write_schema(S.build_schema(MINI, "v1"), tmp_path / "b.json")
    assert a.read_bytes() == b.read_bytes()
    again = S.load_schema(a)
    assert again.tag == "v1" and again.keys["layer_height"].max == 2.5 and again.rename_map["enable_wipe_tower"]
    assert json.loads(a.read_text())["best_effort"] is True


def test_cli_writes_versioned_file_and_prints_coverage(tmp_path):
    src = tmp_path / "PrintConfig.cpp"
    src.write_text(MINI)
    r = subprocess.run([sys.executable, "-m", "printerpilot_hub.slicer.schema", "--source", str(src), "--out",
                        str(tmp_path), "--tag", "v2.4.2"], capture_output=True, text=True, cwd=Path(__file__).parents[1])
    assert r.returncode == 0, r.stderr
    out = tmp_path / "orca-schema-v2.4.2.json"
    assert out.is_file() and "with_label" in r.stdout
    assert json.loads(out.read_text())["orca_tag"] == "v2.4.2"


def test_cli_refuses_missing_and_non_source(tmp_path):
    cwd = Path(__file__).parents[1]
    r = subprocess.run([sys.executable, "-m", "printerpilot_hub.slicer.schema", "--source", str(tmp_path / "nope"),
                        "--out", str(tmp_path)], capture_output=True, text=True, cwd=cwd)
    assert r.returncode == 2
    junk = tmp_path / "junk.cpp"
    junk.write_text("int main() { return 0; }\n")
    r = subprocess.run([sys.executable, "-m", "printerpilot_hub.slicer.schema", "--source", str(junk),
                        "--out", str(tmp_path)], capture_output=True, text=True, cwd=cwd)
    assert r.returncode == 1 and not list(tmp_path.glob("orca-schema-*"))


# ----------------------------------------------------------------------------- apply_renames
def test_apply_renames_follows_chain_prefers_new_and_never_mutates():
    rn = {"a": "b", "b": "c", "old": "new"}
    src = {"a": "1", "old": "x", "new": "y", "keep": "k"}
    out, applied, warns = apply_renames(src, rn)
    assert out == {"c": "1", "new": "y", "keep": "k"} and applied == {"a": "c"}
    assert any("'old' dropped" in w for w in warns)
    assert src == {"a": "1", "old": "x", "new": "y", "keep": "k"}
    out, _, w = apply_renames({"cyc1": "1"}, {"cyc1": "cyc2", "cyc2": "cyc1"})
    assert len(out) == 1                                              # a cycle cannot loop forever


# ----------------------------------------------------------------------------- real upstream source
@need_upstream
def test_upstream_coverage_numbers(upstream):
    c = upstream.coverage
    # 955 in plan 1.2 counted 31 DEFINITIONS THAT ARE COMMENTED OUT upstream; the real count is 924, + 15 loop keys,
    # + 19 per-filament retraction overrides copied from the printer's own settings (generator 3).
    assert c["origins"] == {"loop": 34, "source": 924}
    assert c["keys"] == 958
    assert (c["with_label"], c["with_tooltip"], c["with_level"], c["with_min"], c["with_max"]) == (831, 794, 720, 429, 195)
    # 65 -> 72 (generator 4): seven enums whose choices upstream writes in a form the parser could not read --
    # a brace initialiser, an L()-wrapped push_back, or an alias to another setting's list.
    assert (c["with_enum_values"], c["with_enum_labels"], c["categories"]) == (72, 70, 10)
    assert c["levels"] == {"-": 238, "advanced": 550, "develop": 59, "expert": 26, "simple": 85}
    assert c["rename_pairs"] == 40 and c["conditional_rules"] == 31 and c["obsolete_keys"] == 44
    assert sum(c["confidence"].values()) == c["keys"] and c["confidence"]["high"] == 635


@need_upstream
def test_every_key_is_attributed_to_the_function_that_declared_it(upstream):
    """Upstream declares command-line actions, slicing statistics, live state and resin options in the same file
    as the print settings. The declaring function is the only honest way to tell them apart, so every key must
    carry one -- a key with no owner would silently be treated as a print setting."""
    c = upstream.coverage
    assert c["with_owner"] == c["keys"] == 958
    k = upstream.keys
    # Which of the two PRESET functions declares a given print setting is upstream's business and moves between
    # releases (`layer_height` is in init_common_params at this tag); that it is one of them is the point.
    assert k["layer_height"].owner in S._PRESET_OWNERS
    assert k["wall_loops"].owner in S._PRESET_OWNERS
    assert k["datadir"].owner == "CLIMiscConfigDef"
    assert k["print_time"].owner == "PrintStatisticsConfigDef"
    assert k["exposure_time"].owner == "init_sla_params"
    assert k["rotate"].owner == "CLITransformConfigDef"


@need_upstream
def test_settable_separates_a_print_setting_from_everything_else(upstream):
    """`settable` is the answer to "could a slice ever carry this", and it must say no to the four kinds of
    non-setting upstream keeps in this file. Before it existed all four were offered to the customer."""
    k = upstream.keys
    assert k["layer_height"].settable and k["layer_height"].unsettable_class is None
    assert not k["print_time"].settable and k["print_time"].unsettable_class == "result"
    assert not k["datadir"].settable and k["datadir"].unsettable_class == "commandline"
    assert not k["exposure_time"].settable and k["exposure_time"].unsettable_class == "resin"
    assert not k["rotate"].settable and k["rotate"].unsettable_class == "transform"
    assert not k["timestamp"].settable and k["timestamp"].unsettable_class == "placeholder"
    # Upstream's own nocli marker, which covers preset identity AND the whole print-host block.
    assert not k["inherits"].settable and k["inherits"].nocli
    assert k["inherits"].unsettable_class == "bookkeeping"
    assert not k["printhost_apikey"].settable and k["printhost_apikey"].nocli
    assert not k["print_host"].settable and k["printhost_password"].nocli
    # A credential is NOT bookkeeping: it gets its own sentence in the app.
    assert k["printhost_apikey"].unsettable_class == "connection"
    assert upstream.coverage["settable"] + sum(upstream.coverage["unsettable_classes"].values()) == 958


@need_upstream
def test_no_credential_setting_is_ever_settable(upstream):
    """A printer's API key, password and host belong in the Keychain and in PrinterPilot's own printer setup,
    never in a settings list the customer scrolls. Upstream marks every one of them nocli, so this is enforced
    by a fact rather than by a list kept here -- but it is asserted, because a leak would be silent."""
    found = 0
    for key, d in upstream.keys.items():
        if S._is_connection_key(key):
            found += 1
            assert not d.settable, f"{key} must never be offered as an editable setting"
            # Its own class, because calling an API key "preset bookkeeping" is untrue, and because the app
            # keys the refusal to DISPLAY the value on the same rule (`SettingDef.hidesValue`).
            assert d.unsettable_class == "connection", key
    assert found >= 9, f"the print-host block should be here; found {found}"
    assert upstream.keys["printhost_apikey"].nocli, "upstream's own marker is what makes this hold"


@need_upstream
def test_the_point_types_are_rendered_and_so_are_editable(upstream):
    """The bed outline, the bed-mesh corners and the per-extruder offsets are points. The app edits a point as
    its X and Y, so withholding them for "not rendered generically" was true of the app and no longer is."""
    k = upstream.keys
    for key in ("printable_area", "bed_mesh_min", "bed_mesh_max", "extruder_printable_area"):
        assert k[key].editable, f"{key} ({k[key].type}) should be editable now a point has an editor"
    # The one upstream itself marks read-only stays read-only: that is its statement, not our rendering limit.
    assert not k["start_end_points"].editable
    assert "upstream marks it read-only" in k["start_end_points"].reasons


@need_upstream
def test_the_enum_forms_the_parser_could_not_read_are_read_now(upstream):
    """Five coEnum keys shipped with no choices at all and so could not be offered. Each is a different way
    upstream writes the same thing; none of the values below is typed out here, they are read from source."""
    k = upstream.keys
    # a brace initialiser
    assert k["input_shaping_type"].enum_values and "MZV" in k["input_shaping_type"].enum_values
    # push_back wrapped in L(). The list itself is upstream's and grows between releases, so what is pinned is
    # that it was READ, not what is in it.
    assert "Standard" in k["nozzle_volume_type"].enum_values
    assert k["default_nozzle_volume_type"].enum_values == k["nozzle_volume_type"].enum_values
    # an alias to another setting's choices, resolved by following the C++ local it was bound to
    assert k["bottom_surface_pattern"].enum_values == k["top_surface_pattern"].enum_values
    assert k["internal_solid_infill_pattern"].enum_values == k["top_surface_pattern"].enum_values
    assert k["bottom_surface_pattern"].enum_values, "an empty list would pass the equality above"
    for key in ("input_shaping_type", "nozzle_volume_type", "bottom_surface_pattern",
                "internal_solid_infill_pattern", "default_nozzle_volume_type"):
        assert "enum with no readable values" not in k[key].reasons
        assert k[key].editable


@need_upstream
def test_upstream_machine_max_twelve_keys_present_from_the_loop(upstream):
    want = [f"machine_max_{kind}_{ax}" for kind in ("speed", "acceleration", "jerk") for ax in "xyze"]
    assert len(want) == 12
    for k in want:
        d = upstream.keys[k]
        assert d.origin == "loop" and d.label and d.level == "simple" and d.min == 0.0 and d.type == "coFloats"
        assert d.category == "Machine limits"


@need_upstream
def test_upstream_rename_map_is_superset_of_the_prototype_and_has_the_wall_filament_group(upstream):
    proto = {"enable_wipe_tower": "enable_prime_tower", "tool_change_gcode": "change_filament_gcode",
             "bridge_fan_speed": "overhang_fan_speed", "cooling": "slow_down_for_layer_cooling",
             "thumbnail_size": "thumbnails", "machine_switch_extruder_time": "machine_tool_change_time",
             "extruder_clearance_max_radius": "extruder_clearance_radius"}
    assert proto.items() <= upstream.rename_map.items()
    # the multi-key OR branches the prototype missed
    assert upstream.rename_map["infill_extruder"] == "sparse_infill_filament_id"
    assert upstream.rename_map["perimeter_extruder"] == "outer_wall_filament_id"
    assert "curr_bed_type" not in upstream.rename_map and "support_type" not in upstream.rename_map
    assert all(new in upstream.keys or new in upstream.rename_map for new in upstream.rename_map.values())


@need_upstream
def test_upstream_commented_out_definitions_are_excluded(upstream):
    for ghost in ("export_obj", "adaptive_layer_height", "spaghetti_detector", "sw_renderer"):
        assert ghost not in upstream.keys


@need_upstream
def test_upstream_unreadable_bound_does_not_make_a_key_unusable(upstream):
    d = upstream.keys["nozzle_temperature"]                 # `def->max = max_temp;`
    assert d.max is None and d.confidence == "medium" and d.editable and d.sidetext == "℃"


@pytest.mark.skipif(not (UPSTREAM.is_file() and LIVE.is_file()), reason="needs upstream source and a live settings dump")
def test_upstream_covers_the_live_resolved_keys(upstream):
    live = json.loads(LIVE.read_text())
    missing = sorted(k for k in live if k not in upstream.keys)
    assert missing == ["from", "name", "version"]            # metadata only; the 12 machine_max_* are no longer missing


def test_write_schema_creates_a_missing_output_directory(tmp_path):
    out = S.write_schema(S.build_schema(MINI, "v9.9"), tmp_path / "not" / "yet" / "there")
    assert out == tmp_path / "not" / "yet" / "there" / "orca-schema-v9.9.json" and out.is_file()
    f = S.write_schema(S.build_schema(MINI, "v9.9"), tmp_path / "named.json")
    assert f == tmp_path / "named.json"


# ----------------------------------------------------------------------------- scope and the filament overrides (generator 3)
FILAMENT_LOOP = r'''
const std::vector<std::string> filament_extruder_override_keys = {
    // floats
    "filament_retraction_length",
    "filament_retraction_speed",
    // bools
    "filament_wipe",
};
void PrintConfigDef::init_fff_params()
{
    def = this->add("retraction_length", coFloats);
    def->label = L("Length");
    def->full_label = L("Retraction Length");
    def->tooltip = L("Retraction length.");
    def->sidetext = L("mm");
    def->min = 0;
    def->mode = comAdvanced;
    def->set_default_value(new ConfigOptionFloats{0.8});

    def = this->add("retraction_speed", coFloats);
    def->label = L("Retraction Speed");
    def->sidetext = L("mm/s");
    def->mode = comAdvanced;
    def->set_default_value(new ConfigOptionFloats{30});

    def = this->add("wipe", coBools);
    def->label = L("Wipe while retracting");
    def->mode = comAdvanced;
    def->set_default_value(new ConfigOptionBools{false});

    // Declare retract values for filament profile, overriding the printer's extruder profile.
    for (auto& opt_key : filament_extruder_override_keys) {
        def = this->add_nullable(opt_key, it_opt->second.type);
        if (opt_key =="filament_retraction_length"||
            opt_key=="filament_wipe")
            def->mode       = comSimple;
        else
            def->mode       = comAdvanced;
    }
}
'''

PRESET_CPP = r'''
static std::vector<std::string> s_Preset_print_options{
    "layer_height", "wall_loops", /* a comment */ "sparse_infill_density",
    "shared_key"
};
static std::vector<std::string> s_Preset_filament_options {/*"filament_colour", */ "filament_type",
    "filament_retraction_length", "shared_key"
};
static std::vector<std::string> s_Preset_machine_limits_options {
    "machine_max_speed_x"
};
static std::vector<std::string> s_Preset_printer_options {
    "gcode_flavor", "shared_key"
};
static std::vector<std::string> s_Preset_sla_print_options {
    "sla_only"
};
'''


def test_the_filament_retraction_overrides_are_copies_of_the_printers_own_settings():
    s = S.build_schema(FILAMENT_LOOP, "t")
    for k in ("filament_retraction_length", "filament_retraction_speed", "filament_wipe"):
        assert k in s.keys, f"{k} is held by real presets and resolved by real Orca, and was missing"
    d, base = s.keys["filament_retraction_length"], s.keys["retraction_length"]
    assert (d.type, d.label, d.min, d.sidetext, d.nullable, d.origin) == (base.type, base.label, base.min, base.sidetext, True, "loop")
    assert d.level == "simple" and s.keys["filament_retraction_speed"].level == "advanced", "levels follow upstream's own if/else"
    assert s.keys["filament_wipe"].type == "coBools" and s.keys["filament_wipe"].editable


def test_scope_comes_from_the_option_lists_in_preset_cpp_and_the_first_list_wins_for_a_shared_key():
    sc = S.parse_scopes(PRESET_CPP)
    assert sc["layer_height"] == "process" and sc["filament_type"] == "filament"
    assert sc["machine_max_speed_x"] == "machine" and sc["gcode_flavor"] == "machine"
    assert sc["shared_key"] == "process", "process, then filament, then machine: the runner's own order"
    assert "filament_colour" not in sc, "a commented-out entry is not an option"
    assert "sla_only" not in sc, "SLA lists are not FFF presets"


def test_generation_attaches_scope_and_a_key_in_no_list_has_none():
    s = S.build_schema(MINI, "t", PRESET_CPP)
    assert s.keys["layer_height"].scope == "process"
    assert s.coverage["with_scope"] >= 1
    assert [k for k, d in s.keys.items() if d.scope is None], "most of MINI is in no list: a command-line or object option"
    assert S.Schema.from_dict(json.loads(json.dumps(s.to_dict()))).keys["layer_height"].scope == "process", "survives a round trip"
    assert S.build_schema(MINI, "t").keys["layer_height"].scope is None, "without Preset.cpp nothing has a scope"


def test_cli_warns_when_there_is_no_preset_cpp_to_take_scope_from(tmp_path, capsys):
    src = tmp_path / "PrintConfig.cpp"
    src.write_text(MINI)
    assert S.main(["--source", str(src), "--out", str(tmp_path / "o"), "--tag", "t"]) == 0
    assert "no Preset.cpp found" in capsys.readouterr().err
    (tmp_path / "Preset.cpp").write_text(PRESET_CPP)
    assert S.main(["--source", str(src), "--out", str(tmp_path / "o2"), "--tag", "t"]) == 0
    assert "no Preset.cpp" not in capsys.readouterr().err


@need_upstream
def test_the_measured_scope_table_only_holds_keys_a_real_orca_accepted(upstream):
    """`_MEASURED_SCOPES` is evidence, not a wish list, so every key in it must still be one the schema could
    not place on its own -- and nothing in it may be a key upstream refuses on the command line.

    `flush_volumes_matrix` is the one worth naming. Two probe runs disagreed about it and BOTH were defective:
    one sent a 1-element list for a 16-number value, the other sent sixteen zeroes and read Orca echoing a
    value it already had as proof. It was settled by sending `["137"] * 16` against a baseline of
    `["0", "280", ...]`: all sixteen came back, so Orca honours it. The probe now takes its width from Orca and
    forces the sample to differ from the current value, so neither mistake is reachable again."""
    assert S._MEASURED_SCOPES["flush_volumes_matrix"] == "process"
    assert len(S._MEASURED_SCOPES) == 23
    for key, scope in S._MEASURED_SCOPES.items():
        assert scope in ("process", "filament", "machine"), (key, scope)
        d = upstream.keys.get(key)
        if d is None:
            continue                     # a key this upstream tag does not declare: nothing to check
        assert not d.nocli, f"{key} is refused on the command line; a scope cannot help it"
        assert d.settable, f"{key} is not a print setting, so placing it is meaningless"
        assert d.scope_source == "measured", f"{key} should be marked as measured, not read from Preset.cpp"


@need_upstream
def test_a_measured_scope_never_overrides_one_upstream_states_itself(upstream):
    """Upstream's own option lists always win, so a later Orca that files one of these itself takes over
    silently and the measurement becomes dead weight rather than a competing second opinion."""
    for key in S._MEASURED_SCOPES:
        d = upstream.keys.get(key)
        if d is not None and d.scope_source == "preset_cpp":
            raise AssertionError(f"{key} is in Preset.cpp now; remove it from _MEASURED_SCOPES")


def test_the_two_sources_of_a_scope_are_told_apart_in_the_shipped_file():
    """A scope read from upstream's own option lists and one we measured are both scopes, and the file says
    which is which -- so a measurement can never be mistaken for upstream's own statement, and the ones to
    re-check when Orca changes can be found."""
    raw = json.loads(bundled_schema_path().read_text())["keys"]
    assert raw["layer_height"]["scope_source"] == "preset_cpp"
    assert raw["brim_ears"]["scope_source"] == "measured", "upstream lists it nowhere"
    assert raw["brim_ears"]["scope"] == "process"
    measured = {k for k, d in raw.items() if d.get("scope_source") == "measured"}
    assert measured == set(S._MEASURED_SCOPES), "the shipped file and the table must agree"
    # And nothing without a scope claims a source for one.
    assert not [k for k, d in raw.items() if d.get("scope_source") and not d.get("scope")]
