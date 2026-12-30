"""The move to OrcaSlicer 2.5.1: its compiled presets (orca_opc.py), the choice of Orca with its way back to 2.4.2 (orca_choice.py),
and what follows from them (the preset folder, the settings list, colour mixing, the preview).

Compare 2.5 on his real files and do not switch the hub to 2.5 until 2.5.0 is released stable. 2.5.0 is stable and 2.5.1 is
current, so the hub slices with 2.5.1 and a flag file goes back to 2.4.2.
"""
import json
import os
import struct
import zlib
from pathlib import Path

import pytest

from printerpilot_hub import paths
from printerpilot_hub.slicer import orca_choice, orca_opc, orca_preview, runner
from printerpilot_hub.slicer import service as service_mod
from printerpilot_hub.slicer.profiles import ProfileError, ProfileStore, default_root, has_vendor
from printerpilot_hub.slicer.service import RequestError, SlicerService, bundled_schema_path, schema_choice

APP_251 = Path("/Applications/OrcaSlicer-2.5.1.app")


@pytest.fixture(autouse=True)
def _starts_on_the_normal_orca(isolated_dirs):
    """These tests are about the default and the way back, so each starts on 2.5.1 even in a PRINTERPILOT_TEST_ORCA=2.4.2
    run, and sets the flag itself where it means to."""
    (paths.config_dir() / orca_choice.FLAG_FILE).unlink(missing_ok=True)
REAL_251 = has_vendor(APP_251 / "Contents" / "Resources" / "profiles", "Snapmaker")


# ============================================================================== a tiny .opc writer, for the reader's tests
class _W:
    def __init__(self):
        self.b = bytearray()

    def u8(self, v): self.b += struct.pack("<B", v)
    def u16(self, v): self.b += struct.pack("<H", v)
    def u32(self, v): self.b += struct.pack("<I", v)
    def i32(self, v): self.b += struct.pack("<i", v)
    def u64(self, v): self.b += struct.pack("<Q", v)
    def f64(self, v): self.b += struct.pack("<d", v)

    def s(self, v: str):
        e = v.encode()
        self.u64(len(e))
        self.b += e

    def ss(self, vs):
        self.u64(len(vs))
        for v in vs:
            self.s(v)


# (key, ConfigOptionType, writer of the value)
KEYS = [
    ("layer_height", orca_opc.coFloat, lambda w: w.f64(0.2)),
    ("wall_loops", orca_opc.coInt, lambda w: w.i32(3)),
    ("sparse_infill_density", orca_opc.coPercent, lambda w: w.f64(15.0)),
    ("nozzle_diameter", orca_opc.coFloat + orca_opc.VEC, lambda w: (w.u64(2), w.f64(0.4), w.f64(0.6))),
    ("printable_area", orca_opc.coPoint + orca_opc.VEC,
     lambda w: (w.u64(2), w.f64(0), w.f64(0), w.f64(270), w.f64(0))),
    ("enable_arc_fitting", orca_opc.coEnum, lambda w: (w.u32(1), w.u16(1))),      # enum value index 1 -> "disabled"
    ("retract_when_changing_layer", orca_opc.coBool + orca_opc.VEC, lambda w: (w.u64(2), w.u8(1), w.u8(255))),
    ("filament_type", orca_opc.coString + orca_opc.VEC, lambda w: w.ss(["PLA"])),
    ("bridge_acceleration", orca_opc.coFloatOrPercent, lambda w: (w.f64(50), w.u8(1))),
    ("machine_start_gcode", orca_opc.coString, lambda w: w.s("G28\nM104 S{x}")),
    ("deretraction_speed", orca_opc.coFloat + orca_opc.VEC, lambda w: (w.u64(1), w.f64(float("nan")))),
]


