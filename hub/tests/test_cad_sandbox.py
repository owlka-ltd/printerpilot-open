"""The executor for generated designs: what it contains, how it fails, and that every failure is a sentence.

THREAT MODEL (see ``cad/sandbox.py``): accidents in a script a model wrote, not a hostile one. Each containment claim is
tested the way it would actually go wrong: a loop that never ends, a write to the wrong place, an unwanted import, memory
growing without end. The operating-system layer is tested by driving ANY program through the very same profile, so what is
pinned is what the OS refuses, not what the lint happens to notice.

Mutation notes are on the tests that pin a rule; each was run alone against a cleared __pycache__."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

from platform_marks import mac_only
import cad_helpers as H
from printerpilot_hub.cad import sandbox as S

# The sandbox is the Mac's sandbox-exec profile. Windows has its own: AppContainer + Job Object (cad/winsandbox.py, slice W7), pinned by
# tests/test_cad_sandbox_windows.py (every decision, against a fake Windows API) and proved for real by scripts/windows_cad_smoke.py.
pytestmark = mac_only

H.require_kernel(module_level=True)
_ok, _why = S.available()
if not _ok:
    if os.environ.get("REQUIRE_CAD") == "1":
        pytest.fail(f"REQUIRE_CAD=1 but the sandbox is unavailable: {_why}", pytrace=False)
    pytest.skip(_why, allow_module_level=True)

PY = H._kernel_python()
BOX = "from build123d import *\nwith BuildPart() as p:\n    Box(20, 10, 5)\nresult = p.part\n"


@pytest.fixture
def root(tmp_path):
    return tmp_path / "gen"


def run(src, root, **kw):
    kw.setdefault("python", PY)
    kw.setdefault("cpu_s", 40)
    return S.run_script(src, work_root=root, **kw)


def leftovers(root):
    return sorted(p.name for p in root.iterdir()) if root.exists() else []


# ------------------------------------------------------------------------------------------------ it works
def test_a_good_script_becomes_a_measured_step_and_stl(root):
    r = run(BOX, root)
    assert r.ok and r.kind == "" and r.reason == ""
    assert r.info == {"size_mm": [20.0, 10.0, 5.0], "volume_mm3": 1000.0, "solids": 1,
                     "shift_mm": [0.0, 0.0, 2.5]}               # the box was centred on the origin; it is lifted onto the bed
    assert Path(r.files["step"]).stat().st_size > 0 and Path(r.files["stl"]).stat().st_size > 0
    assert Path(r.files["step"]).parent == Path(r.work_dir)
    r.cleanup()
    assert leftovers(root) == []


def test_a_list_of_shapes_is_one_part(root):
    src = ("from build123d import *\n"
           "a = Box(10, 10, 10)\n"
           "b = Pos(10, 0, 0) * Box(10, 10, 10)\n"
           "result = [a, b]\n")
    r = run(src, root)
    assert r.ok and r.info["volume_mm3"] == pytest.approx(2000.0), r.reason
    r.cleanup()


# ------------------------------------------------------------------------------------------------ it stops what runs away
def test_a_script_that_loops_for_ever_is_killed_and_the_reason_says_so(root):
    """MUTATION: delete the wall-clock branch (`verdict = "timeout"`): the loop then runs to the 40 s processor limit
    and the time assertion fails."""
    r = run("from build123d import *\nwhile True:\n    pass\n", root, wall_s=10)
    assert not r.ok and r.kind == "timeout" and "stopped" in r.reason and "10 seconds" in r.reason
    assert r.seconds < 25, "it must be the wall clock that ended it, not the processor limit"
    assert leftovers(root) == [], "a failed run leaves no directory behind"
    ps = subprocess.run(["/bin/ps", "-axo", "command"], capture_output=True, text=True).stdout
    assert str(root) not in ps, "the killed script's process is gone"


def test_a_huge_counting_loop_is_killed_by_the_wall_clock_too(root):
    """A different shape of runaway from `while True`: one that is merely absurdly long."""
    src = "from build123d import *\nfor i in range(10**12):\n    pass\n"
    r = run(src, root, wall_s=6)
    assert r.kind == "timeout" and r.seconds < 25


def test_the_memory_watch_kills_the_script_when_it_grows_too_large(root, monkeypatch):
    """MUTATION: delete the `elif res.peak_mb > mem_mb` branch in run_script: the loop is no longer stopped for memory
    and this fails (it ends as a timeout instead, which is the wrong reason)."""
    monkeypatch.setattr(S, "_rss_mb", lambda pid: 99999.0)
    r = run("from build123d import *\nwhile True:\n    pass\n", root, mem_mb=512, wall_s=60)
    assert r.kind == "memory" and "512 MB" in r.reason and r.seconds < 30
    assert leftovers(root) == []


def test_real_memory_growth_is_stopped_whichever_layer_gets_there_first(root):
    src = "from build123d import *\nx = []\nwhile True:\n    x.append(bytearray(40_000_000))\n"
    r = run(src, root, mem_mb=700, wall_s=60)
    assert not r.ok and r.kind == "memory", (r.kind, r.reason)
    assert r.seconds < 40


def test_the_processor_limit_fires_on_its_own_when_the_wall_clock_is_far_away(root):
    """The wall clock is set to a minute; only the kernel's CPU limit can end this in 3 s. MUTATION: remove RLIMIT_CPU from
    `_limit` in sandbox_child.py: the loop runs on to the wall clock, so the time assertion fails."""
    r = run("from build123d import *\nwhile True:\n    pass\n", root, cpu_s=3, wall_s=60)
    assert r.kind == "timeout" and "3 seconds of processor time" in r.reason
    assert r.seconds < 15
    assert leftovers(root) == []


PLATE = ("from build123d import *\nwith BuildPart() as p:\n    Box(200, 200, 10)\n"
         "    with Locations(*[(x * 18 - 85, y * 18 - 85, 5) for x in range(10) for y in range(10)]):\n"
         "        Hole(1.5)\nresult = p.part\n")


def test_the_file_size_limit_stops_a_part_too_detailed_to_write_and_says_so(root):
    """100 holes make a roughly 2.5 MB STL. Unlimited it succeeds (proved first, so the limit is what fails it). MUTATION:
    remove RLIMIT_FSIZE from `_limit` in sandbox_child.py: the part is written and this fails."""
    assert (r0 := run(PLATE, root)).ok
    assert Path(r0.files["stl"]).stat().st_size > 1024 * 1024
    r0.cleanup()
    r = run(PLATE, root, file_mb=1)
    assert not r.ok and r.kind == "output_too_big" and "1 MB" in r.reason
    assert leftovers(root) == []


# ------------------------------------------------------------------------------------------------ it cannot write elsewhere
def test_a_script_that_writes_outside_its_directory_does_not_write_there(root, tmp_path):
    """The script uses an ALLOWED import (the kernel's own exporter) to aim at a path outside the work directory.
    MUTATION: change the profile's `(allow file-write* (subpath (param "WORK")) ...)` to `(allow file-write*)`: the file
    appears and this fails."""
    outside = tmp_path / "elsewhere.stl"
    src = f"from build123d import *\nb = Box(5, 5, 5)\nexport_stl(b, {str(outside)!r})\nresult = b\n"
    r = run(src, root)
    assert not outside.exists(), "the operating system must refuse the write"
    r.cleanup()


def test_the_operating_system_refuses_writes_network_and_reads_whatever_the_script_says(root, tmp_path):
    """Drives a program through the SAME profile with none of the lint or builtin restrictions, so this is what the OS
    itself enforces. MUTATIONS, each alone: allow all writes; add `(allow network*)`; allow all reads under /private."""
    work = tmp_path / "w"
    work.mkdir()
    secret = tmp_path / "secret.txt"
    secret.write_text("a token")
    outside = tmp_path / "out.txt"
    code = f"""
import socket
def attempt(name, fn):
    try:
        fn(); print(name, 'ALLOWED')
    except OSError as e:
        print(name, 'REFUSED')
attempt('write_inside', lambda: open('inside.txt', 'w').write('x'))
attempt('write_outside', lambda: open({str(outside)!r}, 'w').write('x'))
attempt('read_elsewhere', lambda: open({str(secret)!r}).read())
attempt('read_home', lambda: open({os.path.expanduser('~/.zshrc')!r}).read())
attempt('network', lambda: socket.create_connection(('1.1.1.1', 80), 2))
attempt('start_program', lambda: __import__('subprocess').run(['/bin/echo', 'hi'], check=True))
"""
    argv = S.sandboxed_argv(PY, str(work), ["-c", code])
    out = subprocess.run(argv, cwd=work, capture_output=True, text=True, timeout=60,
                         env={"PATH": "/usr/bin:/bin", "HOME": str(work)}).stdout.split("\n")
    got = {ln.split()[0]: ln.split()[1] for ln in out if ln.endswith(("ALLOWED", "REFUSED"))}
    assert got == {"write_inside": "ALLOWED", "write_outside": "REFUSED", "read_elsewhere": "REFUSED",
                   "read_home": "REFUSED", "network": "REFUSED", "start_program": "REFUSED"}, out
    assert not outside.exists()
    assert (work / "inside.txt").exists()


def _drive(tmp_path, code):
    work = tmp_path / "w"
    work.mkdir(exist_ok=True)
    argv = S.sandboxed_argv(PY, str(work), ["-c", code])
    return subprocess.run(argv, cwd=work, capture_output=True, text=True, timeout=60,
                          env={"PATH": "/usr/bin:/bin", "HOME": str(work)}).stdout


def test_replacing_the_process_with_another_program_is_refused_by_the_exec_rule_alone(tmp_path):
    """exec involves no fork, so ONLY the profile's exec rule can refuse it: this is the layer the fork test below cannot
    see. MUTATION: change the profile's `(allow process-exec* (subpath ...))` to `(allow process-exec*)`: this fails while
    the fork test still passes, which is exactly why both exist."""
    out = _drive(tmp_path, "import os\ntry:\n    os.execv('/bin/echo', ['echo', 'ESCAPED'])\nexcept OSError:\n    print('REFUSED')\n")
    assert "REFUSED" in out and "ESCAPED" not in out, out


def test_starting_a_second_process_is_refused_by_the_fork_rule_alone(tmp_path):
    """Forking needs no exec. MUTATION: add `(allow process-fork)` to the profile: this fails while the exec test still
    passes."""
    out = _drive(tmp_path, "import os\ntry:\n    pid = os.fork()\n    print('FORKED' if pid else 'CHILD')\n"
                           "    os._exit(0)\nexcept OSError:\n    print('REFUSED')\n")
    assert "REFUSED" in out and "FORKED" not in out, out


# ------------------------------------------------------------------------------------------------ mistakes become sentences
@pytest.mark.parametrize("src,line,fragment", [
    ("import os\nresult = 1\n", 1, "imports 'os'"),
    ("from build123d import *\nimport subprocess\n", 2, "imports 'subprocess'"),
    ("from socket import socket\n", 1, "imports 'socket'"),
    ("from . import x\n", 1, "imports '.'"),
    ("from build123d import *\nf = open('/etc/passwd')\n", 2, "'open'"),
    ("from build123d import *\neval('1')\n", 2, "'eval'"),
    ("from build123d import *\nx = ().__class__\n", 2, "'__class__'"),
    ("def broken(:\n", 1, "not valid Python"),
])
def test_the_lint_rejects_before_anything_runs_and_names_the_line(src, line, fragment, root):
    """MUTATION: add "os" to ALLOWED_IMPORTS in sandbox.py (or drop the FORBIDDEN_NAMES check): the matching case fails."""
    assert S.lint(src)[1] == line
    r = run(src, root)
    assert not r.ok and r.kind == "rejected" and fragment in r.reason and r.line == line
    assert r.seconds == 0.0 and leftovers(root) == [], "nothing was started and nothing was created"


def test_a_script_longer_than_the_cap_is_rejected_not_run(root):
    r = run("# " + "x" * S.MAX_SCRIPT_BYTES + "\n", root)
    assert r.kind == "rejected" and "shorter" in r.reason


def test_the_runtime_import_guard_holds_even_when_the_lint_is_skipped(tmp_path):
    """Starts the child directly, as if the lint had missed it. MUTATION: make `_guarded_import` return real_import
    unchanged in sandbox_child.py: the import succeeds and this fails."""
    work = tmp_path / "w"
    work.mkdir()
    (work / "part.py").write_text("import os\nresult = 1\n")
    child = work / "sandbox_child.py"
    child.write_text(S.CHILD_SRC.read_text())
    argv = S.sandboxed_argv(PY, str(work), [str(child), str(work / "part.py"), str(work), "30", "2000", "50"])
    subprocess.run(argv, cwd=work, capture_output=True, timeout=120, env={"PATH": "/usr/bin:/bin", "HOME": str(work)})
    import json
    doc = json.loads((work / "result.json").read_text())
    assert doc["ok"] is False and doc["kind"] == "script_error" and doc["line"] == 1
    assert "not allowed" in doc["reason"] and "'os'" in doc["reason"]


def test_a_script_that_raises_says_what_and_where(root):
    src = "from build123d import *\nx = 1\ny = x / 0\nresult = Box(1, 1, 1)\n"
    r = run(src, root)
    assert not r.ok and r.kind == "script_error" and r.line == 3
    assert "ZeroDivisionError" in r.reason
    assert leftovers(root) == []


def test_a_kernel_error_inside_the_script_is_reported_with_its_line(root):
    src = "from build123d import *\nb = Box(10, 10, 10)\nc = fillet(b.edges(), radius=50)\nresult = c\n"
    r = run(src, root)
    assert not r.ok and r.kind == "script_error" and r.line == 3


@pytest.mark.parametrize("src,kind,fragment", [
    ("from build123d import *\nx = 1\n", "no_result", "variable called result"),
    ("from build123d import *\nresult = 5\n", "bad_result", "not a solid"),
    ("from build123d import *\nresult = []\n", "bad_result", "not a solid"),
    ("from build123d import *\nresult = Rectangle(10, 10).face()\n", "bad_result", "no solid volume"),
])
def test_a_result_that_is_not_a_solid_is_refused_in_a_sentence(src, kind, fragment, root):
    """MUTATION: drop the `if not solids or not volume > 0` check in sandbox_child.py: the flat face case is accepted."""
    r = run(src, root)
    assert not r.ok and r.kind == kind and fragment in r.reason
    assert leftovers(root) == []


def test_what_the_script_prints_comes_back_as_a_log_tail(root):
    r = run("from build123d import *\nprint('segments: 12')\nresult = Box(1, 1, 1)\n", root)
    assert r.ok and "segments: 12" in r.log
    r.cleanup()


# ------------------------------------------------------------------------------------------------ it never guards less than it says
def test_without_the_operating_system_sandbox_nothing_runs_at_all(root, monkeypatch):
    """MUTATION: make `available()` return (True, "") unconditionally: this runs the script uncontained and fails."""
    monkeypatch.setattr(S, "SANDBOX_EXEC", "/nonexistent/sandbox-exec")
    r = run(BOX, root)
    assert not r.ok and r.kind == "unavailable" and "not available" in r.reason
    assert not root.exists() or leftovers(root) == []


def test_the_child_gets_no_inherited_environment(root, monkeypatch):
    """A secret in the hub's environment must not reach generated code. The script cannot read the environment (no `os`),
    so this checks the environment the host builds, from the one place it is built."""
    monkeypatch.setenv("ANTHROPIC_API_KEY_SHOULD_NOT_LEAK", "sk-x")
    seen = {}
    real = subprocess.Popen

    def spy(argv, **kw):
        if kw.get("env"):                      # the interpreter probe passes none; the child run is the one that matters
            seen.update(kw["env"])
        return real(argv, **kw)
    monkeypatch.setattr(S.subprocess, "Popen", spy)
    r = run(BOX, root)
    assert r.ok
    assert "ANTHROPIC_API_KEY_SHOULD_NOT_LEAK" not in seen and seen["HOME"] == r.work_dir
    r.cleanup()


def test_the_executor_runs_off_the_event_loop(root):
    import asyncio

    async def go():
        ticks = 0
        task = asyncio.ensure_future(S.run_script_async(BOX, work_root=root, python=PY, cpu_s=40))
        while not task.done():
            await asyncio.sleep(0.05)
            ticks += 1
        return ticks, await task
    ticks, r = asyncio.run(go())
    assert r.ok and ticks > 5, "the loop kept turning while the script ran"
    r.cleanup()


# ------------------------------------------------------------------------------------------------ review findings, pinned
def test_the_limits_the_child_relies_on_are_really_applied_by_the_kernel(tmp_path):
    """The review found RLIMIT_AS silently not applied on macOS. The child now reads each limit back after setting it; this
    shows the kernel's behaviour from inside the sandbox. MUTATION: add RLIMIT_AS back to the `_limit` tuple in
    sandbox_child.py: the readback raises, every run reports `unavailable`, and the tests above fail."""
    out = _drive(tmp_path, "import resource\n"
                           "for n in ('RLIMIT_CPU', 'RLIMIT_FSIZE'):\n"
                           "    resource.setrlimit(getattr(resource, n), (7, 7))\n"
                           "    print(n, resource.getrlimit(getattr(resource, n))[0])\n"
                           "try:\n"
                           "    resource.setrlimit(resource.RLIMIT_AS, (10**9, 10**9))\n"
                           "    print('AS applied', resource.getrlimit(resource.RLIMIT_AS)[0] == 10**9)\n"
                           "except (ValueError, OSError):\n"
                           "    print('AS applied False')\n")
    assert "RLIMIT_CPU 7" in out and "RLIMIT_FSIZE 7" in out
    assert "AS applied False" in out, "if this turns True the memory-limit note in sandbox.py can be revisited"


def test_a_write_that_fails_for_size_is_reported_as_too_big_not_as_a_geometry_fault(root):
    """Python ignores SIGXFSZ, so the failure arrives as a failed write; the child notes the signal and says what it was.
    MUTATION: delete the `signal.signal(signal.SIGXFSZ, ...)` line in sandbox_child.py: it comes back `bad_result`."""
    r = run(PLATE, root, file_mb=1)
    assert r.kind == "output_too_big", (r.kind, r.reason)


def test_a_sandbox_that_cannot_start_says_so_instead_of_saying_the_script_crashed(root, monkeypatch):
    monkeypatch.setattr(S, "PROFILE", "(version 1)\n(allow default)\n(this is not valid)\n")
    r = run(BOX, root)
    assert not r.ok and r.kind == "unavailable" and "could not start" in r.reason
    assert leftovers(root) == []


def test_setup_failures_come_back_as_results_not_exceptions(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    r = S.run_script(BOX, work_root=blocker / "sub", python=PY)               # cannot make a directory under a file
    assert not r.ok and r.kind == "crash" and "place to work" in r.reason
    r = S.run_script(BOX, work_root=tmp_path / "ok", python="/nonexistent/python")
    assert not r.ok and r.kind == "crash"
    assert not (tmp_path / "ok").exists() or list((tmp_path / "ok").iterdir()) == []


def test_interrupting_the_host_kills_the_child(root, monkeypatch):
    """MUTATION: remove the `finally:` kill in run_script: the looping child survives the interrupt."""
    pids = []
    real = subprocess.Popen

    def spy(argv, **kw):
        p = real(argv, **kw)
        if argv[0] == S.SANDBOX_EXEC:                       # the child, not the `ps` and probe calls that share Popen
            pids.append(p.pid)
        return p
    monkeypatch.setattr(S.subprocess, "Popen", spy)
    calls = {"n": 0}
    real_rss = S._rss_mb

    def interrupt(pid):
        calls["n"] += 1
        if calls["n"] > 8:
            raise KeyboardInterrupt
        return real_rss(pid)
    monkeypatch.setattr(S, "_rss_mb", interrupt)
    with pytest.raises(KeyboardInterrupt):
        run("from build123d import *\nwhile True:\n    pass\n", root, wall_s=60)
    import time
    time.sleep(1)
    assert pids and subprocess.run(["/bin/ps", "-p", str(pids[0])], capture_output=True).returncode != 0
