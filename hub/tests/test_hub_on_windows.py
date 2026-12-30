"""Slice W0 of the hub on Windows: it installs, imports and starts, and the Mac hub is unchanged.

Windows cannot be run from a Mac, so most of this drives the Windows BRANCH of the code with the operating system's own
answers faked (``sys.platform``, the environment, a missing ``os.nice``). That proves the logic, not Windows. The
``hub`` job in .github/workflows/desktop-windows.yml runs the same suite on a real ``windows-latest`` machine, and the
tests marked ``WINDOWS`` below only run there.
"""
from __future__ import annotations

import ast
import asyncio
import importlib.util
import os
import re
import signal
import socket
import sys
import threading
import types
from pathlib import Path, PureWindowsPath

import pytest

from printerpilot_hub import hostos, paths

HUB = Path(__file__).resolve().parents[1]
PKG = HUB / "printerpilot_hub"
WINDOWS = sys.platform == "win32"


def _load_copy(name: str, relpath: str):
    """A private copy of a module, loaded fresh so patching ``sys.platform`` or ``signal`` affects its import-time code."""
    spec = importlib.util.spec_from_file_location(f"printerpilot_hub.{name}_copy", PKG / relpath,
                                                  submodule_search_locations=None)
    mod = importlib.util.module_from_spec(spec)
    mod.__package__ = "printerpilot_hub"
    spec.loader.exec_module(mod)
    return mod


# ============================================================================================== 1. requirements
def test_every_pyobjc_pin_is_mac_only():
    """MUTATION: remove the marker from any one pyobjc line. Without it `pip install -r requirements.txt` has no
    Windows wheel to find and the whole hub fails to install."""
    lines = [ln for ln in (HUB / "requirements.txt").read_text(encoding="utf-8").splitlines()
             if ln.strip().startswith("pyobjc")]
    assert len(lines) == 6
    for ln in lines:
        assert re.search(r';\s*sys_platform\s*==\s*"darwin"\s*$', ln), ln


def test_nothing_else_is_darwin_only():
    """The marker is for PyObjC alone: the Windows hub still needs every other pin."""
    for ln in (HUB / "requirements.txt").read_text(encoding="utf-8").splitlines():
        if ln.strip() and not ln.startswith("#") and not ln.startswith("pyobjc"):
            if ln.startswith("tzdata"):                                  # Windows has no time-zone database of its own
                assert 'sys_platform == "win32"' in ln, ln
            else:
                assert "sys_platform" not in ln, ln


def test_numpy_is_a_declared_requirement_because_the_hub_draws_with_it():
    """MUTATION: drop the numpy pin. model_preview, thumbnails and plate_layout import it, so a hub installed from
    requirements.txt (a customer's, and the Windows runner's) could not draw an STL, crop a thumbnail or lay out copies.
    It was installed only in a developer's venv, which is why nothing noticed."""
    users = [p.name for p in PKG.rglob("*.py") if p.name not in SANDBOX_CHILDREN and "cad" not in p.parts
             and re.search(r"^\s*import numpy", p.read_text(encoding="utf-8"), re.M)]
    assert users, "nothing in the hub imports numpy any more: this test and the pin can go"
    lines = (HUB / "requirements.txt").read_text(encoding="utf-8").splitlines()
    assert any(re.match(r"numpy==\S+\s*$", ln) for ln in lines), f"{users} import numpy but requirements.txt does not pin it"


def test_windows_gets_a_time_zone_database():
    """MUTATION: drop the tzdata line. zoneinfo then cannot find Europe/London on Windows (claude_cli reads reset
    times that name a zone), and test_llm_claude_cli fails to even import."""
    lines = (HUB / "requirements.txt").read_text(encoding="utf-8").splitlines()
    assert any(re.match(r'tzdata==\S+\s*;\s*sys_platform\s*==\s*"win32"\s*$', ln) for ln in lines)


