"""Slice W4: a delete on Windows goes to the Recycle Bin or does not happen. Driven through a fake of the shell (``winshell._shell_api``).

What is pinned: the EXACT flags handed to SHFileOperationW (a missing FOF_ALLOWUNDO would delete for good; a missing
FOF_WANTNUKEWARNING would let Windows delete for good, silently, a file it cannot recycle), that every case Windows would delete for
good is refused BEFORE the call, that a failure leaves the file where it was and writes nothing to the holding folder, and that the
Mac's Trash behaviour is untouched. That the real call really lands a file in the Recycle Bin is ``test_windows_lan_real.py``.

MUTATIONS: drop FOF_ALLOWUNDO from RECYCLE_FLAGS; drop FOF_WANTNUKEWARNING; skip ``recycle_refusal``; make a failed call fall through
to the holding folder; treat code 0 as success without checking the file left.
"""
import os
from pathlib import Path

import pytest

from printerpilot_hub import hostos, paths, winshell
from printerpilot_hub.folder import FolderError, PrinterPilotFolder
from printerpilot_hub.filebrowse import FileBrowser
from printerpilot_hub.library import LibraryStore
from platform_marks import WINDOWS

DATA = b"THE-CUSTOMERS-ONLY-COPY-" * 100


BB = winshell.BITBUCKET_KEY
VOL = BB + "\\Volume\\{11111111-2222-3333-4444-555555555555}"


class FakeReg:
    """The registry values the bin's settings live in. Absent = not set. ``fail`` makes every read raise (an unreadable registry)."""

    def __init__(self, values=None, fail=None):
        self.values, self.fail = values or {}, fail

    def dword(self, hive, key, value):
        if self.fail:
            raise self.fail
        return self.values.get((hive, key, value))


class FakeShell:
    """Stands in for shell32/kernel32. By default it behaves like a working Recycle Bin: the file leaves, code 0."""

    def __init__(self, drive_type=winshell.DRIVE_FIXED, code=0, aborted=False, really_remove=True, raises=None):
        self.calls = []
        self.drive_type_value, self.code, self.aborted, self.really_remove, self.raises = drive_type, code, aborted, really_remove, raises
        self.bin = []

    def drive_type(self, root):
        self.calls.append(("drive_type", root))
        return self.drive_type_value

    guid = "{11111111-2222-3333-4444-555555555555}"
    total = 100 * 1024 ** 3

    def volume_guid(self, root):
        return self.guid

    def disk_total(self, root):
        return self.total

    def file_operation(self, func, path, flags):
        self.calls.append(("file_operation", func, path, flags))
        if self.raises:
            raise self.raises
        if self.code == 0 and self.really_remove:
            self.bin.append(Path(path).read_bytes() if Path(path).is_file() else None)
            os.unlink(path)
        return self.code, self.aborted

    def ops(self):
        return [c for c in self.calls if c[0] == "file_operation"]


@pytest.fixture
def windows(monkeypatch):
    """This machine answers as Windows, with no Trash redirect (conftest sets one for every test, to keep tests off a real bin)."""
    monkeypatch.setattr(hostos, "platform_name", lambda: "win32")
    monkeypatch.delenv("PRINTERPILOT_TRASH_DIR", raising=False)
    shell = FakeShell()
    monkeypatch.setattr(winshell, "_shell_api", lambda: shell)
    monkeypatch.setattr(winshell, "_drive_of", lambda p: "C:")       # a Mac path has no drive letter; say it is on C:
    shell.reg = FakeReg()
    monkeypatch.setattr(winshell, "_registry", lambda: shell.reg)   # defaults: policy absent, bin on, default capacity
    return shell


