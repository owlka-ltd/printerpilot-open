"""Slice W4: the file browser's Windows places, driven on any machine through a stand-in PC (``winshell.WindowsPlaces``).

The stand-in names real folders under ``tmp_path`` and fakes only the three things Windows is asked: the known folders, the registry
and the drive list. What is pinned is WHAT THE BROWSER DOES WITH THE ANSWERS (which folders become places, what is hidden, what is
refused); that the real calls give those answers is ``test_windows_lan_real.py`` on the Windows runner.

MUTATIONS (each turns a named test red): drop the AppData entry from ``_WIN_HIDDEN_IN_HOME``; let ``cloud_folders`` offer the system
drive; trust a default-path folder outside the profile; skip the known-folder lookup in ``places()``.
"""
import json
from pathlib import Path

import pytest

from printerpilot_hub.filebrowse import FileBrowseError, FileBrowser
from printerpilot_hub.winshell import DRIVE_CDROM, DRIVE_FIXED, DRIVE_REMOTE, DRIVE_REMOVABLE, WindowsPlaces


class FakeRegistry:
    def __init__(self, values=None):
        self.values = values or {}           # {key: {value: data}}

    def get(self, key, value):
        return self.values.get(key, {}).get(value)

    def subkeys(self, key):
        pre = key + "\\"
        return sorted({k[len(pre):].split("\\")[0] for k in self.values if k.startswith(pre)})


class Pc:
    """A Windows PC laid out under tmp_path. ``C`` is the system drive; ``home`` is the profile."""

    def __init__(self, tmp_path):
        self.root = tmp_path.resolve()
        self.home = self.root / "C" / "Users" / "Zoe Smith"
        for d in ("Desktop", "Downloads", "Documents", "AppData/Roaming/Mozilla", "AppData/Local/Packages", ".ssh"):
            (self.home / d).mkdir(parents=True)
        (self.home / "AppData" / "Roaming" / "Mozilla" / "logins.stl").write_text("saved logins")
        (self.home / "Desktop" / "benchy.3mf").write_bytes(b"PK3mf")
        (self.root / "C" / "Windows").mkdir(parents=True)
        self.env = {"SystemDrive": "C:"}
        self.reg = FakeRegistry()
        self.known = {}
        self.drive_list = []
        self.texts = {}

    def places(self):
        return WindowsPlaces(environ=self.env, registry=self.reg, known=lambda n: self.known.get(n),
                             drives=lambda: list(self.drive_list), read_text=lambda p: self.texts.get(p),
                             system_root=str(self.root / "C"))

    def browser(self, extra=None):
        return FileBrowser(home=self.home, volumes=self.root / "Volumes", extra=extra or [], pinned=self.root / "none",
                           windows=self.places())

    def drive(self, letter, kind=DRIVE_FIXED, label=""):
        d = self.root / letter
        d.mkdir(exist_ok=True)
        self.drive_list.append((str(d), kind, label))
        return d


@pytest.fixture
def pc(tmp_path):
    return Pc(tmp_path)


def by_id(b):
    return {p["id"]: p for p in b.places()}


# ---- AppData is hidden -------------------------------------------------------------------------------------
def test_appdata_is_not_listed_and_cannot_be_opened(pc):
    """MUTATION: remove "appdata" from ``_WIN_HIDDEN_IN_HOME``. A profile's AppData holds browser logins and caches; the phone must
    neither list it in Home nor open it by a typed path (in either spelling of the case: Windows ignores case)."""
    b = pc.browser()
    home = by_id(b)["home"]["path"]
    names = [e["name"] for e in b.list_dir(home)["entries"]]
    assert "Desktop" in names and "AppData" not in names and ".ssh" not in names
    for spelling in ("AppData", "appdata", "APPDATA"):
        with pytest.raises(FileBrowseError) as ei:
            b.list_dir(str(Path(home) / spelling))
        assert ei.value.status == 403
    with pytest.raises(FileBrowseError):
        b.model_file(str(Path(home) / "AppData" / "Roaming" / "Mozilla" / "logins.stl"))


def test_the_old_junction_names_for_appdata_are_hidden_too(pc):
    (pc.home / "Application Data").mkdir()
    (pc.home / "Local Settings").mkdir()
    b = pc.browser()
    names = [e["name"] for e in b.list_dir(by_id(b)["home"]["path"])["entries"]]
    assert "Application Data" not in names and "Local Settings" not in names