def test_the_mac_installer_carries_the_markers_through():
    """build_app.sh feeds requirements.txt to `uv pip install` line by line (grep -v). It must not strip a marker."""
    sh = (HUB / "installer" / "build_app.sh").read_text(encoding="utf-8")
    m = re.search(r"grep -v -i -E '([^']+)' \"\$HUB/requirements.txt\"", sh)
    assert m, "build_app.sh no longer filters requirements.txt this way: re-check how the pins reach the bundle"
    keep = lambda ln: not re.search(m.group(1), ln, re.I)
    marked = [ln for ln in (HUB / "requirements.txt").read_text(encoding="utf-8").splitlines()
              if keep(ln) and ln.startswith("pyobjc")]
    assert len(marked) == 6 and all('sys_platform == "darwin"' in ln for ln in marked)


# ====================================================================================== 2. nothing POSIX-only at the top
POSIX_ONLY = {"fcntl", "pwd", "grp", "resource", "termios", "pty", "tty", "syslog"}
WINDOWS_ONLY = {"msvcrt", "winreg", "_winapi", "winsound"}
# The CAD child programs run inside the sandbox. Slice W7 gave them a Windows form: `resource` is imported inside a try (so it is not a
# top-level import) and is None there, because the Job Object around them applies the limits. They are still exempt from the check on
# POSIX-only CALLS below (`signal.SIGXFSZ` is guarded by hasattr).
SANDBOX_CHILDREN = {"sandbox_child.py", "model_child.py", "mesh_child.py", "step_child.py"}


def _top_level_imports(path: Path) -> set[str]:
    out: set[str] = set()
    for node in ast.parse(path.read_text(encoding="utf-8")).body:        # direct children only: a guarded import is fine
        if isinstance(node, ast.Import):
            out |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            out.add(node.module.split(".")[0])
    return out


def test_no_hub_module_imports_a_posix_only_or_windows_only_module_at_the_top():
    """MUTATION: put `import fcntl` back at the top of ownership.py. On Windows that is ImportError, so the hub does
    not even import. `msvcrt` and friends at the top would break the Mac the same way."""
    bad = {}
    for p in PKG.rglob("*.py"):
        hit = _top_level_imports(p) & (POSIX_ONLY | WINDOWS_ONLY)
        if hit:
            bad[str(p.relative_to(HUB))] = sorted(hit)
    assert not bad, bad


def test_no_test_module_imports_a_posix_only_module_at_the_top():
    """Same for the suite itself, so it COLLECTS on Windows (conftest.py imports live_data_guard first of all)."""
    bad = {p.name: sorted(_top_level_imports(p) & (POSIX_ONLY | WINDOWS_ONLY)) for p in Path(__file__).parent.glob("*.py")
           if _top_level_imports(p) & (POSIX_ONLY | WINDOWS_ONLY)}
    assert not bad, bad


def test_the_posix_only_calls_live_in_hostos_and_nowhere_else():
    """MUTATION: call os.nice / os.getloadavg / os.killpg / os.mkfifo / signal.SIGKILL directly again. On Windows each is
    AttributeError, not OSError, so the `except OSError` beside it never fires and a preview or a slice dies."""
    pat = re.compile(r"\b(os\.(nice|getloadavg|killpg|mkfifo|getpgid|setsid|fork)|signal\.SIGKILL)\b")
    hits = []
    for p in PKG.rglob("*.py"):
        if p.name == "hostos.py" or p.name in SANDBOX_CHILDREN:
            continue
        for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if pat.search(line.split("#")[0]) and not line.strip().startswith(("#", '"""', "'")):
                hits.append(f"{p.relative_to(HUB)}:{i}: {line.strip()}")
    assert not hits, "\n".join(hits)


# ================================================================================================= 3. the file lock
def test_a_held_lock_refuses_a_second_taker_and_frees_on_unlock(tmp_path):
    from printerpilot_hub import filelock
    p = tmp_path / "x.lock"
    with open(p, "a") as a, open(p, "a") as b:
        assert filelock.try_lock(a) is True
        assert filelock.try_lock(b) is False
        filelock.unlock(a)
        assert filelock.try_lock(b) is True
        filelock.unlock(b)


