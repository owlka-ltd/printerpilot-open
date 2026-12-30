"""What the REAL OrcaSlicer 2.4.2 does with the files this hub writes, pinned against the FAKE.

These ran for the first time against the real binary and three things the fakes had assumed were wrong: the
adapted 3MF crashed Orca (SIGSEGV), a 3MF from a current Bambu Studio was refused with no message (exit 232),
and per-object speeds and accelerations from the source printer reached the target. The fake Orca in
``slicer_helpers`` now tells the truth about all three, so each regression fails here without a binary. The same
facts are re-measured on the real one in ``test_orca_real.py``. Nothing here needs OrcaSlicer or a printer."""
import json
import re
import zipfile
from pathlib import Path

import pytest

from printerpilot_hub.adapt import engine as E
from printerpilot_hub.adapt import rewrite
from printerpilot_hub.slicer import runner
from printerpilot_hub.slicer.profiles import ProfileStore
from adapt_helpers import U1, a1_settings, cube_model_xml, loaded_u1, make_3mf, make_service
from slicer_helpers import make_fake_orca, make_profiles, pillar_gcode

NEW_BAMBU = "BambuStudio-02.06.00.51"          # what a MakerWorld file saved by a current Bambu Studio says


@pytest.fixture
def svc(tmp_path, monkeypatch):
    return make_service(tmp_path, monkeypatch)[0]


@pytest.fixture
def eng(svc):
    return E.AdaptEngine(svc, poll_s=0.01)


def u1():
    return E.PrinterTarget("u1", "U1", U1, [loaded_u1()[0]])


def repack(src, dst, edit):
    """Copy a zip, passing every (name, bytes) through ``edit`` (return None to drop the entry)."""
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as out:
        for n in zin.namelist():
            d = edit(n, zin.read(n))
            if d is not None:
                out.writestr(n, d)
    return dst


def text(path, name):
    with zipfile.ZipFile(path) as z:
        return z.read(name).decode()


def with_object_settings(path, dst, lines):
    """Add per-object overrides (as Bambu Studio / Orca write them) to every <object> in model_settings.config."""
    extra = "".join(f'    <metadata key="{k}" value="{v}"/>\n' for k, v in lines)
    return repack(path, dst, lambda n, d: d.decode().replace('<object id="1">\n', '<object id="1">\n' + extra).encode()
                  if n == rewrite.MODEL_SETTINGS else d)


# ------------------------------------------------------------------------------------------ the fixture itself
def test_the_fixture_3mf_is_a_package_the_real_orca_can_open(tmp_path):
    """Real Orca says "Loading of a model file failed" (exit 250) for a 3MF with no `_rels/.rels`. The fixture
    lacked it, so every adapt test ran on a file only a fake would accept."""
    with zipfile.ZipFile(make_3mf(tmp_path / "a.3mf")) as z:
        assert "_rels/.rels" in z.namelist()


async def test_the_fake_refuses_a_3mf_with_no_package_root_like_the_real_one(tmp_path, monkeypatch):
    svc, _ = make_service(tmp_path, monkeypatch)
    bad = repack(make_3mf(tmp_path / "a.3mf"), tmp_path / "bad.3mf", lambda n, d: None if n == "_rels/.rels" else d)
    r = await E.AdaptEngine(svc, poll_s=0.01).adapt(bad, u1(), workdir=tmp_path / "w")
    assert r.status == "failed" and "250" in r.reason


# ------------------------------------------------------------------------------------------ SIGSEGV on filament_id
def test_filament_id_is_a_preset_identity_and_never_becomes_a_per_slot_list(svc):
    """Written as a list into the project it killed real Orca 2.4.2 with SIGSEGV right after loading the 3MF."""
    store = svc.profiles()
    machine = store.resolve("Snapmaker", "machine", "Snapmaker U1 (0.4 nozzle)")
    process = store.resolve("Snapmaker", "process", "0.20 Standard @Snapmaker U1 (0.4 nozzle)")
    fil = store.resolve("Snapmaker", "filament", "Snapmaker PLA @U1")
    assert fil.settings["filament_id"] == "GFSNAPPLA"          # the fixture is as real as the real presets are
    cfg, _ = rewrite.assemble_config(machine, process, [fil] * 4, overrides={}, colours=["#FFFFFF"] * 4,
                                     flush_matrix=["0"] * 16)
    assert "filament_id" not in cfg
    assert cfg["filament_type"] == ["PLA"] * 4                  # the per-slot keys are still written


