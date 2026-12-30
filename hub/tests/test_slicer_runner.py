"""The CLI runner, against a FAKE OrcaSlicer script (CI has no Orca). One optional real-binary test is opt-in."""
import asyncio
import hashlib
import json
import os
import time
from pathlib import Path

from fixture_paths import fixture

import pytest

from printerpilot_hub import paths
from printerpilot_hub.slicer import runner
from printerpilot_hub.slicer.profiles import ProfileStore

from slicer_helpers import make_cube, make_fake_orca, make_profiles, pillar_gcode, write_json


@pytest.fixture
def env(tmp_path, monkeypatch):
    root = make_profiles(tmp_path / "profiles")
    store = ProfileStore(root, rename_map={"enable_wipe_tower": "enable_prime_tower"})
    fake = make_fake_orca(tmp_path / "fake-orca")
    gc = pillar_gcode(tmp_path / "plate.gcode", wide=True, time="1d 2h 3m 4s", grams=12.5)
    record = tmp_path / "argv.jsonl"
    monkeypatch.setenv("FAKE_ORCA_GCODE", str(gc))
    monkeypatch.setenv("FAKE_ORCA_RECORD", str(record))
    monkeypatch.delenv("FAKE_ORCA_MODE", raising=False)

    class E:
        pass
    e = E()
    e.root, e.store, e.fake, e.gc, e.record, e.tmp = root, store, str(fake), gc, record, tmp_path
    e.model = make_cube(tmp_path / "cube.stl")
    e.machine = store.resolve("Acme", "machine", "Acme A1 (0.4 nozzle)")
    e.process = store.resolve("Acme", "process", "0.20 Standard @A1")
    e.filament = store.resolve("Acme", "filament", "Acme PLA")

    async def run(overrides=None, plate=None, **kw):
        kw.setdefault("timeout_s", 20)
        return await runner.slice(e.model, e.machine, e.process, e.filament, overrides or {}, plate or {},
                                  store=store, orca_path=e.fake, **kw)
    e.run = run
    e.argv = lambda: [json.loads(line) for line in record.read_text().splitlines()]
    return e


