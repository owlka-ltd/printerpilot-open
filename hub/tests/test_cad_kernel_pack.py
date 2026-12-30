"""The kernel the installer bundles: how a customer's Mac gets a working design engine without anyone typing a command.

Nothing here touches the real ``cad-venv``: every test gets its own data dir (conftest) and a tiny fake bundle. What this
CANNOT show is the real 690 MB kernel; that was built and installed through this same code by hand (see
docs/KERNEL-PACK.md for the numbers).
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from printerpilot_hub.cad import interpreter as I
from printerpilot_hub.cad import kernel_pack as K
from printerpilot_hub.cad import schema
from printerpilot_hub.cad.worker import KernelUnavailable, ProcessKernel
from platform_marks import mac_layout_pack, posix_stand_in_program

PIN = schema.KERNEL_PIN
FORBIDDEN_IN_CUSTOMER_TEXT = ("pip", "terminal", "command line", "brew", "sudo", "PRINTERPILOT_", "/Users", "download")


def no_commands(text: str):
    low = text.lower()
    for w in FORBIDDEN_IN_CUSTOMER_TEXT:
        assert w.lower() not in low, f"customer text mentions {w!r}: {text!r}"


# ------------------------------------------------------------------------------------------------ a fake bundle
def sp_rel() -> str:
    """Where a stand-in pack keeps its packages: the Mac pack's lib/python3.11/site-packages, the Windows pack's Lib/site-packages."""
    return "Lib/site-packages" if K._windows() else "lib/python3.11/site-packages"


def make_pack_tree(root: Path, marker: str = "one") -> None:
    if K._windows():                                         # python-build-standalone on Windows: python.exe at the top. Never run.
        root.mkdir(parents=True)
        (root / "python.exe").write_bytes(b"MZ stand-in")
        (root / "python.exe").chmod(0o755)                   # (a Mac needs the bit for 'runnable'; every file on Windows has it)
    else:
        (root / "bin").mkdir(parents=True)
        py = root / "bin" / "python3"
        py.write_text("#!/bin/sh\necho OK\n")
        py.chmod(0o755)
        (root / "bin" / "python").symlink_to("python3")
    sp = root / sp_rel()
    (sp / f"build123d-{PIN}.dist-info").mkdir(parents=True)
    (sp / f"build123d-{PIN}.dist-info" / "METADATA").write_text("Name: build123d\n")
    (sp / "heavy.bin").write_bytes(os.urandom(200_000) + marker.encode())
    (sp / "small.py").write_text(f"X = '{marker}'\n")
    if not K._windows():
        (root / "lib" / "current").symlink_to("python3.11")             # a symlink to a DIRECTORY, as real Pythons have


def make_bundle(tmp: Path, marker: str = "one") -> Path:
    """A bundled kernel as the installer carries it: a tree with its file index written."""
    root = tmp / f"bundle-{marker}"
    make_pack_tree(root, marker)
    K.write_index(root)
    return root


@pytest.fixture(autouse=True)
def hub_env_has_no_kernel(monkeypatch):
    """A developer's hub venv may carry build123d; a customer's never does. These tests are about the customer's, so neither
    that nor a developer's PRINTERPILOT_CAD_PYTHON override may leak in."""
    monkeypatch.setattr(K, "hub_env_kernel_version", lambda: None)
    monkeypatch.delenv("PRINTERPILOT_CAD_PYTHON", raising=False)


@pytest.fixture(params=["native", "windows-layout"])
def layout(request, monkeypatch):
    """The install behaviour is the same on both packs, so the tests that ask for this run on both. On a Mac the second run lays the
    stand-in pack out the Windows way and asks the module what its Windows branch does (``K._windows`` patched; nothing is executed).
    On Windows 'native' IS the Windows layout, so the second run would repeat it and is skipped."""
    if request.param == "windows-layout":
        if sys.platform == "win32":
            pytest.skip("native is already the Windows layout")
        monkeypatch.setattr(K, "_windows", lambda: True)
    return request.param


@pytest.fixture
def bundle(tmp_path, monkeypatch, request):
    if "layout" in request.fixturenames:
        request.getfixturevalue("layout")                   # before the stand-in pack is laid out
    monkeypatch.setattr(K, "platform_ok", lambda: True)
    return make_bundle(tmp_path)


def ok_smoke(root, kernel):
    return None


