"""Slice W2 of the hub on Windows: PROCESS CONTROL.

Four things, each proven two ways.

* Every child the hub starts lives in a Windows Job Object, so ending the child ends what IT started (a Mac has process
  groups; Windows has nothing unless the hub makes it).
* Background children run at below-normal priority; "the machine is busy" is read from the CPU counters.
* A file another program has open cannot be replaced, and a read-only one cannot be deleted: the hub waits a short bounded
  time, clears the read-only bit, and otherwise refuses in words. It never loses the file.
* There is no named pipe on Windows, so a slice's progress comes from stdout.

Way one is a stand-in for the Windows calls, so the logic (order of the steps, what is killed, what is released, what is
reported) is pinned on every machine. Way two is the real thing, marked Windows-only, and is proved by the Windows run.
Each test says what reverting its change would break."""
import asyncio
import os
import shutil
import stat
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from printerpilot_hub import hostos, safe_files
from platform_marks import WINDOWS

windows_only = pytest.mark.skipif(not WINDOWS, reason="needs real Windows: Job Objects, GetSystemTimes and Windows file sharing")
HUB = Path(__file__).resolve().parent.parent
PKG = HUB / "printerpilot_hub"


# ===================================================================================== a stand-in for the Windows calls
class FakeApi:
    """Records the order of the calls hostos makes. ``fail`` names the call that should fail."""

    def __init__(self, fail=()):
        self.calls, self.fail, self._next = [], set(fail), 100

    def _do(self, name, *a):
        self.calls.append((name, *a))
        if name in self.fail:
            raise OSError(5, f"{name} refused")

    def create_job(self):
        self._do("create")
        self._next += 1
        return self._next

    def assign(self, job, pid):
        self._do("assign", job, pid)

    def resume(self, pid):
        self._do("resume", pid)

    def terminate(self, job):
        self._do("terminate", job)

    def close(self, job):
        self._do("close", job)

    def names(self):
        return [c[0] for c in self.calls]


class FakeProc:
    _pid = 4000

    def __init__(self, argv=None, **kw):
        FakeProc._pid += 1
        self.pid, self.argv, self.kw, self.returncode, self.killed = FakeProc._pid, argv, kw, None, False

    def kill(self):
        self.killed = True

    def poll(self):
        return self.returncode


@pytest.fixture
def fake_windows(monkeypatch):
    api = FakeApi()
    made = []

    def popen(argv, **kw):
        p = FakeProc(argv, **kw)
        made.append(p)
        return p

    async def create(*argv, **kw):
        p = FakeProc(list(argv), **kw)
        made.append(p)
        return p

    monkeypatch.setattr(hostos, "_use_jobs", lambda: True)
    monkeypatch.setattr(hostos, "_jobs_api", lambda: api)
    monkeypatch.setattr(hostos.subprocess, "Popen", popen)
    monkeypatch.setattr(hostos.asyncio, "create_subprocess_exec", create)
    killed_by_taskkill = []
    monkeypatch.setattr(hostos, "_taskkill", killed_by_taskkill.append)
    monkeypatch.setattr(hostos, "_jobs", {})
    api.made, api.taskkilled = made, killed_by_taskkill
    return api


# =============================================================================================== 1. Job Objects (logic)
def test_a_child_is_started_suspended_put_in_its_job_and_only_then_let_run(fake_windows):
    """MUTATION: drop CREATE_SUSPENDED, or resume before assigning. A child that runs before it is in the job can start a
    grandchild that is born OUTSIDE it, and that grandchild outlives every kill."""
    p = hostos.popen(["orca.exe"])
    assert p.kw["creationflags"] & hostos.CREATE_SUSPENDED
    assert fake_windows.names() == ["create", "assign", "resume"]
    assert ("assign", 101, p.pid) in fake_windows.calls and ("resume", p.pid) in fake_windows.calls
    assert "start_new_session" not in p.kw                         # Windows has no such thing; the job is the group


def test_background_children_run_below_normal_and_foreground_ones_do_not(fake_windows):
    """MUTATION: ignore `background`. A drawing or an encode then competes with the live print being watched."""
    assert hostos.popen(["x"], background=True).kw["creationflags"] & hostos.BELOW_NORMAL_PRIORITY_CLASS
    assert not hostos.popen(["x"]).kw["creationflags"] & hostos.BELOW_NORMAL_PRIORITY_CLASS
    assert hostos.popen(["x"]).kw["creationflags"] & hostos.CREATE_NO_WINDOW          # no console flashing at the customer


def test_ending_a_child_ends_its_job_once_and_closes_it(fake_windows):
    """MUTATION: kill only the process (`proc.kill()`). Its children survive, which is the whole bug."""
    p = hostos.popen(["x"])
    fake_windows.calls.clear()
    hostos.kill_process_tree(p.pid, hostos.SIGKILL, p)
    assert fake_windows.names() == ["terminate", "close"] and not p.killed and not fake_windows.taskkilled
    assert p.pid not in hostos._jobs


def test_a_finished_child_has_its_job_closed_which_ends_what_it_left_behind(fake_windows):
    """MUTATION: never release. Every preview then leaks a kernel handle, and a helper a child left running lives on.
    Closing (not terminating) is deliberate: KILL_ON_JOB_CLOSE does the ending."""
    p = hostos.popen(["x"])
    fake_windows.calls.clear()
    hostos.release(p)
    hostos.release(p)                                             # twice is fine
    hostos.release(999999)                                        # a pid that never had a job is fine
    assert fake_windows.names() == ["close"] and p.pid not in hostos._jobs


