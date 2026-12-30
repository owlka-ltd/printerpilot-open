"""PrinterPilot's slicing and adapt engines against the REAL OrcaSlicer, first run (Orca 2.4.2).

Everything else in the suite drives a fake Orca. These tests drive the installed binary, so they skip where there is
none (CI, a fresh checkout) and run where there is. Each pins a MEASURED fact; the fake in ``slicer_helpers`` is
made to agree with each one and ``test_orca_contract.py`` pins the same facts without a binary.

If one of these fails after an Orca upgrade, that is the point: re-measure, then change the fake and the engine to
match what the new binary does. Slices here are a 20 mm cube and take well under a second each."""
import json
import os
import re
import struct
import subprocess
import zipfile
from pathlib import Path

import pytest

from printerpilot_hub.adapt import engine as E
from printerpilot_hub.adapt import rewrite
from printerpilot_hub.slicer import orca_choice, runner
from printerpilot_hub.slicer.profiles import ProfileStore, default_root, has_vendor
from printerpilot_hub.slicer.service import SlicerService
from adapt_helpers import SRC_END, SRC_START, a1_settings, make_3mf

ORCA = runner.orca_binary()
pytestmark = pytest.mark.skipif(
    not (os.path.isfile(ORCA) and os.access(ORCA, os.X_OK) and has_vendor(default_root(), "Snapmaker")),
    reason="needs the real OrcaSlicer app and its bundled profiles (measured on 2.4.2, re-run on 2.5.1)")

U1_MACHINE, U1_PROCESS, U1_FILAMENT = ("Snapmaker U1 (0.4 nozzle)", "0.20 Standard @Snapmaker U1 (0.4 nozzle)",
                                       "Snapmaker PLA @U1")
U1 = {"id": "u1", "name": "Snapmaker U1", "family": "moonraker", "brand": "Snapmaker", "model": "U1",
      "shape": "toolchanger"}


# ------------------------------------------------------------------------------------------ helpers
def cube_stl(path: Path, side=20.0) -> Path:
    v = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)]
    tris = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7),
            (2, 7, 6), (3, 0, 4), (3, 4, 7)]
    with path.open("wb") as f:
        f.write(b"\0" * 80 + struct.pack("<I", len(tris)))
        for t in tris:
            f.write(struct.pack("<3f", 0, 0, 0))
            for i in t:
                f.write(struct.pack("<3f", *[c * side for c in v[i]]))
            f.write(b"\0\0")
    return path


def header(gcode_path, key):
    m = re.search(rf"^; {key} = (.*)$", Path(gcode_path).read_text(errors="replace"), re.M)
    return m.group(1) if m else None


def orca():
    """The binary the hub slices with in THIS test (asked at call time: `PRINTERPILOT_TEST_ORCA=2.4.2` sets the way-back
    flag per test, after this module was imported)."""
    return runner.orca_binary()


def version():
    return orca_choice.active().version


_STORES: dict = {}


@pytest.fixture
def store():
    """One ProfileStore per presets folder, so a 2.4.2 run never resolves 2.5.1's presets (or the other way round)."""
    root = default_root()
    if root not in _STORES:
        _STORES[root] = ProfileStore()
    return _STORES[root]


@pytest.fixture
def u1(store):
    return (store.resolve("Snapmaker", "machine", U1_MACHINE), store.resolve("Snapmaker", "process", U1_PROCESS),
            store.resolve("Snapmaker", "filament", U1_FILAMENT))


@pytest.fixture
def cube(tmp_path):
    return cube_stl(tmp_path / "cube20.stl")


async def slice_(model, u1, store, tmp_path, overrides=None):
    m, p, f = u1
    return await runner.slice(model, m, p, [f], overrides or {}, {}, store=store, workdir=tmp_path / "job",
                              datadir=tmp_path / "orca-data", timeout_s=120)


def raw_orca(args, tmp_path, tag="raw"):
    out = tmp_path / tag
    # --logfile keeps Orca from dropping a `00000.log` into the working directory
    p = subprocess.run([orca(), "--datadir", str(tmp_path / "orca-data"), *args, "--outputdir", str(out),
                        "--logfile", str(tmp_path / f"{tag}.log")],
                       capture_output=True, text=True, timeout=120)
    return p, out


#: The build plate and its bed temperature, as the runner adds them (runner._default_plate) and in the file its scope says.
#: Re-measured on 2.5.1: without them a raw CLI slice of the flat U1 presets exits 195 ("got error when validate: Plate 1:
#: Cool Plate does not support filament 1": Snapmaker PLA @U1 has cool_plate_temp 0), which 2.4.2 never checked. Pinned by
#: test_the_cli_refuses_a_filament_with_no_temperature_for_the_default_cool_plate.
PLATE = {"process": {"curr_bed_type": "Textured PEI Plate"},
         "filament": {"textured_plate_temp": ["65"], "textured_plate_temp_initial_layer": ["65"]}}


def write_flat(u1, tmp_path, process_edit=None, plate=True):
    """The three flattened presets as files, the way the runner writes them; ``process_edit`` mutates the process.
    ``plate`` adds the plate the runner would name (``PLATE``)."""
    files = {}
    for kind, preset in zip(("machine", "process", "filament"), u1):
        d = dict(preset.settings)
        d.update({"from": "system", "type": kind, "name": preset.name, **(PLATE.get(kind, {}) if plate else {})})
        if kind == "process" and process_edit:
            d = process_edit(d)
        files[kind] = tmp_path / f"{kind}.json"
        files[kind].write_text(json.dumps(d))
    return files


def orca_ok_3mf(tmp_path, name="ok.3mf", **over):
    """A 3MF the real CLI will open: package root present, and saved by a Bambu Studio old enough for 2.4.2."""
    src = make_3mf(tmp_path / "src.3mf", a1_settings(**over))
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(tmp_path / name, "w", zipfile.ZIP_DEFLATED) as out:
        for n in zin.namelist():
            d = zin.read(n)
            out.writestr(n, d.replace(b"BambuStudio-02.06.00.51", b"BambuStudio-02.04.00.00")
                         if n == "3D/3dmodel.model" else d)
    return tmp_path / name


# ------------------------------------------------------------------------------------------ 1. does it slice at all
async def test_the_runner_slices_a_cube_on_the_real_orca_for_the_u1(u1, store, cube, tmp_path):
    """Re-measured on 2.5.1: the same cube slices the same (100 layers, 20.05 mm, M190 S65, every footer number parsed
    although 2.5.1 now writes the print statistics AFTER the CONFIG_BLOCK); only the version line moved."""
    r = await slice_(cube, u1, store, tmp_path)
    assert r.ok, r.error and (r.error.message, r.error.stdout, r.error.stderr)
    assert r.exit_code == 0 and r.gcode_path and Path(r.gcode_path).stat().st_size > 10_000
    assert re.search(rf"^; generated by OrcaSlicer {re.escape(version())} ", Path(r.gcode_path).read_text()[:400], re.M)
    assert header(r.gcode_path, "gcode_flavor") == "klipper"                # the U1's, from the flattened chain
    assert r.predicted_time_s and r.filament_g and r.layer_count == 100 and abs(r.object_height_mm - 20.05) < 0.01
    # The only notes are the runner naming the plate and bed it chose (runner._default_plate).
    assert [w for w in r.warnings if "Plate" not in w] == [] and r.resolved_settings["layer_height"] == "0.2"
    assert re.search(r"^M190 S65", Path(r.gcode_path).read_text(), re.M), "the U1 is not sliced onto a cold bed"
    cmd = r.command
    assert cmd[0] == orca() and cmd[cmd.index("--slice") + 1] == "0" and "--export-settings" in cmd
    assert cmd[cmd.index("--load-settings") + 1].count(";") == 1