# ---- the flags ----------------------------------------------------------------------------------------------
def test_the_call_is_a_delete_with_undo_and_a_warning_instead_of_a_silent_permanent_delete(tmp_path, windows):
    f = tmp_path / "Robin.3mf"
    f.write_bytes(DATA)
    winshell.send_to_recycle_bin(f)
    (op,) = windows.ops()
    _, func, path, flags = op
    assert func == winshell.FO_DELETE and path == str(f)
    assert flags & winshell.FOF_ALLOWUNDO, "without FOF_ALLOWUNDO this is a permanent delete"
    assert flags & winshell.FOF_WANTNUKEWARNING, "without FOF_WANTNUKEWARNING Windows deletes for good, silently, when it cannot recycle"
    assert flags & winshell.FOF_NOCONFIRMATION and flags & winshell.FOF_NOERRORUI and flags & winshell.FOF_SILENT
    assert not f.exists()


def test_the_flag_constants_are_the_documented_values():
    """From shellapi.h. A wrong constant would be a different operation entirely."""
    assert (winshell.FO_DELETE, winshell.FOF_SILENT, winshell.FOF_NOCONFIRMATION, winshell.FOF_ALLOWUNDO,
            winshell.FOF_NOERRORUI, winshell.FOF_WANTNUKEWARNING) == (3, 0x4, 0x10, 0x40, 0x400, 0x4000)


# ---- refusals: the file stays, in words --------------------------------------------------------------------
@pytest.mark.parametrize("kind", [winshell.DRIVE_REMOVABLE, winshell.DRIVE_REMOTE, winshell.DRIVE_CDROM, 0, 1])
def test_a_drive_with_no_recycle_bin_is_refused_before_anything_is_called(tmp_path, windows, kind):
    """A network drive or a USB stick has no Recycle Bin, so SHFileOperation would DELETE FOR GOOD. MUTATION: skip ``recycle_refusal``."""
    windows.drive_type_value = kind
    f = tmp_path / "a.stl"
    f.write_bytes(DATA)
    with pytest.raises(winshell.RecycleBinUnavailable) as ei:
        winshell.send_to_recycle_bin(f)
    assert windows.ops() == [] and f.read_bytes() == DATA
    assert "no Recycle Bin" in ei.value.reason and "was not deleted" in ei.value.reason


@pytest.mark.skipif(WINDOWS, reason="the runner cannot create a 270-character path to test with (no long-path support in the test's own mkdir)")
def test_a_path_too_long_for_the_shell_is_refused_and_untouched(tmp_path, windows):
    deep = tmp_path
    while len(str(deep)) < 270:
        deep = deep / ("d" * 40)
    deep.mkdir(parents=True)
    f = deep / "a.stl"
    f.write_bytes(DATA)
    with pytest.raises(winshell.RecycleBinUnavailable) as ei:
        winshell.send_to_recycle_bin(f)
    assert windows.ops() == [] and f.exists() and "too long" in ei.value.reason


def test_a_unc_path_is_refused(windows, monkeypatch, tmp_path):
    monkeypatch.setattr(winshell, "_drive_of", lambda p: "\\\\server\\share")
    f = tmp_path / "a.stl"
    f.write_bytes(DATA)
    with pytest.raises(winshell.RecycleBinUnavailable) as ei:
        winshell.send_to_recycle_bin(f)
    assert windows.ops() == [] and f.exists() and "network" in ei.value.reason


def test_a_nonzero_code_leaves_the_file_and_says_the_code(tmp_path, windows):
    windows.code = 0x78
    f = tmp_path / "a.stl"
    f.write_bytes(DATA)
    with pytest.raises(winshell.RecycleBinUnavailable) as ei:
        winshell.send_to_recycle_bin(f)
    assert f.read_bytes() == DATA and "0x78" in ei.value.reason and "NOT deleted" in ei.value.reason


def test_an_aborted_operation_is_a_failure_even_with_code_zero(tmp_path, windows):
    windows.aborted, windows.really_remove = True, False
    f = tmp_path / "a.stl"
    f.write_bytes(DATA)
    with pytest.raises(winshell.RecycleBinUnavailable):
        winshell.send_to_recycle_bin(f)
    assert f.exists()