def test_a_child_that_cannot_be_put_in_a_job_still_runs_and_is_ended_with_taskkill(fake_windows):
    """A parent job that forbids nesting must not stop a slice from running; it costs the strong kill, and says so."""
    fake_windows.fail = {"assign"}
    p = hostos.popen(["x"])
    assert "resume" in fake_windows.names() and "close" in fake_windows.names()       # the half-made job is not leaked
    hostos.kill_process_tree(p.pid, hostos.SIGKILL, p)
    assert fake_windows.taskkilled == [p.pid] and p.killed


def test_a_child_that_cannot_be_resumed_is_a_failed_start_never_a_frozen_child(fake_windows):
    """MUTATION: swallow the resume error. The child then sits suspended for ever and the slice hangs until its timeout."""
    fake_windows.fail = {"resume"}
    with pytest.raises(OSError):
        hostos.popen(["x"])
    p = fake_windows.made[0]
    assert p.killed and ("terminate", 101) in fake_windows.calls and ("close", 101) in fake_windows.calls
    assert not hostos._jobs


async def test_the_async_spawn_does_the_same(fake_windows):
    p = await hostos.spawn("orca.exe", "--x", background=True)
    assert fake_windows.names() == ["create", "assign", "resume"]
    assert p.kw["creationflags"] & hostos.CREATE_SUSPENDED and p.kw["creationflags"] & hostos.BELOW_NORMAL_PRIORITY_CLASS
    hostos.kill_child(p)
    assert fake_windows.names()[-2:] == ["terminate", "close"]


def test_run_ends_the_whole_tree_on_a_timeout_and_still_raises_it(fake_windows, monkeypatch):
    """MUTATION: use subprocess.run's own timeout, which kills only the child."""
    class Slow(FakeProc):
        calls = 0

        def communicate(self, input=None, timeout=None):
            Slow.calls += 1
            if Slow.calls == 1:
                raise subprocess.TimeoutExpired(self.argv, timeout)
            return b"out", b"err"
    monkeypatch.setattr(hostos.subprocess, "Popen", lambda argv, **kw: Slow(argv, **kw))
    with pytest.raises(subprocess.TimeoutExpired) as ei:
        hostos.run(["x"], capture_output=True, timeout=1)
    assert "terminate" in fake_windows.names() and fake_windows.names()[-1] == "close"
    assert ei.value.stdout == b"out"


def test_run_returns_what_subprocess_run_returns_and_releases_the_job(fake_windows, monkeypatch):
    class Done(FakeProc):
        def communicate(self, input=None, timeout=None):
            self.returncode = 3
            return b"o", b"e"
    monkeypatch.setattr(hostos.subprocess, "Popen", lambda argv, **kw: Done(argv, **kw))
    r = hostos.run(["x"], input=b"in", capture_output=True)
    assert (r.returncode, r.stdout, r.stderr) == (3, b"o", b"e") and not hostos._jobs
    with pytest.raises(subprocess.CalledProcessError):
        hostos.run(["x"], check=True)


def test_a_ctypes_error_while_assigning_does_not_leave_the_child_suspended(fake_windows):
    """MUTATION: catch only OSError around create/assign. A ctypes ArgumentError then escapes before `resume`, and the
    child sits frozen for ever (and its pipes with it)."""
    import ctypes

    def bad_assign(job, pid):
        fake_windows.calls.append(("assign", job, pid))
        raise ctypes.ArgumentError("argument 1: wrong type")
    fake_windows.assign = bad_assign
    p = hostos.popen(["x"])
    assert "resume" in fake_windows.names() and "close" in fake_windows.names()
    hostos.kill_process_tree(p.pid, hostos.SIGKILL, p)
    assert fake_windows.taskkilled == [p.pid]


def test_a_ctypes_error_while_making_the_job_still_lets_the_child_run(fake_windows):
    def bad_create():
        raise ValueError("struct layout")
    fake_windows.create_job = bad_create
    hostos.popen(["x"])
    assert fake_windows.names() == ["resume"]


def test_if_the_windows_api_cannot_load_the_child_is_killed_and_the_start_fails(fake_windows, monkeypatch):
    def broken():
        raise AttributeError("no kernel32")
    monkeypatch.setattr(hostos, "_jobs_api", broken)
    with pytest.raises(OSError):
        hostos.popen(["x"])
    assert fake_windows.made[0].killed


def test_a_failed_resume_waits_for_the_killed_child_and_closes_its_pipes(fake_windows, monkeypatch):
    """MUTATION: drop `_reap`. The killed child stays a zombie and its three pipe handles stay open."""
    fake_windows.fail = {"resume"}
    closed, waited = [], []

    class Pipe:
        def __init__(self, n):
            self.n = n

        def close(self):
            closed.append(self.n)

    class WithPipes(FakeProc):
        def __init__(self, argv=None, **kw):
            super().__init__(argv, **kw)
            self.stdin, self.stdout, self.stderr = Pipe("in"), Pipe("out"), Pipe("err")

        def wait(self, timeout=None):
            waited.append(timeout)
    monkeypatch.setattr(hostos.subprocess, "Popen", lambda argv, **kw: WithPipes(argv, **kw))
    with pytest.raises(OSError):
        hostos.popen(["x"])
    assert sorted(closed) == ["err", "in", "out"] and waited


async def test_a_failed_resume_in_spawn_waits_for_the_killed_child(fake_windows, monkeypatch):
    fake_windows.fail = {"resume"}
    waited = []

    class Async(FakeProc):
        async def wait(self):
            waited.append(1)

    async def create(*argv, **kw):
        return Async(list(argv), **kw)
    monkeypatch.setattr(hostos.asyncio, "create_subprocess_exec", create)
    with pytest.raises(OSError):
        await hostos.spawn("x")
    assert waited


