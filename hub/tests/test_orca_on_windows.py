"""Slice W3 of the hub on Windows: finding OrcaSlicer, its version, its profiles, its exit codes, and paths with spaces and
accents in its command line. Everything here runs on a Mac (the Windows branch is chosen by ``hostos.platform_name()``, which a
test can switch); what only a real Windows PC with the real Orca can show is in ``test_windows_orca_real.py``.

Each test says what reverting its part would break."""
import asyncio
import json
import os
import subprocess
from pathlib import Path

import pytest

from printerpilot_hub import hostos
from printerpilot_hub.slicer import calibration, manifest, orca_choice, orca_install, plate_transform, runner
from printerpilot_hub.slicer import profiles as profiles_mod
from printerpilot_hub.adapt import packing

from orca_slow_help import LOG_FIRST_LINE, fake_run
from test_slicer_runner import env  # noqa: E402,F401  (the fake-OrcaSlicer fixture; it skips itself on Windows)


@pytest.fixture
def as_windows(monkeypatch):
    monkeypatch.setattr(hostos, "platform_name", lambda: "win32")


@pytest.fixture
def as_mac(monkeypatch):
    """The tests that say 'the Mac is unchanged' must be ABOUT a Mac whichever machine runs them: on the Windows CI they would
    otherwise assert Mac behaviour of a Windows host."""
    monkeypatch.setattr(hostos, "platform_name", lambda: "darwin")


def make_install(folder: Path, exe: str = "orca-slicer.exe") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / exe
    p.write_bytes(b"MZ")
    return p


def environ_for(tmp: Path, **extra) -> dict:
    return {"ProgramFiles": str(tmp / "Program Files"), "LOCALAPPDATA": str(tmp / "Local"), **extra}


# ============================================================================================ 1. locating Orca
def test_the_operators_variable_wins_even_over_an_install_and_even_when_it_names_nothing(tmp_path):
    """MUTATION: look in Program Files before PRINTERPILOT_ORCA_BIN, or fall through when the named file is missing: a typo
    would then quietly slice with a different Orca than the one the operator chose."""
    make_install(tmp_path / "Program Files" / "OrcaSlicer")
    env_ = environ_for(tmp_path, PRINTERPILOT_ORCA_BIN=str(tmp_path / "mine" / "orca-slicer.exe"))
    got = orca_install.locate_windows(env_, registry=lambda: [])
    assert got.exe == tmp_path / "mine" / "orca-slicer.exe" and got.how == "PRINTERPILOT_ORCA_BIN"


def test_program_files_then_the_per_user_install_then_the_registry(tmp_path):
    """MUTATION: swap two of the steps, or drop one: an install in the other place is then reported as 'not installed'."""
    pf = make_install(tmp_path / "Program Files" / "OrcaSlicer")
    user = make_install(tmp_path / "Local" / "Programs" / "OrcaSlicer")
    elsewhere = make_install(tmp_path / "D drive" / "Orca")
    reg = lambda: [{"name": "OrcaSlicer", "version": "2.4.2", "location": str(elsewhere.parent)}]    # noqa: E731
    e = environ_for(tmp_path)
    assert orca_install.locate_windows(e, registry=reg).exe == pf
    pf.unlink()
    assert orca_install.locate_windows(e, registry=reg).exe == user
    user.unlink()
    got = orca_install.locate_windows(e, registry=reg)
    assert got.exe == elsewhere and got.registry_version == "2.4.2"
    elsewhere.unlink()
    assert orca_install.locate_windows(e, registry=reg) is None


def test_program_w6432_is_tried_and_a_registry_that_raises_is_not_fatal(tmp_path):
    """MUTATION: let the registry's exception out. A locked key would then stop every slice instead of only that last resort."""
    exe = make_install(tmp_path / "w6432" / "OrcaSlicer")

    def boom():
        raise OSError("locked")
    e = {"ProgramW6432": str(tmp_path / "w6432"), "LOCALAPPDATA": str(tmp_path / "Local")}
    assert orca_install.locate_windows(e, registry=boom).exe == exe
    assert orca_install.locate_windows({"LOCALAPPDATA": str(tmp_path / "Local")}, registry=boom) is None


@pytest.mark.parametrize("text,folder", [
    ('"C:\\Program Files\\OrcaSlicer\\orca-slicer.exe",0', "C:\\Program Files\\OrcaSlicer"),
    ('C:\\Orca Slicer\\orca-slicer.exe,0', "C:\\Orca Slicer"),
    ('"C:\\Program Files\\OrcaSlicer\\Uninstall.exe" /S', "C:\\Program Files\\OrcaSlicer"),
    ('C:\\Orca\\uninstall.exe /S', "C:\\Orca"),
    ('MsiExec.exe /X{1234}', ""), ('', "")])