async def test_the_cli_does_not_follow_inherits_so_flattening_is_load_bearing(u1, store, cube, tmp_path):
    """Handed the U1's leaf presets, which `inherits` their parents, the real CLI exits 0 and slices with every
    inherited value missing: klipper became marlin (M486 object labels the U1 rejects), the wall speed fell from 200
    to 60. No message anywhere. The runner's flattening is the only thing standing between that and a print.

    Re-measured on 2.5.1 (whose presets are compiled .opc, so the leaves are written out exactly as the store reads
    them, with 2.4.2's `"from": "system"` and without the list-valued `renamed_from` 2.5.1 refuses): 2.5.1 still does
    not resolve `inherits` from a file, but no longer slices: it exits 251, "can not resolve preset ... Preset was not
    found in the loaded bundle". Wrong-and-silent became refused; flattening is still the only way to slice. And 2.5.1
    writes the per-extruder outer wall speed as one value per head (200,200,200,200: the Standard variant)."""
    idx = store.vendor_index("Snapmaker")
    leaf = {}
    for kind, name in (("machine", U1_MACHINE), ("process", U1_PROCESS), ("filament", U1_FILAMENT)):
        d = dict(store._read(store.root / "Snapmaker" / idx.lists[kind][name]))
        assert d.get("inherits"), (kind, name)                             # a leaf, not a flattened preset
        d.pop("renamed_from", None)
        d.setdefault("from", "system")
        leaf[kind] = tmp_path / f"leaf-{kind}.json"
        leaf[kind].write_text(json.dumps(d))
    p, out = raw_orca(["--load-settings", f"{leaf['machine']};{leaf['process']}", "--load-filaments",
                       str(leaf["filament"]), "--slice", "0", str(cube)], tmp_path, "leaf")
    if version() == "2.4.2":
        assert p.returncode == 0 and (out / "plate_1.gcode").is_file()
        assert header(out / "plate_1.gcode", "gcode_flavor") == "marlin"   # WRONG for a U1, and silent
    else:
        assert p.returncode == 251 and not (out / "plate_1.gcode").is_file()
        assert "can not resolve preset" in p.stderr and "not found in the loaded bundle" in p.stderr
    r = await slice_(cube, u1, store, tmp_path / "flat")
    assert r.ok and header(r.gcode_path, "gcode_flavor") == "klipper"
    assert set(header(r.gcode_path, "outer_wall_speed").split(",")) == {"200"}


def test_a_machine_preset_file_with_no_from_is_refused_with_exit_251(u1, cube, tmp_path):
    files = write_flat(u1, tmp_path)
    d = json.loads(files["machine"].read_text())
    del d["from"]
    files["machine"].write_text(json.dumps(d))
    p, _ = raw_orca(["--load-settings", f"{files['machine']};{files['process']}", "--load-filaments",
                     str(files["filament"]), "--slice", "0", str(cube)], tmp_path)
    assert p.returncode == 251
    assert "from" in (p.stdout + p.stderr) and "unsupported" in (p.stdout + p.stderr)


def test_the_cli_refuses_a_filament_with_no_temperature_for_the_default_cool_plate(u1, cube, tmp_path):
    """MEASURED on 2.5.1: the flat U1 presets with NO plate named (Orca's default is the Cool Plate, and Snapmaker PLA
    @U1 has cool_plate_temp 0) exit 195, "got error when validate: Plate 1: Cool Plate does not support filament 1".
    2.4.2 never checked and sliced onto a 0 C plate, which is why the runner names the plate itself
    (runner._default_plate) and every raw call here does too (``PLATE``)."""
    files = write_flat(u1, tmp_path, plate=False)
    p, out = raw_orca(["--load-settings", f"{files['machine']};{files['process']}", "--load-filaments",
                       str(files["filament"]), "--slice", "0", str(cube)], tmp_path)
    if version() == "2.4.2":
        assert p.returncode == 0
    else:
        assert p.returncode == 195 and "Cool Plate does not support filament 1" in p.stderr
        assert not (out / "plate_1.gcode").is_file()


# ------------------------------------------------------------------------------------------ 2. schema vs the binary
async def test_a_key_the_binary_does_not_know_is_ignored_silently_and_never_echoed(u1, store, cube, tmp_path):
    """Why the runner refuses an override no preset holds, and why it reads `--export-settings` back: Orca exits 0,
    slices, and drops a key it does not define without a word.

    Re-measured on 2.5.1: unchanged, once the files name the plate as the runner's do (``PLATE``; the exit 195 seen
    first was 2.5.1 refusing the Cool Plate for this filament, not the unknown key)."""
    files = write_flat(u1, tmp_path, lambda d: {**d, "zzz_not_a_real_key": "1", "enable_wipe_tower": "1"})
    exp = tmp_path / "exp.json"
    p, out = raw_orca(["--load-settings", f"{files['machine']};{files['process']}", "--load-filaments",
                       str(files["filament"]), "--slice", "0", "--export-settings", str(exp), str(cube)], tmp_path)
    assert p.returncode == 0 and (out / "plate_1.gcode").is_file()
    exported = json.loads(exp.read_text())
    assert "zzz_not_a_real_key" not in exported
    assert "enable_wipe_tower" not in exported       # a legacy name in a CLI file is NOT migrated by the CLI itself


def test_every_key_the_intent_map_and_the_classifier_name_is_a_key_this_binary_defines(u1, cube, tmp_path):
    """Name-level agreement between the repo's hand-kept key lists and the binary (the generated schema cannot be
    compared: it needs upstream's PrintConfig.cpp, which is not on this machine). A key the binary does not define
    would be 'carried' into a file where Orca drops it silently.

    Re-measured on 2.5.1: every key is still defined; the exit 195 first seen was the Cool Plate refusal
    (``PLATE``), not a key."""
    from printerpilot_hub.adapt import classes
    from printerpilot_hub.slicer import intent
    files = write_flat(u1, tmp_path)
    exp = tmp_path / "exp.json"
    p, _ = raw_orca(["--load-settings", f"{files['machine']};{files['process']}", "--load-filaments",
                     str(files["filament"]), "--slice", "0", "--export-settings", str(exp), str(cube)], tmp_path)
    assert p.returncode == 0
    known = set(json.loads(exp.read_text()))
    ax = {f"machine_max_{k}_{a}" for k in ("speed", "acceleration", "jerk") for a in "xyze"}
    assert sorted(set(intent.load().keys()) - known) == []
    assert sorted(set(classes.load().intent_keys()) - known) == []
    assert sorted(ax - known) == []


@pytest.mark.parametrize("key,bad", [("layer_height", "-1"), ("wall_loops", "-1"), ("sparse_infill_density", "-1%"),
                                     ("brim_width", "200")])
async def test_a_value_outside_orcas_own_bounds_fails_with_a_message_the_runner_recognises(u1, store, cube, tmp_path,
                                                                                         key, bad):
    process = u1[1]
    if key not in process.settings:
        pytest.skip(f"{key} is not in the flattened U1 process preset")
    r = await slice_(cube, u1, store, tmp_path, {key: bad})
    assert not r.ok and r.exit_code == 238 and r.error.kind == "invalid_setting"
    assert key in r.error.recognised