def noprog(*a):
    pass


def data_dir() -> Path:
    from printerpilot_hub import paths
    return paths.data_dir()


def leftovers() -> list[str]:
    return sorted(p.name for p in data_dir().iterdir() if p.name.startswith("cad-venv"))


def install(bundle, **kw):
    return K.install_bundled(bundle, noprog, smoke=kw.pop("smoke", ok_smoke), **kw)


# ------------------------------------------------------------------------------------------------ there is nothing to download
def test_nothing_in_the_hub_can_fetch_a_kernel_from_the_internet():
    """No dormant downloader may remain: it would be an unexercised second mechanism."""
    src = (Path(K.__file__)).read_text()
    for needle in ("urllib", "urlopen", "Range", "tarfile", "threading", "http://", "https://"):
        assert needle not in src, f"kernel_pack.py still mentions {needle!r}"
    for gone in ("download", "Installer", "INSTALLER", "Manifest", "load_manifest", "ensure_started", "make_archive", "verify_archive", "unpack"):
        assert not hasattr(K, gone), f"kernel_pack.{gone} should have been deleted with the downloader"
    assert not (Path(K.__file__).with_name("kernel_pack_manifest.json")).exists()


# ------------------------------------------------------------------------------------------------ index and tree check
def test_quick_check_sees_a_missing_file_and_a_short_file_and_deep_sees_a_changed_one(tmp_path):
    d = make_bundle(tmp_path)
    sp = d / sp_rel()
    (sp / "small.py").write_text("X = 'two'\n")             # same length, different bytes
    assert K.check_tree(d, deep=False) == []                # the cheap check cannot see this ...
    assert any("small.py" in b for b in K.check_tree(d, deep=True))     # ... the deep one can
    (sp / "heavy.bin").write_bytes(b"short")
    assert any("heavy.bin" in b for b in K.check_tree(d, deep=False))
    (sp / "heavy.bin").unlink()
    assert any("heavy.bin: missing" in b for b in K.check_tree(d, deep=False))


# ------------------------------------------------------------------------------------------------ the install
@mac_layout_pack
def test_a_good_bundle_installs_whole_and_is_what_the_hub_then_uses(bundle):
    seen = []
    assert K.install_bundled(bundle, seen.append, smoke=ok_smoke) == "installed"
    assert leftovers() == ["cad-venv"]
    assert K.check_tree(K.venv_dir(), deep=True) == []
    assert (K.venv_dir() / "lib" / "current").is_symlink() and os.readlink(K.venv_dir() / "lib" / "current") == "python3.11"
    assert os.access(K.venv_dir() / "bin" / "python3", os.X_OK)
    assert K.read_receipt()["kernel"] == PIN and K.read_receipt()["bundle_sha256"] == K.bundle_id(bundle)
    assert K.disk_state() == "ready"
    py, how = I.resolve()
    assert how == "conventional path" and py.endswith("cad-venv/bin/python")
    assert seen == ["copying", "checking", "testing"]


def test_installing_the_same_build_again_copies_nothing(bundle, monkeypatch, layout):
    """A hub update that did not change the kernel must cost the customer nothing: no 700 MB copy, no 40 s scan."""
    install(bundle)
    before = K.read_receipt()
    monkeypatch.setattr(K, "_copy_tree", lambda *a, **k: pytest.fail("copied a kernel that was already installed"))
    assert install(bundle, smoke=lambda *a: pytest.fail("tested a kernel that was already installed")) == "already_current"
    assert K.read_receipt() == before


def test_the_same_build_with_a_file_gone_is_put_back(bundle, layout):
    install(bundle)
    (K.venv_dir() / sp_rel() / "heavy.bin").unlink()
    K.forget_cache()
    assert K.disk_state() == "damaged"
    assert install(bundle) == "installed"
    assert K.disk_state() == "ready" and K.check_tree(K.venv_dir(), deep=True) == []


def test_a_changed_file_that_keeps_its_size_is_also_put_back(bundle, layout):
    install(bundle)
    (K.venv_dir() / sp_rel() / "small.py").write_text("X = 'two'\n")       # same length: the quick check cannot see it
    K.forget_cache()
    assert K.disk_state() == "ready"
    assert install(bundle) == "installed"
    assert (K.venv_dir() / sp_rel() / "small.py").read_text() == "X = 'one'\n"