# ----------------------------------------------------------------------------------- the Mac path is what it was
def test_on_a_mac_nothing_changes_for_the_children(monkeypatch):
    """MUTATION: pass creationflags, or call the Windows API, off Windows. The Mac path must stay exactly as it was:
    `start_new_session=True` (a process group the kill can signal) and plain subprocess calls."""
    seen = {}
    monkeypatch.setattr(hostos, "_use_jobs", lambda: False)
    monkeypatch.setattr(hostos, "_jobs_api", lambda: pytest.fail("touched the Windows API off Windows"))
    monkeypatch.setattr(hostos.subprocess, "Popen", lambda argv, **kw: seen.update(popen=kw) or FakeProc(argv))
    monkeypatch.setattr(hostos.subprocess, "run", lambda argv, **kw: seen.update(run=kw))

    async def create(*argv, **kw):
        seen["spawn"] = kw
        return FakeProc()
    monkeypatch.setattr(hostos.asyncio, "create_subprocess_exec", create)
    hostos.popen(["x"], env={"A": "1"})
    hostos.popen(["x"], group=False)
    assert seen["popen"] == {}                                    # group=False: nothing added
    hostos.popen(["x"], env={"A": "1"})
    assert seen["popen"] == {"env": {"A": "1"}, "start_new_session": True}
    asyncio.run(hostos.spawn("x", cwd="/tmp"))
    assert seen["spawn"] == {"cwd": "/tmp", "start_new_session": True}
    hostos.run(["x"], background=True, capture_output=True, timeout=5, input=b"i", env={})
    assert seen["run"] == {"capture_output": True, "timeout": 5, "input": b"i", "env": {}}
    hostos.run(["x"])
    assert seen["run"] == {}
    hostos.release(123)                                           # does nothing, quietly


# =========================================================================================== 2. priority and 3. load
def test_a_cpu_load_is_a_number_of_busy_cpus_and_is_smoothed_not_jumpy():
    """The Windows stand-in for os.getloadavg. MUTATION: return a constant, or the since-boot figure every time."""
    t, ticks = [0.0], {"v": (0, 0, 0)}

    def read():
        return ticks["v"]
    c = hostos._CpuLoad(read, clock=lambda: t[0], cpus=8, tau=60.0)
    ticks["v"] = (900, 1000, 1000)                       # since boot: (1000+1000-900)/(2000) ... kernel includes idle
    first = c.value()
    assert 0.0 < first < 8.0
    t[0] += 10
    ticks["v"] = (900 + 100, 1000 + 100, 1000 + 100)     # the last 10 s: 200 ticks of which 100 idle -> half busy
    assert c.value() == pytest.approx(4.0)               # the first real interval replaces the since-boot guess
    t[0] += 10
    ticks["v"] = (1000, 1200, 1200)                    # 200 ticks, 0 idle: flat out
    v = c.value()
    assert 4.0 < v < 8.0                                 # moving up, not jumping straight to 8
    assert c.value() == v                                # asked again at once: the same answer, no new sample


def test_a_cpu_load_does_not_divide_by_nothing():
    c = hostos._CpuLoad(lambda: (0, 0, 0), clock=lambda: 0.0, cpus=4)
    assert c.value() == 0.0


def test_busy_on_windows_means_the_same_as_busy_on_a_mac(monkeypatch):
    """MUTATION: have load_average return None on Windows again (the W0 degrade): the hub is then never busy and draws
    pictures flat out while it is recording a live print."""
    monkeypatch.delattr(os, "getloadavg", raising=False)
    monkeypatch.setattr(hostos, "_use_jobs", lambda: True)
    state = {"v": (0, 0, 0)}

    class Api:
        def system_times(self):
            return state["v"]
    monkeypatch.setattr(hostos, "_jobs_api", lambda: Api())
    monkeypatch.setattr(hostos, "_cpu_load", None)
    state["v"] = (10, 1000, 1000)                         # nearly all busy since boot
    load = hostos.load_average()
    assert load is not None and load > (os.cpu_count() or 1) * 0.9
    assert hostos.machine_is_busy(0.75) is True


def test_where_the_counters_cannot_be_read_the_machine_is_not_busy(monkeypatch):
    monkeypatch.delattr(os, "getloadavg", raising=False)
    monkeypatch.setattr(hostos, "_use_jobs", lambda: True)
    monkeypatch.setattr(hostos, "_cpu_load", None)

    def boom():
        raise OSError("no counters")
    monkeypatch.setattr(hostos, "_jobs_api", boom)
    assert hostos.load_average() is None and hostos.machine_is_busy(0.75) is False


def test_priority_is_set_through_the_windows_call_where_there_is_no_nice(monkeypatch):
    seen = []

    class Api:
        def set_own_priority(self, cls):
            seen.append(cls)
    monkeypatch.delattr(os, "nice", raising=False)
    monkeypatch.setattr(hostos, "platform_name", lambda: "win32")
    monkeypatch.setattr(hostos, "_jobs_api", lambda: Api())
    hostos.lower_own_priority(15)
    hostos.lower_own_priority(19)
    assert seen == [hostos.BELOW_NORMAL_PRIORITY_CLASS, hostos.IDLE_PRIORITY_CLASS]


# ============================================================ the event loop is never made to sleep (review round 1)
async def test_a_busy_file_met_on_the_event_loop_is_refused_at_once_without_sleeping(monkeypatch):
    """MUTATION: delete the `_on_event_loop()` test in `_retry`. On Windows a locked preview then freezes the whole aiohttp
    hub for up to 1.6 s per file, and `rmtree` for 1.6 s per locked file in the tree."""
    monkeypatch.setattr(hostos.time, "sleep", lambda s: pytest.fail("slept on the event loop's thread"))
    tries = []

    def op():
        tries.append(1)
        raise PermissionError(13, "in use")
    with pytest.raises(hostos.FileBusy):
        hostos._retry(op, path="Benchy.3mf", what="replaced")
    assert len(tries) == 1                                         # one attempt, as before W2