async def test_an_adapted_project_does_not_crash_the_slicer_on_load(eng, tmp_path):
    r = await eng.adapt(make_3mf(tmp_path / "a1.3mf"), u1(), workdir=tmp_path / "w")
    assert r.status == "ready", r.reason
    assert "filament_id" not in json.loads(text(r.adapted_path, rewrite.PROJECT_SETTINGS))


# ------------------------------------------------------------------------------------------ exit 232, no message
async def test_a_current_bambu_studio_file_is_refused_by_the_cli_unless_told_it_may_be_newer(tmp_path, monkeypatch):
    """Orca's CLI refuses a 3MF saved by a slicer newer than itself: exit 232, and on stdout only "run found error, exit".
    The reason is in the log. Every MakerWorld download is such a file. The bare flag `--allow-newer-file` lifts that
    check (and only that check), and the RUNNER passes it so these files reach Orca at all."""
    import subprocess
    fake = make_fake_orca(tmp_path / "fake-orca")
    monkeypatch.setenv("FAKE_ORCA_GCODE", str(pillar_gcode(tmp_path / "plate.gcode")))
    src = make_3mf(tmp_path / "src.3mf")
    assert NEW_BAMBU in text(src, "3D/3dmodel.model")
    raw = [str(fake), "--logfile", str(tmp_path / "raw.log"), "--outputdir", str(tmp_path / "raw-out"), str(src)]
    refused = subprocess.run(raw, capture_output=True, text=True)
    assert refused.returncode == 232 and "Version Check" not in refused.stdout and refused.stderr == ""
    log_text = (tmp_path / "raw.log").read_text()
    assert runner.classify_failure(232, refused.stdout, refused.stderr, log_text)[0] == "file_version_unsupported"
    assert subprocess.run([raw[0], "--allow-newer-file", *raw[1:]], capture_output=True, text=True).returncode == 0

    store = ProfileStore(make_profiles(tmp_path / "profiles"))
    monkeypatch.setenv("FAKE_ORCA_RECORD", str(tmp_path / "argv.jsonl"))
    r = await runner.slice(src, store.resolve("Acme", "machine", "Acme A1 (0.4 nozzle)"),
                           store.resolve("Acme", "process", "0.20 Standard @A1"),
                           store.resolve("Acme", "filament", "Acme PLA"), {}, {}, store=store, orca_path=str(fake),
                           timeout_s=20)
    assert r.ok, r.error and (r.error.kind, r.error.message)
    argv = json.loads((tmp_path / "argv.jsonl").read_text().splitlines()[-1])
    assert argv.count("--allow-newer-file") == 1
    assert argv[argv.index("--allow-newer-file") + 1].startswith("--")      # bare: "--allow-newer-file 1" would make "1" a file


async def test_the_adapted_file_is_stamped_so_the_cli_accepts_it(eng, tmp_path):
    """The same file, adapted, must slice: its settings were rebuilt from the installed Orca's own profiles, so it
    carries an `OrcaSlicer` tag with the installed version (the tag outranks the Bambu Studio Application string)."""
    r = await eng.adapt(make_3mf(tmp_path / "a1.3mf"), u1(), workdir=tmp_path / "w")
    assert r.status == "ready", r.reason
    xml = text(r.adapted_path, "3D/3dmodel.model")
    assert NEW_BAMBU in xml                                     # provenance is untouched, the tag is ADDED
    assert xml.count('<metadata name="OrcaSlicer">2.4.2</metadata>') == 1


def test_stamp_adds_replaces_and_refuses_junk():
    xml = cube_model_xml()
    once = rewrite.stamp_orca_version(xml, "2.4.2")
    assert once.count('name="OrcaSlicer"') == 1
    assert rewrite.stamp_orca_version(once, "2.4.2") == once                       # idempotent
    assert '>2.4.9<' in rewrite.stamp_orca_version(once, "2.4.9") and 'name="OrcaSlicer">2.4.2<' not in \
        rewrite.stamp_orca_version(once, "2.4.9")                                  # replaces, never duplicates
    for junk in ("", "2.4.2</metadata><x/>", "unknown version"):
        assert rewrite.stamp_orca_version(xml, junk) == xml                        # never writes unvetted text
    bare = '<model unit="millimeter"><resources/></model>'
    assert 'name="OrcaSlicer">2.4.2<' in rewrite.stamp_orca_version(bare, "2.4.2")  # no Application line: still stamped


async def test_an_unreadable_orca_version_stamps_nothing_rather_than_a_guess(tmp_path, monkeypatch):
    svc, _ = make_service(tmp_path, monkeypatch)
    svc.manifests().installed_orca_version = lambda: "unknown"
    eng = E.AdaptEngine(svc, poll_s=0.01)
    assert eng._orca_version() is None