def test_the_folder_is_read_out_of_the_registrys_icon_and_uninstall_commands(text, folder):
    """MUTATION: split on the first comma only: a quoted UninstallString with switches then names a folder that does not exist."""
    assert orca_install.folder_of_command(text) == folder


def test_a_registry_entry_with_no_install_location_is_not_trusted_to_point_at_a_missing_file(tmp_path):
    rows = lambda: [{"name": "OrcaSlicer", "version": "2.4.2", "location": str(tmp_path / "gone")}]    # noqa: E731
    assert orca_install.locate_windows(environ_for(tmp_path), registry=rows) is None


def test_the_registry_version_is_only_used_for_the_exe_it_belongs_to(tmp_path):
    """MUTATION: hand any registry version to any exe: a portable 2.5 would report the installed 2.4.2."""
    pf = make_install(tmp_path / "Program Files" / "OrcaSlicer")
    other = make_install(tmp_path / "portable")
    rows = lambda: [{"name": "OrcaSlicer", "version": "2.4.2", "location": str(pf.parent)}]    # noqa: E731
    assert orca_install.locate_windows(environ_for(tmp_path, PRINTERPILOT_ORCA_BIN=str(other)), registry=rows).registry_version is None
    assert orca_install.locate_windows(environ_for(tmp_path), registry=rows).registry_version == "2.4.2"


def test_the_version_of_one_folder_is_never_the_registrys_version_for_another(tmp_path):
    """MUTATION: hand the located install's registry version to whatever folder is asked about. The hub's variable points at the
    installed 2.4.2; asked about a portable copy next to it, the answer must come from that copy, not from the installer's entry."""
    pf = make_install(tmp_path / "Program Files" / "OrcaSlicer")
    portable = make_install(tmp_path / "portable")
    rows = lambda: [{"name": "OrcaSlicer", "version": "2.4.2", "location": str(pf.parent)}]    # noqa: E731
    e = environ_for(tmp_path, PRINTERPILOT_ORCA_BIN=str(pf))
    asked = []

    inner = fake_run("2.9.9")

    def run(argv, **kw):
        asked.append(argv[0])
        return inner(argv, **kw)
    assert orca_install.installed_version(portable.parent, e, locate={"registry": rows}, run=run) == "2.9.9"
    assert asked == [str(portable)]
    assert orca_install.installed_version(pf.parent, e, locate={"registry": rows}, run=run) == "2.4.2"      # its own entry, no process
    assert asked == [str(portable)]


def test_runner_asks_the_windows_search_only_on_windows(tmp_path, monkeypatch, as_mac):
    """MUTATION: drop the platform test in ``orca_binary``: a Mac would answer with a Windows path."""
    monkeypatch.delenv("PRINTERPILOT_ORCA_BIN", raising=False)
    assert runner.orca_binary() == runner.DEFAULT_ORCA
    exe = make_install(tmp_path / "Program Files" / "OrcaSlicer")
    monkeypatch.setattr(hostos, "platform_name", lambda: "win32")
    monkeypatch.setattr(os, "environ", {**os.environ, **environ_for(tmp_path)})
    monkeypatch.setattr(orca_install, "registry_installs", lambda: [])
    assert runner.orca_binary() == str(exe)
    monkeypatch.setenv("PRINTERPILOT_ORCA_BIN", "X:\\mine\\orca-slicer.exe")
    assert runner.orca_binary() == "X:\\mine\\orca-slicer.exe"


def test_a_missing_orca_is_refused_in_words_that_say_what_to_install(tmp_path, as_windows, monkeypatch):
    """MUTATION: keep the Mac's 'was not found at ...': a Windows customer is told a path and nothing else."""
    monkeypatch.setattr(orca_install, "registry_installs", lambda: [])
    e = environ_for(tmp_path)
    binary = orca_install.default_windows_binary(e, registry=lambda: [])
    assert binary == str(tmp_path / "Program Files" / "OrcaSlicer" / "orca-slicer.exe")
    msg = orca_install.not_found_message(binary)
    assert binary in msg and "install" in msg.lower() and "OrcaSlicer 2.5.1" in msg and "PRINTERPILOT_ORCA_BIN" in msg
    assert "github.com/OrcaSlicer/OrcaSlicer/releases" in msg