async def test_the_same_call_on_a_thread_still_waits_and_succeeds(monkeypatch):
    """MUTATION: refuse to wait everywhere (or treat every thread as the loop's). The Windows retry is then worth nothing."""
    slept = []
    monkeypatch.setattr(hostos.time, "sleep", slept.append)
    tries = []

    def op():
        tries.append(1)
        if len(tries) < 3:
            raise PermissionError(13, "in use")
        return "done"
    got = await asyncio.to_thread(hostos._retry, op, path="p", what="replaced")
    assert got == "done" and len(tries) == 3 and len(slept) == 2


async def test_unlink_and_rmtree_on_the_loop_do_not_sleep_but_on_a_thread_they_retry(monkeypatch, tmp_path):
    monkeypatch.setattr(hostos, "platform_name", lambda: "win32")
    monkeypatch.setattr(hostos.time, "sleep", lambda s: pytest.fail("slept on the loop"))
    f = tmp_path / "a"
    f.write_text("x")
    calls = []
    real = os.unlink

    def busy_twice(p, *a, **k):
        calls.append(1)
        if len(calls) <= 2:
            raise PermissionError(13, "in use", str(p))
        return real(p, *a, **k)
    monkeypatch.setattr(os, "unlink", busy_twice)
    with pytest.raises(hostos.FileBusy):
        hostos.unlink(f)                                           # on the loop: the first refusal is final
    assert len(calls) == 1 and f.exists()
    monkeypatch.setattr(hostos.time, "sleep", lambda s: None)
    await asyncio.to_thread(hostos.unlink, f)                      # off the loop: waits through the next refusal
    assert not f.exists()


def test_no_async_function_calls_a_waiting_file_call_directly():
    """MUTATION: put a bare `hostos.unlink(...)` (or rmtree, move, replace, rename) back inside an `async def`. Even with
    the loop guard it would lose the Windows wait; the caller should hand it to `asyncio.to_thread`."""
    import ast
    bad = []
    for p in PKG.rglob("*.py"):
        if p.name == "hostos.py":
            continue
        for fn in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            if isinstance(fn, ast.AsyncFunctionDef):
                for n in ast.walk(fn):
                    if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name)
                            and n.func.value.id == "hostos" and n.func.attr in ("unlink", "rmtree", "move", "replace", "rename")):
                        bad.append(f"{p.relative_to(PKG)}:{n.lineno} in {fn.name}")
    assert not bad, bad


# ===================================================================== 4. files: open files, read-only files (on a Mac)
@pytest.fixture
def like_windows(monkeypatch):
    """Windows' two file rules, imposed on a Mac: a read-only file cannot be deleted, and a file 'in use' cannot be
    replaced. The retry waits are removed (the count of tries is what is bounded)."""
    monkeypatch.setattr(hostos, "platform_name", lambda: "win32")
    monkeypatch.setattr(hostos, "RETRY_DELAYS_S", (0.0,) * 6)
    monkeypatch.setattr(shutil, "_use_fd_functions", False, raising=False)
    if hasattr(shutil, "_rmtree_impl"):                          # Python 3.13+ picks its rmtree once, at import
        monkeypatch.setattr(shutil, "_rmtree_impl", shutil._rmtree_unsafe)
    real_unlink, real_replace = os.unlink, os.replace
    state = {"busy": set(), "tries": {}, "free_after": {}}

    def writable(p):
        return bool(os.stat(p).st_mode & stat.S_IWRITE)

    def unlink(p, *a, **k):
        if not writable(p):
            raise PermissionError(13, "Access is denied", str(p))
        return real_unlink(p, *a, **k)

    def replace(src, dst, *a, **k):
        key = str(dst)
        state["tries"][key] = state["tries"].get(key, 0) + 1
        if key in state["busy"] and state["tries"][key] <= state["free_after"].get(key, 10 ** 9):
            raise PermissionError(13, "The process cannot access the file because it is being used", key)
        if os.path.exists(dst) and not writable(dst):
            raise PermissionError(13, "Access is denied", key)
        return real_replace(src, dst, *a, **k)
    monkeypatch.setattr(os, "unlink", unlink)
    monkeypatch.setattr(os, "replace", replace)
    return state


def test_a_read_only_file_is_deleted_after_its_bit_is_cleared(like_windows, tmp_path):
    """MUTATION: delete the `_clear_readonly` call in `_retry`. A design revision is written 0444 on purpose, so every
    discarded design would stay on disk and the customer would be told it was gone."""
    f = tmp_path / "a.txt"
    f.write_text("x")
    f.chmod(0o444)
    with pytest.raises(PermissionError):
        f.unlink()                                                # the imposed rule is real: the plain call refuses
    hostos.unlink(f)
    assert not f.exists()
    hostos.unlink(f, missing_ok=True)                             # already gone is fine when asked
    with pytest.raises(FileNotFoundError):
        hostos.unlink(f)


def test_a_folder_of_read_only_files_is_removed_whole(like_windows, tmp_path):
    root = tmp_path / "design"
    (root / "revisions" / "r1").mkdir(parents=True)
    for n in ("revision.json", "model.step"):
        q = root / "revisions" / "r1" / n
        q.write_text("x")
        q.chmod(0o444)
    with pytest.raises(PermissionError):
        shutil.rmtree(root)                                       # the plain call leaves it half-deleted
    assert root.exists()
    hostos.rmtree(root)
    assert not root.exists()