def test_a_lock_dies_with_its_file_handle(tmp_path):
    """A crashed hub must never leave a lock behind: closing the handle is enough."""
    from printerpilot_hub import filelock
    p = tmp_path / "x.lock"
    fd = os.open(p, os.O_RDWR | os.O_CREAT)
    assert filelock.try_lock(fd)
    with open(p, "a") as other:
        assert filelock.try_lock(other) is False
    os.close(fd)
    with open(p, "a") as other:
        assert filelock.try_lock(other) is True


def test_a_blocking_lock_waits_for_the_holder(tmp_path):
    from printerpilot_hub import filelock
    p = tmp_path / "x.lock"
    got = threading.Event()
    with open(p, "a") as holder:
        filelock.lock(holder)

        def waiter():
            with open(p, "a") as w:
                filelock.lock(w)
                got.set()
                filelock.unlock(w)
        t = threading.Thread(target=waiter, daemon=True)
        t.start()
        assert not got.wait(0.4), "the second taker got in while the first still held the lock"
        filelock.unlock(holder)
        assert got.wait(5), "the second taker never got in after the first let go"
        t.join(5)


def test_the_owner_store_lock_and_the_design_store_lock_use_the_shim():
    """MUTATION: call fcntl.flock directly again in either file."""
    for rel in ("ownership.py", "cad/store.py"):
        src = (PKG / rel).read_text(encoding="utf-8")
        assert "filelock." in src and "fcntl" not in src, rel


def test_the_windows_branch_locks_one_byte_far_past_the_end_and_never_waits_on_the_kernel(tmp_path, monkeypatch):
    """Driven with a stand-in `msvcrt` (there is no real one on a Mac): the Windows branch must (a) import it only
    inside the branch, (b) lock ONE byte beyond the data the lock file carries (cad/store.py writes its pid into it),
    (c) put the file position back, (d) report a refused lock as False, and (e) unlock the same byte."""
    calls: list[tuple] = []
    state = {"held": False}

    def locking(fd, mode, nbytes):
        calls.append((mode, nbytes, os.lseek(fd, 0, os.SEEK_CUR)))
        if mode == 2:                                    # LK_NBLCK
            if state["held"]:
                raise OSError(36, "Resource deadlock avoided")
            state["held"] = True
        elif mode == 0:                                  # LK_UNLCK
            state["held"] = False

    fake = types.SimpleNamespace(LK_UNLCK=0, LK_LOCK=1, LK_NBLCK=2, locking=locking)
    monkeypatch.setitem(sys.modules, "msvcrt", fake)
    monkeypatch.setattr(sys, "platform", "win32")
    fl = _load_copy("filelock", "filelock.py")
    fd = os.open(tmp_path / "w.lock", os.O_RDWR | os.O_CREAT)
    try:
        os.write(fd, b'{"pid": 1}')
        pos = os.lseek(fd, 0, os.SEEK_CUR)
        assert fl.try_lock(fd) is True
        assert os.lseek(fd, 0, os.SEEK_CUR) == pos, "the file position must be put back"
        assert fl.try_lock(fd) is False                  # already held
        fl.unlock(fd)
        assert state["held"] is False
    finally:
        os.close(fd)
    assert all(c[1] == 1 for c in calls), calls
    assert all(c[2] >= 1_000_000 for c in calls), "the locked byte must lie past any data in the lock file"
    assert [c[0] for c in calls] == [2, 2, 0]


# ================================================================================================== 4. stop signals
async def test_where_the_loop_has_signal_handlers_they_are_used():
    from printerpilot_hub import hub
    registered = []

    class Loop:
        def add_signal_handler(self, sig, cb):
            registered.append(sig)

    stop = asyncio.Event()
    hub.install_stop_handlers(Loop(), stop)
    assert registered == [signal.SIGINT, signal.SIGTERM]