def make_opc(vendor="Acme", entries=None, *, version_word=2, corrupt_crc=False, extra=b"") -> bytes:
    """Bytes laid out as OrcaSlicer v2.5.1's PresetCacheFormat.cpp writes them."""
    entries = entries if entries is not None else {
        "process": [("fdm_base", "process/fdm_base.json", [0, 1, 2], "", [])],
        "filament": [("Acme PLA", "filament/Acme PLA.json", [7, 10], "", ["Old Acme PLA"])],
        "machine": [("Acme One 0.4", "machine/Acme One 0.4.json", [3, 4, 5, 6, 8, 9], "fdm_machine", [])],
    }
    w = _W()
    w.u32(2)
    w.s(vendor)
    w.s("2.5.0.1")
    w.ss([k for k, _t, _f in KEYS])
    w.u64(len(KEYS))
    for _k, t, _f in KEYS:
        w.u16(t)
    w.ss(["", "disabled", "enabled"])
    # map<string, VendorProfile>: one vendor with one printer model
    w.u64(1)
    w.s(vendor)
    w.s(vendor); w.s(vendor.lower()); w.s("2.5.0.1"); w.s(""); w.s("")
    w.u64(1)                                                   # models
    w.s("acme-one"); w.s("Acme One"); w.s(""); w.u8(0); w.s("Acme")
    w.u64(1); w.s("0.4")                                       # variants
    w.ss(["Acme PLA"]); w.ss([])
    for _ in range(9):
        w.s("")
    w.ss(["Acme PLA"]); w.ss([])                               # default filaments, sla
    for kind in ("process", "filament", "machine"):
        es = entries.get(kind, [])
        w.u32(len(es))
        for name, sub, idxs, inherits, renamed in es:
            w.s(name); w.s(sub)
            w.u32(len(idxs))
            for i in idxs:
                w.u16(i)
                KEYS[i][2](w)
            w.s(inherits); w.ss([]); w.s(""); w.s("true"); w.s(""); w.s(""); w.ss(renamed)
    w.u64(0)
    body = bytes(w.b) + extra
    crc = zlib.crc32(body) & 0xFFFFFFFF
    if corrupt_crc:
        crc ^= 1
    return struct.pack("<IIQI", orca_opc.MAGIC, version_word, len(body), crc) + body


# ============================================================================== orca_opc: reading a vendor's compiled presets
def test_every_value_type_reads_back_as_the_text_a_json_profile_carries():
    v = orca_opc.read_bytes(make_opc(), "Acme")
    assert (v.name, v.version, v.parse_errors) == ("Acme", "2.5.0.1", 0)
    m = v.files["machine/Acme One 0.4.json"]
    assert m["type"] == "machine" and m["inherits"] == "fdm_machine" and m["instantiation"] == "true"
    assert m["nozzle_diameter"] == ["0.4", "0.6"]
    assert m["printable_area"] == ["0x0", "270x0"]
    assert m["enable_arc_fitting"] == "disabled"
    assert m["bridge_acceleration"] == "50%"
    assert m["retract_when_changing_layer"] == ["1", "nil"]                 # 255 is a nullable bool's nil
    assert m["machine_start_gcode"] == "G28\nM104 S{x}"
    f = v.files["filament/Acme PLA.json"]
    assert f["filament_type"] == ["PLA"] and f["deretraction_speed"] == ["nil"]
    assert f["renamed_from"] == ["Old Acme PLA"]
    p = v.files["process/fdm_base.json"]
    assert p["layer_height"] == "0.2" and "inherits" not in p
    assert p["wall_loops"] == "3" and p["sparse_infill_density"] == "15%"


def test_the_index_has_the_shape_of_a_vendor_json():
    v = orca_opc.read_bytes(make_opc(), "Acme")
    assert v.index["machine_model_list"] == [{"name": "Acme One", "sub_path": "machine/Acme One.json"}]
    assert v.index["filament_list"] == [{"name": "Acme PLA", "sub_path": "filament/Acme PLA.json"}]
    assert v.index["version"] == "2.5.0.1"


@pytest.mark.parametrize("data,words", [
    (make_opc(corrupt_crc=True), "checksum"),
    (make_opc(version_word=3), "format 3"),
    (make_opc()[:-9], "size"),
    (b"XXXX" + make_opc()[4:], "magic"),
    (make_opc(extra=b"\0"), "left over"),
], ids=["crc", "format", "truncated", "magic", "trailing-bytes"])
def test_a_damaged_or_unknown_cache_is_refused_in_words(data, words):
    with pytest.raises(orca_opc.OpcError) as e:
        orca_opc.read_bytes(data, "Acme")
    assert words in e.value.reason


def test_a_cache_for_another_vendor_is_refused():
    with pytest.raises(orca_opc.OpcError) as e:
        orca_opc.read_bytes(make_opc("Acme"), "Other")
    assert "Acme" in e.value.reason


# ============================================================================== ProfileStore over .opc
def _opc_root(tmp_path: Path, entries=None) -> Path:
    root = tmp_path / "profiles"
    (root / "Acme").mkdir(parents=True)                           # 2.5 keeps the images folder beside the cache
    (root / "Acme.opc").write_bytes(make_opc("Acme", entries))
    return root