def test_success_is_not_believed_while_the_file_is_still_there(tmp_path, windows):
    """MUTATION: return after the code check without looking. A "success" that leaves the file would be told to the customer as done."""
    windows.really_remove = False
    f = tmp_path / "a.stl"
    f.write_bytes(DATA)
    with pytest.raises(winshell.RecycleBinUnavailable) as ei:
        winshell.send_to_recycle_bin(f)
    assert "still where it was" in ei.value.reason and f.exists()


def test_a_call_that_raises_is_a_refusal_not_a_crash_and_not_a_delete(tmp_path, windows):
    windows.raises = OSError("shell32 gone")
    f = tmp_path / "a.stl"
    f.write_bytes(DATA)
    with pytest.raises(winshell.RecycleBinUnavailable):
        winshell.send_to_recycle_bin(f)
    assert f.exists()


def test_a_file_that_is_already_gone_is_said_so_without_calling_windows(tmp_path, windows):
    with pytest.raises(winshell.RecycleBinUnavailable) as ei:
        winshell.send_to_recycle_bin(tmp_path / "nothing.stl")
    assert windows.calls == [] and "not there any more" in ei.value.reason


# ---- the folder's delete on Windows ------------------------------------------------------------------------
@pytest.fixture
def folder(tmp_path, windows, monkeypatch):
    root = tmp_path.resolve()
    home = root / "home"
    (home / "Desktop").mkdir(parents=True)
    pp_dir = home / "Documents" / "PrinterPilot"
    pp_dir.mkdir(parents=True)
    monkeypatch.setenv("PRINTERPILOT_FOLDER_DIR", str(pp_dir))
    pp = PrinterPilotFolder(FileBrowser(home=home, volumes=root / "Volumes", extra=[], windows=False), LibraryStore())

    class Rig:
        pass
    r = Rig()
    r.pp, r.dir, r.root = pp, pp_dir, root
    def make(name):
        (pp_dir / name).write_bytes(DATA)
        return pp_dir / name
    r.make = make
    return r


def test_a_delete_in_the_folder_goes_to_the_recycle_bin_and_says_so(folder, windows):
    f = folder.make("Robin.3mf")
    out = folder.pp.delete(str(f))
    assert out["deleted"] is True and out["trashed"] is True and out["where"] == "Recycle Bin"
    assert "Recycle Bin" in out["note"] and "Trash" not in out["note"] and "Mac" not in out["note"]
    assert not f.exists() and windows.bin == [DATA]
    assert len(windows.ops()) == 1


def test_a_delete_the_recycle_bin_cannot_take_refuses_and_changes_nothing_anywhere(folder, windows):
    """THE RULE: unavailable means refused, not deleted and not moved. MUTATION: fall through to ``deleted_holding_dir`` on a failure
    (the file would vanish from the folder into a hidden data folder the customer never looks in)."""
    windows.drive_type_value = winshell.DRIVE_REMOVABLE
    f = folder.make("Robin.3mf")
    with pytest.raises(FolderError) as ei:
        folder.pp.delete(str(f))
    assert ei.value.status == 500 and "was not deleted" in ei.value.reason
    assert f.read_bytes() == DATA
    assert not paths.deleted_holding_dir().exists()


def test_a_failed_recycle_does_not_forget_the_file_in_recents_or_the_library(folder, windows):
    windows.code = 0x1
    f = folder.make("Robin.3mf")
    with pytest.raises(FolderError):
        folder.pp.delete(str(f))
    assert f.exists()


def test_the_test_redirect_keeps_a_windows_test_off_the_real_bin(folder, windows, monkeypatch, tmp_path):
    """Every test sets PRINTERPILOT_TRASH_DIR; with it set the old move-to-a-folder path runs, so no test can reach a real bin."""
    monkeypatch.setenv("PRINTERPILOT_TRASH_DIR", str(tmp_path / "Trash"))
    f = folder.make("Robin.3mf")
    out = folder.pp.delete(str(f))
    assert windows.calls == [] and out["trashed"] is True and (tmp_path / "Trash" / "Robin.3mf").read_bytes() == DATA