# ------------------------------------------------------------------------------------------ per-object leaks
OBJECT_MACHINE = [("outer_wall_speed", "77"), ("outer_wall_acceleration", "777"), ("travel_speed", "555"),
                  ("retraction_length", "9"), ("nozzle_temperature", "333")]
OBJECT_INTENT = [("support_style", "default"), ("sparse_infill_density", "40%"), ("wall_loops", "6")]


async def test_per_object_machine_overrides_from_the_source_printer_are_not_carried(eng, tmp_path):
    """Orca honours a setting written on an object and it outranks every preset, so a speed or acceleration the
    designer tuned for the SOURCE printer reached the target untouched (measured on the real binary: the predicted
    time of an adapted slice moved). Intent overrides on the object are the designer's and stay."""
    src = with_object_settings(make_3mf(tmp_path / "a1.3mf"), tmp_path / "obj.3mf", OBJECT_MACHINE + OBJECT_INTENT)
    r = await eng.adapt(src, u1(), workdir=tmp_path / "w")
    assert r.status == "ready", r.reason
    ms = text(r.adapted_path, rewrite.MODEL_SETTINGS)
    for k, _ in OBJECT_MACHINE:
        assert f'key="{k}"' not in ms, k
    for k, v in OBJECT_INTENT:
        assert f'key="{k}" value="{v}"' in ms, k
    assert 'key="name" value="cube"' in ms and 'key="extruder"' in ms           # structure is not a setting
    dropped = {d["key"]: d["reason"] for d in r.diff["keys_dropped"]}
    for k, _ in OBJECT_MACHINE:
        assert "original printer" in dropped[k], k                               # said out loud, not silently lost


def test_strip_only_touches_object_blocks_and_counts_what_it_removed():
    xml = ('<config>\n  <object id="1">\n    <metadata key="outer_wall_speed" value="9"/>\n'
           '    <part id="1">\n      <metadata key="outer_wall_speed" value="9"/>\n    </part>\n  </object>\n'
           '  <plate>\n    <metadata key="outer_wall_speed" value="9"/>\n  </plate>\n</config>\n')
    out, removed = rewrite.strip_object_settings(xml, lambda k: k == "outer_wall_speed")
    assert removed == {"outer_wall_speed": 2}
    assert out.count("outer_wall_speed") == 1 and "<plate>" in out and out.index("<plate>") < out.index("outer_wall")


# ------------------------------------------------------------------------------------------ preset precedence
async def test_cli_preset_values_outrank_the_3mf_but_keys_the_presets_lack_keep_the_3mfs(tmp_path, monkeypatch):
    """Measured on the real binary (re-run in test_orca_real.py): per KEY, a value in a --load-settings file beats
    the same key embedded in the 3MF; a key the CLI files do not carry keeps the 3MF's. The runner flattens
    presets, so the 3MF's embedded values lose nearly everywhere, which is why the adapt engine rebuilds the
    embedded settings from the target rather than relying on the old assumption that the 3MF wins."""
    store = ProfileStore(make_profiles(tmp_path / "profiles"))
    fake = make_fake_orca(tmp_path / "fake-orca")
    cfg = a1_settings(wall_loops="9", future_orca_option="only-in-the-3mf")
    cfg["version"] = "02.04.00.00"
    src = make_3mf(tmp_path / "src.3mf", cfg)
    src = repack(src, tmp_path / "ok.3mf", lambda n, d: d.replace(NEW_BAMBU.encode(), b"BambuStudio-02.04.00.00")
                 if n == "3D/3dmodel.model" else d)
    r = await runner.slice(src, store.resolve("Acme", "machine", "Acme A1 (0.4 nozzle)"),
                           store.resolve("Acme", "process", "0.20 Standard @A1"),
                           store.resolve("Acme", "filament", "Acme PLA"), {}, {}, store=store, orca_path=str(fake),
                           timeout_s=20)
    assert r.ok, r.error and r.error.message
    assert r.resolved_settings["wall_loops"] == "3"                              # the preset (3) beat the 3MF (9)
    assert r.resolved_settings["future_orca_option"] == "only-in-the-3mf"        # nothing in the presets: 3MF stays