def test_a_store_reads_a_vendor_that_ships_only_an_opc(tmp_path):
    st = ProfileStore(root=_opc_root(tmp_path))
    assert st.vendors() == ["Acme"] and has_vendor(st.root, "Acme")
    assert st.vendor_index("Acme").machine_model_names == ["Acme One"]
    r = st.resolve("Acme", "filament", "Acme PLA")
    assert r.settings["filament_type"] == ["PLA"] and r.vendor == "Acme"


def test_an_old_preset_name_follows_orcas_own_renamed_from_and_says_so(tmp_path):
    st = ProfileStore(root=_opc_root(tmp_path))
    r = st.resolve("Acme", "filament", "Old Acme PLA")
    assert r.name == "Acme PLA"
    assert any('renamed the filament preset "Old Acme PLA" to "Acme PLA"' in n for n in r.notes)
    with pytest.raises(ProfileError):
        st.resolve("Acme", "filament", "Never Existed")


def test_include_layers_over_the_parent_and_under_the_presets_own_keys(tmp_path):
    root = tmp_path / "profiles"
    (root / "V" / "process").mkdir(parents=True)
    (root / "V.json").write_text(json.dumps({"name": "V", "version": "1", "process_list": [
        {"name": n, "sub_path": f"process/{n}.json"} for n in ("base", "inc", "leaf")]}))
    w = lambda n, d: (root / "V" / "process" / f"{n}.json").write_text(json.dumps(d))
    w("base", {"name": "base", "layer_height": "0.2", "wall_loops": "2", "sparse_infill_density": "10%"})
    w("inc", {"name": "inc", "instantiation": "false", "wall_loops": "4", "sparse_infill_density": "30%"})
    w("leaf", {"name": "leaf", "inherits": "base", "include": ["inc"], "sparse_infill_density": "50%"})
    s = ProfileStore(root=root).resolve("V", "process", "leaf").settings
    assert (s["layer_height"], s["wall_loops"], s["sparse_infill_density"]) == ("0.2", "4", "50%")
    assert "include" not in s
    w("leaf", {"name": "leaf", "inherits": "base", "include": "missing"})
    with pytest.raises(ProfileError, match="includes 'missing'"):
        ProfileStore(root=root).resolve("V", "process", "leaf")


# ============================================================================== orca_choice: 2.5.1, and the way back
def test_the_hub_slices_with_2_5_1_by_default(isolated_dirs, monkeypatch):
    monkeypatch.delenv("PRINTERPILOT_ORCA_BIN", raising=False)
    monkeypatch.delenv("PRINTERPILOT_ORCA_PROFILES", raising=False)
    assert orca_choice.active() is orca_choice.CURRENT and orca_choice.CURRENT.version == "2.5.1"
    assert runner.orca_binary() == "/Applications/OrcaSlicer-2.5.1.app/Contents/MacOS/OrcaSlicer" == runner.DEFAULT_ORCA
    assert runner.orca_datadir() == paths.data_dir() / "slicer" / "orca-data-2.5.1"
    assert default_root() == APP_251 / "Contents" / "Resources" / "profiles"
    assert bundled_schema_path().name == "orca-schema-v2.5.1.facts.json"
    assert json.loads(bundled_schema_path().read_text())["orca_tag"] == "v2.5.1"
    assert orca_choice.to_dict()["set_back"] is False


def test_the_flag_file_goes_back_to_2_4_2_exactly_as_before_and_no_restart(isolated_dirs, monkeypatch):
    monkeypatch.delenv("PRINTERPILOT_ORCA_BIN", raising=False)
    monkeypatch.delenv("PRINTERPILOT_ORCA_PROFILES", raising=False)
    f = paths.config_dir() / orca_choice.FLAG_FILE
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("")
    assert orca_choice.active().version == "2.4.2"
    assert runner.orca_binary() == "/Applications/OrcaSlicer.app/Contents/MacOS/OrcaSlicer"
    assert runner.orca_datadir() == paths.data_dir() / "slicer" / "orca-data"          # 2.4.2's own, never 2.5.1's
    assert default_root() == Path("/Applications/OrcaSlicer.app/Contents/Resources/profiles")
    assert bundled_schema_path().name == "orca-schema-v2.4.2.facts.json"
    d = orca_choice.to_dict()
    assert d["set_back"] is True and "Delete" in d["message"]
    f.write_text("# my copy\n/Applications/Old Orca.app\n")
    assert orca_choice.active().binary == "/Applications/Old Orca.app/Contents/MacOS/OrcaSlicer"
    f.unlink()
    assert orca_choice.active().version == "2.5.1"