async def test_on_windows_the_stop_signal_is_set_through_the_loop_from_the_signal_context(monkeypatch):
    """The Windows loop raises NotImplementedError for add_signal_handler. The fallback is signal.signal for SIGINT and
    SIGBREAK, and its handler runs OUTSIDE the loop (another thread, or between bytecodes), so it must go through
    call_soon_threadsafe. MUTATION: call stop.set() directly in the handler and the wait below never wakes."""
    from printerpilot_hub import hub
    monkeypatch.setattr(signal, "SIGBREAK", 21, raising=False)
    handlers = {}
    monkeypatch.setattr(signal, "signal", lambda s, h: handlers.__setitem__(s, h))
    handed_over = []

    class NoSignals:
        def add_signal_handler(self, *a):
            raise NotImplementedError

        def call_soon_threadsafe(self, fn, *args):
            handed_over.append(fn)

    stop = asyncio.Event()
    hub.install_stop_handlers(NoSignals(), stop)
    assert set(handlers) == {signal.SIGINT, 21}
    for sig in (signal.SIGINT, 21):
        handlers[sig](sig, None)
    assert not stop.is_set(), "the handler touched the Event itself instead of handing it to the loop"
    assert handed_over == [stop.set, stop.set]
    handed_over[0]()                                     # the loop runs what it was handed
    assert stop.is_set()


# ======================================================================================================= 5. paths
LOCAL = "C:\\Users\\Zoë\\AppData\\Local"