def test_on_a_mac_appdata_is_an_ordinary_folder_name(tmp_path):
    """The Windows rules must not leak onto a Mac (its ~/AppData is just a folder; ``~/Library`` is the one hidden there)."""
    home = tmp_path / "home"
    (home / "AppData").mkdir(parents=True)
    (home / "Desktop").mkdir()
    b = FileBrowser(home=home, volumes=tmp_path / "v", extra=[], windows=False)
    assert "AppData" in [e["name"] for e in b.list_dir(str(home.resolve()))["entries"]]


# ---- Desktop, Downloads, Documents: where Windows says they are --------------------------------------------
def test_desktop_downloads_documents_follow_windows_when_onedrive_moves_them(pc):
    """MUTATION: build the three places from ``home/<name>`` only (skip ``w.known``). With OneDrive's "back up my folders" on, the
    real Desktop is ``~/OneDrive/Desktop`` and ``~/Desktop`` is empty or missing, so the customer would see the wrong folders."""
    od = pc.home / "OneDrive"
    for n in ("Desktop", "Downloads", "Documents"):
        (od / n).mkdir(parents=True)
        pc.known[n.lower()] = od / n
    (od / "Desktop" / "gear.stl").write_text("solid")
    b = pc.browser()
    p = by_id(b)
    assert p["desktop"]["path"] == str((od / "Desktop").resolve())
    assert [e["name"] for e in b.list_dir(p["desktop"]["path"])["entries"]] == ["gear.stl"]
    assert b.model_file(str(od / "Desktop" / "gear.stl"))


def test_a_known_folder_windows_cannot_name_falls_back_to_the_profile_folder(pc):
    p = by_id(pc.browser())
    assert p["desktop"]["path"] == str((pc.home / "Desktop").resolve())


def test_a_documents_folder_moved_to_another_drive_is_a_place_and_browsable(pc):
    d = pc.drive("D", label="Data")
    (d / "Docs").mkdir()
    (d / "Docs" / "part.stl").write_text("s")
    pc.known["documents"] = d / "Docs"
    b = pc.browser()
    assert by_id(b)["documents"]["path"] == str((d / "Docs").resolve())
    assert b.model_file(str(d / "Docs" / "part.stl"))


# ---- cloud folders -----------------------------------------------------------------------------------------
def test_onedrive_is_found_from_its_registry_entry_and_its_variables_and_named(pc):
    """The sync app's own record wins over a guess, and a business account is labelled with its tenant."""
    personal = pc.home / "OneDrive"
    business = pc.root / "C" / "Users" / "Zoe Smith" / "OneDrive - Contoso"
    personal.mkdir()
    business.mkdir()
    pc.reg.values = {r"Software\Microsoft\OneDrive\Accounts\Personal": {"UserFolder": str(personal)},
                     r"Software\Microsoft\OneDrive\Accounts\Business1": {"UserFolder": str(business)}}
    pc.env["OneDriveCommercial"] = str(business)           # the same folder named twice is still one place
    got = [(p["name"], p["kind"]) for p in pc.browser().places() if p["id"].startswith("onedrive")]
    assert sorted(got) == [("OneDrive", "cloud"), ("OneDrive (Contoso)", "cloud")]


def test_onedrive_moved_outside_the_profile_is_a_place_because_the_sync_app_named_it(pc):
    elsewhere = pc.root / "D" / "My OneDrive"
    elsewhere.mkdir(parents=True)
    (elsewhere / "m.stl").write_text("s")
    pc.reg.values = {r"Software\Microsoft\OneDrive\Accounts\Personal": {"UserFolder": str(elsewhere)}}
    b = pc.browser()
    assert any(p["path"] == str(elsewhere.resolve()) and p["kind"] == "cloud" for p in b.places())
    assert b.model_file(str(elsewhere / "m.stl"))


def test_dropbox_personal_and_business_come_from_its_info_json(pc):
    """MUTATION: ignore ``business`` in info.json: a customer with both would see one of their two Dropboxes."""
    pers, biz = pc.root / "D" / "Dropbox", pc.root / "D" / "Dropbox (Work)"
    pers.mkdir(parents=True)
    biz.mkdir()
    pc.env["LOCALAPPDATA"] = str(pc.home / "AppData" / "Local")
    pc.texts[str(Path(pc.env["LOCALAPPDATA"]) / "Dropbox" / "info.json")] = json.dumps(
        {"personal": {"path": str(pers)}, "business": {"path": str(biz)}})
    names = sorted(p["name"] for p in pc.browser().places() if p["id"].startswith("dropbox"))
    assert names == ["Dropbox (business)", "Dropbox (personal)"]