def test_a_generated_list_for_another_orca_is_passed_over_and_said_so(isolated_dirs, monkeypatch):
    """The user's hub has a generated orca-schema-v2.4.2.json in its data folder: it must not outrank 2.5.1's list (the
    version guard would then refuse every slice), and it must come back while the hub is set back to 2.4.2."""
    monkeypatch.delenv("PRINTERPILOT_ORCA_SCHEMA", raising=False)
    d = paths.data_dir() / "slicer"
    d.mkdir(parents=True, exist_ok=True)
    gen = json.loads((Path(service_mod.__file__).with_name("data") / "orca-schema-v2.4.2.facts.json").read_text())
    (d / "orca-schema-v2.4.2.json").write_text(json.dumps(gen))
    monkeypatch.setattr(service_mod, "_untrusted_reason", lambda p: None)
    chosen, skipped = schema_choice()
    assert chosen == bundled_schema_path() and chosen.name == "orca-schema-v2.5.1.facts.json"
    assert skipped and "this hub slices with OrcaSlicer 2.5.1" in skipped[0]["reason"]
    (paths.config_dir() / orca_choice.FLAG_FILE).write_text("")
    assert schema_choice()[0] == d / "orca-schema-v2.4.2.json"


# ============================================================================== colour mixing and the retired preview
def test_mixing_is_an_ordinary_slice_on_2_5_1_and_refused_in_words_on_2_4_2(isolated_dirs):
    svc = SlicerService()
    mix = {"mix": [{"components": [1, 2]}]}
    assert svc.mix_engine(mix) is None
    assert svc.mix_engine({**mix, "orca": "preview"}) is None              # what an app from October sends
    (paths.config_dir() / orca_choice.FLAG_FILE).write_text("")
    with pytest.raises(RequestError) as e:
        svc.mix_engine(mix)
    assert e.value.status == 409 and "set back to OrcaSlicer 2.4.2" in e.value.reason


def test_the_preview_is_retired_off_whatever_the_flag_says(isolated_dirs):
    assert orca_preview.preview_schema_path() is None
    (paths.config_dir() / orca_preview.FLAG_FILE).write_text("")          # the user's hub has this empty file
    pv = orca_preview.read()
    assert pv.on is False and pv.to_dict()["available"] is False
    with pytest.raises(orca_preview.PreviewOff) as e:
        orca_preview.require()
    assert "no OrcaSlicer preview at the moment" in e.value.reason


# ============================================================================== the real 2.5.1 bundle
real = pytest.mark.skipif(not REAL_251, reason="needs OrcaSlicer 2.5.1 installed at /Applications/OrcaSlicer-2.5.1.app")


@real
def test_real_2_5_1_presets_for_owners_printers_resolve_from_its_own_opc():
    st = ProfileStore(root=APP_251 / "Contents" / "Resources" / "profiles")
    assert not list(st.root.glob("Snapmaker.json"))                       # really the compiled form
    u1 = st.resolve("Snapmaker", "machine", "Snapmaker U1 (0.4 nozzle)").settings
    assert u1["printer_model"] == "Snapmaker U1" and u1["gcode_flavor"] == "klipper"
    assert u1["printer_extruder_id"] == ["1", "1", "2", "2", "3", "3", "4", "4"]
    assert "SET_PURIFIER_MODE" in u1["machine_start_gcode"]               # Snapmaker's own now, not the hub's
    assert st.resolve("Snapmaker", "process", "0.20 Standard @Snapmaker U1 (0.4 nozzle)").settings["layer_height"] == "0.2"
    sv = st.resolve("Sovol", "machine", "Sovol SV08 MAX 0.4 nozzle").settings
    assert sv["printer_model"] == "Sovol SV08 MAX"
    a1 = st.resolve("BBL", "machine", "Bambu Lab A1 0.4 nozzle").settings
    assert a1["printer_model"] == "Bambu Lab A1"
    assert st.machine_models_matching({"brand": "Snapmaker", "model": "U1"}) == [("Snapmaker", "Snapmaker U1")]