@pytest.fixture
def as_windows(monkeypatch):
    """The Windows answers, driven from any machine: the platform, the environment and the system's Documents folder."""
    for v in ("PRINTERPILOT_DATA_DIR", "PRINTERPILOT_CONFIG_DIR", "PRINTERPILOT_FOLDER_DIR", "HOME", "USERPROFILE"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setattr(hostos, "platform_name", lambda: "win32")
    monkeypatch.setenv("LOCALAPPDATA", LOCAL)
    monkeypatch.setenv("USERPROFILE", "C:\\Users\\Zoë")
    monkeypatch.setattr(hostos, "known_documents_folder", lambda: Path("C:\\Users\\Zoë\\Documents"))


def parts(p: Path) -> tuple[str, ...]:
    """A path's components as Windows reads them, so the test says the same thing whichever machine runs it."""
    return PureWindowsPath(str(p)).parts


def test_windows_config_and_data_live_under_local_appdata(as_windows):
    """The desktop app looks here (desktop/src-tauri/src/hubpaths.rs): a hub anywhere else is a hub it cannot pair with.
    MUTATION: use ~/.config/printerpilot on Windows."""
    assert parts(paths.config_dir()) == ("C:\\", "Users", "Zoë", "AppData", "Local", "PrinterPilot", "config")
    assert parts(paths.data_dir()) == ("C:\\", "Users", "Zoë", "AppData", "Local", "PrinterPilot", "data")
    assert parts(paths.tokens_path())[-3:] == ("PrinterPilot", "config", "tokens.json")


def test_an_empty_local_appdata_falls_back_to_the_profile_as_hubpaths_rs_does(as_windows, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", "")
    assert parts(paths.config_dir()) == ("C:\\", "Users", "Zoë", "AppData", "Local", "PrinterPilot", "config")
    monkeypatch.delenv("LOCALAPPDATA")
    assert parts(paths.config_dir()) == ("C:\\", "Users", "Zoë", "AppData", "Local", "PrinterPilot", "config")


def test_home_is_read_in_the_order_hubpaths_rs_reads_it(as_windows, monkeypatch):
    """HOME first, then USERPROFILE; an empty one is no value (hubpaths.rs `home_dir`)."""
    monkeypatch.delenv("LOCALAPPDATA")
    monkeypatch.setenv("HOME", "C:\\msys\\home\\zoe")
    assert parts(paths.config_dir())[:4] == ("C:\\", "msys", "home", "zoe")
    monkeypatch.setenv("HOME", "")
    assert parts(paths.config_dir())[:3] == ("C:\\", "Users", "Zoë")


def test_the_customer_folder_is_the_real_documents_folder_even_when_onedrive_moved_it(as_windows, monkeypatch):
    monkeypatch.setattr(hostos, "known_documents_folder", lambda: Path("C:\\Users\\Zoë\\OneDrive - Smith Family\\Documents"))
    assert parts(paths.printerpilot_folder()) == ("C:\\", "Users", "Zoë", "OneDrive - Smith Family", "Documents",
                                                  "PrinterPilot")
    assert "OneDrive" in str(paths.printerpilot_folder())


def test_the_customer_folder_falls_back_to_home_documents_when_windows_cannot_say(as_windows, monkeypatch):
    monkeypatch.setattr(hostos, "known_documents_folder", lambda: None)
    assert parts(paths.printerpilot_folder()) == ("C:\\", "Users", "Zoë", "Documents", "PrinterPilot")


def test_a_non_ascii_user_name_survives_every_location(as_windows):
    for p in (paths.config_dir(), paths.data_dir(), paths.printerpilot_folder(), paths.relay_identity_path()):
        assert "Zoë" in str(p), p
        assert str(p).encode("utf-8").decode("utf-8") == str(p)


def test_the_environment_overrides_still_win_on_windows(as_windows, monkeypatch, tmp_path):
    monkeypatch.setenv("PRINTERPILOT_CONFIG_DIR", str(tmp_path / "c"))
    monkeypatch.setenv("PRINTERPILOT_DATA_DIR", str(tmp_path / "d"))
    monkeypatch.setenv("PRINTERPILOT_FOLDER_DIR", str(tmp_path / "f"))
    assert paths.config_dir() == tmp_path / "c" and paths.data_dir() == tmp_path / "d"
    assert paths.printerpilot_folder() == tmp_path / "f"


def test_an_override_never_asks_windows_where_documents_is(as_windows, monkeypatch, tmp_path):
    monkeypatch.setenv("PRINTERPILOT_FOLDER_DIR", str(tmp_path / "f"))
    monkeypatch.setattr(hostos, "known_documents_folder", lambda: pytest.fail("asked the system for Documents"))
    paths.printerpilot_folder()


def test_mac_and_linux_defaults_are_exactly_what_they_were(monkeypatch, tmp_path):
    """MUTATION: change a Mac default. An existing Mac hub's data would silently stop being found."""
    for v in ("PRINTERPILOT_DATA_DIR", "PRINTERPILOT_CONFIG_DIR", "PRINTERPILOT_FOLDER_DIR", "PRINTERPILOT_TRASH_DIR",
              "PRINTERPILOT_CLAUDE_DIR"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))                     # what `~` means on Windows
    for plat in ("darwin", "linux"):
        monkeypatch.setattr(hostos, "platform_name", lambda plat=plat: plat)
        assert paths.config_dir() == tmp_path / ".config" / "printerpilot"
        assert paths.data_dir() == tmp_path / ".local" / "share" / "printerpilot"
        assert paths.printerpilot_folder() == tmp_path / "Documents" / "PrinterPilot"
        assert paths.trash_dir() == tmp_path / ".Trash"
        assert paths.claude_dir() == tmp_path / ".claude"


def test_the_desktop_app_and_the_hub_agree_on_where_the_config_is():
    """The same rule is written in desktop/src-tauri/src/hubpaths.rs (and pinned by its own tests). If either side
    moves, this fails and names the other."""
    rs = (HUB.parent / "desktop" / "src-tauri" / "src" / "hubpaths.rs").read_text(encoding="utf-8")
    assert 'local_appdata(get, home).map(|p| p.join("PrinterPilot").join("config"))' in rs
    assert 'join("AppData").join("Local")' in rs
    assert 'for k in ["HOME", "USERPROFILE"]' in rs
    assert 'if !v.is_empty()' in rs                                      # an empty LOCALAPPDATA is ignored there too


@pytest.mark.skipif(not WINDOWS, reason="asks the real Windows shell where Documents is; there is none to ask on a Mac")
def test_real_windows_names_a_documents_folder_that_exists():
    docs = hostos.known_documents_folder()
    assert docs is not None and docs.is_dir(), docs


def test_asking_for_the_known_folder_off_windows_is_a_plain_none(monkeypatch):
    monkeypatch.setattr(hostos, "platform_name", lambda: "darwin")
    assert hostos.known_documents_folder() is None


# ================================================================================ 6. degrade, not AttributeError
def test_priority_is_lowered_where_the_os_can_and_skipped_where_it_cannot(monkeypatch):
    seen = []
    monkeypatch.setattr(os, "nice", lambda n: seen.append(n), raising=False)
    hostos.lower_own_priority(15)
    assert seen == [15]
    monkeypatch.delattr(os, "nice", raising=False)
    hostos.lower_own_priority(15)                                        # must not raise AttributeError


def test_the_machine_is_never_busy_where_there_is_no_load_average(monkeypatch):
    monkeypatch.setattr(os, "getloadavg", lambda: (999.0, 0, 0), raising=False)
    assert hostos.machine_is_busy(0.75) is True
    monkeypatch.setattr(os, "getloadavg", lambda: (0.0, 0, 0), raising=False)
    assert hostos.machine_is_busy(0.75) is False
    monkeypatch.delattr(os, "getloadavg", raising=False)
    assert hostos.machine_is_busy(0.75) is False


def test_the_prewarm_busy_check_uses_it(monkeypatch):
    from printerpilot_hub import gcode_preview
    monkeypatch.delattr(os, "getloadavg", raising=False)
    assert gcode_preview.hub_is_busy() is False


@pytest.mark.parametrize("module", ["gcode_preview", "model_preview"])
def test_a_preview_child_without_os_nice_still_runs(module, monkeypatch, tmp_path, capsys):
    """MUTATION: call os.nice(15) directly. Every preview child on Windows dies on its first line."""
    import importlib
    monkeypatch.delattr(os, "nice", raising=False)
    mod = importlib.import_module(f"printerpilot_hub.{module}")
    rc = mod._main([module, str(tmp_path / "does-not-exist.gcode"), str(tmp_path / "out.png")])
    assert rc == 1                                                       # "could not draw", with a reason; not a crash
    assert capsys.readouterr().out.strip()


async def test_killing_a_slice_falls_back_to_the_one_process_where_there_are_no_process_groups(monkeypatch):
    """MUTATION: call os.killpg directly in the runner. On Windows that is AttributeError and the kill never happens."""
    from printerpilot_hub.slicer import runner
    monkeypatch.delattr(os, "killpg", raising=False)
    proc = await asyncio.create_subprocess_exec(sys.executable, "-c", "import time; time.sleep(60)")
    try:
        await runner._terminate(proc, proc.pid)
        assert proc.returncode is not None, "the child is still running"
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


@pytest.mark.skipif(WINDOWS, reason="POSIX process groups (killpg); on Windows the same kill is a Job Object, tested in "
                   "test_hub_windows_process_control.py")
def test_process_group_kill_is_used_where_it_exists(monkeypatch):
    seen = []
    monkeypatch.setattr(os, "killpg", lambda pid, sig: seen.append((pid, sig)), raising=False)

    class P:
        def kill(self):
            seen.append("killed the one")
    hostos.kill_process_tree(4242, hostos.SIGTERM, P())
    assert seen == [(4242, hostos.SIGTERM)]


def test_a_process_that_is_already_gone_is_not_an_error(monkeypatch):
    monkeypatch.delattr(os, "killpg", raising=False)

    class Gone:
        def kill(self):
            raise ProcessLookupError()
    hostos.kill_process_tree(1, hostos.SIGKILL, Gone())
    hostos.kill_process_tree(1, hostos.SIGKILL, None)


def test_sigkill_has_a_stand_in_where_the_signal_module_has_none(monkeypatch):
    monkeypatch.delattr(signal, "SIGKILL", raising=False)
    h = _load_copy("hostos", "hostos.py")
    assert h.SIGKILL == signal.SIGTERM


def test_a_named_pipe_is_made_where_the_os_has_them_and_skipped_where_not(tmp_path, monkeypatch):
    if hasattr(os, "mkfifo"):
        assert hostos.make_fifo(tmp_path / "p") is True and (tmp_path / "p").exists()
    monkeypatch.delattr(os, "mkfifo", raising=False)
    assert hostos.make_fifo(tmp_path / "q") is False and not (tmp_path / "q").exists()


def test_background_priority_prefix_is_empty_where_the_mac_tool_is_absent(monkeypatch):
    class Missing:
        def __init__(self, *_):
            pass

        def exists(self):
            return False
    monkeypatch.setattr(hostos, "Path", Missing)
    assert hostos.background_prefix() == []


from test_slicer_runner import env  # noqa: E402,F401  (the fake-OrcaSlicer fixture, which skips itself on Windows)


async def test_a_slice_without_named_pipes_still_works_and_asks_orca_for_no_pipe(env, monkeypatch):
    """MUTATION: pass `--pipe` (or create the fifo) unconditionally. Without os.mkfifo the slice would fail before it
    started, and with no fifo there is nothing for Orca to write to."""
    monkeypatch.delattr(os, "mkfifo", raising=False)
    r = await env.run()
    assert r.ok, r.error
    (argv,) = env.argv()
    assert "--pipe" not in argv


async def test_a_slice_with_named_pipes_still_passes_pipe_exactly_as_before(env):
    r = await env.run()
    assert r.ok
    (argv,) = env.argv()
    assert "--pipe" in argv


# ================================================================================================ 7. one hub per PC
def _listener() -> tuple[socket.socket, int]:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if os.name != "nt":
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("127.0.0.1", 0))
    s.listen(1)
    return s, s.getsockname()[1]


