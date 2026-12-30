"""A 3MF saved by a NEWER slicer (a MakerWorld download from Bambu Studio 2.9) must slice. No Orca needed: the fake in
``slicer_helpers`` agrees with what the real 2.5.1 was measured to do (``test_orca_real.py`` pins the same three refusals
against the real binary, where there is one).

The owner's file, met three refusals in a row: 232 "Version Check: File Version 2.9.2.62 not supported" -> the runner passes
  the bare ``--allow-newer-file`` 238 "raft_first_layer_expansion: -1 not in range [0, ...]" -> ``project_repair`` removes
  out-of-range embedded values 156 "Unknown label object id!" (G-code export) -> ``project_repair`` removes
  ``support_object_skip_flush``
Each test below goes red when the matching piece is taken out (mutations listed on each)."""
import json
import zipfile
from pathlib import Path

import pytest

from printerpilot_hub.slicer import project_repair as PR
from printerpilot_hub.slicer import runner
from printerpilot_hub.slicer.profiles import ProfileStore

from adapt_helpers import a1_settings, make_3mf
from slicer_helpers import make_fake_orca, make_profiles, pillar_gcode

BOUNDS = PR.load_bounds(PR.schema_path_for("v2.5.1"))


def cfg_of(path: Path) -> dict:
    with zipfile.ZipFile(path) as z:
        return json.loads(z.read(PR.PROJECT_SETTINGS))


@pytest.fixture
def env(tmp_path, monkeypatch):
    store = ProfileStore(make_profiles(tmp_path / "profiles"))
    monkeypatch.setenv("FAKE_ORCA_GCODE", str(pillar_gcode(tmp_path / "plate.gcode")))
    monkeypatch.setenv("FAKE_ORCA_RECORD", str(tmp_path / "argv.jsonl"))
    monkeypatch.delenv("FAKE_ORCA_MODE", raising=False)
    fake = make_fake_orca(tmp_path / "fake-orca")

    class E:
        pass
    e = E()
    e.tmp, e.store, e.fake = tmp_path, store, str(fake)

    async def run(model, plate=None):
        return await runner.slice(model, store.resolve("Acme", "machine", "Acme A1 (0.4 nozzle)"),
                                  store.resolve("Acme", "process", "0.20 Standard @A1"),
                                  store.resolve("Acme", "filament", "Acme PLA"), {}, plate or {}, store=store,
                                  orca_path=e.fake, timeout_s=30)
    e.run = run
    e.argv = lambda: json.loads((tmp_path / "argv.jsonl").read_text().splitlines()[-1])
    return e


# ------------------------------------------------------------------------------------------ out-of-range values
def test_bambus_automatic_minus_one_is_outside_what_orca_accepts():
    """MUTATION: `load_bounds` returning {} (or `_outside` always False) makes every assertion below fail."""
    assert PR.out_of_range({"raft_first_layer_expansion": "-1"}, BOUNDS) == ["raft_first_layer_expansion"]
    assert PR.out_of_range({"raft_first_layer_expansion": "0"}, BOUNDS) == []        # the bound itself is allowed
    assert PR.out_of_range({"raft_first_layer_expansion": "2.5"}, BOUNDS) == []
    # a different setting, to show the method is the settings list and not a raft special case (wall_loops is 0..1000)
    assert PR.out_of_range({"wall_loops": "-3", "layer_height": "0.2"}, BOUNDS) == ["wall_loops"]
    assert PR.out_of_range({"sparse_infill_density": "150%"}, BOUNDS) == ["sparse_infill_density"]
    assert PR.out_of_range({"sparse_infill_density": "15%"}, BOUNDS) == []


def test_a_list_with_one_bad_entry_counts_and_text_nil_and_unknown_keys_are_left_alone():
    vec = next(k for k, (t, lo, _hi) in BOUNDS.items() if t == "coFloats" and lo is not None)
    lo = BOUNDS[vec][1]
    assert PR.out_of_range({vec: [str(lo + 1), str(lo - 1)]}, BOUNDS) == [vec]
    assert PR.out_of_range({vec: [str(lo + 1), "nil"]}, BOUNDS) == []
    assert PR.out_of_range({"wall_loops": "auto", "a_key_from_the_future": "-99", "layer_height": ""}, BOUNDS) == []