async def test_a_layer_height_equal_to_the_nozzle_is_refused_by_orca(u1, store, cube, tmp_path):
    """The intent map allows layer_height up to 0.4. On a 0.4 nozzle the binary refuses 0.40 (exit 205, "Too small line
    width") and accepts 0.36. Measured; the map has no notion of nozzle size. Re-measured on 2.5.1: the same exit 205
    and 0.36 still slices; Orca's words are now "Line width too small" (runner.INVALID_RE carries the whole "got
    error when validate: ..." line, so it is recognised either way)."""
    ok = await slice_(cube, u1, store, tmp_path / "a", {"layer_height": "0.36"})
    assert ok.ok
    bad = await slice_(cube, u1, store, tmp_path / "b", {"layer_height": "0.4"})
    assert not bad.ok and bad.exit_code == 205 and bad.error.kind == "invalid_setting"
    assert ("Too small line width" if version() == "2.4.2" else "Line width too small") in bad.error.recognised


@pytest.mark.xfail(strict=True, reason="KNOWN DISAGREEMENT (2026-10-02): the intent map allows layer_height 0.4, which "
                                       "real Orca refuses on a 0.4 nozzle. Remove this marker when the map is fixed.")
def test_the_intent_maps_layer_height_ceiling_is_sliceable_on_a_0_4_nozzle():
    from printerpilot_hub.slicer import intent
    assert intent.load().entry("layer_height")["range"]["max"] < 0.4


# ------------------------------------------------------------------------------------------ 3. preset precedence
def test_cli_preset_values_outrank_the_3mfs_embedded_ones_key_by_key(u1, tmp_path):
    """The old measured fact ("the 3MF's embedded project_settings values WIN over CLI presets") is true only for a key
    the CLI files do NOT carry. A key that IS in a --load-settings file wins, so with fully flattened presets the
    3MF's own infill (40%) loses to the U1's (15%), and with a process file that omits infill the 3MF's 40% stays.
    Re-measured on 2.5.1: unchanged. The sparse process names the plate (``PLATE``) because 2.5.1 refuses the default
    Cool Plate for this filament (exit 195), which 2.4.2 never checked."""
    model = orca_ok_3mf(tmp_path, sparse_infill_density="40%")
    files = write_flat(u1, tmp_path)
    args = lambda proc: ["--load-settings", f"{files['machine']};{proc}", "--load-filaments", str(files["filament"]),
                         "--slice", "0", "--arrange", "1", str(model)]
    p, out = raw_orca(args(files["process"]), tmp_path, "flat")
    assert p.returncode == 0 and header(out / "plate_1.gcode", "sparse_infill_density") == "15%"
    sparse = tmp_path / "sparse-process.json"
    sparse.write_text(json.dumps({"from": "system", "type": "process", "name": u1[1].name, "layer_height": "0.2",
                                  "compatible_printers": u1[1].settings["compatible_printers"], **PLATE["process"]}))
    p, out = raw_orca(args(sparse), tmp_path, "sparse")
    assert p.returncode == 0 and header(out / "plate_1.gcode", "sparse_infill_density") == "40%"


# ------------------------------------------------------------------------------------------ 4. the 3MF the CLI will open
async def test_the_cli_refuses_a_current_bambu_studio_3mf_with_no_message_unless_the_runner_allows_it(u1, store, tmp_path):
    """Exit 232 and nothing on stderr; stdout is only "run found error, exit". The reason is in the log. Bambu Studio
    02.06 and newer is refused (2.5.1; 02.05 opens), and so is any OrcaSlicer tag newer than the CLI. The RUNNER
    passes `--allow-newer-file`, so such a file slices; the classification of the refusal (`classify_failure`) stays
    for a CLI run without it, which is what this pins."""
    src = make_3mf(tmp_path / "src.3mf")                                  # saved by BambuStudio-02.06.00.51
    files = write_flat(u1, tmp_path)
    p, _ = raw_orca(["--load-settings", f"{files['machine']};{files['process']}", "--load-filaments",
                     str(files["filament"]), "--slice", "0", str(src)], tmp_path, "refused")
    log_text = (tmp_path / "refused.log").read_text(errors="replace")
    assert p.returncode == 232 and p.stderr == "" and "Version Check" not in p.stdout
    assert f"File Version 2.6.0.51 not supported by current cli version {version()}" in log_text
    assert runner.classify_failure(232, p.stdout, p.stderr, log_text)[0] == "file_version_unsupported"
    r = await slice_(src, u1, store, tmp_path)
    assert r.ok, r.error and r.error.message
    ok = await slice_(orca_ok_3mf(tmp_path), u1, store, tmp_path / "ok")  # 02.04.00.00 is accepted
    assert ok.ok, ok.error and ok.error.message


# ------------------------------------------------------------------------------------------ 5. adapt, end to end
def adapt_real(tmp_path):
    svc = SlicerService(profiles=ProfileStore(), orca_path=orca(), timeout_s=120)
    return E.AdaptEngine(svc, poll_s=0.05), E.PrinterTarget(
        "u1", "Snapmaker U1", U1, [{"slot": 0, "tool": 0, "colour_hex": "#FF0000", "type": "PLA", "name": "PLA"}])


def body_of(gcode_path):
    """The G-code minus the lines that vary run to run."""
    return "\n".join(l for l in Path(gcode_path).read_text(errors="replace").splitlines()
                     if not l.startswith(("; generated by", "; estimated", "; total", "; filament used")))


async def test_a_current_bambu_file_adapts_slices_and_no_source_machine_value_reaches_the_gcode(tmp_path):
    """The whole one-click flow on the real binary. Previously, this exited -11 (SIGSEGV: `filament_id` written as a
    list) and, once past that, 232 (a current Bambu Studio file the CLI refuses). Re-measured on 2.5.1: ready, nothing
    of the A1 carried; the speeds and accelerations are now written as one value per U1 head (outer_wall_speed
    200,200,200,200; default_acceleration 10000,10000,10000,10000)."""
    eng, target = adapt_real(tmp_path)
    # distinctive source values, so a coincidence with the U1's own cannot pass for "not carried" (the A1 fixture's
    # default 10000 happens to be the U1 preset's default_acceleration too)
    src = make_3mf(tmp_path / "a1.3mf", a1_settings(default_acceleration="31337", outer_wall_speed="301",
                                                    travel_speed="777"))
    r = await eng.adapt(src, target, workdir=tmp_path / "w")
    assert r.status == "ready", r.reason
    assert r.numbers["time_s"] and r.numbers["filament_g"] and r.numbers["objects_on_plate"] == 1
    g = Path(r.gcode_path).read_text(errors="replace")
    assert header(r.gcode_path, "gcode_flavor") == "klipper" and "PRINT_START" in g
    assert SRC_START not in g and SRC_END not in g and "BAMBU_" not in g     # the A1's G-code never crossed
    assert header(r.gcode_path, "printer_model") == "Snapmaker U1"
    # 2.5.1 writes these per-extruder speeds as one value per head ("200,200,200,200"), so every entry is compared:
    # a single head carrying the A1's value would be a leak.
    for k in ("default_acceleration", "outer_wall_speed", "travel_speed"):
        got = header(r.gcode_path, k).split(",")
        assert not set(got) & {"31337", "301", "777"}, (k, got)             # the A1 file's values: not carried
    assert set(header(r.gcode_path, "outer_wall_speed").split(",")) == {"200"}            # the U1 preset's own
    assert set(header(r.gcode_path, "default_acceleration").split(",")) == {"10000"}


