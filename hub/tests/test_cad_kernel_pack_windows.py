"""The kernel pack on Windows (slice W7): where its python lives, what 'whole' means, the install, and the rename that Defender can hold up.

The Mac tests (``test_cad_kernel_pack.py``) lay a stand-in pack out the Mac way (bin/python3, links) and are skipped on Windows; THESE
lay it out the Windows way (python-build-standalone: ``python.exe`` at the top, ``Lib\\site-packages`` beneath) and run on both, by
asking the module what its Windows branch would do (``K._windows`` patched; nothing is executed: the stand-in programs are never run).

MUTATIONS: make ``_windows_python`` look only in Scripts; make ``_venv_python`` return bin/python on Windows; drop the retry loop in
``_rename_dir``; make ``platform_ok`` accept ARM64; put ``os.rename`` back in ``install_bundled``.
"""
import json
import os
import re
import sys
from pathlib import Path

import pytest

from printerpilot_hub import hostos
from printerpilot_hub.cad import interpreter as I
from printerpilot_hub.cad import kernel_pack as K
from printerpilot_hub.cad import schema

PIN = schema.KERNEL_PIN
HUB = Path(__file__).resolve().parents[1]


def make_windows_pack(root: Path, marker: str = "one", *, at_top: bool = True) -> None:
    py = root / "python.exe" if at_top else root / "Scripts" / "python.exe"
    py.parent.mkdir(parents=True)
    py.write_bytes(b"MZ stand-in, never run")
    py.chmod(0o755)                         # (a Mac needs the bit for 'runnable'; every file on Windows has it)
    sp = root / "Lib" / "site-packages"
    (sp / f"build123d-{PIN}.dist-info").mkdir(parents=True)
    (sp / f"build123d-{PIN}.dist-info" / "METADATA").write_text("Name: build123d\n")
    (sp / "heavy.bin").write_bytes(os.urandom(100_000) + marker.encode())
    (sp / "small.py").write_text(f"X = '{marker}'\n")


@pytest.fixture(autouse=True)
def as_windows(monkeypatch):
    monkeypatch.setattr(K, "_windows", lambda: True)
    monkeypatch.setattr(K, "hub_env_kernel_version", lambda: None)
    monkeypatch.delenv("PRINTERPILOT_CAD_PYTHON", raising=False)
    monkeypatch.setattr(K.platform, "machine", lambda: "AMD64")


def bundle(tmp_path, marker="one"):
    root = tmp_path / f"bundle-{marker}"
    make_windows_pack(root, marker)
    K.write_index(root)
    return root


def noprog(*a):
    pass


def ok_smoke(root, kernel):
    return None


# ------------------------------------------------------------------------------------------------ layout
def test_python_is_at_the_top_of_a_pack_and_in_scripts_of_a_hand_made_venv(tmp_path):
    """MUTATION: look only in Scripts (the old assumption): a python-build-standalone pack is then 'damaged' forever."""
    make_windows_pack(tmp_path / "pack")
    make_windows_pack(tmp_path / "venv", at_top=False)
    assert K._python_in(tmp_path / "pack") == tmp_path / "pack" / "python.exe"
    assert K._python_in(tmp_path / "venv") == tmp_path / "venv" / "Scripts" / "python.exe"
    assert K._venv_python(tmp_path / "pack") == tmp_path / "pack" / "python.exe"
    both = tmp_path / "both"
    make_windows_pack(both)
    (both / "Scripts").mkdir()
    (both / "Scripts" / "python.exe").write_bytes(b"MZ")
    assert K._python_in(both) == both / "python.exe", "a pack's python wins over a Scripts one in the same folder"
    assert K._python_in(tmp_path / "nothing") == tmp_path / "nothing" / "python.exe", "with neither, the pack's place (the message names the right file)"


def test_the_kernel_version_is_read_from_the_pack_without_starting_it(tmp_path):
    make_windows_pack(tmp_path / "pack")
    assert K.kernel_version_at(str(tmp_path / "pack" / "python.exe")) == PIN


def test_this_machine_must_be_64_bit_intel_or_amd(monkeypatch):
    assert K.platform_ok()
    monkeypatch.setattr(K.platform, "machine", lambda: "ARM64")
    assert not K.platform_ok()
    assert "64-bit Windows" in K.status()["message"] and "Mac" not in K.status()["message"]
    monkeypatch.setattr(K.platform, "machine", lambda: "x86_64")
    assert K.platform_ok()


# ------------------------------------------------------------------------------------------------ install and states
def test_a_windows_pack_installs_whole_and_is_what_the_hub_then_uses(tmp_path, monkeypatch):
    b = bundle(tmp_path)
    seen = []
    assert K.install_bundled(b, seen.append, smoke=ok_smoke) == "installed"
    assert seen == ["copying", "checking", "testing"]
    venv = K.venv_dir()
    assert (venv / "python.exe").is_file() and K.check_tree(venv, deep=True) == []
    assert sorted(p.name for p in venv.parent.iterdir() if p.name.startswith("cad-venv")) == ["cad-venv"]
    assert K.disk_state() == "ready" and K.status()["ready"] and K.status()["source"] == "pack"
    assert K.read_receipt()["kernel"] == PIN
    monkeypatch.setattr(I.sys, "platform", "win32")
    py, how = I.resolve()
    assert how == "conventional path" and Path(py) == venv / "python.exe"
    assert K.conventional_usable() is True