def test_a_kernel_that_will_not_start_is_never_switched_on(bundle):
    def refuse(root, kernel):
        raise K.PackError("The design tools would not start on this Mac, so I have not switched them on.", "boom")
    with pytest.raises(K.PackError):
        K.install_bundled(bundle, noprog, smoke=refuse)
    assert not K.venv_dir().exists() and not K.staging_dir().exists()


def test_a_bundle_that_does_not_match_its_own_index_is_refused(tmp_path, monkeypatch):
    """The index vouches that what was copied is what was built. A tree that changed after it was indexed (or a disk image
    that was damaged) is refused, and nothing is switched on."""
    monkeypatch.setattr(K, "platform_ok", lambda: True)
    root = make_bundle(tmp_path)
    (root / sp_rel() / "small.py").write_text("X = 'xxx'\n")
    with pytest.raises(K.PackError, match="damaged while being copied") as e:
        install(root)
    assert "small.py" in e.value.detail and not K.venv_dir().exists() and not K.staging_dir().exists()


def test_a_folder_that_is_not_a_bundle_is_refused_in_plain_words(tmp_path, monkeypatch):
    monkeypatch.setattr(K, "platform_ok", lambda: True)
    (tmp_path / "empty").mkdir()
    with pytest.raises(K.PackError, match="incomplete") as e:
        install(tmp_path / "empty")
    no_commands(e.value.reason)
    assert not K.venv_dir().exists()


@posix_stand_in_program
def test_the_real_smoke_test_fails_on_a_wrong_answer_and_on_a_missing_engine(tmp_path):
    root = tmp_path / "p"
    (root / "bin").mkdir(parents=True)
    with pytest.raises(K.PackError, match="no engine"):
        K.smoke_test(root, PIN)
    py = root / "bin" / "python3"
    py.write_text("#!/bin/sh\necho 'ModuleNotFoundError: build123d' >&2\nexit 1\n"); py.chmod(0o755)
    with pytest.raises(K.PackError, match="would not start") as e:
        K.smoke_test(root, PIN)
    assert "ModuleNotFoundError" in e.value.detail and "ModuleNotFoundError" not in e.value.reason
    py.write_text("#!/bin/sh\necho OK 0.13.0\n")
    K.smoke_test(root, PIN)


@mac_layout_pack
def test_the_start_up_check_does_not_change_the_tree_it_is_checking(tmp_path, monkeypatch):
    """Found on the real kernel: `-I` made the interpreter ignore PYTHONDONTWRITEBYTECODE, so the 'does it start' check
    rewrote ~5,000 compiled files inside the tree it was vouching for."""
    root = tmp_path / "p"
    (root / "bin").mkdir(parents=True)
    (root / "bin" / "python3").write_text("#!/bin/sh\necho OK\n"); (root / "bin" / "python3").chmod(0o755)
    seen = {}
    real_run = subprocess.run

    def spy(cmd, **kw):
        seen["cmd"], seen["env"] = cmd, kw["env"]
        return real_run(cmd, **kw)
    monkeypatch.setattr(K.subprocess, "run", spy)
    K.smoke_test(root, PIN)
    assert "-B" in seen["cmd"] and "-I" in seen["cmd"]
    assert not str(root) in seen["env"]["HOME"], "HOME must be outside the tree, or the interpreter's caches land inside it"


@mac_layout_pack
def test_a_hand_made_environment_is_never_replaced_or_removed(bundle, monkeypatch):
    hand = K.venv_dir() / "bin"
    hand.mkdir(parents=True)
    (hand / "python").write_text("#!/bin/sh\n"); (hand / "python").chmod(0o755)
    (K.venv_dir() / "precious.txt").write_text("alex's")
    monkeypatch.setattr(K, "_copy_tree", lambda *a, **k: pytest.fail("copied over a hand-made environment"))
    with pytest.raises(K.PackError) as e:
        install(bundle)
    assert e.value.kind == "blocked"
    assert (K.venv_dir() / "precious.txt").read_text() == "alex's"
    assert K.disk_state() == "hand" and I.resolve()[1] == "conventional path"