def test_a_folder_that_cannot_be_removed_is_an_error_unless_the_caller_said_to_ignore_it(like_windows, tmp_path, monkeypatch):
    root = tmp_path / "d"
    root.mkdir()
    (root / "f").write_text("x")
    monkeypatch.setattr(os, "unlink", lambda *a, **k: (_ for _ in ()).throw(PermissionError(13, "in use", "f")))
    with pytest.raises(hostos.FileBusy):
        hostos.rmtree(root)
    hostos.rmtree(root, ignore_errors=True)                       # the caller asked: no exception
    assert (root / "f").exists()                                  # and nothing was claimed to be deleted


def test_a_replace_waits_for_an_open_file_and_then_succeeds(like_windows, tmp_path):
    """MUTATION: call os.replace directly. A virus scanner holding the old file for a moment would fail every save."""
    dst, src = tmp_path / "index.json", tmp_path / "index.json.tmp"
    dst.write_text("old")
    src.write_text("new")
    like_windows["busy"].add(str(dst))
    like_windows["free_after"][str(dst)] = 3                      # open for the first three tries
    hostos.replace(src, dst)
    assert dst.read_text() == "new" and not src.exists() and like_windows["tries"][str(dst)] == 4


def test_a_replace_onto_a_read_only_file_clears_the_bit_and_goes_through(like_windows, tmp_path):
    dst, src = tmp_path / "a.stl", tmp_path / "a.part"
    dst.write_text("old")
    dst.chmod(0o444)
    src.write_text("new")
    hostos.replace(src, dst)
    assert dst.read_text() == "new"


def test_a_file_that_stays_open_ends_in_words_with_nothing_lost_and_the_wait_is_bounded(like_windows, tmp_path):
    """MUTATION: retry for ever, or swallow the error and drop the new content."""
    dst, src = tmp_path / "Benchy.3mf", tmp_path / "part"
    dst.write_text("old")
    src.write_text("new")
    like_windows["busy"].add(str(dst))
    with pytest.raises(hostos.FileBusy) as ei:
        hostos.replace(src, dst)
    assert like_windows["tries"][str(dst)] == 1 + len(hostos.RETRY_DELAYS_S)
    assert "Benchy.3mf" in ei.value.strerror and "another program" in ei.value.strerror
    assert dst.read_text() == "old" and src.read_text() == "new"  # the original is untouched and the new copy is not lost


def test_a_save_over_a_file_that_stays_open_refuses_in_plain_words_and_leaves_the_original(like_windows, tmp_path):
    """The customer's save: `commit_over`. It must say what is wrong and what to do, and change nothing."""
    dst, part = tmp_path / "Dragon.3mf", tmp_path / ".pp-incoming-1.part"
    dst.write_text("old")
    part.write_text("new")
    like_windows["busy"].add(str(dst))
    with pytest.raises(safe_files.PlaceError) as ei:
        safe_files.commit_over(part, dst)
    msg = f"{ei.value.reason} {ei.value.fix}"
    assert "Dragon.3mf" in msg and "another program" in msg and "Close" in msg
    assert dst.read_text() == "old"


def test_a_save_that_hits_a_brief_lock_just_works(like_windows, tmp_path):
    dst, part = tmp_path / "Dragon.3mf", tmp_path / ".pp-incoming-2.part"
    dst.write_text("old")
    part.write_text("new")
    like_windows["busy"].add(str(dst))
    like_windows["free_after"][str(dst)] = 2
    safe_files.commit_over(part, dst)
    assert dst.read_text() == "new"


def test_moving_a_file_out_never_leaves_two_copies_or_none(like_windows, tmp_path, monkeypatch):
    """The Trash/holding move across drives is copy-then-delete. If the original cannot be deleted (open), the copy is
    removed again: one file where the customer started, not two. MUTATION: skip the cleanup."""
    src, dst = tmp_path / "a" / "m.stl", tmp_path / "b" / "m.stl"
    src.parent.mkdir()
    dst.parent.mkdir()
    src.write_text("model")
    real_rename = os.rename

    def cross_drive(a, b):
        raise OSError(18, "Invalid cross-device link")
    monkeypatch.setattr(os, "rename", cross_drive)
    like_windows_unlink = os.unlink

    def locked(p, *a, **k):
        if Path(p) == src:
            raise PermissionError(13, "in use", str(p))
        return like_windows_unlink(p, *a, **k)
    monkeypatch.setattr(os, "unlink", locked)
    with pytest.raises(hostos.FileBusy):
        hostos.move(src, dst)
    assert src.read_text() == "model" and not dst.exists()
    monkeypatch.setattr(os, "unlink", like_windows_unlink)
    hostos.move(src, dst)                                         # and when it can be deleted, it simply moves
    assert dst.read_text() == "model" and not src.exists()
    monkeypatch.setattr(os, "rename", real_rename)


def test_the_mac_file_calls_are_the_plain_calls(monkeypatch, tmp_path):
    """MUTATION: add a retry or a chmod on the Mac path. On a Mac a failure is a failure, at once."""
    monkeypatch.setattr(hostos, "platform_name", lambda: "darwin")
    calls = []
    monkeypatch.setattr(os, "replace", lambda a, b: calls.append(("replace", a, b)) or (_ for _ in ()).throw(PermissionError()))
    with pytest.raises(PermissionError) as ei:
        hostos.replace("a", "b")
    assert not isinstance(ei.value, hostos.FileBusy) and calls == [("replace", "a", "b")]
    monkeypatch.setattr(hostos.time, "sleep", lambda s: pytest.fail("waited on a Mac"))
    if not WINDOWS:                                               # (a real Windows cannot delete a read-only file at all)
        f = tmp_path / "ro"
        f.write_text("x")
        f.chmod(0o444)
        hostos.unlink(f)                                          # a Mac deletes a read-only file in a writable folder
        assert not f.exists()