def test_a_pack_for_another_kernel_version_is_not_used_on_windows_either(tmp_path):
    K.install_bundled(bundle(tmp_path), noprog, smoke=ok_smoke)
    rec = K.read_receipt()
    rec["kernel"] = "0.0.1"
    (K.venv_dir() / K.RECEIPT_REL).write_text(json.dumps(rec))
    assert K.disk_state() == "outdated" and K.conventional_usable() is False
    assert I.resolve()[1] == "fallback"


def test_a_missing_file_makes_it_damaged_and_a_hand_made_venv_is_left_alone(tmp_path):
    K.install_bundled(bundle(tmp_path), noprog, smoke=ok_smoke)
    K.forget_cache()
    (K.venv_dir() / "Lib" / "site-packages" / "small.py").unlink()
    assert K.disk_state() == "damaged"
    hand = K.venv_dir().parent / "x"
    assert hand != K.venv_dir()


def test_a_hand_made_windows_venv_is_trusted_and_never_replaced(tmp_path):
    make_windows_pack(K.venv_dir(), at_top=False)               # Scripts\python.exe, no receipt
    (K.venv_dir() / "precious.txt").write_text("alex's")
    assert K.disk_state() == "hand" and K.conventional_usable() is True
    with pytest.raises(K.PackError) as e:
        K.install_bundled(bundle(tmp_path), noprog, smoke=ok_smoke)
    assert e.value.kind == "blocked" and (K.venv_dir() / "precious.txt").read_text() == "alex's"


def test_an_unsupported_machine_refuses_in_plain_words_and_changes_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(K.platform, "machine", lambda: "ARM64")
    with pytest.raises(K.PackError) as e:
        K.install_bundled(bundle(tmp_path), noprog, smoke=ok_smoke)
    assert e.value.kind == "unsupported" and "64-bit Windows" in e.value.reason and not K.venv_dir().exists()


# ------------------------------------------------------------------------------------------------ the rename Defender holds up
def test_a_folder_the_antivirus_has_open_is_waited_for_not_given_up_on(tmp_path, monkeypatch):
    """MUTATION: drop the loop in _rename_dir (one hostos.rename call). hostos.rename waits ~1.6 s; a freshly copied 700 MB kernel
    can be held far longer, and the install would fail with the old kernel moved aside."""
    b = bundle(tmp_path)
    real = hostos.rename
    busy = {"left": 4, "calls": 0}

    def flaky(src, dst):
        busy["calls"] += 1
        if Path(dst) == K.venv_dir() and busy["left"] > 0:
            busy["left"] -= 1
            raise hostos.FileBusy(src, "renamed")
        return real(src, dst)
    slept = []
    monkeypatch.setattr(hostos, "rename", flaky)
    monkeypatch.setattr(K.time, "sleep", lambda s: slept.append(s))
    assert K.install_bundled(b, noprog, smoke=ok_smoke) == "installed"
    assert busy["left"] == 0 and len(slept) == 4
    assert K.disk_state() == "ready"


def test_a_folder_that_stays_busy_fails_in_words_and_the_old_kernel_is_still_there(tmp_path, monkeypatch):
    K.install_bundled(bundle(tmp_path, "one"), noprog, smoke=ok_smoke)
    before = K.read_receipt()
    real = hostos.rename

    def stuck(src, dst):
        if Path(dst) == K.venv_dir() and Path(src) == K.staging_dir():
            raise hostos.FileBusy(src, "renamed")
        return real(src, dst)
    monkeypatch.setattr(hostos, "rename", stuck)
    monkeypatch.setattr(K, "RENAME_PATIENCE_S", 0.0)
    with pytest.raises(K.PackError) as e:
        K.install_bundled(bundle(tmp_path, "two"), noprog, smoke=ok_smoke)
    assert "could not be put in place" in e.value.reason
    assert K.venv_dir().is_dir() and K.read_receipt() == before and K.check_tree(K.venv_dir(), deep=True) == []
    assert sorted(p.name for p in K.venv_dir().parent.iterdir() if p.name.startswith("cad-venv")) == ["cad-venv"]


def test_a_mac_install_still_uses_the_plain_rename(tmp_path, monkeypatch):
    """The Mac path must not gain a retry loop (it would hide a real failure). MUTATION: remove the `not _windows()` early return."""
    monkeypatch.setattr(K, "_windows", lambda: False)
    calls = []
    monkeypatch.setattr(hostos, "rename", lambda s, d: calls.append((s, d)) or (_ for _ in ()).throw(hostos.FileBusy(s, "renamed")))
    monkeypatch.setattr(K.time, "sleep", lambda s: pytest.fail("a Mac waited"))
    with pytest.raises(hostos.FileBusy):
        K._rename_dir(Path("a"), Path("b"))
    assert calls == [(Path("a"), Path("b"))]