def test_an_upgrade_swaps_our_own_kernel_and_cleans_up(bundle, tmp_path, layout):
    install(bundle)
    old_receipt = K.read_receipt()
    two = make_bundle(tmp_path, marker="two")
    assert install(two) == "installed"
    assert K.read_receipt()["bundle_sha256"] == K.bundle_id(two) != old_receipt["bundle_sha256"]
    assert (K.venv_dir() / sp_rel() / "small.py").read_text() == "X = 'two'\n"
    assert leftovers() == ["cad-venv"]


def test_a_failed_upgrade_leaves_the_working_kernel_alone(bundle, tmp_path, layout):
    install(bundle)
    before = K.read_receipt()
    two = make_bundle(tmp_path, marker="two")

    def refuse(root, kernel):
        raise K.PackError("would not start", "x")
    with pytest.raises(K.PackError):
        install(two, smoke=refuse)
    assert K.read_receipt() == before and K.disk_state() == "ready" and leftovers() == ["cad-venv"]
    assert (K.venv_dir() / sp_rel() / "small.py").read_text() == "X = 'one'\n"


def test_a_kill_between_the_two_renames_is_undone_on_the_next_start(bundle, layout):
    install(bundle)
    os.rename(K.venv_dir(), K.replaced_dir())               # what a kill between "move old aside" and "move new in" leaves
    assert K.disk_state() == "absent"
    K.restore_interrupted()
    assert K.disk_state() == "ready" and not K.replaced_dir().exists()


def test_if_the_final_rename_fails_the_working_kernel_is_put_back(bundle, monkeypatch, tmp_path, layout):
    install(bundle)
    before = K.read_receipt()
    two = make_bundle(tmp_path, marker="two")
    real_rename = os.rename

    def flaky(src, dst):
        if Path(src).name == "cad-venv.installing":                 # the switch-on rename: fail it
            raise OSError("simulated")
        return real_rename(src, dst)
    monkeypatch.setattr(K.os, "rename", flaky)
    with pytest.raises(K.PackError, match="could not be put in place"):
        install(two)
    monkeypatch.setattr(K.os, "rename", real_rename)
    assert K.read_receipt() == before and K.disk_state() == "ready" and leftovers() == ["cad-venv"]


def test_not_enough_disk_is_said_before_anything_is_copied(bundle, monkeypatch):
    monkeypatch.setattr(K, "_free_bytes", lambda p: 10_000_000)
    monkeypatch.setattr(K, "_copy_tree", lambda *a, **k: pytest.fail("copied with no room"))
    with pytest.raises(K.PackError) as e:
        install(bundle)
    assert e.value.kind == "space" and "free space" in e.value.reason
    no_commands(e.value.reason)


def test_an_intel_mac_is_told_so_and_nothing_is_copied(bundle, monkeypatch):
    monkeypatch.setattr(K, "platform_ok", lambda: False)
    with pytest.raises(K.PackError) as e:
        install(bundle)
    assert e.value.kind == "unsupported" and not K.venv_dir().exists()


def test_the_copy_carries_no_quarantine_mark(bundle):
    if sys.platform != "darwin":
        pytest.skip("macOS only")
    mark = "com.apple.quarantine"
    f = bundle / "lib/python3.11/site-packages/small.py"
    subprocess.run(["/usr/bin/xattr", "-w", mark, "0083;00000000;Safari;", str(f)], check=True)
    install(bundle)
    out = subprocess.run(["/usr/bin/xattr", "-l", str(K.venv_dir() / sp_rel() / "small.py")], capture_output=True, text=True)
    assert mark not in out.stdout


# ------------------------------------------------------------------------------------------------ the command the installer runs
def _cli(*args, env_extra=None):
    env = {**os.environ, **(env_extra or {})}
    return subprocess.run([sys.executable, "-m", "printerpilot_hub.cad.kernel_pack", *args], capture_output=True, text=True, env=env,
                          cwd=str(Path(K.__file__).resolve().parents[2]))


@posix_stand_in_program
def test_the_installer_command_reports_in_plain_words_and_by_exit_status(bundle, tmp_path):
    env = {"PRINTERPILOT_DATA_DIR": str(tmp_path / "data")}
    r = _cli("install", str(tmp_path / "not-a-bundle"), env_extra=env)
    assert r.returncode == 1 and r.stdout.startswith("FAILED") and "incomplete" in r.stdout
    # a hand-made environment is a different exit status, so the installer can carry on instead of calling it a failure
    hand = tmp_path / "data" / "cad-venv" / "bin"
    hand.mkdir(parents=True)
    (hand / "python").write_text("#!/bin/sh\n"); (hand / "python").chmod(0o755)
    r = _cli("install", str(bundle), env_extra=env)
    if "Apple-silicon" in r.stdout:
        pytest.skip("not an Apple-silicon Mac, which this command checks first")
    assert r.returncode == 3 and "left it alone" in r.stdout