# ===================================================== the callers use them (a source scan, so a revert is caught)
CALLERS = ["library", "folder", "safe_files", "recorder", "compactor", "gcode_preview", "model_preview", "fits_cache",
           "measured", "preview3mf", "print_picture", "print_queue", "print_files", "cad/store", "cad/service",
           "cad/kernel_pack", "cad/sandbox", "cad/mesh_sandbox"]


def test_the_places_that_replace_and_delete_customer_files_go_through_hostos():
    """MUTATION: put `os.replace(`, `shutil.rmtree(`, `os.rename(`, `os.remove(` or `shutil.move(` back in any of these.
    On Windows each of those fails on an open or read-only file, and `ignore_errors=True` hides it: the customer is told
    a design or recording is deleted and it is still on disk."""
    import re
    pat = re.compile(r"(?<![\w.])(os\.(replace|rename|remove|unlink)|shutil\.(rmtree|move))\(")
    hits = []
    for name in CALLERS:
        for i, line in enumerate((PKG / f"{name}.py").read_text(encoding="utf-8").splitlines(), 1):
            code = line.split("#")[0]
            if pat.search(code) and not line.strip().startswith(('"', "'", "`")):
                hits.append(f"{name}.py:{i}: {line.strip()}")
    assert not hits, "\n".join(hits)


# Every place that starts a program. Those under COVERED start it through hostos (a Job Object on Windows); the rest are
# listed WITH THE REASON they are not, so a new spawn site cannot appear unnoticed.
COVERED = {"compactor.py", "gcode_preview.py", "fits_cache.py", "measured.py", "fuse/apply.py", "cad/worker.py",
           "cad/sandbox.py", "cad/mesh_sandbox.py", "slicer/runner.py",
           # W6: the Claude CLI's sign-in and the gate's self-test, through hostos.spawn / hostos.run (claude_cli.py is below)
           "chat_gate.py", "llm/claude_login.py"}
NOT_COVERED = {
    "advertise.py": "asks the Mac for its name (scutil) and waits for the answer; no children",
    "credentials.py": "the Mac keychain tool, one short call (Windows uses Credential Manager through ctypes and starts nothing: W1)",
    "llm/providers/claude_cli.py": "the Claude CLI: `spawn` is `hostos.spawn` (a Job Object) on Windows, and the plain call it always made "
                                   "on a Mac, which is the one match here (W6)",
    "shutdown_incident.py": "mails an incident note with a helper; one short call that starts nothing of its own",
    "cad/kernel_pack.py": "short checks of the CAD environment: the install's start-up test of the kernel it is about to switch on, "
                          "and one question to a hand-made interpreter (waited for, killed on a timeout)",
    "__main__.py": "the UTF-8 relaunch of the hub itself, which waits for it",
    "timelapse.py": "ffmpeg turning a printer's AVI timelapse into an mp4 the phone can play: one child, waited for and killed "
                    "on ENCODE_TIMEOUT_S, at background priority (hostos.background_prefix); it starts nothing of its own",
    "layer_profile.py": "reads one kept job file layer by layer in the hub's own Python (`-m printerpilot_hub.layer_profile`), "
                        "waited for and killed on CHILD_TIMEOUT_S (hostos.kill_child); it lowers its own priority and starts "
                        "nothing of its own",
    "slicer/heavy_guard.py": "reads the Mac's free memory (memory_pressure, vm_stat, sysctl): short calls, each waited for with a "
                             "15 s timeout, that start nothing of their own",
}


# Short utility calls inside a covered file. On Windows `ps` is not used (the Job Object reports memory, winsandbox.py); the
# interpreter-prefix probe is a short question to the pack's own python that is waited for.
UTILITY_CALLS = {"cad/sandbox.py": 2}      # `ps` for memory (Mac), and the interpreter-prefix probe


def test_every_place_that_starts_a_program_is_either_covered_or_named_with_a_reason():
    """MUTATION: put `asyncio.create_subprocess_exec(` or `start_new_session=True` back in a covered file, or add a new one
    anywhere without naming it in NOT_COVERED: that child would be in no Job Object on Windows."""
    import re
    pat = re.compile(r"(?<![\w.])(subprocess\.(run|Popen|call|check_output|check_call)\(|asyncio\.create_subprocess_exec|"
                     r"os\.(spawn\w*|exec\w*|system|popen)\(|start_new_session)")
    found = {}
    for p in PKG.rglob("*.py"):
        rel = p.relative_to(PKG).as_posix()
        if rel == "hostos.py":
            continue
        for line in p.read_text(encoding="utf-8").splitlines():
            code = line.split("#")[0]
            if pat.search(code) and not line.strip().startswith(('"', "'", "`")):
                found.setdefault(rel, []).append(line.strip())
    uncovered = {k: v for k, v in found.items() if k not in NOT_COVERED and len(v) != UTILITY_CALLS.get(k, 0)}
    assert not uncovered, f"a program is started without hostos and with no reason given: {uncovered}"
    for k, n in UTILITY_CALLS.items():
        assert all("subprocess.run(" in ln for ln in found.get(k, [])), found.get(k)
    stale = [k for k in NOT_COVERED if k not in found]
    assert not stale, f"listed as starting a program but no longer does: {stale}"
    for f in COVERED:
        assert "hostos." in (PKG / f).read_text(encoding="utf-8"), f


# ====================================================================== 5. no named pipe: progress comes from stdout
from test_slicer_runner import env  # noqa: E402,F401  (the fake-OrcaSlicer fixture, which skips itself on Windows)