def test_the_install_goes_through_hostos_for_every_rename_and_delete():
    """A source pin, like the one for the other callers: os.rename / shutil.rmtree on a freshly copied tree fails on Windows."""
    src = (HUB / "printerpilot_hub" / "cad" / "kernel_pack.py").read_text(encoding="utf-8")
    code = "\n".join(line.split("#")[0] for line in src.splitlines())
    assert not re.search(r"(?<![\w.])(os\.(rename|replace|remove|unlink)|shutil\.(rmtree|move))\(", code)


# ------------------------------------------------------------------------------------------------ the lock and the builder
def _entries(path: Path) -> dict[str, tuple[str, int]]:
    out = {}
    for b in re.split(r"\n(?=[A-Za-z0-9_.\-]+==)", path.read_text()):
        m = re.match(r"([A-Za-z0-9_.\-]+)==(\S+)", b)
        if m:
            out[m.group(1).lower().replace("_", "-")] = (m.group(2), b.count("--hash=sha256:"))
    return out


def test_the_windows_lock_is_the_mac_lock_at_the_same_versions_with_hashes():
    """MUTATION: regenerate without the constraint (uv then picks the newest of everything, Pillow 13 among it) or hand-edit a version."""
    mac, win = _entries(HUB / "requirements-cad.lock"), _entries(HUB / "requirements-cad-windows.lock")
    assert len(win) > 40 and all(n >= 1 for _v, n in win.values())
    differ = {k: (mac[k][0], win[k][0]) for k in set(mac) & set(win) if mac[k][0] != win[k][0]}
    assert not differ, differ
    assert set(win) - set(mac) <= {"colorama"} and set(mac) - set(win) <= {"pexpect", "ptyprocess"}, (set(win) - set(mac), set(mac) - set(win))
    for line in (HUB / "requirements-cad.txt").read_text().splitlines():
        m = re.match(r"([A-Za-z0-9_.\-]+)==(\S+)$", line.strip())
        if m:
            assert win[m.group(1).lower().replace("_", "-")][0] == m.group(2), line
    text = (HUB / "requirements-cad-windows.lock").read_text()
    assert "/tmp/" not in text.replace("/tmp/mac-pins.txt", ""), "a build machine's path leaked into the lock"


def test_the_windows_builder_installs_by_hash_only_the_cad_lock_and_publishes_nothing():
    b = (HUB / "installer" / "build_cad_kernel_windows.ps1").read_text(encoding="utf-8")
    assert "--require-hashes" in b and "requirements-cad-windows.lock" in b and '":all:"' in b
    assert not re.search(r'Join-Path \$Hub "requirements(-cad)?\.txt"', b), "the kernel is never installed from the hub's own requirements"
    assert '"-r", (Join-Path $Hub "requirements-cad-windows.lock")' in b
    assert "compileall" in b and "unchecked-hash" in b and "kernel_pack_check_pyc.py" in b
    assert "kernel_pack_licences.py" in b, "the LGPL notices and the source offer travel with the pack"
    for verb in ("scp ", "rsync ", "curl ", "Invoke-WebRequest", "gh release", "signtool", "git " + "push", "Invoke-RestMethod"):
        assert verb not in b, f"the builder must not publish, sign or fetch on its own ({verb!r})"
    # every Python step runs on the kernel's own interpreter ($py), never on whatever `python` the PATH offers
    for n, line in enumerate(b.split("param(", 1)[1].splitlines(), 1):
        code = line.split("#")[0]
        assert not re.search(r"(?<![\w$\\.\-])python(\.exe)?\s+-", code), f"line {n} calls a bare python: {line.strip()}"


def test_the_licence_assembly_finds_a_windows_pack(tmp_path):
    """MUTATION: drop the Lib/site-packages glob: the notices then list no package at all for a Windows pack."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("kpl", HUB / "installer" / "kernel_pack_licences.py")
    kpl = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(kpl)
    root = tmp_path / "pack"
    sp = root / "Lib" / "site-packages"
    di = sp / "widget-1.0.dist-info"
    di.mkdir(parents=True)
    (di / "METADATA").write_text("Metadata-Version: 2.1\nName: widget\nVersion: 1.0\nLicense: MIT\n")
    (di / "LICENSE").write_text("MIT text")
    (sp / "OCP").mkdir()
    (sp / "OCP" / "TKernel-abc123.dll").write_bytes(b"x")
    facts = kpl.assemble(root, "https://example.invalid/sources.tar.gz")
    notices = (root / "LICENCES" / "NOTICES.md").read_text()
    assert facts["packages"] == 1 and "widget" in notices and "TKernel-abc123.dll" in notices
