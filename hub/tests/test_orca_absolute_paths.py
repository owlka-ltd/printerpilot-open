"""Every path the runner hands OrcaSlicer is absolute (a RELATIVE --export-3mf made Orca 2.4.2 write into its own app bundle,
Contents/Resources, and broke the installed app's code signature). A relative path is refused before Orca starts."""
import asyncio
import json
import os
from pathlib import Path

import pytest

from printerpilot_hub.slicer import runner

from test_slicer_runner import env  # noqa: F401  (the fixture: a fake Orca that records its argv)

PATH_FLAGS = ("--datadir", "--outputdir", "--export-3mf", "--export-settings", "--logfile", "--pipe")


def path_values(argv):
    out = []
    for i, a in enumerate(argv):
        if a in PATH_FLAGS:
            out.append((a, argv[i + 1]))
        elif a in ("--load-settings", "--load-filaments"):
            out += [(a, v) for v in argv[i + 1].split(";")]
    out.append(("model", argv[-1]))
    return out


def assert_all_absolute(argv):
    vals = path_values(argv)
    assert {f for f, _ in vals} >= {"--datadir", "--load-settings", "--load-filaments", "model"}
    for flag, v in vals:
        assert os.path.isabs(v), f"{flag} got a relative path {v!r}"


def test_slice_hands_orca_only_absolute_paths(env):
    res = asyncio.run(env.run())
    assert res.ok, res.error
    argv = env.argv()[-1]
    assert_all_absolute(argv)
    assert {"--outputdir", "--export-settings", "--logfile"} <= set(argv)


def test_export_3mf_hands_orca_only_absolute_paths(env):
    dest = env.tmp / "proj" / "out.3mf"
    ok, why = asyncio.run(runner.export_3mf(env.model, dest, env.machine, env.process, [env.filament], store=env.store,
                                            orca_path=env.fake, timeout_s=20))
    argv = env.argv()[-1]
    assert_all_absolute(argv)
    assert "--export-3mf" in argv


def test_export_3mf_refuses_a_relative_destination_and_never_starts_orca(env, monkeypatch):
    monkeypatch.chdir(env.tmp)
    ok, why = asyncio.run(runner.export_3mf(env.model, Path("w_set.3mf"), env.machine, env.process, [env.filament],
                                            store=env.store, orca_path=env.fake, timeout_s=20))
    assert not ok and "not a full path" in why
    assert not env.record.exists()                      # Orca was never started


def test_slice_refuses_a_relative_workdir_and_never_starts_orca(env, monkeypatch):
    monkeypatch.chdir(env.tmp)
    res = asyncio.run(env.run(workdir=Path("rel-work")))
    assert not res.ok and res.error.kind == "relative_path" and "not a full path" in res.error.message
    assert not env.record.exists()


def test_the_checker_names_every_path_flag_and_the_model():
    base = ["/o", "--datadir", "/d", "--load-settings", "/a.json;/b.json", "--outputdir", "/out", "/m.stl"]
    runner.check_orca_paths_absolute(base)
    for bad in (["--datadir", "d"], ["--outputdir", "out"], ["--logfile", "x.log"], ["--export-settings", "s.json"],
                ["--export-3mf", "w.3mf"], ["--load-filaments", "/a.json;b.json"], ["--load-settings", "/a.json;b.json"]):
        with pytest.raises(runner.RelativeOrcaPathError, match="not a full path"):
            runner.check_orca_paths_absolute(["/o", *bad, "/m.stl"])
    with pytest.raises(runner.RelativeOrcaPathError):
        runner.check_orca_paths_absolute(["/o", "--datadir", "/d", "m.stl"])