def digest(root: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        if p.is_file():
            h.update(p.name.encode() + p.read_bytes())
    return h.hexdigest()


# ----------------------------------------------------------------------------- success path
async def test_successful_slice_reports_everything_from_the_gcode(env):
    r = await env.run()
    assert r.ok and r.error is None and r.exit_code == 0
    assert Path(r.gcode_path).is_file() and Path(r.gcode_path).name == "plate_1.gcode"
    assert r.predicted_time_s == 86400 + 2 * 3600 + 3 * 60 + 4
    assert (r.filament_g, r.filament_mm, r.filament_cost, r.layer_count, r.object_height_mm) == (12.5, 1020.5, 0.1, 130, 26.0)
    assert r.resolved_settings["wall_loops"] == "3" and r.resolved_settings["gcode_flavor"] == "klipper"
    assert r.warnings == [] and r.duration_s > 0


async def test_command_line_shape_and_hub_owned_directories(env):
    r = await env.run(plate={"rotate": 90, "scale": 1.5, "orient": True})
    # A mesh given a turn or a resize is saved as an Orca project first and the hub writes the turn and the size into it:
    # Orca's own --rotate / --scale segfault, so neither is ever passed.
    export, argv = env.argv()
    assert "--export-3mf" in export and export[-1] == str(env.model)
    assert argv[argv.index("--slice") + 1] == "0"
    assert argv[argv.index("--arrange") + 1] == "0"          # a turn is sliced unarranged: Orca's arrange would undo it
    assert argv[argv.index("--orient") + 1] == "1" and Path(argv[-1]).suffix == ".3mf"
    assert not {"--rotate", "--scale", "--rotate-x", "--rotate-y", "--repetitions", "--clone-objects"} & set(argv)
    datadir = Path(argv[argv.index("--datadir") + 1])
    assert paths.data_dir() in datadir.parents and datadir.is_dir()
    assert "--pipe" in argv and "--logfile" in argv and "--export-settings" in argv
    # nothing it was told to write lives in the Orca bundle or the user's Orca data directory
    for a in argv[1:]:
        assert "/Applications/OrcaSlicer.app" not in a and "Application Support/OrcaSlicer" not in a
    assert r.ok


async def test_unknown_plate_option_is_refused_not_ignored(env):
    r = await env.run(plate={"rotte": 1})
    assert not r.ok and r.error.kind == "bad_input" and "rotte" in r.error.message
    assert not env.record.exists()                                      # Orca never ran


# ----------------------------------------------------------------------------- overrides
async def test_override_goes_into_a_flattened_temp_copy_and_never_mutates_a_source(env):
    src = write_json(env.tmp / "user-process.json", {"name": "user", "type": "process", "wall_loops": "2",
                                                      "layer_height": "0.2"})
    before = {"src": src.read_bytes(), "tree": digest(env.root)}
    r = await runner.slice(env.model, env.machine, src, env.filament, {"wall_loops": 6}, {},
                           store=env.store, orca_path=env.fake, timeout_s=20)
    assert r.ok
    (argv,) = env.argv()
    pfile, = [Path(p) for p in argv[argv.index("--load-settings") + 1].split(";") if "process" in Path(p).name]
    written = json.loads(pfile.read_text())
    assert written["wall_loops"] == "6" and written["from"] == "system" and "inherits" not in written
    assert pfile.parent.parent == Path(r.workdir) and pfile != src
    assert src.read_bytes() == before["src"] and digest(env.root) == before["tree"]
    assert r.resolved_settings["wall_loops"] == "6"
    assert r.override_effects["wall_loops"] == {"requested": "6", "resolved": "6", "applied": True, "preset": "process"}


async def test_override_lands_in_the_preset_that_holds_the_key_and_scalars_broadcast_over_lists(env):
    r = await env.run({"nozzle_temperature": 215, "wall_loops": "4"})
    assert r.ok
    (argv,) = env.argv()
    fil = json.loads(Path(argv[argv.index("--load-filaments") + 1]).read_text())
    assert fil["nozzle_temperature"] == ["215"]                          # the preset held a one-element list
    assert r.override_effects["nozzle_temperature"]["preset"] == "filament"
    assert r.override_effects["wall_loops"]["preset"] == "process"
    # the library's own two-extruder list is broadcast to both extruders
    f2 = env.store.resolve("Acme", "filament", "Generic PLA")
    r2 = await runner.slice(env.model, env.machine, env.process, f2, {"nozzle_temperature": 210}, {},
                            store=env.store, orca_path=env.fake, timeout_s=20)
    fil2 = json.loads(Path(json.loads(env.record.read_text().splitlines()[-1])[
        json.loads(env.record.read_text().splitlines()[-1]).index("--load-filaments") + 1]).read_text())
    assert r2.ok and fil2["nozzle_temperature"] == ["210", "210"]


async def test_stale_override_key_is_renamed_to_the_current_one(env):
    r = await env.run({"enable_wipe_tower": False})
    assert r.ok and r.override_effects["enable_wipe_tower"]["applied"] is True
    (argv,) = env.argv()
    p = json.loads(Path(argv[argv.index("--load-settings") + 1].split(";")[1]).read_text())
    assert p["enable_prime_tower"] == "0" and "enable_wipe_tower" not in p


async def test_override_of_a_key_no_preset_holds_is_refused_before_orca_runs(env):
    r = await env.run({"wall_loops": 3, "no_such_setting": 1})
    assert not r.ok and r.error.kind == "profile_error" and "no_such_setting" in r.error.message
    assert not env.record.exists()


async def test_override_orca_silently_ignored_is_reported_not_claimed(env, monkeypatch):
    monkeypatch.setenv("FAKE_ORCA_MODE", "stale_settings")               # fake "resolves" wall_loops back to 2
    r = await env.run({"wall_loops": 6})
    assert r.ok                                                           # the slice itself worked
    assert r.override_effects["wall_loops"]["applied"] is False and r.override_effects["wall_loops"]["resolved"] == "2"
    assert any("did not take effect" in w for w in r.warnings)


# ----------------------------------------------------------------------------- settings a preset never mentions
# A real Snapmaker U1 preset holds 268 keys; Orca resolves 640. The other settings used to be REFUSED, so 496 of 842
# declared settings could not be changed. The schema's scope (from Preset.cpp) now says which preset FILE holds each, and
# the change is written there. A key with no scope is not a preset setting and is still refused, in words.
SCOPES = {"enable_support": "process", "filament_flow_ratio": "filament", "machine_max_speed_x": "machine",
          "nozzle_diameter": "machine", "wall_loops": "process", "retraction_length": "machine"}
LISTS = {"filament_flow_ratio", "machine_max_speed_x", "nozzle_diameter", "retraction_length"}


def with_scopes(env):
    env.store.scopes, env.store.list_keys = dict(SCOPES), set(LISTS)


def written(env):
    """The three preset files exactly as Orca was handed them."""
    (argv,) = env.argv()
    m, p = argv[argv.index("--load-settings") + 1].split(";")
    f = argv[argv.index("--load-filaments") + 1]
    load = lambda x: json.loads(Path(x).read_text())
    return {"machine": load(m), "process": load(p), "filament": load(f)}


async def test_a_setting_no_preset_mentions_is_written_to_the_preset_file_its_scope_names(env):
    with_scopes(env)
    r = await env.run({"enable_support": True, "filament_flow_ratio": 0.95, "retraction_length": 1.2})
    assert r.ok
    w = written(env)
    assert w["process"]["enable_support"] == "1"
    assert w["filament"]["filament_flow_ratio"] == ["0.95"]
    assert w["machine"]["retraction_length"] == ["1.2"], "a list setting is written as a list, the shape Orca reads"
    for k, kind in (("enable_support", "process"), ("filament_flow_ratio", "filament"), ("retraction_length", "machine")):
        assert r.override_effects[k]["preset"] == kind and r.override_effects[k]["applied"] is True
        assert all(k not in w[other] for other in w if other != kind), f"{k} must not leak into another file"


async def test_a_key_a_preset_does_hold_still_goes_where_it_is_held_not_where_its_scope_points(env):
    with_scopes(env)
    env.store.scopes["wall_loops"] = "machine"               # a deliberately wrong scope must not win over the holder
    r = await env.run({"wall_loops": 5})
    assert r.ok and written(env)["process"]["wall_loops"] == "5" and "wall_loops" not in written(env)["machine"]


async def test_a_key_with_no_scope_is_refused_in_words_before_orca_runs(env):
    with_scopes(env)
    r = await env.run({"wall_loops": 3, "datadir": "/tmp/x"})
    assert not r.ok and r.error.kind == "profile_error"
    assert "datadir" in r.error.message and "not a printer, print or filament setting" in r.error.message
    assert not env.record.exists()


async def test_a_filament_scoped_setting_goes_into_every_filament_file(env):
    with_scopes(env)
    f2 = env.store.resolve("Acme", "filament", "Generic PLA")
    r = await runner.slice(env.model, env.machine, env.process, [env.filament, f2], {"filament_flow_ratio": 0.9}, {},
                           store=env.store, orca_path=env.fake, timeout_s=20)
    assert r.ok
    (argv,) = env.argv()
    files = [json.loads(Path(p).read_text()) for p in argv[argv.index("--load-filaments") + 1].split(";")]
    assert [f["filament_flow_ratio"] for f in files] == [["0.9"], ["0.9"]]


async def test_a_filament_setting_the_first_file_holds_still_reaches_every_filament_file(env):
    """Held and not-held must agree. Acme PLA holds nozzle_temperature; Generic PLA holds it too, but a key only the
    first holds must still go to the second. REVERT: stop at the first holder and filament 2 is silently unchanged."""
    with_scopes(env)
    env.store.scopes["filament_cost"] = "filament"
    env.store.list_keys.add("filament_cost")
    f2 = env.store.resolve("Acme", "filament", "Generic PLA")
    f1 = env.store.resolve("Acme", "filament", "Acme PLA")
    f1.settings["only_in_first"] = ["7"]
    env.store.scopes["only_in_first"] = "filament"; env.store.list_keys.add("only_in_first")
    r = await runner.slice(env.model, env.machine, env.process, [f1, f2], {"only_in_first": 9}, {},
                           store=env.store, orca_path=env.fake, timeout_s=20)
    assert r.ok
    (argv,) = env.argv()
    files = [json.loads(Path(p).read_text()) for p in argv[argv.index("--load-filaments") + 1].split(";")]
    assert [f["only_in_first"] for f in files] == [["9"], ["9"]]


async def test_orca_still_validates_a_value_for_a_setting_the_preset_never_held(env, monkeypatch):
    with_scopes(env)
    monkeypatch.setenv("FAKE_ORCA_MODE", "invalid_setting")
    r = await env.run({"enable_support": "banana"})
    assert not r.ok and r.error.kind == "invalid_setting" and r.error.exit_code == 238


async def test_a_change_orca_silently_ignores_is_still_reported_for_an_unheld_setting(env, monkeypatch):
    with_scopes(env)
    monkeypatch.setenv("FAKE_ORCA_MODE", "stale_settings")
    r = await env.run({"wall_loops": 6, "enable_support": True})
    assert r.ok and r.override_effects["wall_loops"]["applied"] is False, "the honesty check is unchanged"


# ----------------------------------------------------------------------------- failure is the normal case
async def test_nonzero_exit_with_no_output_is_a_typed_error_never_success(env, monkeypatch):
    monkeypatch.setenv("FAKE_ORCA_MODE", "silent_fail")
    r = await env.run()
    assert r.ok is False and r.gcode_path is None and r.predicted_time_s is None
    e = r.error
    assert e.kind == "nonzero_exit" and e.exit_code == 232 and e.recognised is None
    assert "no explanation" in e.message and "232" in e.message
    assert e.stdout == "" and e.stderr == "" and "fake orca log line 2" in e.log     # raw text attached
    assert r.to_dict()["ok"] is False


async def test_unrecognised_failure_text_is_attached_verbatim_and_not_reinterpreted(env, monkeypatch):
    monkeypatch.setenv("FAKE_ORCA_MODE", "noisy_fail")
    r = await env.run()
    e = r.error
    assert not r.ok and e.kind == "nonzero_exit" and e.recognised is None and e.exit_code == 3
    assert e.stdout == "something unrecognised happened\n" and e.stderr == "boom\n"
    assert "no explanation" not in e.message                              # it DID print something; we do not claim otherwise


async def test_conflict_detection_message_is_recognised_specifically(env, monkeypatch):
    monkeypatch.setenv("FAKE_ORCA_MODE", "conflict")
    r = await env.run()
    e = r.error
    assert not r.ok and e.kind == "conflict" and e.exit_code == 1
    assert "slicing-result conflict" in e.message
    assert "found slicing result conflict" in e.recognised or "conflicts found" in e.recognised
    assert "gcode path conflicts found" in e.stderr                      # the raw text rides along


async def test_exit_zero_without_gcode_is_not_a_success(env, monkeypatch):
    monkeypatch.setenv("FAKE_ORCA_MODE", "no_gcode")
    r = await env.run()
    assert not r.ok and r.error.kind == "no_output" and r.gcode_path is None and "NOT a successful slice" in r.error.message


async def test_exit_zero_with_empty_gcode_is_not_a_success(env, monkeypatch):
    monkeypatch.setenv("FAKE_ORCA_MODE", "empty_gcode")
    r = await env.run()
    assert not r.ok and r.error.kind == "empty_output"


async def test_stale_gcode_from_a_previous_run_is_not_mistaken_for_output(env, monkeypatch):
    work = env.tmp / "reused"
    (work / "out").mkdir(parents=True)
    (work / "out" / "plate_1.gcode").write_text("; stale\n")
    monkeypatch.setenv("FAKE_ORCA_MODE", "silent_fail")
    r = await env.run(workdir=work)
    assert not r.ok and r.error.kind == "nonzero_exit"                    # exit code is checked before any file is read


async def test_input_problems_never_spawn_orca(env):
    r = await runner.slice(env.tmp / "missing.stl", env.machine, env.process, env.filament, {}, {},
                           store=env.store, orca_path=env.fake)
    assert not r.ok and r.error.kind == "bad_input"
    txt = env.tmp / "notes.txt"
    txt.write_text("x")
    r = await runner.slice(txt, env.machine, env.process, env.filament, {}, {}, store=env.store, orca_path=env.fake)
    assert r.error.kind == "bad_input"
    semi = make_cube(env.tmp / "a;b.stl")
    r = await runner.slice(semi, env.machine, env.process, env.filament, {}, {}, store=env.store, orca_path=env.fake)
    assert r.error.kind == "bad_input" and "';'" in r.error.message
    r = await runner.slice(env.model, env.machine, env.process, env.filament, {}, {}, store=env.store,
                           orca_path=str(env.tmp / "no-such-orca"))
    assert r.error.kind == "binary_missing"
    assert not env.record.exists()


# ----------------------------------------------------------------------------- timeout and process groups
def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    # a zombie still answers kill(0); treat it as dead if ps says so
    import subprocess
    st = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(st) and not st.startswith("Z")


async def wait_for_file(p: Path, secs=5.0):
    end = time.monotonic() + secs
    while time.monotonic() < end and not (p.exists() and p.read_text().strip()):
        await asyncio.sleep(0.05)
    return p.read_text().strip()


async def test_timeout_kills_the_whole_process_group_including_children(env, monkeypatch):
    childpid = env.tmp / "child.pid"
    monkeypatch.setenv("FAKE_ORCA_MODE", "hang")
    monkeypatch.setenv("FAKE_ORCA_CHILD_PID", str(childpid))
    t0 = time.monotonic()
    r = await env.run(timeout_s=1.0)
    assert time.monotonic() - t0 < 10
    assert not r.ok and r.error.kind == "timeout" and "killed" in r.error.message and r.gcode_path is None
    pid = int(childpid.read_text())                                        # the grandchild `sleep 300`
    for _ in range(40):
        if not alive(pid):
            break
        await asyncio.sleep(0.05)
    assert not alive(pid), "the child of the slicer survived the timeout"


async def test_cancelling_a_slice_also_kills_the_process_group(env, monkeypatch):
    childpid = env.tmp / "child2.pid"
    monkeypatch.setenv("FAKE_ORCA_MODE", "hang")
    monkeypatch.setenv("FAKE_ORCA_CHILD_PID", str(childpid))
    task = asyncio.create_task(env.run(timeout_s=60))
    pid = int(await wait_for_file(childpid))
    assert alive(pid)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    for _ in range(40):
        if not alive(pid):
            break
        await asyncio.sleep(0.05)
    assert not alive(pid)


# ----------------------------------------------------------------------------- progress
async def test_progress_is_surfaced_from_the_pipe_and_the_runner_stages(env, monkeypatch):
    monkeypatch.setenv("FAKE_ORCA_MODE", "pipe_progress")
    events = []
    r = await env.run(on_progress=events.append)
    assert r.ok
    stages = [e.stage for e in events]
    assert stages[0] == "preparing" and stages[-1] == "done" and "slicing" in stages and "collecting" in stages
    piped = [e for e in events if e.source == "pipe"]
    assert [e.percent for e in piped][:2] == [42.0, 87.0]
    assert events[-1].percent == 100.0 and all(e.elapsed_s >= 0 for e in events)


async def test_async_progress_callback_is_awaited(env):
    seen = []

    async def cb(p):
        seen.append(p.stage)
    r = await env.run(on_progress=cb)
    assert r.ok and "done" in seen


# ----------------------------------------------------------------------------- gcode metrics
def test_time_parser_handles_days_hours_minutes_seconds():
    assert runner.parse_time_s("15m 22s") == 922
    assert runner.parse_time_s("1d 2h 3m 4s") == 93784
    assert runner.parse_time_s("45s") == 45 and runner.parse_time_s("nothing") is None


def test_missing_metrics_stay_none_never_zero(tmp_path):
    g = tmp_path / "a.gcode"
    g.write_text("G1 X1 Y1\n")
    m = runner.parse_gcode_metrics(g)
    assert m == {"predicted_time_s": None, "filament_g": None, "filament_mm": None, "filament_cost": None,
                 "layer_count": None, "object_height_mm": None, "filament_mm_per_filament": None,
                 "grams_per_filament": None}


async def test_a_gcode_with_no_time_estimate_warns(env, monkeypatch):
    bare = env.tmp / "bare.gcode"
    bare.write_text("; total layers count = 3\nG1 X1 Y1 E1\n")
    monkeypatch.setenv("FAKE_ORCA_GCODE", str(bare))
    r = await env.run()
    assert r.ok and r.predicted_time_s is None and any("unknown, not zero" in w for w in r.warnings)


# ----------------------------------------------------------------------------- real Orca (opt-in)
@pytest.mark.skipif(os.environ.get("PRINTERPILOT_REAL_ORCA") != "1" or not fixture("cube.stl").is_file(),
                    reason=f"set PRINTERPILOT_REAL_ORCA=1 to run one real slice of {fixture('cube.stl')} (local CPU only)")
async def test_real_orca_slices_a_cube_with_an_override():
    real = Path("/Applications/OrcaSlicer.app/Contents/Resources/profiles")
    st = ProfileStore(real)
    r = await runner.slice(str(fixture("cube.stl")), st.resolve("Snapmaker", "machine", "Snapmaker U1 (0.4 nozzle)"),
                           st.resolve("Snapmaker", "process", "0.20 Standard @Snapmaker U1 (0.4 nozzle)"),
                           st.resolve("Snapmaker", "filament", "Snapmaker PLA"), {"wall_loops": 4}, {},
                           store=st, timeout_s=60)
    assert r.ok, r.error
    assert r.override_effects["wall_loops"]["applied"] and r.layer_count and r.predicted_time_s


def test_a_multi_colour_slice_reports_grams_per_filament(tmp_path):
    """REDESIGN: the model page's Preview says grams PER COLOUR ("96 g red · 22 g white") on the phone and the Mac. The slice
    result carries Orca's per-filament grams line, in slice order. MUTATION: drop the `GRAMS_PER_FILAMENT` read from
    `parse_gcode_metrics` (or from `SliceResult.to_dict`) -> red."""
    g = tmp_path / "two.gcode"
    g.write_text("; HEADER_BLOCK_START\n; total layer number: 10\n; HEADER_BLOCK_END\nG1 X1\n"
                 "; filament used [mm] = 32000.10, 7300.00\n; filament used [g] = 96.03, 21.87\n"
                 "; total filament used [g] = 117.90\n; estimated printing time (normal mode) = 3h 12m 0s\n")
    m = runner.parse_gcode_metrics(g)
    assert m["grams_per_filament"] == [96.03, 21.87]
    assert m["filament_g"] == 117.9
    res = runner.SliceResult(ok=True)
    for k, v in m.items():
        setattr(res, k, v)
    assert res.to_dict()["grams_per_filament"] == [96.03, 21.87]
    one = tmp_path / "one.gcode"
    one.write_text("G1 X1\n; total filament used [g] = 12.00\n")
    assert runner.parse_gcode_metrics(one)["grams_per_filament"] is None, "no per-filament line: nothing claimed"