async def test_a_per_object_speed_from_the_source_printer_does_not_change_the_target_slice(tmp_path):
    """Orca honours per-object overrides and they outrank every preset. Measured: adding outer_wall_speed=77 and
    outer_wall_acceleration=777 to each object moved an adapted slice from 29 min to 32 min. Adapted G-code must be
    identical with and without them."""
    eng, target = adapt_real(tmp_path)
    plain = await eng.adapt(make_3mf(tmp_path / "a1.3mf"), target, workdir=tmp_path / "w1")
    extra = "".join(f'    <metadata key="{k}" value="{v}"/>\n'
                    for k, v in (("outer_wall_speed", "77"), ("outer_wall_acceleration", "777")))
    src = tmp_path / "obj.3mf"
    with zipfile.ZipFile(tmp_path / "a1.3mf") as zin, zipfile.ZipFile(src, "w", zipfile.ZIP_DEFLATED) as out:
        for n in zin.namelist():
            d = zin.read(n)
            out.writestr(n, d.decode().replace('<object id="1">\n', '<object id="1">\n' + extra).encode()
                         if n == rewrite.MODEL_SETTINGS else d)
    leaky = await eng.adapt(src, target, workdir=tmp_path / "w2")
    assert plain.status == leaky.status == "ready"
    assert body_of(plain.gcode_path) == body_of(leaky.gcode_path)


def test_a_process_preset_without_compatible_printers_is_refused_with_exit_239(u1, cube, tmp_path):
    """The 239 an earlier note blamed on `inherits` itself. It is Orca's "process not compatible with printer": a
    process file that does not NAME the machine in its own `compatible_printers`, which a leaf preset that inherits
    that list does not. (The U1's leaves carry their own list, so they slice, wrongly: see the flattening test.)

    Re-measured on 2.5.1: a process with NO `compatible_printers` now slices (exit 0: an absent list is read as "any
    printer"); one whose list names a DIFFERENT printer is still refused with 239. The runner's flattened process
    always carries the preset's own list, so neither changes what the hub sends."""
    def run(tag, edit):
        files = write_flat(u1, tmp_path / tag, edit)
        p, _ = raw_orca(["--load-settings", f"{files['machine']};{files['process']}", "--load-filaments",
                         str(files["filament"]), "--slice", "0", str(cube)], tmp_path, tag)
        return p.returncode
    (tmp_path / "none").mkdir()
    (tmp_path / "other").mkdir()
    assert run("none", lambda d: {k: v for k, v in d.items() if k != "compatible_printers"}) == (
        239 if version() == "2.4.2" else 0)
    assert run("other", lambda d: {**d, "compatible_printers": ["Bambu Lab A1 0.4 nozzle"]}) == 239


async def test_a_bambu_machine_slice_reports_its_time_from_the_header(store, cube, tmp_path):
    """The Bambu A1's G-code has no footer time (and `filament cost`, not `total filament cost`). Every other
    vendor sampled does. Before this was handled, a Bambu target's slice came back with predicted_time_s None."""
    bbl = (store.resolve("BBL", "machine", "Bambu Lab A1 0.4 nozzle"),
           store.resolve("BBL", "process", "0.20mm Standard @BBL A1"),
           store.resolve("BBL", "filament", "Bambu PLA Basic @BBL A1"))
    r = await slice_(cube, bbl, store, tmp_path)
    assert r.ok, r.error and r.error.message
    text = Path(r.gcode_path).read_text()
    assert "estimated printing time (normal mode)" not in text.split("; CONFIG_BLOCK_END")[-1]   # no footer time
    m = re.search(r"^; model printing time: .*total estimated time: (.+)$", text, re.M)
    assert m and r.predicted_time_s == runner.parse_time_s(m.group(1)) and r.predicted_time_s > 0
    assert r.filament_g and r.filament_mm and r.filament_cost is not None and r.layer_count and r.object_height_mm
    assert not any("time estimate" in w for w in r.warnings)


# ------------------------------------------------------------------------------------------ a genuine MakerWorld file
MAKERWORLD = Path(__file__).parent / "fixtures" / "makerworld_h2c_reduced.3mf"


@pytest.mark.skipif(not (Path(__file__).parent / "fixtures" / "makerworld_h2c_reduced.3mf").exists(), reason="that file is not included")
async def test_the_allow_newer_file_flag_alone_is_not_a_way_in_for_a_real_makerworld_file(u1, tmp_path):
    """`--allow-newer-file` lifts the version refusal (232) and nothing else. This file, saved by Bambu Studio
    02.05.00.66, then fails Orca's own range checks (238): Bambu uses -1 as "auto" for settings such as
    `raft_first_layer_expansion` and `tree_support_wall_count`, which Orca 2.4.2 bounds at 0. The log's closing "total
    1 models, 0 objects" is the aftermath, not the cause. So the flag alone is not enough, and the runner (which passes
    it, to reach exactly this check) first removes such values in `project_repair`; the adapted copy, whose settings
    are rebuilt from the target, never carried them.

    Re-measured on 2.5.1: a 02.05 file is no longer newer than the CLI, so there is no 232 to lift: plain and with the
    flag alike, it fails the same range check (238, "raft_first_layer_expansion: -1 not in range"). The flag is still
    no way in, and the adapted copy is still what must be sliced."""
    files = write_flat(u1, tmp_path)
    base = ["--load-settings", f"{files['machine']};{files['process']}", "--load-filaments", str(files["filament"]),
            "--slice", "0"]
    p, _ = raw_orca([*base, str(MAKERWORLD)], tmp_path, "plain")
    if version() == "2.4.2":
        assert p.returncode == 232
        assert "Version Check: File Version 2.5.0.66 not supported" in (tmp_path / "plain.log").read_text(errors="replace")
    else:
        assert p.returncode == 238 and "raft_first_layer_expansion: -1" in p.stderr
    p, _ = raw_orca([*base, "--allow-newer-file", str(MAKERWORLD)], tmp_path, "newer")
    assert p.returncode == 238 and "not in range" in p.stderr and "raft_first_layer_expansion: -1" in p.stderr


async def newer_bambu_project(u1, store, cube, tmp_path, name="bambu29.3mf", **cfg_over):
    """A small project that has what "Spiky Test Ball 12X" (Bambu Studio 2.9.2.62, MakerWorld) had: it is saved by
    a Bambu Studio newer than the CLI, it carries Bambu's -1 ("automatic") in `raft_first_layer_expansion`, and it turns
    `support_object_skip_flush` on. Built by having the real Orca save a cube as a project, then rewriting only those three
    things, so everything else in it is exactly what Orca writes."""
    m, p, f = u1
    base = tmp_path / "orca-made.3mf"
    ok, why = await runner.export_3mf(cube, base, m, p, [f], store=store, datadir=tmp_path / "orca-data",
                                      timeout_s=120)
    assert ok, why
    cfg_over = {"raft_first_layer_expansion": "-1", "support_object_skip_flush": "1", **cfg_over}
    dest = tmp_path / name
    with zipfile.ZipFile(base) as zin, zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as out:
        for info in zin.infolist():
            d = zin.read(info.filename)
            if info.filename == "3D/3dmodel.model":
                t = d.decode()
                t = re.sub(r'<metadata name="OrcaSlicer">[^<]*</metadata>\s*', "", t)      # the tag would outrank Application
                t = re.sub(r'(<metadata name="Application">)[^<]*', r"\1BambuStudio-02.09.02.62", t)
                assert "BambuStudio-02.09.02.62" in t and 'name="OrcaSlicer"' not in t
                d = t.encode()
            elif info.filename == "Metadata/project_settings.config":
                cfg = json.loads(d)
                cfg.update(cfg_over)
                d = json.dumps(cfg, indent=4).encode()
            out.writestr(info, d)
    return dest