def test_a_taken_port_is_seen_and_a_free_one_is_not():
    from printerpilot_hub import hub
    s, port = _listener()
    try:
        assert hub.port_is_free("127.0.0.1", port) is False
    finally:
        s.close()
    assert hub.port_is_free("127.0.0.1", port) is True                  # closed again: not mistaken for a running hub


def test_a_hub_on_every_interface_sees_another_program_on_loopback():
    """A program holding 127.0.0.1:<port> makes the port taken for a hub on 0.0.0.0, because the desktop app on this
    computer would reach that program, not the hub (devd on 127.0.0.1:8096).
    MUTATION: check only the hub's own host in port_is_free -> on a Mac the wildcard bind succeeds, this fails."""
    from printerpilot_hub import hub
    s, port = _listener()                                   # another program on loopback only
    try:
        assert hub.port_is_free("0.0.0.0", port) is False
    finally:
        s.close()
    assert hub.port_is_free("0.0.0.0", port) is True


async def test_a_second_hub_says_so_in_one_sentence_before_it_touches_anything(monkeypatch):
    """MUTATION: drop the check. The second hub would reconnect every printer (a Bambu allows few connections) and then
    die with a traceback from the socket."""
    from printerpilot_hub import hub
    monkeypatch.setattr(hub, "build_context", lambda *a, **k: pytest.fail("a second hub started building itself"))
    s, port = _listener()
    try:
        with pytest.raises(hub.PortTaken) as e:
            await hub.serve("127.0.0.1", port)
    finally:
        s.close()
    msg = str(e.value)
    assert str(port) in msg and "already running" in msg and "\n" not in msg and "Traceback" not in msg
    assert msg.count(".") <= 3                                           # a sentence or three, not a dump