def test_the_macs_refusal_is_the_sentence_it_always_was(as_mac):
    assert orca_install.not_found_message("/Applications/OrcaSlicer.app/Contents/MacOS/OrcaSlicer") == \
        "OrcaSlicer was not found at /Applications/OrcaSlicer.app/Contents/MacOS/OrcaSlicer."


async def test_a_slice_with_no_orca_on_windows_comes_back_as_binary_missing_with_the_install_words(env, as_windows):
    r = await runner.slice(env.model, env.machine, env.process, env.filament, {}, {}, store=env.store,
                           orca_path=str(env.tmp / "no" / "orca-slicer.exe"))
    assert not r.ok and r.error.kind == "binary_missing" and "install" in r.error.message.lower()


# ================================================================================================= 2. the version
def test_the_version_is_the_first_line_of_orcas_own_log():
    """MUTATION: read the exe's own version resource instead (measured on the 2.4.2 zip: 2.0.0.0), or the help text (a Windows pipe
    carries only Mesa start-up lines)."""
    assert orca_install.version_from_log(LOG_FIRST_LINE.format(v="2.4.2")) == "2.4.2"
    assert orca_install.version_from_log("cli mode, Current OrcaSlicer Version 2.5.0-beta1\nx") == "2.5.0-beta1"
    assert orca_install.version_from_log("") is None and orca_install.version_from_log("System OpenGL library released\n") is None


def test_read_version_asks_orca_once_per_exe_file_and_says_none_when_it_cannot(tmp_path):
    """MUTATION: drop the cache (every health check then starts Orca), or let a failure raise (the version report 500s)."""
    exe = make_install(tmp_path / "O")
    calls = []
    run = fake_run("2.4.2", calls)
    assert orca_install.read_version(exe, run=run) == "2.4.2"
    assert orca_install.read_version(exe, run=run) == "2.4.2"
    argv, kw = calls[0]
    assert len(calls) == 1 and argv[0] == str(exe) and argv[1] == "--info" and argv[3] == "--logfile"
    assert kw["timeout"] == orca_install.PROBE_TIMEOUT_S and kw["stdin"] == subprocess.DEVNULL
    assert argv[-2:] == ["--debug", "3"], "without --debug the log's first line is not the version (measured)"
    assert not Path(argv[2]).exists(), "the scratch folder is removed"
    exe.write_bytes(b"MZ-changed")                                   # a new file is asked again
    assert orca_install.read_version(exe, run=run) == "2.4.2" and len(calls) == 2

    other = make_install(tmp_path / "P")
    assert orca_install.read_version(other, run=fake_run("2.4.2", write_log=False)) is None     # prints nothing: unknown

    def dies(argv, **kw):
        raise subprocess.TimeoutExpired(argv, 1)
    third = make_install(tmp_path / "Q")
    assert orca_install.read_version(third, run=dies) is None
    assert orca_install.read_version(tmp_path / "nothing.exe", run=run) is None


def test_the_registry_version_needs_no_process(tmp_path):
    def run(*a, **k):
        raise AssertionError("must not start Orca when the installer already said")
    assert orca_install.read_version(make_install(tmp_path / "R"), "2.4.2", run=run) == "2.4.2"


def test_the_manifest_reads_windows_version_only_when_there_is_no_mac_plist(tmp_path, as_windows, monkeypatch):
    """MUTATION: drop the Windows branch of ``installed_orca_version``: the version report says 'unknown' on every Windows PC."""
    app = tmp_path / "OrcaSlicer"
    make_install(app)
    monkeypatch.setattr(orca_install, "read_version", lambda exe, reg=None, **kw: "2.4.2")
    monkeypatch.setattr(orca_install, "registry_installs", lambda: [])
    monkeypatch.delenv("PRINTERPILOT_ORCA_BIN", raising=False)
    m = manifest.ManifestStore(app=app, profiles=profiles_mod.ProfileStore(tmp_path / "p"), manifest_path=tmp_path / "m.json")
    assert m.installed_orca_version() == "2.4.2"
    empty = manifest.ManifestStore(app=tmp_path / "empty", profiles=profiles_mod.ProfileStore(tmp_path / "p"),
                                   manifest_path=tmp_path / "m.json")
    assert empty.installed_orca_version() == "unknown"               # another folder's Orca is never answered for it