def raw_label_files(u1, tmp_path):
    return write_flat(u1, tmp_path, process_edit=lambda d: {**d, "gcode_label_objects": "1"})


async def test_each_refusal_a_newer_bambu_project_meets_is_real_and_in_this_order(u1, store, cube, tmp_path):
    """The three refusals the owner's file met, one behind the other, each measured on the real binary: 232 (newer than the
    CLI), 238 (`raft_first_layer_expansion: -1 not in range`), 156 ("Unknown label object id!", written while the G-code is
    exported, so after the whole slice had run). The runner's `--allow-newer-file` and `project_repair` exist for these
    three, and test_a_newer_bambu_project_slices_end_to_end is what needs both."""
    files = raw_label_files(u1, tmp_path)
    base = ["--load-settings", f"{files['machine']};{files['process']}", "--load-filaments", str(files["filament"]),
            "--slice", "0"]
    proj = await newer_bambu_project(u1, store, cube, tmp_path)
    p, _ = raw_orca([*base, str(proj)], tmp_path, "plain")
    assert p.returncode == 232
    assert "Version Check: File Version 2.9.2.62 not supported" in (tmp_path / "plain.log").read_text(errors="replace")
    p, _ = raw_orca([*base, "--allow-newer-file", str(proj)], tmp_path, "flag")
    assert p.returncode == 238 and "raft_first_layer_expansion: -1 not in range" in p.stderr
    only_label = await newer_bambu_project(u1, store, cube, tmp_path, "label.3mf", raft_first_layer_expansion="0")
    p, _ = raw_orca([*base, "--allow-newer-file", str(only_label)], tmp_path, "label")
    assert p.returncode == 156 and "Unknown label object id!" in p.stderr
    fine = await newer_bambu_project(u1, store, cube, tmp_path, "fine.3mf", raft_first_layer_expansion="0",
                                     support_object_skip_flush="0")
    p, out = raw_orca([*base, "--allow-newer-file", str(fine)], tmp_path, "fine")
    assert p.returncode == 0 and (out / "plate_1.gcode").is_file()


async def test_a_newer_bambu_project_slices_end_to_end(u1, store, cube, tmp_path):
    """The owner's failure, in small. MUTATION (checked): take `ALLOW_NEWER_FILE` out of the command and this fails with
    file_version_unsupported; make `project_repair.repair` return None and it fails with invalid_setting (238); remove
    `support_object_skip_flush` from `KNOWN_BAD_EMBEDDED` and it fails with exit 156."""
    proj = await newer_bambu_project(u1, store, cube, tmp_path)
    before = proj.read_bytes()
    r = await slice_(proj, u1, store, tmp_path)
    assert r.ok, r.error and (r.error.kind, r.error.message, r.error.stderr)
    assert Path(r.gcode_path).stat().st_size > 1000 and r.layer_count and r.predicted_time_s
    assert proj.read_bytes() == before                                   # the customer's file is never edited
    assert "--allow-newer-file" in r.command
    said = " ".join(r.warnings)
    assert "raft_first_layer_expansion = -1" in said and "support_object_skip_flush" in said


@pytest.mark.skipif(not (Path(__file__).parent / "fixtures" / "makerworld_h2c_reduced.3mf").exists(), reason="that file is not included")
async def test_a_real_makerworld_h2c_file_adapts_and_slices_for_the_u1(tmp_path):
    eng, target = adapt_real(tmp_path)
    r = await eng.adapt(MAKERWORLD, target, workdir=tmp_path / "w")
    assert r.status == "cannot" and r.options == ["one_colour"]                   # nine colours, four heads: said so
    r = await eng.adapt(MAKERWORLD, target, workdir=tmp_path / "w2", option="one_colour")
    assert r.status == "ready", r.reason
    assert header(r.gcode_path, "gcode_flavor") == "klipper" and header(r.gcode_path, "printer_model") == "Snapmaker U1"
    assert abs(r.numbers["height_mm"] - 20.05) < 0.1 and r.numbers["time_s"]
    assert "H2C" not in Path(r.gcode_path).read_text(errors="replace")           # nothing of the source printer


def object_centres(gcode_path):
    return sorted(tuple(float(v) for v in m.groups()) for m in re.finditer(
        r"EXCLUDE_OBJECT_DEFINE NAME=\S+ CENTER=([-\d.]+),([-\d.]+)", Path(gcode_path).read_text(errors="replace")))


async def test_a_hand_made_four_corner_layout_comes_out_where_it_was_put(tmp_path):
    """MEASURED on 2.4.2: with `--arrange 1` four cubes at the corners of the U1 bed came out as a cluster near the
    middle (146.5,147 / 146.5,125 / 124.5,147 / 124.5,125). The engine sent arrange on every slice.
    MUTATION: put `"plate": {"arrange": True}` back in `AdaptEngine._adapt` and the centres below collapse inward."""
    from test_adapt_layout import cubes
    eng, target = adapt_real(tmp_path)
    src = cubes(tmp_path / "corners.3mf", [(40, 40), (210, 40), (40, 210), (210, 210)])   # centres 50/220 on each axis
    r = await eng.adapt(src, target, workdir=tmp_path / "w")
    assert r.status == "ready", r.reason
    assert r.layout["action"] == "kept"
    assert object_centres(r.gcode_path) == [(50.0, 50.0), (50.0, 220.0), (220.0, 50.0), (220.0, 220.0)]


async def test_a_two_plate_file_is_refused_not_folded_into_one_plate(tmp_path):
    """MEASURED: `--arrange 1` on a two-plate file merges both plates into a single plate_1.gcode, so `plate_count`
    was 1 and the engine's multi-plate refusal could never fire. Kept as authored, Orca writes one G-code per
    plate and the refusal does what its comment says.
    MUTATION: delete the `plates > 1` branch in `layout.judge` and this comes back `ready` with the plates merged."""
    from test_adapt_layout import cubes
    eng, target = adapt_real(tmp_path)
    src = cubes(tmp_path / "two.3mf", [(40, 40), (210, 40), (40 + 324, 210), (210 + 324, 210)], plates=2)
    with zipfile.ZipFile(src) as zi:
        keep = {n: zi.read(n) for n in zi.namelist()}
    def plate(n, ids):
        inst = "".join(f'<model_instance><metadata key="object_id" value="{i}"/><metadata key="instance_id" '
                       f'value="0"/></model_instance>' for i in ids)
        return f'<plate><metadata key="plater_id" value="{n}"/>{inst}</plate>'
    keep["Metadata/model_settings.config"] = (
        '<config><object id="1"><metadata key="name" value="a"/></object>' + plate(1, [1, 2]) + plate(2, [3, 4])
        + "</config>").encode()
    with zipfile.ZipFile(src, "w", zipfile.ZIP_DEFLATED) as zo:
        for n, b in keep.items():
            zo.writestr(n, b)
    r = await eng.adapt(src, target, workdir=tmp_path / "w")
    assert r.status == "cannot" and r.measurement == {"kind": "plates", "plates": 2}, (r.status, r.reason)