# ------------------------------------------------------------------------------------------ Orca's own validation
async def test_a_value_orca_itself_refuses_is_reported_as_that_and_names_the_setting(tmp_path, monkeypatch):
    """Orca checks bounds itself (exit 238) and says which setting on stderr. Without this the caller got "failed
    and printed no explanation" for a failure Orca had in fact explained."""
    store = ProfileStore(make_profiles(tmp_path / "profiles"))
    fake = make_fake_orca(tmp_path / "fake-orca")
    monkeypatch.setenv("FAKE_ORCA_MODE", "invalid_setting")
    model = tmp_path / "m.stl"
    model.write_text("solid x\nendsolid x\n")
    r = await runner.slice(model, store.resolve("Acme", "machine", "Acme A1 (0.4 nozzle)"),
                           store.resolve("Acme", "process", "0.20 Standard @A1"),
                           store.resolve("Acme", "filament", "Acme PLA"), {}, {}, store=store, orca_path=str(fake),
                           timeout_s=20)
    assert r.exit_code == 238 and r.error.kind == "invalid_setting"
    assert "layer_height: invalid value" in r.error.recognised


# ------------------------------------------------------------------------------------------ G-code metrics, both shapes
def test_bambu_gcode_carries_its_time_in_the_header_and_the_parser_reads_it(tmp_path):
    """Real Orca 2.4.2 writes the print time as a FOOTER line for every vendor but Bambu. For a Bambu machine the only
    estimate is a HEADER line, so a parser that read the footer alone returned no time (and no cost) for every
    Bambu target: measured on a real A1 slice. The fake wrote only the footer form, which is why this went unseen."""
    bbl = pillar_gcode(tmp_path / "bbl.gcode", wide=True, time="21m 38s", grams=5.64, style="bbl")
    m = runner.parse_gcode_metrics(bbl)
    assert m["predicted_time_s"] == 21 * 60 + 38           # the TOTAL (what a Bambu printer shows), not 15m 23s
    assert m["filament_g"] == 5.64 and m["filament_mm"] == 1000.5 and m["filament_cost"] == 0.10
    assert m["layer_count"] == 130 and m["object_height_mm"] == 26.0
    assert runner.reached_footer(bbl)                       # and the truncation guard still sees a finished file


def test_klipper_style_gcode_still_reads_its_footer(tmp_path):
    kl = pillar_gcode(tmp_path / "kl.gcode", wide=True, time="15m 8s", grams=3.63, style="klipper")
    m = runner.parse_gcode_metrics(kl)
    assert m["predicted_time_s"] == 15 * 60 + 8 and m["filament_g"] == 3.63 and m["filament_cost"] == 0.10


async def test_a_bambu_slice_through_the_runner_reports_a_time_and_no_missing_time_warning(tmp_path, monkeypatch):
    store = ProfileStore(make_profiles(tmp_path / "profiles"))
    fake = make_fake_orca(tmp_path / "fake-orca")
    monkeypatch.setenv("FAKE_ORCA_GCODE", str(pillar_gcode(tmp_path / "bbl.gcode", wide=True, time="21m 38s",
                                                           style="bbl")))
    model = tmp_path / "m.stl"
    model.write_text("solid x\nendsolid x\n")
    r = await runner.slice(model, store.resolve("Acme", "machine", "Acme A1 (0.4 nozzle)"),
                           store.resolve("Acme", "process", "0.20 Standard @A1"),
                           store.resolve("Acme", "filament", "Acme PLA"), {}, {}, store=store, orca_path=str(fake),
                           timeout_s=20)
    assert r.ok and r.predicted_time_s == 1298
    assert not any("time estimate" in w for w in r.warnings)


# ------------------------------------------------------------------------------------------ a genuine MakerWorld file
MAKERWORLD = Path(__file__).parent / "fixtures" / "makerworld_h2c_reduced.3mf"


async def test_a_real_makerworld_h2c_file_is_refused_honestly_then_adapts_in_one_colour(eng, tmp_path):
    """`fixtures/makerworld_h2c_reduced.3mf` is a real MakerWorld download (Bambu Studio 02.05.00.66, Bambu Lab H2C, nine
    filaments, painted) with the 100 MB mesh swapped for a painted 20 mm cube. The CLI would refuse it (232), so it
    only slices because the adapted copy is stamped. Nine colours onto four heads is refused with the way out."""
    assert "BambuStudio-02.05.00.66" in text(MAKERWORLD, "3D/3dmodel.model")
    r = await eng.adapt(MAKERWORLD, u1(), workdir=tmp_path / "w1")
    assert r.status == "cannot" and "9 colours" in r.reason and r.options == ["one_colour"]
    r = await eng.adapt(MAKERWORLD, u1(), workdir=tmp_path / "w2", option="one_colour")
    assert r.status == "ready", r.reason
    assert '<metadata name="OrcaSlicer">2.4.2</metadata>' in text(r.adapted_path, "3D/3dmodel.model")