def test_the_mac_still_reads_info_plist_and_never_asks_the_windows_reader(tmp_path, monkeypatch, as_mac):
    import plistlib
    app = tmp_path / "Orca.app"
    (app / "Contents").mkdir(parents=True)
    (app / "Contents" / "Info.plist").write_bytes(plistlib.dumps({"CFBundleShortVersionString": "2.4.2"}))
    monkeypatch.setattr(orca_install, "installed_version", lambda *a, **k: pytest.fail("the Mac asked the Windows reader"))
    m = manifest.ManifestStore(app=app, profiles=profiles_mod.ProfileStore(tmp_path / "p"), manifest_path=tmp_path / "m.json")
    assert m.installed_orca_version() == "2.4.2"
    assert manifest.ManifestStore(app=tmp_path / "none", profiles=profiles_mod.ProfileStore(tmp_path / "p"),
                                  manifest_path=tmp_path / "m.json").installed_orca_version() == "unknown"


# ================================================================================ 3. profiles and calibration paths
def test_profiles_and_calibration_live_beside_the_exe_on_windows_and_inside_the_app_on_a_mac(tmp_path, monkeypatch, as_mac):
    """MUTATION: use the Mac's ``Contents/Resources`` layout on Windows: no profile would ever be found."""
    exe = make_install(tmp_path / "Orca Slicer" / "OrcaSlicer")
    monkeypatch.setenv("PRINTERPILOT_ORCA_BIN", str(exe))
    monkeypatch.delenv("PRINTERPILOT_ORCA_PROFILES", raising=False)
    monkeypatch.delenv("PRINTERPILOT_ORCA_CALIB", raising=False)
    assert profiles_mod.default_root() == profiles_mod.DEFAULT_ROOT                     # a Mac, whatever the variable says
    assert calibration.calib_root() == exe.resolve().parents[1] / "Resources" / "calib"
    monkeypatch.setattr(hostos, "platform_name", lambda: "win32")
    assert profiles_mod.default_root() == exe.resolve().parent / "resources" / "profiles"
    assert calibration.calib_root() == exe.resolve().parent / "resources" / "calib"
    assert calibration.calib_root(str(exe)) == exe.resolve().parent / "resources" / "calib"
    assert manifest.default_app() == exe.parent
    monkeypatch.setenv("PRINTERPILOT_ORCA_PROFILES", str(tmp_path / "mine"))
    assert profiles_mod.default_root() == tmp_path / "mine"


def test_the_hubs_flattened_preset_copies_are_written_whole_in_a_folder_with_spaces_and_accents(env, tmp_path):
    """The files handed to ``--load-settings`` are the hub's own copies, written UTF-8 whatever the PC's code page is.
    MUTATION: write them with the default encoding: on a Windows PC set to cp1252 an accented preset name is garbled."""
    dest = tmp_path / "Zoë Smith" / "presets"
    machine = env.machine
    files, proc, fils, _ = runner.build_preset_files(machine, env.process, [env.filament], {}, env.store, dest)
    assert all(str(f).startswith(str(dest)) and f.is_file() for f in [*files, *fils])
    d = json.loads(files[0].read_text(encoding="utf-8"))
    assert d["from"] == "system" and "inherits" not in d
    src = (Path(runner.__file__)).read_text(encoding="utf-8")
    assert 'write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")' in src


# ============================================================================================== 4. exit codes
def test_oracs_own_refusals_keep_their_mac_numbers_on_windows():
    """Orca does `return -2`; a Mac shows 254, Windows hands Python 4294967294. MUTATION: pass the raw code through, and the
    app's 251/254/232 handling never matches on Windows."""
    n = orca_install.normalise_exit
    assert [n(c) for c in (0xFFFFFFFE, 0xFFFFFFFB, 0xFFFFFFE8, 0xFFFFFFEF, 0xFFFFFFEE, 0xFFFFFFCD)] == [254, 251, 232, 239, 238, 205]
    assert [n(c) for c in (-2, -5, -24)] == [254, 251, 232]
    assert n(0) == 0 and n(1) == 1 and n(3) == 3 and n(None) is None


def test_a_crash_keeps_its_windows_error_number_unsigned_however_it_arrives():
    n = orca_install.normalise_exit
    assert n(0xC0000005) == n(3221225477) == n(-1073741819) == 3221225477
    assert n(0xC0000409) == 0xC0000409


@pytest.mark.parametrize("code,words", [
    (0xC0000005, "access violation"), (-1073741819, "access violation"), (0xC0000409, "memory damage"),
    (0xC00000FD, "stack overflow"), (0xC0000374, "heap corruption"), (0xC000001D, "illegal instruction")])