def two_heads_3mf(tmp_path):
    """Two 10 mm cubes, the first on extruder 1 and the second on extruder 2, as a project the CLI opens (two filaments
    in its settings, saved by a Bambu Studio old enough for 2.4.2), so the slice has a real tool change in both
    directions every layer. Every value the project carries is outranked by the flattened presets."""
    from test_adapt_layout import cubes
    src = cubes(tmp_path / "two-heads.3mf", [(60, 100), (160, 100)], size=10)
    with zipfile.ZipFile(src) as zi:
        keep = {n: zi.read(n) for n in zi.namelist()}
    keep["Metadata/project_settings.config"] = json.dumps(a1_settings(
        version="02.04.00.00", filament_type=["PLA", "PLA"], filament_colour=["#FF0000", "#00FF00"],
        filament_settings_id=["Bambu PLA Basic @BBL A1"] * 2, flush_volumes_matrix=["0", "100", "100", "0"])).encode()
    keep["3D/3dmodel.model"] = keep["3D/3dmodel.model"].replace(b"BambuStudio-02.06.00.51", b"BambuStudio-02.04.00.00")
    keep["Metadata/model_settings.config"] = (
        '<config>' + "".join(f'<object id="{i}"><metadata key="name" value="c{i}"/><metadata key="extruder" value="{i}"/>'
                             '</object>' for i in (1, 2)) + '<plate><metadata key="plater_id" value="1"/></plate></config>').encode()
    with zipfile.ZipFile(src, "w", zipfile.ZIP_DEFLATED) as zo:
        for n, b in keep.items():
            zo.writestr(n, b)
    return src


def toolchange_retracts(gcode_path):
    """{tool being changed TO: [mm retracted from the head being left, at each change]}: every negative E move between
    Orca's `; CP TOOLCHANGE UNLOAD` and the `T<n>` that follows (the retract and the wipe's share of it)."""
    out, total, inside = {}, 0.0, False
    for line in Path(gcode_path).read_text(errors="replace").splitlines():
        if line.startswith("; CP TOOLCHANGE UNLOAD"):
            inside, total = True, 0.0
        elif inside and line.startswith("G1") and (m := re.search(r"\bE-([\d.]+)", line)):
            total += float(m.group(1))
        elif inside and re.match(r"^T\d+\s*$", line):
            out.setdefault(line.strip(), []).append(round(total, 2))
            inside = False
    return out


async def test_snapmakers_tuned_tool_change_retract_reaches_the_real_slicer(tmp_path, store):
    """Upstream ignores the fork's per-filament key, so the value travels in the machine's per-extruder list. Orca's own
    resolved settings are the witness. MUTATION: remove the `vendor_tuning` call in `build_preset_files`.

    Re-measured on 2.5.1, now on a real two-head slice (two cubes, Silk on head 1, PLA on head 2): 2.5.1 knows
    `filament_retract_length_toolchange` and Snapmaker's U1 Silk carries 5 (PLA carries none: the printer's 10), so vendor_tuning
    stands aside. BUT 2.5.1's command line fills a key missing from filament 2's file with FILAMENT 1's value: [Silk, PLA]
    retracted 5 mm leaving the PLA head (resolved 5,5,5,5) where it must be 10. The runner now writes "nil" ("the printer's own")
    for the PLA (runner.nil_missing_filament_overrides), and the G-code retracts 5 mm leaving the Silk head and 10 mm leaving the
    PLA head. MUTATION (2.5.1): remove that call in `build_preset_files` and the T0 changes below retract 5. No plate temperature
    is stated: since the plate fix (plates.fill_filament_temps) the PLA head gets its own Textured PEI figure, where before 2.5.1
    refused the pair ("Textured PEI Plate does not support filament 2")."""
    m = store.resolve("Snapmaker", "machine", U1_MACHINE)
    p = store.resolve("Snapmaker", "process", U1_PROCESS)
    silk = store.resolve("Snapmaker", "filament", "Snapmaker PLA Silk @U1")
    plain = store.resolve("Snapmaker", "filament", U1_FILAMENT)
    r = await runner.slice(two_heads_3mf(tmp_path), m, p, [silk, plain], {}, {"arrange": False}, store=store,
                           workdir=tmp_path / "job", orca_path=orca(), datadir=tmp_path / "dd")
    assert r.ok, r.error and (r.error.message, r.error.stderr)
    changes = toolchange_retracts(r.gcode_path)
    assert set(changes["T1"]) == {5.0}, changes            # leaving the Silk head
    if version() == "2.4.2":
        assert r.resolved_settings["retract_length_toolchange"][:2] == ["5", "10"]
        # MEASURED on 2.4.2: its G-code retracts the FIRST head's value at every tool change, whichever head is left
        # ([PLA, Silk] gives 10 at both), so the PLA head's 10 never reaches the G-code there. 2.5.1 fixes it.
        assert set(changes["T0"]) == {5.0}, changes
    else:
        assert r.resolved_settings["filament_retract_length_toolchange"] == ["5", "5", "nil", "nil"]
        assert set(changes["T0"]) == {10.0}, changes       # leaving the PLA head: the printer's own 10 mm


def purifier_lines(gcode_path):
    return [l.strip() for l in Path(gcode_path).read_text(errors="replace").splitlines()
            if l.startswith(("SET_PURIFIER_MODE", "WAIT_CHAMBER_TEMP"))]


#: What a U1 slice's purifier lines are, per OrcaSlicer. 2.4.2: the hub's own literals (vendor_tuning.apply_chamber_gcode).
#: 2.5.1: Snapmaker's OWN start G-code, which picks the mode from the plate's lowest `temperature_vitrification`
#: (<=50 strong cooling, <=70 weak cooling, else keep warm); the hub stands aside, so the lines appear exactly once.
COOL = {"2.4.2": ["SET_PURIFIER_MODE MODE=1 DESIRE_TEMP=42 ALARM_TEMP=45 FAN_SPEED=0.6 DELAY_OFF=0",
                  "WAIT_CHAMBER_TEMP TIMEOUT=180"],
        "2.5.1": ["SET_PURIFIER_MODE MODE=1 DESIRE_TEMP=42 ALARM_TEMP=48 FAN_SPEED=0.6 DELAY_OFF=0 ; strong cooling",
                  "WAIT_CHAMBER_TEMP TIMEOUT=180"]}
WARM = {"2.4.2": "SET_PURIFIER_MODE MODE=3 DESIRE_TEMP=45 FAN_SPEED=0.6 DELAY_OFF=600",
        "2.5.1": "SET_PURIFIER_MODE MODE=3 DESIRE_TEMP=45 FAN_SPEED=0.6 DELAY_OFF=600 ; keep warm"}