@real
def test_real_2_5_1_every_vendor_decodes():
    root = APP_251 / "Contents" / "Resources" / "profiles"
    for f in sorted(root.glob("*.opc")):
        v = orca_opc.read(f)
        assert v.files and v.name == f.stem


@real
def test_real_2_5_1_the_u1s_own_toolchange_retract_wins_over_the_hubs_old_table():
    """2.5.1 carries Snapmaker's per-filament tool-change retract itself; the hub's 2.4.2-era table stands aside (and
    would have written into the wrong slot of 2.5's two-entries-per-extruder list)."""
    from printerpilot_hub.slicer import vendor_tuning
    st = ProfileStore(root=APP_251 / "Contents" / "Resources" / "profiles")
    m = dict(st.resolve("Snapmaker", "machine", "Snapmaker U1 (0.4 nozzle)").settings)
    before = list(m["retract_length_toolchange"])
    f = st.resolve("Snapmaker", "filament", "Snapmaker TPU 90A @U1").settings
    assert vendor_tuning.apply_toolchange_retract(m, ["Snapmaker TPU 90A @U1"], [f]) == {}
    assert m["retract_length_toolchange"] == before


# ============================================================================== the U1 start command's single figures
@pytest.mark.parametrize("value,want", [
    ([220, 500, 220, 500], "220"), ("220,500,220,500", "220"), (150.0, "150.0"), ("0.2,0.2", "0.2"), (None, None),
    ("by layer", None)])
def test_a_per_variant_list_gives_the_touchscreen_its_first_figure(value, want):
    """2.5.1 writes outer_wall_speed per extruder and nozzle kind; the start command's OUTER_WALL_SPEED was silently left
    out when it arrived as a list. It is the first entry: extruder 1's standard nozzle, what 2.4.2's one value was."""
    from printerpilot_hub import tool_map
    assert tool_map._num(value) == want


# ============================================================================== every filament a bed temperature for the plate
U1_MACHINE = {"printer_model": "Snapmaker U1"}


def _f(ftype, **plates):
    keys = {"tex": "textured_plate_temp", "hot": "hot_plate_temp", "eng": "eng_plate_temp"}
    d = {"filament_type": [ftype]}
    for k, v in plates.items():
        d[keys[k]] = [str(v)]
        d[keys[k] + "_initial_layer"] = [str(v)]
    return d


def test_each_filament_without_a_plate_temperature_gets_one_and_the_others_keep_theirs():
    """2.5.1 refuses a slice when ANY filament has no temperature for the plate (Silk + Snapmaker PLA on the U1:
    "Textured PEI Plate does not support filament 2"); 2.4.2 only read filament 1."""
    from printerpilot_hub.slicer import plates
    silk, pla, abs_ = _f("PLA", tex=65, hot=65), _f("PLA", tex=0, hot=55), _f("ABS", tex=0, hot=100)
    notes = plates.fill_filament_temps(U1_MACHINE, "Textured PEI Plate", [("Silk", silk), ("PLA", pla), ("ABS", abs_)], {})
    assert silk["textured_plate_temp"] == ["65"]                         # its own, untouched
    assert pla["textured_plate_temp"] == ["65"] == pla["textured_plate_temp_initial_layer"]     # the owner's PLA figure
    assert abs_["textured_plate_temp"] == ["100"]                        # its own High Temp Plate figure
    assert any(n.startswith("Filament 2 (PLA)") and "65°C" in n for n in notes)
    assert any(n.startswith("Filament 3 (ABS)") and "High Temp Plate" in n for n in notes)


def test_no_safe_figure_is_said_in_words_and_nothing_is_invented():
    from printerpilot_hub.slicer import plates
    odd = _f("PC", tex=0, hot=0, eng=0)
    notes = plates.fill_filament_temps(U1_MACHINE, "Textured PEI Plate", [("Odd PC", odd)], {})
    assert odd["textured_plate_temp"] == ["0"]
    assert "cannot pick a safe one" in notes[0]


def test_the_customers_own_plate_temperature_is_never_replaced_and_an_unknown_printer_is_left_alone():
    from printerpilot_hub.slicer import plates
    pla = _f("PLA", tex=0, hot=55)
    assert plates.fill_filament_temps(U1_MACHINE, "Textured PEI Plate", [("PLA", pla)], {"textured_plate_temp": "50"}) == []
    assert pla["textured_plate_temp"] == ["0"]
    assert plates.fill_filament_temps({"printer_model": "Nobody's Printer"}, "Textured PEI Plate", [("PLA", pla)], {}) == []