# ------------------------------------------------------------------------------------------------ what the hub does with it
def test_a_damaged_installed_kernel_is_not_used_and_says_what_to_do(bundle, layout):
    install(bundle)
    (K.venv_dir() / sp_rel() / "heavy.bin").unlink()
    K.forget_cache()
    assert K.disk_state() == "damaged"
    assert I.resolve()[1] == "fallback"                      # never hands a half-kernel to the worker
    s = K.status()
    assert s["state"] == "damaged" and not s["ready"]
    no_commands(s["message"])
    assert "Opening the PrinterPilot Hub app again" in s["message"]


def test_a_kernel_for_another_version_is_not_used(bundle, layout):
    install(bundle)
    rec = K.read_receipt(); rec["kernel"] = "0.0.1"
    (K.venv_dir() / K.RECEIPT_REL).write_text(json.dumps(rec))
    assert K.disk_state() == "outdated" and I.resolve()[1] == "fallback"
    assert K.status()["state"] == "outdated"


def test_no_kernel_at_all_is_a_plain_state(monkeypatch):
    monkeypatch.setattr(K, "platform_ok", lambda: True)
    s = K.status()
    assert s["state"] == "missing" and not s["ready"] and "not set up" in s["message"]
    no_commands(s["message"])
    assert set(s) == {"ready", "state", "message", "source"}          # nothing about downloads or progress is left to report


@mac_layout_pack
def test_the_worker_notices_a_kernel_installed_after_the_hub_started(bundle):
    kernel = ProcessKernel()                                  # built at hub start-up, before any kernel exists
    assert kernel.python != str(K.venv_dir() / "bin" / "python")
    install(bundle)
    assert kernel.python == str(K.venv_dir() / "bin" / "python")


async def test_a_worker_with_no_kernel_says_why_in_plain_words(monkeypatch):
    monkeypatch.setattr(K, "platform_ok", lambda: True)
    k = ProcessKernel()
    with pytest.raises(KernelUnavailable) as e:
        await k.run({"cmd": "ping"})
    no_commands(e.value.reason + " " + e.value.fix)
    assert "not set up on this Mac yet" in e.value.reason


def test_the_sandboxes_say_the_same_thing_and_not_a_python_error(monkeypatch):
    monkeypatch.setattr(K, "platform_ok", lambda: True)
    from printerpilot_hub.cad import sandbox
    r = sandbox.run_script("from build123d import *\nresult = Box(1,1,1)\n")
    if r.kind == "unavailable" and "macOS sandbox" in r.reason:
        pytest.skip("no sandbox on this machine")
    assert r.kind == "unavailable" and "not set up on this Mac yet" in r.reason
    no_commands(r.reason)


def test_the_mesh_and_fuse_paths_say_the_same_plain_thing_when_there_is_no_engine(monkeypatch):
    monkeypatch.setattr(K, "platform_ok", lambda: True)
    from printerpilot_hub.cad import mesh_sandbox
    from printerpilot_hub.fuse import apply as fuse_apply
    r = mesh_sandbox.run_mesh_job({"op": "cut"}, {})
    if r.kind == "unavailable" and "macOS sandbox" in r.reason:
        pytest.skip("no sandbox on this machine")
    assert r.kind == "unavailable" and "not set up on this Mac yet" in r.reason
    no_commands(r.reason + " " + r.fix)
    with pytest.raises(fuse_apply.FuseError, match="not set up on this Mac yet"):
        fuse_apply.kernel_python()


@mac_layout_pack
def test_health_reports_the_kernel_the_hub_will_actually_use(bundle):
    from printerpilot_hub.cad.service import kernel_status
    assert kernel_status()["ok"] is False
    install(bundle)
    st = kernel_status()
    assert st["ok"] is True and st["kernel"] == PIN and st["install"]["state"] == "ready" and st["install"]["source"] == "pack"