async def test_a_u1_slice_carries_snapmakers_purifier_command_and_chamber_wait(tmp_path, store, u1, cube):
    """The hub sliced U1 files with NO purifier command at all (upstream's U1 profile has none). Now the vendor's own
    lines are written in: cooling for an ordinary filament, warm when Snapmaker's data flags every filament hot.
    MUTATION: remove the `apply_chamber_gcode` call in `build_preset_files`.

    Re-measured on 2.5.1: Snapmaker's U1 start G-code carries its own purifier block now, and the hub adds nothing (one SET_PURIFIER_MODE,
    never two). PLA (vitrification 45) gives strong cooling with ALARM_TEMP=48 (the hub's 2.4.2 literal said 45); Snapmaker ABS @U1
    (vitrification 100) keeps warm. The warm slice is on the U1's default Textured PEI Plate: that ABS gives 0 there, which 2.5.1 refused
    (exit 195), so the hub now fills its own High Temp Plate figure (100 C, plates.fill_filament_temps) and the slice runs. On 2.4.2 the hub's
    own name table still decides ("Generic ABS")."""
    m, p, f = u1
    v = version()
    r = await runner.slice(cube, m, p, [f], {}, {}, store=store, workdir=tmp_path / "cool", orca_path=orca(),
                           datadir=tmp_path / "dd")
    assert r.ok, r.error
    assert purifier_lines(r.gcode_path) == COOL[v]
    if v == "2.4.2":
        hot, over = dict(f.settings, name="Generic ABS"), {}   # a name Snapmaker's own data flags as high temperature
    else:
        hot, over = store.resolve("Snapmaker", "filament", "Snapmaker ABS @U1"), {}
    r = await runner.slice(cube, m, p, [hot], over, {}, store=store, workdir=tmp_path / "warm", orca_path=orca(),
                           datadir=tmp_path / "dd2")
    assert r.ok, r.error
    assert purifier_lines(r.gcode_path) == [WARM[v], "WAIT_CHAMBER_TEMP TIMEOUT=180"]
    assert not any("mixes" in w for w in r.warnings), r.warnings      # one filament: no mixed-plate warning


async def test_the_06_nozzle_u1_slice_starts_like_the_04_and_carries_the_purifier_lines(tmp_path, store, cube):
    """Upstream's 0.6 profile produced `PRINT_START ... BED_TEMP=0` with no bed heat and no homing (the live printer's
    PRINT_START only initialises). The store now completes it with Snapmaker's U1 sequence. Real Orca, real 0.6 profile.
    MUTATION: remove the `complete_u1_machine` call in `ProfileStore.resolve`.

    Re-measured on 2.5.1: the 0.6 profile carries Snapmaker's real U1 start G-code of its own (homing, M190 S65, mesh,
    its own purifier block), so the store leaves it alone and there is NO completion sentence to tell."""
    m = store.resolve("Snapmaker", "machine", "Snapmaker U1 (0.6 nozzle)")
    proc = next(n for n in store.vendor_index("Snapmaker").lists["process"] if "U1 (0.6 nozzle)" in n)
    p = store.resolve("Snapmaker", "process", proc)
    f = store.resolve("Snapmaker", "filament", U1_FILAMENT)
    r = await runner.slice(cube, m, p, [f], {}, {}, store=store, workdir=tmp_path / "job06", orca_path=orca(),
                           datadir=tmp_path / "dd06")
    assert r.ok, r.error
    g = Path(r.gcode_path).read_text(errors="replace")
    assert purifier_lines(r.gcode_path) == COOL[version()]
    heads = [l for l in g.splitlines() if l.startswith(("M190", "G28", "BED_MESH_CALIBRATE", "PRINT_START"))]
    assert any(l.startswith("M190") for l in heads) and any(l.startswith("G28") for l in heads), heads
    assert not any("BED_TEMP=0" in l for l in heads)
    # THE CUSTOMER IS TOLD: the completion sentence is in the slice result's warnings (which the adapt answer carries).
    said = [w for w in r.warnings if "start sequence" in w]
    if version() == "2.4.2":
        assert len(said) == 1 and "0.6" in said[0] and "inference" not in said[0], r.warnings
    else:
        assert said == [], r.warnings                                  # nothing was completed, so nothing is claimed


async def test_the_mixed_nozzle_u1_profile_slices_and_the_customer_is_told_about_the_bridge_limit(tmp_path, store, cube):
    """Nozzle selection now routes a 0.4/0.6 toolchanger to `Snapmaker U1 (0.4+0.6 nozzle)`, which Orca refused outright
    (`Bridge line width must not exceed nozzle diameter: 0.6`, exit 238): the default 100% bridge width is resolved against
    the larger nozzle and checked against the smaller. Real Orca, real profile.
    MUTATION: remove the `mixed_nozzle_bridge_width` clamp in `build_preset_files`; this then fails with invalid_setting."""
    m = store.resolve("Snapmaker", "machine", "Snapmaker U1 (0.4+0.6 nozzle)")
    p = store.resolve("Snapmaker", "process", "0.20 Standard @Snapmaker U1 (0.4+0.6 nozzle)")
    f = store.resolve("Snapmaker", "filament", U1_FILAMENT)
    r = await runner.slice(cube, m, p, [f], {}, {}, store=store, workdir=tmp_path / "job0406", orca_path=orca(),
                           datadir=tmp_path / "dd0406")
    assert r.ok, r.error
    assert header(r.gcode_path, "nozzle_diameter") == "0.4,0.4,0.6,0.6"
    assert header(r.gcode_path, "bridge_line_width") == "0.4"
    said = [w for w in r.warnings if "different nozzles" in w and "0.4mm" in w]
    assert len(said) == 1, r.warnings
    assert [w for w in r.warnings if "our inference" in w], "the profile's own inference note must still reach the customer"


# ------------------------------------------------------------------------------------------ 6. prepared, then sliced
async def test_a_file_prepared_then_sliced_gives_the_same_gcode_as_one_sliced_directly(tmp_path):
    """THE WHOLE POINT OF "PREPARE, LOOK, THEN SLICE". The slice now happens later, from state the conversion left behind, so
    if that state were stale or incomplete the customer would get a different file from the one a direct slice makes,
    silently. Compared on the real binary, body to body, with only the lines that vary run to run removed. No AI provider on
    either side, so nothing nondeterministic is asked."""
    eng, target = adapt_real(tmp_path)
    src = make_3mf(tmp_path / "a1.3mf", a1_settings(default_acceleration="31337", outer_wall_speed="301", wall_loops="5"))
    direct = await eng.adapt(src, target, workdir=tmp_path / "direct")
    assert direct.status == "ready", direct.reason
    prepared = await eng.adapt(src, target, workdir=tmp_path / "prep", do_slice=False)
    assert prepared.status == "prepared" and prepared.gcode_path is None and prepared.numbers is None
    later = await eng._slice_stage(prepared._stage)
    assert later.status == "ready", later.reason
    assert body_of(later.gcode_path) == body_of(direct.gcode_path), "prepared-then-sliced differs from a direct slice"
    assert later.numbers["layers"] == direct.numbers["layers"]
    assert later.changes == direct.changes and later.warnings == direct.warnings


# ------------------------------------------------------------------------------------------ 7. copies / fill the plate
def objects_in(gcode_path):
    """-> [(name, min_x, max_x, min_y, max_y)] from the EXCLUDE_OBJECT_DEFINE polygons Orca writes for the U1."""
    out = []
    for line in Path(gcode_path).read_text(errors="replace").splitlines():
        if line.startswith("EXCLUDE_OBJECT_DEFINE"):
            pts = [(float(a), float(b)) for a, b in re.findall(r"\[(-?[\d.]+),(-?[\d.]+)\]", line)]
            out.append((re.search(r"NAME=(\S+)", line).group(1), min(p[0] for p in pts), max(p[0] for p in pts),
                        min(p[1] for p in pts), max(p[1] for p in pts)))
    return out