async def test_the_race_is_covered_too_when_the_port_is_taken_between_the_check_and_the_listen(monkeypatch):
    """The port is free when asked and gone when listened on. Same outcome, and the half-started hub is wound down."""
    from printerpilot_hub import hub
    from printerpilot_hub.credentials import MemoryStore
    real = hub.build_context
    monkeypatch.setattr(hub, "build_context", lambda *a, **k: real(MemoryStore()))
    monkeypatch.setattr(hub, "port_is_free", lambda h, p: True)
    monkeypatch.setattr(hub.advertise, "start", lambda *a, **k: pytest.fail("advertised a hub that never listened"))
    s, port = _listener()
    try:
        with pytest.raises(hub.PortTaken):
            await hub.serve("127.0.0.1", port)
    finally:
        s.close()


def test_the_run_command_prints_the_sentence_and_exits_non_zero(capsys):
    from printerpilot_hub.__main__ import main
    s, port = _listener()
    try:
        rc = main(["run", "--host", "127.0.0.1", "--port", str(port)])
    finally:
        s.close()
    err = capsys.readouterr().err
    assert rc != 0 and "already running" in err and "Traceback" not in err and err.count("\n") == 1


# ======================================================================================================== 8. UTF-8
def test_windows_without_utf8_mode_relaunches_with_it():
    cmd = hostos.utf8_relaunch_command(["run", "--port", "8095"], platform="win32", utf8_mode=0,
                                       executable="C:\\py\\python.exe", environ={})
    assert cmd == ["C:\\py\\python.exe", "-X", "utf8", "-m", "printerpilot_hub", "run", "--port", "8095"]