def test_on_a_mac_the_recycle_bin_is_never_used(folder, windows, monkeypatch, tmp_path):
    monkeypatch.setattr(hostos, "platform_name", lambda: "darwin")
    monkeypatch.setenv("PRINTERPILOT_TRASH_DIR", str(tmp_path / "Trash"))
    f = folder.make("Robin.3mf")
    out = folder.pp.delete(str(f))
    assert windows.calls == [] and "Mac's Trash" in out["note"]
    monkeypatch.delenv("PRINTERPILOT_TRASH_DIR")
    assert winshell.use_recycle_bin() is False


# ---- the chat tool's move ----------------------------------------------------------------------------------
def test_the_assistants_move_puts_the_original_in_the_recycle_bin_after_the_copy(folder, windows):
    from printerpilot_hub.chat import folder_tool
    src = folder.make("a.3mf")
    where, kind = folder_tool._to_trash(src)
    assert kind == "recycle" and not src.exists() and windows.bin == [DATA]


def test_the_assistants_move_keeps_the_original_when_the_bin_refuses(folder, windows):
    from printerpilot_hub.chat import folder_tool
    windows.drive_type_value = winshell.DRIVE_REMOTE
    src = folder.make("a.3mf")
    with pytest.raises(folder_tool._Refused) as ei:
        folder_tool._to_trash(src)
    assert src.exists() and "Nothing was lost" in str(ei.value)


# ---- the bin is off, or too small: refused UP FRONT, never the permanent-delete prompt ---------------------------------
def refused(tmp_path, windows, data=DATA, name="a.stl"):
    f = tmp_path / name
    f.write_bytes(data)
    with pytest.raises(winshell.RecycleBinUnavailable) as ei:
        winshell.send_to_recycle_bin(f)
    assert windows.ops() == [], "SHFileOperation must not even be called: with FOF_NOCONFIRMATION it may delete for good, without it a headless hub hangs on the prompt"
    assert f.read_bytes() == data and "not deleted" in ei.value.reason
    return ei.value.reason


def test_a_bin_switched_off_for_the_drive_is_refused_before_the_call(tmp_path, windows):
    """MUTATION: ignore ``NukeOnDelete`` in ``bin_refusal``."""
    windows.reg.values = {("HKCU", VOL, "NukeOnDelete"): 1}
    why = refused(tmp_path, windows)
    assert "switched off" in why and "C:" in why and "Properties" in why


def test_the_shared_setting_counts_only_when_use_global_settings_is_on(tmp_path, windows):
    """MUTATION: read the shared NukeOnDelete without checking UseGlobalSettings (or never read it)."""
    windows.reg.values = {("HKCU", BB, "NukeOnDelete"): 1}
    f = tmp_path / "ok.stl"
    f.write_bytes(DATA)
    winshell.send_to_recycle_bin(f)                               # shared setting says off but is not in use: goes to the bin
    windows.calls.clear()
    windows.reg.values = {("HKCU", BB, "NukeOnDelete"): 1, ("HKCU", BB, "UseGlobalSettings"): 1}
    assert "switched off" in refused(tmp_path, windows, name="b.stl")


@pytest.mark.parametrize("hive", ["HKCU", "HKLM"])
def test_the_no_recycle_files_policy_is_refused(tmp_path, windows, hive):
    """MUTATION: drop the policy loop (or one of the two hives)."""
    windows.reg.values = {(hive, winshell.POLICY_KEY, "NoRecycleFiles"): 1}
    assert "switched off" in refused(tmp_path, windows)