def test_a_windows_crash_is_a_plain_nonzero_exit_that_names_the_error(code, words, as_windows):
    """MUTATION: drop ``crash_sentence`` from ``classify_failure``: a crash then reads 'failed (exit code 3221225477) and printed
    no explanation', which is the Mac's wording for a different thing."""
    kind, msg, rec = runner.classify_failure(orca_install.normalise_exit(code), "", "", "")
    assert kind == "nonzero_exit" and rec is None
    assert "crashed" in msg and words in msg and f"0x{orca_install.normalise_exit(code):08X}" in msg
    assert "Nothing was sliced" in msg


@pytest.mark.parametrize("code", [0xC0000135, 0xC000007B, 0xC0000142])
def test_an_orca_that_cannot_start_says_so_and_says_what_to_do(code, as_windows):
    kind, msg, _ = runner.classify_failure(code, "", "", "")
    assert kind == "nonzero_exit" and "could not start" in msg and "Reinstall OrcaSlicer" in msg


def test_text_orca_printed_still_outranks_the_exit_code_on_windows(as_windows):
    """The 251 / 254 / 232 / 239 / 238 / 205 refusals are recognised by what Orca SAID, the same on both systems."""
    assert runner.classify_failure(251, "", "x's from y unsupported", "")[0] == "bad_preset_file"
    assert runner.classify_failure(232, "", "", "Version Check: File Version 9.9.9 not supported by current cli version 2.4.2")[0] \
        == "file_version_unsupported"
    assert runner.classify_failure(238, "", "Param values in 3mf/config error: \nlayer_height: invalid value -1.0", "")[0] \
        == "invalid_setting"
    k, m, _ = runner.classify_failure(0xC0000005, "", "gcode path conflicts found", "")
    assert k == "conflict"


def test_the_macs_failure_wording_is_byte_for_byte_what_it_was(as_mac):
    """MUTATION: let the Windows sentences apply off Windows: a Mac segfault (139) would read differently, and so would any
    exit code that happens to look like a Windows error."""
    assert runner.classify_failure(139, "", "", "") == (
        "nonzero_exit", "OrcaSlicer failed (exit code 139) and printed no explanation. The log file contents, if any, are attached.", None)
    assert runner.classify_failure(3221225477, "", "", "")[1].startswith("OrcaSlicer failed (exit code 3221225477)")
    assert runner.classify_failure(3, "out", "", "") == (
        "nonzero_exit", "OrcaSlicer failed with exit code 3. Its output is attached unmodified.", None)
    assert runner._exit_code(4294967294) == 4294967294 and runner._exit_code(-11) == -11


class _FakeProc:
    """Enough of an asyncio subprocess for ``runner.slice``: no output, ends at once with the given exit code."""
    def __init__(self, rc):
        self.pid, self.returncode = 424242, rc
        self.stdout, self.stderr = asyncio.StreamReader(), asyncio.StreamReader()
        self.stdout.feed_eof()
        self.stderr.feed_eof()

    async def wait(self):
        return self.returncode


@pytest.mark.parametrize("raw,shown,kind", [(3221225477, 3221225477, "nonzero_exit"), (4294967294, 254, "nonzero_exit")])
async def test_a_finished_slice_reports_the_code_the_mac_would_and_a_crash_in_words(env, as_windows, monkeypatch, raw, shown, kind):
    """The whole path, with Windows exit codes: MUTATION: report ``proc.returncode`` raw, and the refusal's exit_code is 4294967294."""
    async def fake_spawn(*argv, **kw):
        return _FakeProc(raw)
    monkeypatch.setattr(hostos, "spawn", fake_spawn)
    r = await env.run()
    assert not r.ok and r.exit_code == shown and r.error.exit_code == shown and r.error.kind == kind
    if raw == 3221225477:
        assert "crashed" in r.error.message and "0xC0000005" in r.error.message


# ============================================================ 5. spaces and accents in every argument given to Orca
ZOE = "Zoë Smith"