def test_dropbox_with_one_account_is_just_dropbox_and_a_broken_info_json_is_ignored(pc):
    one = pc.home / "Dropbox"
    one.mkdir()
    pc.env["APPDATA"] = str(pc.home / "AppData" / "Roaming")
    pc.texts[str(Path(pc.env["APPDATA"]) / "Dropbox" / "info.json")] = "{not json"
    assert [p["name"] for p in pc.browser().places() if p["id"].startswith("dropbox")] == ["Dropbox"]   # the default folder


def test_google_drive_is_the_virtual_drive_named_google_drive_and_is_not_also_a_disk(pc):
    """Drive for desktop makes a drive letter whose volume label is "Google Drive". It is offered once, as Google Drive."""
    g = pc.drive("G", label="Google Drive")
    (g / "My Drive").mkdir()
    (g / "My Drive" / "bracket.stl").write_text("s")
    b = pc.browser()
    gd = [p for p in b.places() if p["name"] == "Google Drive"]
    assert len(gd) == 1 and gd[0]["kind"] == "cloud" and gd[0]["path"] == str(g.resolve())
    assert not any(p["kind"] == "drive" for p in b.places())
    assert b.model_file(str(g / "My Drive" / "bracket.stl"))


def test_icloud_drive_default_folders_in_the_profile(pc):
    (pc.home / "iCloudDrive").mkdir()
    assert [p["name"] for p in pc.browser().places() if p["id"] == "icloud"] == ["iCloud Drive"]


def test_nothing_is_invented_when_no_cloud_app_is_installed(pc):
    assert [p for p in pc.browser().places() if p["kind"] in ("cloud", "drive")] == []


def test_a_default_named_folder_that_links_outside_the_profile_is_not_trusted(pc, tmp_path):
    """MUTATION: treat every detected folder as trusted. ``~/Dropbox`` as a junction to a system folder must not become shareable
    (people do make such links); only a path a sync app NAMED may live outside the profile."""
    import os
    target = pc.root / "C" / "Windows"
    (target / "x.stl").write_text("s")
    try:
        os.symlink(target, pc.home / "Dropbox", target_is_directory=True)
    except OSError:
        pytest.skip("cannot make a symlink here")
    b = pc.browser()
    assert not any(p["id"] == "dropbox" for p in b.places())
    with pytest.raises(FileBrowseError):
        b.model_file(str(pc.home / "Dropbox" / "x.stl"))


# ---- drives ------------------------------------------------------------------------------------------------
def test_other_local_drives_are_places_but_the_system_drive_network_and_optical_are_not(pc):
    """MUTATION: drop the ``system_root`` comparison (the whole of C:, Windows and Program Files included, becomes browsable) or
    admit ``DRIVE_REMOTE`` / ``DRIVE_CDROM``."""
    pc.drive("C", label="Windows")
    pc.drive("D", label="Models")
    pc.drive("E", kind=DRIVE_REMOVABLE, label="")
    pc.drive("Z", kind=DRIVE_REMOTE, label="share")
    pc.drive("F", kind=DRIVE_CDROM, label="DVD")
    drives = [p for p in pc.browser().places() if p["kind"] == "drive"]
    assert sorted(p["name"] for p in drives) == sorted(
        [f"Models ({str(pc.root / 'D')[:2]})", f"Removable Disk ({str(pc.root / 'E')[:2]})"])
    assert not any(p["path"] == str((pc.root / "C").resolve()) for p in pc.browser().places())


def test_a_drive_root_lists_but_hides_its_recycle_bin_and_volume_records(pc):
    d = pc.drive("D", label="Models")
    for n in ("$RECYCLE.BIN", "System Volume Information", "Prints"):
        (d / n).mkdir()
    (d / "Prints" / "a.stl").write_text("s")
    b = pc.browser()
    drive = next(p for p in b.places() if p["kind"] == "drive")
    assert [e["name"] for e in b.list_dir(drive["path"])["entries"]] == ["Prints"]
    with pytest.raises(FileBrowseError) as ei:
        b.list_dir(str(d / "$RECYCLE.BIN"))
    assert ei.value.status == 403
    assert b.model_file(str(d / "Prints" / "a.stl"))


def test_a_drive_that_will_not_list_is_skipped_and_the_rest_still_work(pc):
    def boom():
        raise OSError("device not ready")
    w = pc.places()
    w.drives = boom
    (pc.home / "Dropbox").mkdir()
    b = FileBrowser(home=pc.home, volumes=pc.root / "v", extra=[], windows=w)
    assert [p["id"] for p in b.places() if p["kind"] == "cloud"] == ["dropbox"]