async def test_a_slice_without_a_named_pipe_still_reports_progress_from_stdout(env, monkeypatch):
    """Windows has no mkfifo. MUTATION: pass `--pipe` anyway, or stop reading stdout: the percentages never arrive and
    the customer watches a bar that does not move for the whole slice."""
    monkeypatch.setattr(hostos, "make_fifo", lambda path: False)
    monkeypatch.setenv("FAKE_ORCA_MODE", "stdout_progress")
    events = []
    r = await env.run(on_progress=events.append)
    assert r.ok
    assert not any("--pipe" in a for a in env.argv()[-1])
    from_stdout = [e.percent for e in events if e.source == "stdout" and e.percent is not None]
    assert from_stdout[:2] == [42.0, 87.0]
    assert not any(e.source == "pipe" for e in events)


# ================================================================================ REAL WINDOWS (proved by the CI run)
GRANDPARENT = textwrap.dedent('''
    import subprocess, sys, time
    kid = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    open(sys.argv[1], "w").write(str(kid.pid))
    open(sys.argv[2], "w").write(str(__import__("os").getpid()))
    time.sleep(120)
''')


def _alive(pid: int) -> bool:
    import ctypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = ctypes.c_void_p
    h = k.OpenProcess(0x1000, False, pid)              # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    try:
        code = ctypes.c_ulong()
        k.GetExitCodeProcess(ctypes.c_void_p(h), ctypes.byref(code))
        return code.value == 259                       # STILL_ACTIVE
    finally:
        k.CloseHandle(ctypes.c_void_p(h))


def _wait_for_pids(kid: Path, me: Path, secs: float = 20.0) -> tuple[int, int]:
    end = time.monotonic() + secs
    while time.monotonic() < end:
        if kid.exists() and me.exists() and kid.read_text().strip() and me.read_text().strip():
            return int(me.read_text()), int(kid.read_text())
        time.sleep(0.05)
    raise AssertionError("the runaway child never reported its pids")


def _wait_dead(*pids: int, secs: float = 10.0) -> list[int]:
    end = time.monotonic() + secs
    while time.monotonic() < end:
        living = [p for p in pids if _alive(p)]
        if not living:
            return []
        time.sleep(0.05)
    return [p for p in pids if _alive(p)]


@pytest.fixture
def runaway(tmp_path):
    script = tmp_path / "runaway.py"
    script.write_text(GRANDPARENT)
    kid, me = tmp_path / "kid.pid", tmp_path / "me.pid"
    return [sys.executable, str(script), str(kid), str(me)], kid, me


@windows_only
def test_killing_a_runaway_child_kills_the_grandchild_it_started_too(runaway):
    """THE W2 PROOF. MUTATION: kill the process only (`proc.kill()`): the pid of the grandchild is still alive."""
    argv, kid, me = runaway
    p = hostos.popen(argv)
    try:
        parent_pid, grandchild_pid = _wait_for_pids(kid, me)
        assert parent_pid == p.pid and _alive(parent_pid) and _alive(grandchild_pid)
        hostos.kill_process_tree(p.pid, hostos.SIGKILL, p)
        assert _wait_dead(parent_pid, grandchild_pid) == [], "a process of the killed tree survived"
    finally:
        hostos.kill_process_tree(p.pid, hostos.SIGKILL, p)
        p.wait(timeout=10)
        hostos.release(p)


@windows_only
def test_finishing_with_a_child_ends_what_it_left_running(runaway):
    """KILL_ON_JOB_CLOSE: `release` alone is enough. MUTATION: leave the job flag off and a helper outlives its Orca."""
    argv, kid, me = runaway
    p = hostos.popen(argv)
    parent_pid, grandchild_pid = _wait_for_pids(kid, me)
    p.kill()                                                    # the child is gone; its own child is not
    p.wait(timeout=10)
    assert _alive(grandchild_pid)
    hostos.release(p)
    assert _wait_dead(grandchild_pid) == []


@windows_only
def test_a_timeout_in_run_ends_the_tree(runaway):
    argv, kid, me = runaway
    with pytest.raises(subprocess.TimeoutExpired):
        hostos.run(argv, capture_output=True, timeout=3)
    parent_pid, grandchild_pid = int(me.read_text()), int(kid.read_text())
    assert _wait_dead(parent_pid, grandchild_pid) == []


@windows_only
async def test_the_slicers_own_kill_ends_the_whole_tree(runaway):
    """`runner._terminate` is what a timeout or a cancelled slice calls. MUTATION: kill_process_tree without the job."""
    from printerpilot_hub.slicer import runner
    argv, kid, me = runaway
    proc = await hostos.spawn(*argv, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                              stderr=asyncio.subprocess.PIPE)
    try:
        parent_pid, grandchild_pid = await asyncio.to_thread(_wait_for_pids, kid, me)
        await runner._terminate(proc, proc.pid)
        assert proc.returncode is not None
        assert await asyncio.to_thread(_wait_dead, parent_pid, grandchild_pid) == []
    finally:
        hostos.release(proc)


@windows_only
def test_a_background_child_runs_below_normal_priority():
    """A Windows child inherits its parent's class, so 'an ordinary child' is compared with THIS process's own class."""
    import ctypes
    k = ctypes.WinDLL("kernel32")
    k.GetCurrentProcess.restype = ctypes.c_void_p
    k.GetPriorityClass.argtypes = [ctypes.c_void_p]
    mine = k.GetPriorityClass(k.GetCurrentProcess())
    code = ("import ctypes; k=ctypes.WinDLL('kernel32'); k.GetCurrentProcess.restype=ctypes.c_void_p; "
            "k.GetPriorityClass.argtypes=[ctypes.c_void_p]; print(k.GetPriorityClass(k.GetCurrentProcess()))")
    r = hostos.run([sys.executable, "-c", code], capture_output=True, text=True, background=True, timeout=30)
    assert int(r.stdout.strip()) == hostos.BELOW_NORMAL_PRIORITY_CLASS
    r = hostos.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30)
    assert int(r.stdout.strip()) == mine                          # not lowered by `background`, only inherited