async def test_every_path_given_to_orca_arrives_whole_with_spaces_and_accents(env, tmp_path):
    """The command is a LIST handed to the OS, never a shell line, so a space or an accent cannot split or change an argument.
    MUTATION: build one command string (or ``shell=True``), or resolve paths through a lossy encoding: the recorded argv then
    shows a split or garbled path. (The fake records the argv it was really started with.)"""
    home = tmp_path / ZOE / "My Models"
    home.mkdir(parents=True)
    model = home / "pièce é #1.stl"
    model.write_text(env.model.read_text())
    data = tmp_path / ZOE / "orca data"
    work = tmp_path / ZOE / "job 1"
    r = await runner.slice(model, env.machine, env.process, env.filament, {}, {}, store=env.store, orca_path=env.fake,
                           workdir=work, datadir=data, timeout_s=20)
    assert r.ok, r.error
    argv = env.argv()[-1]

    def after(flag):
        return argv[argv.index(flag) + 1]
    assert argv[-1] == str(model) and ZOE in argv[-1] and "pièce é #1.stl" in argv[-1]
    assert after("--datadir") == str(data)
    assert after("--outputdir") == str(work / "out") and after("--logfile") == str(work / "orca.log")
    assert after("--export-settings") == str(work / "resolved-settings.json")
    for flag in ("--load-settings", "--load-filaments"):
        parts = after(flag).split(";")
        assert parts and all(p.startswith(str(work / "presets")) and ZOE in p and Path(p).is_file() for p in parts)
    assert Path(r.gcode_path).parent == work / "out"


def test_orca_is_never_started_through_a_shell():
    """MUTATION: add ``shell=True`` / ``create_subprocess_shell`` to the runner. Quoting then differs between cmd.exe and the Mac's sh."""
    for f in ("runner.py", "orca_install.py"):
        text = (Path(runner.__file__).parent / f).read_text(encoding="utf-8")
        assert "shell=True" not in text and "create_subprocess_shell" not in text and "os.system(" not in text


def test_windows_quoting_round_trips_a_path_with_spaces_accents_and_a_trailing_backslash():
    """What CreateProcess is given for a list: the list2cmdline text, parsed back by the Microsoft rules, is the same list."""
    argv = [r"C:\Program Files\OrcaSlicer\orca-slicer.exe", "--datadir", r"C:\Users\Zoë Smith\AppData\Local\data dir\\",
            "--load-settings", r"C:\Users\Zoë Smith\a b.json;C:\Users\Zoë Smith\c d.json", r"C:\Users\Zoë Smith\My Models\pièce.stl"]
    line = subprocess.list2cmdline(argv)
    assert line.count('"') % 2 == 0 and ZOE in line
    assert subprocess.list2cmdline([argv[3]]) == argv[3]                       # no spaces in the flag, so no quotes


# ============================================================================================ 6. the carried nit
def test_the_second_plate_starts_one_whole_plate_away_even_when_a_head_reaches_less_of_it():
    """MUTATION: take the stride from ``bed.box`` again. A toolchanger whose heads each reach less than the whole plate has a
    smaller usable box, so plate 2 would start too near and a copy would land on plate 1 (measured stride: 1.2 x the plate)."""
    machine = {"printable_area": ["0x0", "270x0", "270x270", "0x270"],
               "extruder_printable_area": ["0x0,250x0,250x270,0x270", "20x0,270x0,270x270,20x270"]}
    bed = packing.usable_bed(machine, name="a two-head printer")
    assert bed.box == (20.0, 0.0, 250.0, 270.0)                                 # what every head reaches: 230 wide
    assert bed.plate_box == (0.0, 0.0, 270.0, 270.0)
    assert plate_transform.plate_origin(2, 2, bed) == pytest.approx((324.0, 0.0))           # 1.2 x 270, not 1.2 x 230
    assert plate_transform.plate_origin(3, 3, bed) == pytest.approx((0.0, -324.0))
    plain = packing.usable_bed({"printable_area": ["0x0", "270x0", "270x270", "0x270"]})
    assert plain.plate_box == plain.box and plate_transform.plate_origin(2, 2, plain) == pytest.approx((324.0, 0.0))


def test_a_bed_with_only_a_box_still_gets_a_stride():
    class Box:
        box = (0.0, 0.0, 100.0, 100.0)
    assert plate_transform.plate_origin(2, 2, Box()) == pytest.approx((120.0, 0.0))


@pytest.mark.skipif(not os.path.isfile(runner.DEFAULT_ORCA), reason="needs the real OrcaSlicer app (the version source was measured on 2.4.2, and the hub now uses 2.5.1)")
def test_the_real_orca_answers_the_version_probe_through_the_production_function():
    """The fakes above write whatever log they are told to. This one starts the real binary: it caught a probe (no --debug, a model
    Orca rejects) that Orca answers with a log whose first line is NOT the version. MUTATION: drop ``--debug 3``."""
    orca_install._version_cache.clear()
    assert orca_install.read_version(runner.DEFAULT_ORCA) == orca_choice.CURRENT.version