def test_repair_changes_only_the_settings_file_and_never_the_source(tmp_path):
    src = make_3mf(tmp_path / "src.3mf", a1_settings(raft_first_layer_expansion="-1", wall_loops="3"))
    before = src.read_bytes()
    rep = PR.repair(src, tmp_path / "fixed.3mf", settings_for="v2.5.1")
    assert rep is not None and rep.path == tmp_path / "fixed.3mf" and rep.removed_out_of_range == {
        "raft_first_layer_expansion": "-1"}
    assert src.read_bytes() == before
    fixed = cfg_of(rep.path)
    assert "raft_first_layer_expansion" not in fixed and fixed["wall_loops"] == "3"
    assert fixed["future_orca_option"] == "keep-me-verbatim"                          # every other key verbatim
    with zipfile.ZipFile(src) as a, zipfile.ZipFile(rep.path) as b:
        assert a.namelist() == b.namelist()
        for n in a.namelist():
            if n != PR.PROJECT_SETTINGS:
                assert a.read(n) == b.read(n), n                                      # meshes and everything else: byte for byte
    assert not list(tmp_path.glob("*.tmp"))


def test_nothing_to_repair_means_no_copy(tmp_path):
    src = make_3mf(tmp_path / "ok.3mf")
    assert PR.repair(src, tmp_path / "fixed.3mf") is None and not (tmp_path / "fixed.3mf").exists()
    assert PR.repair(make_3mf(tmp_path / "bare.3mf", with_settings=False), tmp_path / "f2.3mf") is None
    junk = tmp_path / "junk.3mf"
    junk.write_bytes(b"not a zip")
    assert PR.repair(junk, tmp_path / "f3.3mf") is None


def test_the_known_bad_setting_is_removed_only_when_it_is_on(tmp_path):
    on = make_3mf(tmp_path / "on.3mf", a1_settings(support_object_skip_flush="1"))
    rep = PR.repair(on, tmp_path / "fixed.3mf")
    assert rep is not None and rep.removed_known_bad == {"support_object_skip_flush": "1"}
    assert "support_object_skip_flush" not in cfg_of(rep.path)
    off = make_3mf(tmp_path / "off.3mf", a1_settings(support_object_skip_flush="0"))
    assert PR.repair(off, tmp_path / "f2.3mf") is None


# ------------------------------------------------------------------------------------------ through the runner
async def test_the_runner_passes_the_bare_allow_newer_flag(env):
    """MUTATION: take ALLOW_NEWER_FILE out of the command line and the 2.9 file is refused with exit 232."""
    src = make_3mf(env.tmp / "src.3mf")                      # saved by BambuStudio-02.06.00.51, newer than the fake's 2.4.2
    r = await env.run(src)
    assert r.ok, r.error and (r.error.kind, r.error.message)
    argv = env.argv()
    assert argv.count("--allow-newer-file") == 1
    assert argv[argv.index("--allow-newer-file") + 1].startswith("--")      # bare: a value would be read as a model file


async def test_a_value_orca_refuses_is_removed_from_the_copy_that_is_sliced(env):
    """MUTATION: make `project_repair.repair` return None and this is exit 238, kind invalid_setting."""
    src = make_3mf(env.tmp / "src.3mf", a1_settings(raft_first_layer_expansion="-1"))
    before = src.read_bytes()
    r = await env.run(src)
    assert r.ok, r.error and (r.error.kind, r.error.stderr)
    sliced = Path(env.argv()[-1])
    assert sliced != src and sliced.name == "src-repaired.3mf" and "raft_first_layer_expansion" not in cfg_of(sliced)
    assert src.read_bytes() == before
    assert any("raft_first_layer_expansion = -1" in w for w in r.warnings)       # said in words, not hidden


async def test_the_setting_that_breaks_the_gcode_export_is_removed(env):
    """MUTATION: empty `KNOWN_BAD_EMBEDDED` and this is exit 156, "Unknown label object id!", kind nonzero_exit."""
    src = make_3mf(env.tmp / "src.3mf", a1_settings(support_object_skip_flush="1"))
    r = await env.run(src)
    assert r.ok, r.error and (r.error.kind, r.error.exit_code, r.error.stderr)
    assert "support_object_skip_flush" not in cfg_of(Path(env.argv()[-1]))
    assert any("support_object_skip_flush" in w for w in r.warnings)


async def test_all_three_at_once_like_the_owners_file_and_a_plate_control_on_top(env):
    src = make_3mf(env.tmp / "src.3mf", a1_settings(raft_first_layer_expansion="-1", support_object_skip_flush="1"))
    r = await env.run(src)
    assert r.ok, r.error and (r.error.kind, r.error.stderr)
    r = await env.run(src, {"rotate": 90})          # the hub's own turn is made on the repaired copy, not the original
    assert r.ok, r.error and (r.error.kind, r.error.message, r.error.stderr)
    sliced = Path(env.argv()[-1])
    assert sliced.name.endswith("-plated.3mf")
    assert "raft_first_layer_expansion" not in cfg_of(sliced) and "support_object_skip_flush" not in cfg_of(sliced)


async def test_a_project_that_needs_nothing_is_sliced_as_it_is(env):
    src = make_3mf(env.tmp / "src.3mf")
    r = await env.run(src)
    assert r.ok and Path(env.argv()[-1]) == src and not any("came from a newer slicer" in w for w in r.warnings)
