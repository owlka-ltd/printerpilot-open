"""The Windows design sandbox (AppContainer + Job Object, slice W7): every DECISION it makes, against a FAKE Windows API.

What this proves, on any machine: how a run is set up (the container, then the openings, before any file is written; the child
started inside it; the environment scrubbed; the limits handed over), what the watch loop does with the child's memory and output,
and, above all, THAT A SANDBOX THAT CANNOT BE SET UP REFUSES AND NOTHING RUNS. What it cannot prove is that Windows accepts the calls:
``scripts/windows_cad_smoke.py`` does that on a real runner.

Per the implementers' brief, nothing here flips a guard and lets real code run: ``sandbox._windows`` is patched to True only together
with a fake ``winsandbox.get_api``, and every test arms TRIPWIRES on the ways a program could start for real (``hostos.popen``,
``subprocess.Popen``, ``hostos.kill_process_tree``): a test that reaches one fails, and nothing is started.

MUTATIONS (each run alone, then restored; see the commit message for the results):
  * in ``sandbox.run_script`` catch ``SandboxUnavailable`` from ``start_windows_child`` and fall back to ``hostos.popen`` -> the
    ``spawn fails`` row fails (the tripwire fires);
  * delete the ``has_access`` check after the read grant (or after the write grant) in ``winsandbox.open_box`` -> the matching
    ``entry that does not take`` row fails;
  * move ``open_windows_box`` after the ``copyfile`` calls -> ``the box is opened before any file is written`` fails;
  * make ``_windows_env`` return ``dict(os.environ)`` -> ``the environment is scrubbed`` fails.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from printerpilot_hub import hostos
from printerpilot_hub.cad import mesh_sandbox as MS
from printerpilot_hub.cad import sandbox as S
from printerpilot_hub.cad import winsandbox as W

BOX = "from build123d import *\nwith BuildPart() as p:\n    Box(20, 10, 5)\nresult = p.part\n"
PY = "C:\\fake\\pack\\python.exe"
PACK = "C:\\fake\\pack"
SID = "S-1-15-2-1-2-3-4-5-6-7"


class Tripped(AssertionError):
    pass


class FakeChild:
    def __init__(self, pid=4242, polls_until_exit=1, peak=10.0, code=0):
        self.pid, self.returncode, self._polls, self._peak, self._code = pid, None, polls_until_exit, peak, code
        self.killed = False

    def poll(self):
        if self.returncode is None and self._polls <= 0:
            self.returncode = self._code
        self._polls -= 1
        return self.returncode

    def wait(self, timeout=None):
        self.returncode = self._code if self.returncode is None else self.returncode
        return self.returncode

    def peak_mb(self):
        return self._peak

    cpu = 0.0

    def cpu_seconds(self):
        return self.cpu


class FakeApi:
    """Records every call. ``faults`` names what to break. ``result`` is what the 'child' leaves behind in its work folder."""

    def __init__(self, faults=(), result="box", child=None, side_effect=None):
        self.faults, self.calls, self.child = set(faults), [], child or FakeChild()
        self.granted: dict[tuple[str, str], str] = {}
        self.spawned: list[dict] = []
        self.files_when_granted: dict[str, list[str]] = {}
        self.result, self.side_effect = result, side_effect

    # ---- the interface winsandbox.open_box / Box.start use
    def container_sid(self, name):
        self.calls.append(("sid", name))
        if "sid" in self.faults:
            raise OSError(0, "CreateAppContainerProfile: HRESULT 0x80070057")
        return SID

    def has_access(self, path, sid, mode):
        self.calls.append(("has", path, mode))
        return (path, mode) in self.granted

    def grant(self, path, sid, mode):
        self.calls.append(("grant", path, mode))
        if "grant" in self.faults:
            raise OSError(5, "Access is denied")
        self.files_when_granted[path] = sorted(os.listdir(path)) if os.path.isdir(path) else []
        if f"no_take_{'read' if mode == 'rx' else 'write'}" not in self.faults:
            self.granted[(path, mode)] = sid

    def spawn(self, sid, exe, argv, cwd, env, log_file, *, mem_mb, cpu_s):
        self.calls.append(("spawn", exe))
        if "spawn" in self.faults:
            raise OSError(5, "CreateProcess: Access is denied")
        self.spawned.append({"sid": sid, "exe": exe, "argv": argv, "cwd": cwd, "env": env, "mem_mb": mem_mb, "cpu_s": cpu_s})
        work = cwd
        if self.result == "box":
            Path(work, "part.step").write_text("step")
            Path(work, "part.stl").write_text("stl")
            Path(work, "result.json").write_text(json.dumps({
                "ok": True, "info": {"size_mm": [20.0, 10.0, 5.0], "volume_mm3": 1000.0, "solids": 1, "shift_mm": [0, 0, 2.5]},
                "files": {"step": str(Path(work, "part.step")), "stl": str(Path(work, "part.stl"))}}))
        if self.side_effect:
            self.side_effect(work)
        return self.child


@pytest.fixture
def armed(monkeypatch, tmp_path):
    """Windows mode with a fake API, and tripwires on every way a program could really start."""
    state = {"api": FakeApi(), "killed": []}
    monkeypatch.setattr(S, "_windows", lambda: True)
    monkeypatch.setattr(W, "get_api", lambda: state["api"])
    monkeypatch.setattr(S, "_prefixes", lambda python: (PACK, PACK))

    def trip(name):
        def _t(*a, **k):
            raise Tripped(f"{name} was called: a program was started outside the Windows sandbox")
        return _t
    monkeypatch.setattr(hostos, "popen", trip("hostos.popen"))
    monkeypatch.setattr(subprocess, "Popen", trip("subprocess.Popen"))
    monkeypatch.setattr(hostos, "kill_process_tree", lambda pid, sig=None, proc=None: state["killed"].append(pid))
    monkeypatch.setattr(hostos, "release", lambda proc: None)
    monkeypatch.setattr(S, "WATCH_EVERY_S", 0.001)
    state["root"] = tmp_path / "gen"
    return state


def run(armed, src=BOX, **kw):
    kw.setdefault("python", PY)
    kw.setdefault("work_root", armed["root"])
    return S.run_script(src, **kw)


def leftovers(armed):
    return sorted(p.name for p in armed["root"].iterdir()) if armed["root"].exists() else []


# ------------------------------------------------------------------------------------------------ a good run
def test_a_good_run_is_opened_then_started_inside_the_box_and_read_back(armed):
    api = armed["api"]
    r = run(armed)
    assert r.ok and r.info["size_mm"] == [20.0, 10.0, 5.0] and Path(r.files["step"]).is_file()
    order = [c[0] for c in api.calls]
    assert order[0] == "sid" and order.index("grant") < order.index("spawn"), order
    s = api.spawned[0]
    assert s["sid"] == SID and s["exe"] == PY
    assert s["argv"][:4] == ["-I", "-B", "-X", "utf8"], "isolated, no bytecode written, UTF-8 output"
    assert s["argv"][4].endswith("sandbox_child.py") and s["argv"][5].endswith("part.py")
    assert s["argv"][-3:] == [str(S.DEFAULT_CPU_S), str(S.DEFAULT_MEM_MB), str(S.DEFAULT_FILE_MB)]
    assert (s["mem_mb"], s["cpu_s"]) == (S.DEFAULT_MEM_MB, S.DEFAULT_CPU_S), "the Job Object gets the same caps the child is told"
    assert s["cwd"] == r.work_dir
    r.cleanup()
    assert leftovers(armed) == []


def test_the_box_is_opened_before_any_file_is_written(armed):
    """MUTATION: open the box after the copyfile calls. A file written first would rely on the system pushing the entry onto
    existing files; the folder must be EMPTY at the moment the write entry is made."""
    run(armed).cleanup()
    api = armed["api"]
    work = next(p for (p, m) in api.granted if m == "rw")
    assert api.files_when_granted[work] == []


def test_only_the_interpreter_folders_and_the_work_folder_are_opened(armed):
    """The container is given read on the kernel pack and read-write on ONE work folder. Nothing else."""
    r = run(armed)
    granted = sorted(armed["api"].granted)
    assert granted == sorted([(PACK, "rx"), (r.work_dir, "rw")]), granted
    r.cleanup()


def test_the_environment_is_scrubbed(armed, monkeypatch):
    """MUTATION: return dict(os.environ). Nothing the hub holds may reach the child, and every 'home' is the work folder."""
    monkeypatch.setenv("PRINTERPILOT_SECRET_TOKEN", "hunter2")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    r = run(armed)
    env = armed["api"].spawned[0]["env"]
    assert "hunter2" not in json.dumps(env) and "sk-test" not in json.dumps(env)
    assert set(env) >= {"SystemRoot", "PATH", "TEMP", "TMP", "USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA"}
    for k in ("TEMP", "TMP", "USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA"):
        assert env[k] == r.work_dir, k
    assert env["PYTHONDONTWRITEBYTECODE"] == "1" and env["PYTHONNOUSERSITE"] == "1"
    r.cleanup()


def test_a_second_run_is_not_asked_to_open_the_pack_again(armed):
    run(armed).cleanup()
    run(armed).cleanup()
    reads = [c for c in armed["api"].calls if c[0] == "grant" and c[2] == "rx"]
    assert len(reads) == 1, "the pack's folder keeps its entry, so only the first run pays for the inheritance"


# ------------------------------------------------------------------------------------------------ cannot set up -> refuse
FAULTS = {
    "the container cannot be made": dict(faults={"sid"}),
    "an access-list entry cannot be written": dict(faults={"grant"}),
    "a read entry that does not take": dict(faults={"no_take_read"}),
    "a write entry that does not take": dict(faults={"no_take_write"}),
    "the process cannot be created": dict(faults={"spawn"}),
}


@pytest.mark.parametrize("what", list(FAULTS))
def test_a_sandbox_that_cannot_be_set_up_refuses_and_nothing_runs(armed, what):
    """THE POINT OF THE SLICE. Four ways the OS layer can fail; every one is 'unavailable', one plain sentence, nothing left behind,
    and no program started any other way (the tripwires on hostos.popen / subprocess.Popen are armed).
    MUTATIONS: fall back to hostos.popen when start_windows_child raises; delete the has_access check after EACH grant in open_box
    (the read one and the write one are separate rows, so neither check can hide behind the other)."""
    armed["api"] = FakeApi(**FAULTS[what])
    r = run(armed)
    assert not r.ok and r.kind == "unavailable" and r.reason == W.UNAVAILABLE
    low = r.reason.lower()
    assert "traceback" not in low and "hresult" not in low and "0x" not in low and "\\" not in r.reason
    assert armed["api"].spawned == [], "nothing was started"
    assert leftovers(armed) == [], "the work folder was removed"
    assert r.work_dir == ""


def test_with_no_windows_api_at_all_the_sandbox_is_unavailable_in_words(monkeypatch, tmp_path):
    def boom():
        raise OSError("userenv.dll could not be loaded")
    monkeypatch.setattr(S, "_windows", lambda: True)
    monkeypatch.setattr(W, "get_api", boom)
    monkeypatch.setattr(hostos, "popen", lambda *a, **k: (_ for _ in ()).throw(Tripped("hostos.popen")))
    ok, why = S.available()
    assert ok is False and "Windows' app sandbox" in why and "not run at all" in why and "userenv" not in why
    r = S.run_script(BOX, python=PY, work_root=tmp_path / "g")
    assert not r.ok and r.kind == "unavailable" and r.reason == why
    assert not (tmp_path / "g").exists() or list((tmp_path / "g").iterdir()) == []


def test_mesh_work_refuses_the_same_way(armed, tmp_path, monkeypatch):
    monkeypatch.setattr(MS, "_runnable", lambda python: True)          # the stand-in interpreter is a name, not a file
    armed["api"] = FakeApi(faults={"sid"})
    src = tmp_path / "m.stl"
    src.write_text("solid x\nendsolid x\n")
    r = MS.run_mesh_job({"op": "cut"}, {"base": src}, work_root=armed["root"], python=PY)
    assert not r.ok and r.kind == "unavailable" and "so nothing was run" in r.reason and "PC" in r.reason
    assert leftovers(armed) == [] and armed["api"].spawned == []


def test_mesh_work_whose_process_cannot_be_created_refuses_and_never_starts_unsandboxed(armed, tmp_path, monkeypatch):
    """MUTATION: fall back to hostos.popen in mesh_sandbox when the sandboxed start is refused (the tripwire fires)."""
    monkeypatch.setattr(MS, "_runnable", lambda python: True)
    armed["api"] = FakeApi(faults={"spawn"})
    src = tmp_path / "m.stl"
    src.write_text("solid x\nendsolid x\n")
    r = MS.run_mesh_job({"op": "cut"}, {"base": src}, work_root=armed["root"], python=PY)
    assert not r.ok and r.kind == "unavailable" and "so nothing was run" in r.reason
    assert leftovers(armed) == [] and armed["api"].spawned == []


def test_mesh_work_starts_inside_the_box_too(armed, tmp_path, monkeypatch):
    monkeypatch.setattr(MS, "_runnable", lambda python: True)
    src = tmp_path / "m.stl"
    src.write_text("solid x\nendsolid x\n")
    seen = {}

    def leave_answer(work):
        seen["files"] = sorted(os.listdir(work))
        Path(work, "result.json").write_text(json.dumps({"ok": True, "info_only": True, "info": {"triangles": 12}}))
    armed["api"] = FakeApi(result="none", side_effect=leave_answer)
    r = MS.run_mesh_job({"op": "info"}, {"base": src}, work_root=armed["root"], python=PY)
    assert r.ok and r.info == {"triangles": 12}
    assert "base.stl" in seen["files"] and "job.json" in seen["files"] and "mesh_child.py" in seen["files"]
    assert armed["api"].spawned[0]["sid"] == SID
    r.cleanup()


# ------------------------------------------------------------------------------------------------ the watch
def test_memory_past_the_cap_ends_the_job_in_words(armed):
    armed["api"] = FakeApi(result="none", child=FakeChild(polls_until_exit=3000, peak=5000.0))     # ~3 s if the watch is broken, not for ever
    r = run(armed, mem_mb=1000)
    assert not r.ok and r.kind == "memory" and "1000 MB" in r.reason
    assert armed["killed"] == [4242], "the whole job is ended through hostos.kill_process_tree"
    assert leftovers(armed) == []


def test_a_script_that_never_ends_is_stopped_after_the_wall_clock(armed):
    armed["api"] = FakeApi(result="none", child=FakeChild(polls_until_exit=3000))
    r = run(armed, wall_s=0.05)
    assert not r.ok and r.kind == "timeout" and "0.05 seconds" in r.reason
    assert armed["killed"] == [4242] and leftovers(armed) == []


def test_files_beyond_the_cap_end_the_job_because_windows_has_no_per_process_limit(armed, monkeypatch):
    """The Mac's RLIMIT_FSIZE has no Windows twin, so the host watches the folder's size."""
    monkeypatch.setattr(S, "_dir_mb", lambda path: 999.0)
    armed["api"] = FakeApi(result="none", child=FakeChild(polls_until_exit=40))
    # the size check runs once a second, so give the loop that long
    monkeypatch.setattr(S, "WATCH_EVERY_S", 0.2)
    r = run(armed, wall_s=30, file_mb=10)
    assert not r.ok and r.kind == "output_too_big" and "10 MB" in r.reason
    assert armed["killed"] == [4242]


def test_a_child_that_dies_without_an_answer_is_a_crash_in_words(armed):
    armed["api"] = FakeApi(result="none", child=FakeChild(code=3221225477))
    r = run(armed)
    assert not r.ok and r.kind == "crash" and "without an answer" in r.reason and leftovers(armed) == []


# ------------------------------------------------------------------------------------------------ the pieces
def test_the_top_most_folder_wins_because_a_grant_inherits_downwards():
    assert W._top_most(["/a/b", "/a", "/a/b/c", "/x", "/a"]) == ["/a", "/x"]
    assert W._top_most(["/a", "/ab"]) == ["/a", "/ab"], "a folder whose name merely starts the same is not inside it"


def test_open_box_checks_the_entry_is_really_in_the_list(tmp_path):
    for fault in ("no_take_read", "no_take_write"):
        api = FakeApi(faults={fault})
        with pytest.raises(W.SandboxUnavailable) as e:
            W.open_box(str(tmp_path), [str(tmp_path / "pack")], api=api)
        assert e.value.reason == W.UNAVAILABLE and "did not take" in e.value.detail


def test_every_failure_is_one_exception_type_with_a_plain_reason(tmp_path):
    for faults in ({"sid"}, {"grant"}, {"no_take_read"}, {"no_take_write"}):
        with pytest.raises(W.SandboxUnavailable) as e:
            W.open_box(str(tmp_path), [str(tmp_path / "pack")], api=FakeApi(faults=faults))
        assert e.value.reason == W.UNAVAILABLE
    box = W.open_box(str(tmp_path), [str(tmp_path / "pack")], api=FakeApi(faults={"spawn"}))
    with pytest.raises(W.SandboxUnavailable) as e:
        box.start(PY, ["x.py"], {}, open(os.devnull, "wb"), mem_mb=100, cpu_s=10)
    assert e.value.reason == W.UNAVAILABLE


def test_the_module_has_no_windows_only_import_at_the_top_and_loads_on_any_os():
    import ast
    src = Path(W.__file__).read_text(encoding="utf-8")
    top = {n.names[0].name.split(".")[0] for n in ast.parse(src).body if isinstance(n, ast.Import)}
    top |= {n.module.split(".")[0] for n in ast.parse(src).body if isinstance(n, ast.ImportFrom) and n.module and not n.level}
    assert not top & {"msvcrt", "winreg", "_winapi", "winsound"}


@pytest.mark.skipif(sys.platform == "win32", reason="asks what a machine WITHOUT Windows says")
def test_off_windows_the_real_api_cannot_be_built_and_that_reads_as_unavailable_not_a_crash(monkeypatch):
    monkeypatch.setattr(W, "_api", None)
    ok, why = W.available()
    assert ok is False and "app sandbox" in why


def test_a_child_the_job_ended_at_its_processor_time_limit_is_reported_as_that(armed):
    """Run 40464868565: the runaway script was stopped by the job's CPU limit, which leaves no answer, and the hub said only that the
    engine 'stopped without an answer'. The Mac says 'processor time' (SIGXCPU). MUTATION: drop the `win and cpu_used` clause."""
    child = FakeChild(code=1)
    child.cpu = 59.9
    armed["api"] = FakeApi(result="none", child=child)
    r = run(armed, cpu_s=60)
    assert not r.ok and r.kind == "timeout" and "60 seconds of processor time" in r.reason
    child2 = FakeChild(code=1)
    child2.cpu = 3.0
    armed["api"] = FakeApi(result="none", child=child2)
    r = run(armed, cpu_s=60)
    assert r.kind == "crash" and "without an answer" in r.reason, "a crash after little processor time is still a crash"


async def test_the_ask_path_consults_the_windows_sandbox_not_the_macs(armed, monkeypatch):
    """If the ask path decided 'no sandbox' on Windows, no customer could design. It asks sandbox.available(), which on Windows asks
    winsandbox: with the API there the model IS asked; without it, it is not. MUTATION: make available() check SANDBOX_EXEC first."""
    from printerpilot_hub.ask import generate as G
    from printerpilot_hub.llm.errors import OutputError

    class Counting:
        def __init__(self):
            self.calls = 0

        async def complete_json(self, *a, **k):
            self.calls += 1
            raise OutputError("The AI did not answer in the expected format.", "")
    monkeypatch.setattr(S, "SANDBOX_EXEC", "/nonexistent")                # the Mac's sandbox is absent, as it is on Windows
    if True:
        p = Counting()
        o = await G.generate_part(p, None, "a block", max_attempts=1)
        assert p.calls == 1 and not o.ok and "not available" not in o.message, "the Windows sandbox exists, so the model is asked"

        def boom():                                                       # now the Windows API cannot be loaded
            raise OSError("no userenv")
        monkeypatch.setattr(W, "get_api", boom)
        p2 = Counting()
        o2 = await G.generate_part(p2, None, "a block", max_attempts=1)
        assert p2.calls == 0 and "not available" in o2.message