async def test_the_kernel_route_reports_and_there_is_no_install_route(isolated_dirs, monkeypatch, bundle):
    from test_cad_server import make_hub
    c, rec, svc = await make_hub(isolated_dirs, monkeypatch, object())
    try:
        r = await c.get("/v1/cad/kernel", headers=c.h)
        assert r.status == 200 and (await r.json())["state"] == "missing"
        assert (await c.get("/v1/cad/kernel")).status == 401                    # signed in only
        r = await c.post("/v1/cad/kernel/install", headers=c.h)
        assert r.status in (404, 405), "there is nothing left to start: the kernel arrives with the installer"
        install(bundle)
        r = await c.get("/v1/cad/kernel", headers=c.h)
        assert (await r.json())["state"] == "ready"
    finally:
        await c.ctx.cad.close(); await svc.close(); await c.close(); rec.close()


def test_an_empty_folder_or_a_kernel_missing_its_receipt_does_not_block_a_fresh_install(bundle, layout):
    K.venv_dir().mkdir(parents=True)
    assert K.disk_state() == "absent"                       # an empty cad-venv is nobody's environment
    install(bundle)
    assert K.disk_state() == "ready"
    (K.venv_dir() / K.RECEIPT_REL).unlink()                  # ours, receipt gone: damaged and repairable, not "hand-made"
    K.forget_cache()
    assert K.disk_state() == "damaged"
    install(bundle)
    assert K.disk_state() == "ready"


# ------------------------------------------------------------------------------------------------ the smoke script itself
def _run_smoke_text(monkeypatch, root: Path, version: str, kernel_file: str):
    """Execute the REAL smoke script in this process against stand-in modules, so its assertions are exercised rather than assumed."""
    import types
    out = []
    bd = types.ModuleType("build123d")
    bd.__version__, bd.__file__ = version, kernel_file
    bd.Box = lambda a, b, c: types.SimpleNamespace(volume=a * b * c)
    for name in ("trimesh", "manifold3d", "networkx", "lxml", "lxml.etree"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    monkeypatch.setitem(sys.modules, "build123d", bd)
    monkeypatch.setattr(sys, "argv", ["-c", str(root), PIN])
    monkeypatch.setattr("builtins.print", lambda *a, **k: out.append(" ".join(map(str, a))))
    exec(compile(K._SMOKE, "smoke", "exec"), {"__name__": "__main__"})
    return out


def test_the_real_smoke_script_accepts_the_right_kernel_and_refuses_a_wrong_version_or_one_found_outside_the_pack(tmp_path, monkeypatch):
    root = tmp_path / "pack"
    inside = root / "lib" / "python3.11" / "site-packages" / "build123d" / "__init__.py"
    inside.parent.mkdir(parents=True)
    inside.write_text("")
    assert _run_smoke_text(monkeypatch, root, PIN, str(inside)) == [f"OK {PIN}"]
    with pytest.raises(AssertionError, match="wanted"):
        _run_smoke_text(monkeypatch, root, "9.9.9", str(inside))
    with pytest.raises(AssertionError, match="outside the pack"):
        _run_smoke_text(monkeypatch, root, PIN, str(tmp_path / "elsewhere" / "build123d" / "__init__.py"))


@posix_stand_in_program
def test_the_kernel_version_is_read_from_a_windows_layout_and_otherwise_asked_of_the_interpreter_once(tmp_path):
    win = tmp_path / "w"
    (win / "Lib" / "site-packages" / f"build123d-{PIN}.dist-info").mkdir(parents=True)
    (win / "Scripts").mkdir()
    assert K.kernel_version_at(str(win / "Scripts" / "python.exe")) == PIN
    odd = tmp_path / "odd" / "bin"
    odd.mkdir(parents=True)
    py = odd / "python"
    py.write_text(f"#!/bin/sh\necho {PIN}\n"); py.chmod(0o755)
    K._version_cache.clear()
    assert K.kernel_version_at(str(py)) == PIN
    py.write_text("#!/bin/sh\nexit 1\n")                              # changed, but the answer is cached: asked once
    assert K.kernel_version_at(str(py)) == PIN
    nope = tmp_path / "nope" / "bin"
    nope.mkdir(parents=True)
    n = nope / "python"
    n.write_text("#!/bin/sh\nexit 1\n"); n.chmod(0o755)
    assert K.kernel_version_at(str(n)) is None