@windows_only
def test_a_preview_child_lowers_its_own_priority():
    code = ("from printerpilot_hub import hostos; import ctypes; hostos.lower_own_priority(15); k=ctypes.WinDLL('kernel32'); "
            "k.GetCurrentProcess.restype=ctypes.c_void_p; k.GetPriorityClass.argtypes=[ctypes.c_void_p]; "
            "print(k.GetPriorityClass(k.GetCurrentProcess()))")
    r = hostos.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60, cwd=str(HUB))
    assert int(r.stdout.strip()) == hostos.BELOW_NORMAL_PRIORITY_CLASS, r.stderr


@windows_only
def test_the_windows_load_signal_is_a_real_number():
    """MUTATION: return None (the W0 degrade) or a constant."""
    a = hostos.load_average()
    assert isinstance(a, float) and 0.0 <= a <= (os.cpu_count() or 1) + 0.01
    assert isinstance(hostos.machine_is_busy(0.75), bool)
    from printerpilot_hub import gcode_preview
    assert isinstance(gcode_preview.hub_is_busy(), bool)
    end = time.monotonic() + 3.0
    spin = 0
    while time.monotonic() < end:                               # burn the CPU for a moment: the signal must notice
        spin += 1
    time.sleep(1.1)
    b = hostos.load_average()
    assert b is not None and b >= a * 0.5


@windows_only
def test_a_real_read_only_file_and_a_real_read_only_folder_are_deleted(tmp_path):
    f = tmp_path / "a.txt"
    f.write_text("x")
    os.chmod(f, stat.S_IREAD)
    with pytest.raises(PermissionError):
        os.unlink(f)                                            # the plain call refuses: this is the Windows rule
    hostos.unlink(f)
    assert not f.exists()
    root = tmp_path / "design" / "revisions" / "r1"
    root.mkdir(parents=True)
    for n in ("revision.json", "model.step", "model.stl"):
        (root / n).write_text("x")
        os.chmod(root / n, stat.S_IREAD)
    hostos.rmtree(tmp_path / "design")
    assert not (tmp_path / "design").exists()


@windows_only
def test_replacing_a_file_another_handle_has_open_waits_then_succeeds_or_refuses(tmp_path):
    import threading
    dst, src = tmp_path / "index.json", tmp_path / "index.json.tmp"
    dst.write_text("old")
    src.write_text("new")
    held = open(dst, "rb")                                      # Python opens without delete-sharing: os.replace is refused
    with pytest.raises(PermissionError):
        os.replace(src, dst)
    threading.Timer(0.3, held.close).start()
    hostos.replace(src, dst)                                    # waits for the handle to be closed
    assert dst.read_text() == "new" and not src.exists()
    src.write_text("newer")
    held2 = open(dst, "rb")
    try:
        with pytest.raises(hostos.FileBusy) as ei:
            hostos.replace(src, dst)                            # open for longer than the wait: a refusal in words
        assert "another program" in ei.value.strerror
        assert dst.read_text() == "new" and src.read_text() == "newer"
    finally:
        held2.close()


@windows_only
def test_a_save_over_an_open_file_is_refused_in_words_and_changes_nothing(tmp_path):
    dst, part = tmp_path / "Dragon.3mf", tmp_path / ".pp-incoming-9.part"
    dst.write_text("old")
    part.write_text("new")
    held = open(dst, "rb")
    try:
        with pytest.raises(safe_files.PlaceError) as ei:
            safe_files.commit_over(part, dst)
        assert "Dragon.3mf" in ei.value.reason and "another program" in ei.value.fix
    finally:
        held.close()
    assert dst.read_text() == "old"


@windows_only
async def test_a_fit_is_computed_in_a_job_and_the_job_is_let_go(tmp_path, monkeypatch):
    """The fit runs in a child process (hostos.run). MUTATION: start it with plain subprocess.run: it is then in no job."""
    from printerpilot_hub import fits_cache, measured
    from printerpilot_hub.adapt import copies as C
    from printerpilot_hub.adapt import fits as F
    from adapt_helpers import make_3mf
    adopted = []
    real = hostos._adopt
    monkeypatch.setattr(hostos, "_adopt", lambda proc: (adopted.append(proc.pid), real(proc))[1])
    fits_cache._mem.clear()
    p = make_3mf(tmp_path / "m.3mf")
    targets = [F.Target("sv08", "SV08 Max", C.bed_from_size(350, 350, "the SV08 Max"))]
    got = fits_cache.answer(p, targets, child=True)
    assert got == F.answer(p, targets)
    assert adopted, "the fit child was not put in a Job Object"
    assert not hostos._jobs, "a finished child's job was not released"


@windows_only
async def test_a_preview_is_drawn_by_a_child_in_a_job(tmp_path, monkeypatch):
    """A G-code preview end to end on Windows: the drawer is a child process, the picture comes back."""
    from printerpilot_hub import gcode_preview as gp
    from test_gcode_first_class import square_layers
    adopted = []
    real = hostos._adopt
    monkeypatch.setattr(hostos, "_adopt", lambda proc: (adopted.append(proc.pid), real(proc))[1])
    g = tmp_path / "a.gcode"
    g.write_bytes(square_layers(5))
    svc = gp.PreviewService(tmp_path / "cache", budget_s=60)
    await svc.draw_keyed(g, "k1")
    out = tmp_path / "cache" / "k1.png"
    assert out.is_file() and out.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    assert adopted and not hostos._jobs