def assert_nine_on_the_u1(objs, n):
    assert len(objs) == n, f"expected {n} objects in the slice, Orca made {len(objs)}"
    assert all(0.5 <= x0 and x1 <= 270.5 and 1 <= y0 and y1 <= 271 for _n, x0, x1, y0, y1 in objs), "an object is off the bed"
    for i in range(n):
        for j in range(i + 1, n):
            a, b = objs[i], objs[j]
            assert a[2] <= b[1] or b[2] <= a[1] or a[4] <= b[3] or b[4] <= a[3], f"{a[0]} and {b[0]} overlap"


@pytest.mark.parametrize("painted", [False, True], ids=["one-colour", "painted"])
async def test_a_prepared_plate_with_copies_slices_to_that_many_objects_inside_the_bed(tmp_path, painted):
    """The point of the feature on the real binary: prepare (no slice), ask for as many as fit, slice, count the objects."""
    from printerpilot_hub.adapt import copies
    eng, target = adapt_real(tmp_path)
    src = make_3mf(tmp_path / "a1.3mf", a1_settings(), size=(60.0, 60.0, 20.0), paint=painted)
    prepared = await eng.adapt(src, target, workdir=tmp_path / "prep", do_slice=False)
    assert prepared.status == "prepared"
    info = await eng.set_copies(prepared, None)
    n = info["placed"]
    # 60 mm parts + 8 mm: 4 x 4 fills the U1's 270 mm bed. A print that is certainly one colour builds no prime tower,
    # so all 16 go on. A painted one keeps the tower's square clear and gives up a cell for it. The U1's real priming
    # line, read from its own start G-code, is kept clear either way.
    assert info["bed_mm"] == [270.0, 270.0] and (12 <= n < 16 if painted else n == 16), info
    assert info["kept_clear"] == ["the priming line the printer draws before every print",
                                  *(["the prime tower"] if painted else [])], info
    assert prepared.numbers is None and prepared.gcode_path is None, "copies alone must not slice"
    sliced = await eng._slice_stage(prepared._stage)
    assert sliced.status == "ready", sliced.reason
    assert sliced.numbers["objects_on_plate"] == n
    assert_nine_on_the_u1(objects_in(sliced.gcode_path), n)
    # kept as laid out: had a copy collided with the prime tower Orca would have refused and the engine would have
    # re-arranged the plate and said "kept_failed" here
    assert sliced.layout["reason"] == "copies" and not [w for w in sliced.warnings if "rearranged" in w]
    single = await eng.adapt(src, target, workdir=tmp_path / "one")
    assert sliced.numbers["filament_g"] > 8.5 * single.numbers["filament_g"], "the estimate reflects every copy"
    assert sliced.numbers["time_s"] > 8 * single.numbers["time_s"]


async def test_an_stl_copied_to_a_plate_is_sliced_where_it_was_put_through_the_services_own_default(tmp_path, store, u1):
    from printerpilot_hub.adapt import copies
    stl = cube_stl(tmp_path / "c.stl", side=40.0)
    bed = copies.bed_from_settings(u1[0].settings, "the U1")
    out = tmp_path / "c-x.3mf"
    info = copies.make_copies(stl, out, bed, 12)
    assert info["placed"] == 12
    m, p, f = u1
    r = await runner.slice(out, m, p, [f], {}, SlicerService._plate_for(out, None), store=store, workdir=tmp_path / "job",
                           datadir=tmp_path / "orca-data", timeout_s=120)
    assert r.ok, r.error and (r.error.message, r.error.stdout, r.error.stderr)
    assert_nine_on_the_u1(objects_in(r.gcode_path), 12)


def prism_stl(path: Path, side=50.0, h=8.0) -> Path:
    """An equilateral-triangle prism: the packer pairs it with a half-turned twin, so its copies are written TURNED."""
    import math as _m
    r = side / _m.sqrt(3)
    base = [(r * _m.cos(_m.radians(a)) + 40, r * _m.sin(_m.radians(a)) + 40) for a in (90, 210, 330)]
    v = [(x, y, 0.0) for x, y in base] + [(x, y, h) for x, y in base]
    tris = [(0, 2, 1), (3, 4, 5), (0, 1, 4), (0, 4, 3), (1, 2, 5), (1, 5, 4), (2, 0, 3), (2, 3, 5)]
    with path.open("wb") as f:
        f.write(b"\0" * 80 + struct.pack("<I", len(tris)))
        for t in tris:
            f.write(struct.pack("<3f", 0, 0, 0))
            for i in t:
                f.write(struct.pack("<3f", *v[i]))
            f.write(b"\0\0")
    return path


def object_polygons(gcode_path):
    out = []
    for line in Path(gcode_path).read_text(errors="replace").splitlines():
        if line.startswith("EXCLUDE_OBJECT_DEFINE"):
            out.append([(float(a), float(b)) for a, b in re.findall(r"\[(-?[\d.]+),(-?[\d.]+)\]", line)])
    return out


async def test_turned_copies_slice_where_they_were_put_and_do_not_touch(tmp_path, store, u1):
    """copies are now packed with rotation. The real slicer must keep every turned copy where it was put: as many labelled
    objects as copies, each inside the U1's bed, no two overlapping (convex outlines, not boxes: turned triangles' boxes
    overlap by design), and the plate kept as laid out."""
    from printerpilot_hub.adapt import copies, packing
    stl = prism_stl(tmp_path / "tri.stl")
    bed = copies.bed_from_settings(u1[0].settings, "the U1")
    out = tmp_path / "tri-x.3mf"
    info = copies.make_copies(stl, out, bed, None)
    n = info["placed"]
    assert len({round(p["angle"]) % 360 for p in info["layout"]}) >= 2, "some copies are turned"
    m, p, f = u1
    r = await runner.slice(out, m, p, [f], {}, SlicerService._plate_for(out, None), store=store, workdir=tmp_path / "job",
                           datadir=tmp_path / "orca-data", timeout_s=180)
    assert r.ok, r.error and (r.error.message, r.error.stdout, r.error.stderr)
    polys = [packing.convex_hull(pp) for pp in object_polygons(r.gcode_path)]
    assert len(polys) == n, f"{n} copies laid out, Orca labelled {len(polys)}"
    for q in polys:
        assert all(0.5 - 0.01 <= x <= 270.5 + 0.01 and 1 - 0.01 <= y <= 271 + 0.01 for x, y in q), "off the bed"
    for i in range(n):
        for j in range(i + 1, n):
            assert not packing.overlap(polys[i], polys[j]), "two turned copies overlap in the slice"
    # Where Orca put each copy is where the plan said (centres within a millimetre, matched by nearest).
    cents = [((min(x for x, _ in q) + max(x for x, _ in q)) / 2, (min(y for _, y in q) + max(y for _, y in q)) / 2)
             for q in polys]
    for pl in info["layout"]:
        px0, py0, px1, py1 = packing.bbox(pl["polygon"])
        c = ((px0 + px1) / 2, (py0 + py1) / 2)
        assert min(((a - c[0]) ** 2 + (b - c[1]) ** 2) ** 0.5 for a, b in cents) < 1.0