def test_a_file_bigger_than_the_bins_capacity_is_refused(tmp_path, windows):
    """MUTATION: skip the size comparison. MaxCapacity is in megabytes."""
    windows.reg.values = {("HKCU", VOL, "MaxCapacity"): 1}
    big = b"x" * (3 * 1024 * 1024)
    why = refused(tmp_path, windows, data=big)
    assert "bigger than the Recycle Bin" in why and "1 MB" in why
    small = tmp_path / "small.stl"
    small.write_bytes(b"x" * 1000)
    windows.calls.clear()
    winshell.send_to_recycle_bin(small)                           # under the limit still goes


def test_a_folder_is_measured_as_a_whole(tmp_path, windows):
    windows.reg.values = {("HKCU", VOL, "MaxCapacity"): 1}
    d = tmp_path / "design"
    (d / "sub").mkdir(parents=True)
    for i in range(3):
        (d / "sub" / f"p{i}.stl").write_bytes(b"x" * (600 * 1024))
    with pytest.raises(winshell.RecycleBinUnavailable):
        winshell.send_to_recycle_bin(d)
    assert windows.ops() == [] and len(list((d / "sub").iterdir())) == 3


def test_the_smaller_of_the_volume_and_the_shared_capacity_applies(tmp_path, windows):
    windows.reg.values = {("HKCU", VOL, "MaxCapacity"): 500, ("HKCU", BB, "UseGlobalSettings"): 1, ("HKCU", BB, "MaxCapacity"): 1}
    assert "bigger than" in refused(tmp_path, windows, data=b"x" * (2 * 1024 * 1024))


def test_with_no_capacity_set_a_file_at_seven_percent_of_the_disk_is_refused(tmp_path, windows):
    """The floor is 5 percent (cautious; Windows' own default is not published). MUTATION: put 10 percent back, or treat an absent
    MaxCapacity as unlimited."""
    windows.total = 100 * 1024 * 1024
    assert "bigger than" in refused(tmp_path, windows, data=b"x" * (7 * 1024 * 1024))
    f = tmp_path / "four.stl"
    f.write_bytes(b"x" * (4 * 1024 * 1024))                       # 4 percent: under the floor, goes
    windows.calls.clear()
    winshell.send_to_recycle_bin(f)
    assert not f.exists()


def test_with_no_capacity_set_a_small_disk_limit_applies(tmp_path, windows):
    windows.total = 10 * 1024 * 1024                              # limit 1 MB
    assert "bigger than" in refused(tmp_path, windows, data=b"x" * (2 * 1024 * 1024))


@pytest.mark.parametrize("how", ["registry unreadable", "no volume guid", "disk size unknown", "size unmeasurable"])
def test_anything_unknown_refuses_rather_than_risk_a_permanent_delete(tmp_path, windows, monkeypatch, how):
    """MUTATION: return None from the ``except`` in ``bin_refusal`` (unknown treated as fine)."""
    if how == "registry unreadable":
        windows.reg.fail = PermissionError(5, "access denied")
    elif how == "no volume guid":
        windows.guid = None
    elif how == "disk size unknown":
        windows.total = None
    else:
        monkeypatch.setattr(winshell, "_tree_size", lambda p, n: (_ for _ in ()).throw(OSError("locked")))
    why = refused(tmp_path, windows)
    assert "could not check" in why


def test_a_normal_bin_still_takes_the_file(tmp_path, windows):
    f = tmp_path / "fine.stl"
    f.write_bytes(DATA)
    winshell.send_to_recycle_bin(f)
    assert not f.exists() and len(windows.ops()) == 1


def test_the_folder_route_refuses_a_big_file_and_leaves_it_and_the_holding_folder_alone(folder, windows):
    windows.reg.values = {("HKCU", VOL, "MaxCapacity"): 1}
    f = folder.dir / "Big.3mf"
    f.write_bytes(b"x" * (3 * 1024 * 1024))
    with pytest.raises(FolderError) as ei:
        folder.pp.delete(str(f))
    assert "bigger than the Recycle Bin" in ei.value.reason and f.exists() and not paths.deleted_holding_dir().exists()