@pytest.mark.parametrize("plat,mode,env", [("win32", 1, {}), ("darwin", 0, {}), ("linux", 0, {}),
                                           ("win32", 0, {"PRINTERPILOT_NO_UTF8_RELAUNCH": "1"})])
def test_no_relaunch_when_not_needed(plat, mode, env):
    """In UTF-8 mode already (so the relaunched copy does not relaunch again), or on a Mac, or opted out."""
    assert hostos.utf8_relaunch_command(["run"], platform=plat, utf8_mode=mode, environ=env) is None


def test_the_entry_point_hands_over_to_the_utf8_copy_and_returns_its_exit_code(monkeypatch):
    """MUTATION: remove the relaunch call from main(). Windows would then read hub files in the legacy code page."""
    import subprocess
    from printerpilot_hub import __main__ as entry
    sent = []
    monkeypatch.setattr(sys, "argv", ["printerpilot_hub", "list"])
    monkeypatch.setattr(hostos, "utf8_relaunch_command", lambda argv, **k: ["python", "-X", "utf8", *argv])
    monkeypatch.setattr(subprocess, "call", lambda cmd: sent.append(cmd) or 7)
    monkeypatch.setattr("printerpilot_hub.manager.Manager", lambda *a, **k: pytest.fail("ran the command itself"))
    assert entry.main() == 7
    assert sent == [["python", "-X", "utf8", "list"]]


def test_a_driven_main_never_relaunches(monkeypatch, capsys):
    """Tests (and anything else that passes argv) run in-process."""
    from printerpilot_hub import __main__ as entry
    monkeypatch.setattr(hostos, "utf8_relaunch_command", lambda *a, **k: pytest.fail("relaunched"))
    assert entry.main(["crashes"]) == 0


@pytest.mark.skipif(not WINDOWS, reason="UTF-8 mode is only off by default on Windows")
def test_on_real_windows_the_hub_wants_the_relaunch_unless_utf8_mode_is_already_on():
    cmd = hostos.utf8_relaunch_command(["run"])
    assert (cmd is None) == bool(sys.flags.utf8_mode)


def test_no_route_hands_an_open_named_temporary_file_to_a_reader():
    """MUTATION: put NamedTemporaryFile back in the 3MF preview route. Windows refuses a second open of a temporary file
    that is still open, so every preview there answered 422 (found by the first real Windows run)."""
    hits = [str(p.relative_to(HUB)) for p in PKG.rglob("*.py") if "NamedTemporaryFile" in p.read_text(encoding="utf-8")]
    assert not hits, hits