def test_a_files_outside_every_place_is_still_refused(pc):
    pc.drive("D", label="Models")
    outside = pc.root / "E" / "secret.stl"
    outside.parent.mkdir()
    outside.write_text("s")
    with pytest.raises(FileBrowseError) as ei:
        pc.browser().model_file(str(outside))
    assert ei.value.status == 403


def test_the_filesystem_root_is_never_an_explicit_place(pc):
    """The W0 xfail, fixed: ``/`` resolves to a drive root on Windows and ``os.sep`` comparison missed it. MUTATION: compare with
    ``os.sep`` again (``real != os.sep``): on Windows the system drive's root becomes a place; here a root-shaped path is simulated."""
    import ntpath
    import posixpath
    from printerpilot_hub import filebrowse
    assert filebrowse._is_fs_root("/", posixpath) and not filebrowse._is_fs_root("/Users", posixpath)
    assert filebrowse._is_fs_root("C:\\", ntpath) and filebrowse._is_fs_root("D:\\", ntpath) and filebrowse._is_fs_root("\\", ntpath)
    assert not filebrowse._is_fs_root("C:\\Users", ntpath) and not filebrowse._is_fs_root("D:\\Models", ntpath)
    assert not filebrowse._is_fs_root(str(pc.home))
    assert [p for p in pc.browser(extra=["/"]).places() if p["id"].startswith("place-")] == []


# ---- case-insensitive matching, and junctions ----------------------------------------------------------------------
def test_appdata_hiding_ignores_the_case_of_the_home_path(pc, monkeypatch):
    """MUTATION: compare ``real == self.home`` again in ``_hidden_names``. Windows paths ignore case, so a home spelled in another
    case must still hide AppData. (``os.path.normcase`` is lower-casing here, as on Windows.)"""
    import os
    monkeypatch.setattr(os.path, "normcase", lambda p: str(p).lower())
    b = pc.browser()
    b.places()
    from printerpilot_hub.filebrowse import _WIN_HIDDEN_IN_HOME
    assert b._hidden_names(str(pc.home).upper()) == _WIN_HIDDEN_IN_HOME
    assert b._hidden_names(str(pc.home / "Desktop")) == frozenset()


class _Entry:
    """A directory entry that is a Windows junction: not a symlink to Python, but flagged as a reparse point."""

    def __init__(self, real, reparse):
        self._real, self.name, self.path = real, real.name, str(real)
        self._reparse = reparse

    def is_symlink(self):
        return False

    def stat(self, follow_symlinks=True):
        st = self._real.stat()
        if follow_symlinks:
            return st
        return type("St", (), {"st_file_attributes": 0x400 if self._reparse else 0, "st_mode": st.st_mode})()


class _Scan:
    def __init__(self, entries):
        self.entries = entries

    def __enter__(self):
        return iter(self.entries)

    def __exit__(self, *a):
        return False


def test_a_junction_that_leads_outside_every_place_is_not_listed_but_one_that_stays_inside_is(pc, monkeypatch):
    """MUTATION: make ``_is_link`` return ``de.is_symlink()`` only (the pre-W4 rule). A junction is not a symlink to Python, so a
    link such as ``~/Desktop/Work`` -> ``C:\\Windows`` would be listed and its files browsable."""
    import os
    outside = pc.root / "C" / "Windows" / "System32"
    outside.mkdir(parents=True)
    (outside / "x.stl").write_text("s")
    (pc.home / "Desktop" / "inside").mkdir()
    (pc.home / "Desktop" / "inside" / "a.stl").write_text("s")
    desktop = pc.home / "Desktop"
    entries = [_Entry(outside, reparse=True), _Entry(desktop / "inside", reparse=True), _Entry(desktop / "benchy.3mf", reparse=False)]
    # the junction is at <Desktop>\\Work but resolves to the outside folder
    real_realpath = os.path.realpath
    work = str(desktop / "Work")
    monkeypatch.setattr(os.path, "realpath", lambda p, *a, **k: str(outside) if str(p) == work else real_realpath(p, *a, **k))
    entries[0].name = "Work"
    b = pc.browser()
    real_scandir = os.scandir
    monkeypatch.setattr(os, "scandir", lambda p: _Scan(entries) if str(p) == str(desktop.resolve()) else real_scandir(p))
    names = [e["name"] for e in b.list_dir(str(desktop.resolve()))["entries"]]
    assert "Work" not in names
    assert "inside" in names and "benchy.3mf" in names
