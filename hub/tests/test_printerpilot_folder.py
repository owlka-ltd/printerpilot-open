"""The PrinterPilot folder: the one place a customer's work lives, and the move / copy / leave question.

THE RULES THESE TESTS PIN, most important first (each docstring names the MUTATION that must turn it red):
  * a MOVE THAT FAILS PARTWAY leaves the original exactly where it was, untouched, and nothing half-written behind;
  * a name already taken at the destination is NEVER overwritten: the new file gets the next free name and the
    answer says so;
  * a file the customer left where it is (or that lives in their PrinterPilot folder) SURVIVES a Library delete;
  * opening a file never moves or copies anything; only an explicit choice does;
  * the answer is remembered per file, can be forgotten, and a moved file is still found at its new place;
  * Recent files is a real record: the last 20 files that still exist, newest first.

Clear `__pycache__` and run one mutation at a time: a same-second .pyc makes a revert-check lie.
"""
import errno
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from aiohttp import FormData
from aiohttp.test_utils import TestClient, TestServer

from printerpilot_hub import safe_files
from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.executor import Executor
from printerpilot_hub.filebrowse import FileBrowser
from printerpilot_hub.folder import FolderError, PrinterPilotFolder
from printerpilot_hub.library import LibraryStore
from printerpilot_hub.manager import Manager
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import Context, build_app

ORIGINAL = b"MY-ONLY-COPY-" * 500


@pytest.fixture
def mac(tmp_path, monkeypatch):
    """A fake Mac: a home with Desktop and Downloads, and the PrinterPilot folder under Documents."""
    root = tmp_path.resolve()
    home = root / "home"
    for d in ("Desktop", "Downloads"):
        (home / d).mkdir(parents=True)
    folder = home / "Documents" / "PrinterPilot"
    monkeypatch.setenv("PRINTERPILOT_FOLDER_DIR", str(folder))
    files = FileBrowser(home=home, volumes=root / "Volumes", extra=[])
    lib = LibraryStore()
    pp = PrinterPilotFolder(files, lib)

    def make(where: str, name: str, data: bytes = ORIGINAL) -> Path:
        p = home / where / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return p

    return SimpleNamespace(home=home, folder=folder, files=files, lib=lib, pp=pp, make=make, root=root)


def folder_contents(folder: Path) -> list[str]:
    """Every entry, hidden part files included: a half-written file left behind is a failure too."""
    return sorted(p.name for p in folder.iterdir()) if folder.exists() else []


# ---- 1. a failed move leaves the original intact --------------------------------------------------------------
def _fail_during_write(monkeypatch):
    def boom(fd):
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(safe_files.os, "fsync", boom)


def _corrupt_the_copy(monkeypatch):
    real = os.fsync

    def bad(fd):
        os.write(fd, b"!")            # one extra byte lands in the copy
        real(fd)
    monkeypatch.setattr(safe_files.os, "fsync", bad)


def _corrupt_same_size(monkeypatch):
    real = os.fsync

    def flip(fd):
        here = os.lseek(fd, 0, os.SEEK_CUR)      # os.pwrite does not exist on Windows: seek, write, and put the position back
        os.lseek(fd, 0, os.SEEK_SET)
        os.write(fd, b"?")        # one byte CHANGED, the length is identical: only the hash can tell
        os.lseek(fd, here, os.SEEK_SET)
        real(fd)
    monkeypatch.setattr(safe_files.os, "fsync", flip)


def _original_edited_mid_copy(monkeypatch, src):
    real = os.fsync

    def edit(fd):
        real(fd)
        os.utime(src, ns=(1, 1))      # somebody saved the original while it was being copied
    monkeypatch.setattr(safe_files.os, "fsync", edit)


@pytest.mark.parametrize("how", ["disk_full", "corrupt_copy", "same_size_corruption", "original_edited"])
def test_a_move_that_fails_while_copying_leaves_the_original_untouched(mac, monkeypatch, how):
    """MUTATION: in `choose`, call `src.unlink()` BEFORE `stage_copy`/`publish` have succeeded; or in `stage_copy`
    delete ONLY the hash comparison (`h_dst.digest() != h_src.digest() or`: the `same_size_corruption` case is the
    one that goes red, because the size check alone cannot see it) or the size/mtime recheck. The
    original must still be there with every byte, no copy may be left in the folder, no part file, and no
    remembered answer."""
    src = mac.make("Desktop", "benchy.3mf")
    mtime = src.stat().st_mtime_ns
    if how == "disk_full":
        _fail_during_write(monkeypatch)
    elif how == "corrupt_copy":
        _corrupt_the_copy(monkeypatch)
    elif how == "same_size_corruption":
        _corrupt_same_size(monkeypatch)
    else:
        _original_edited_mid_copy(monkeypatch, src)
        mtime = 1
    with pytest.raises(FolderError) as e:
        mac.pp.choose(str(src), "move")
    assert e.value.status == 500 and e.value.reason
    assert src.read_bytes() == ORIGINAL
    if how != "original_edited":
        assert src.stat().st_mtime_ns == mtime
    assert folder_contents(mac.folder) == []
    assert mac.pp.choices() == []
    assert mac.lib.list_models() == []


def test_a_move_whose_original_cannot_be_removed_changes_nothing(mac, monkeypatch):
    """MUTATION: in `choose` drop the rollback after a failed `src.unlink()` (leave the copy and the record). The
    customer would be told the move failed while a second copy sat in their folder and a record said it had
    succeeded. Original intact, folder empty, nothing remembered, and the error says the file is where it was."""
    src = mac.make("Desktop", "benchy.3mf")
    real_unlink = Path.unlink

    def unlink(self, *a, **k):
        if self == src:
            raise PermissionError(errno.EACCES, "Permission denied")
        return real_unlink(self, *a, **k)
    monkeypatch.setattr(Path, "unlink", unlink)
    # The product deletes through hostos, which on Windows calls os.unlink directly (and retries a refusal). Make the file
    # unremovable there too, by the same means a customer's open file would be, and do not wait for the retries.
    from printerpilot_hub import hostos
    real_os_unlink = os.unlink

    def os_unlink(p, *a, **k):
        if Path(p) == src:
            raise PermissionError(errno.EACCES, "Permission denied")
        return real_os_unlink(p, *a, **k)
    monkeypatch.setattr(os, "unlink", os_unlink)
    monkeypatch.setattr(hostos, "RETRY_DELAYS_S", (0.0, 0.0))
    with pytest.raises(FolderError) as e:
        mac.pp.choose(str(src), "move")
    assert "still where it was" in e.value.fix
    assert src.read_bytes() == ORIGINAL
    assert folder_contents(mac.folder) == []
    assert mac.pp.choices() == []


@pytest.mark.parametrize("choice", ["move", "copy"])
def test_if_the_answer_cannot_be_recorded_nothing_is_moved(mac, monkeypatch, choice):
    """MUTATION: in `choose`, drop the `_unlink(final)` after a failed `_record` (the verified copy stays in the
    folder with no record of it), or remove the original BEFORE `_record` succeeds. A move nobody wrote down is a
    file the customer cannot be shown again: the original stays, and the folder is as it was."""
    src = mac.make("Desktop", "benchy.3mf")

    def cannot_save(self, doc):
        raise FolderError(500, "The hub could not save its list of your files.", "Check the hub's disk.")
    monkeypatch.setattr(PrinterPilotFolder, "_save", cannot_save)
    with pytest.raises(FolderError):
        mac.pp.choose(str(src), choice)
    assert src.read_bytes() == ORIGINAL
    assert folder_contents(mac.folder) == []


def _after_record(monkeypatch, action):
    """Run `action` at the moment between "the answer is recorded" and "the original is removed"."""
    real = PrinterPilotFolder._record

    def record(self, doc, key, choice, final):
        real(self, doc, key, choice, final)
        action()
    monkeypatch.setattr(PrinterPilotFolder, "_record", record)


def test_an_original_that_vanishes_before_the_unlink_means_the_move_succeeded(mac, monkeypatch):
    """MUTATION: catch `FileNotFoundError` with the generic `except OSError` rollback in `choose` (delete `final` and
    the record). A cloud-sync client removed the original between the verify and the unlink, so the copy in the
    folder is the ONLY copy: it must survive, the record must stand, and the answer must be a success."""
    src = mac.make("Desktop", "benchy.3mf")
    _after_record(monkeypatch, src.unlink)
    out = mac.pp.choose(str(src), "move")
    assert Path(out["path"]).read_bytes() == ORIGINAL
    assert folder_contents(mac.folder) == ["benchy.3mf"]
    assert [c["choice"] for c in mac.pp.choices()] == ["move"]
    assert mac.pp.open(str(src))["decision"] == "remembered"


def test_an_original_edited_after_the_verify_is_not_removed(mac, monkeypatch):
    """MUTATION: delete the re-stat against `before` ahead of `src.unlink()`. An edit saved after the copy was
    verified would be deleted with the original. The original keeps its edit; nothing is recorded or left behind."""
    src = mac.make("Desktop", "benchy.3mf")
    _after_record(monkeypatch, lambda: (src.write_bytes(ORIGINAL + b"LATEST EDIT"), os.utime(src, ns=(5, 5))))
    with pytest.raises(FolderError) as e:
        mac.pp.choose(str(src), "move")
    assert "nothing was changed" in e.value.reason and "latest edit" in e.value.fix
    assert src.read_bytes() == ORIGINAL + b"LATEST EDIT"
    assert folder_contents(mac.folder) == [] and mac.pp.choices() == []


def test_a_crashed_copys_part_file_is_swept_but_a_live_one_is_not(mac):
    """MUTATION: remove `sweep_stale_parts` from `ensure`. A part file from a crash is a partial copy of the
    customer's file (and iCloud would upload it); one under an hour old may be a copy in progress."""
    mac.folder.mkdir(parents=True)
    old, fresh = mac.folder / ".pp-incoming-old.part", mac.folder / ".pp-incoming-fresh.part"
    old.write_bytes(b"x"); fresh.write_bytes(b"x")
    os.utime(old, (time.time() - 7200,) * 2)
    mac.pp.ensure()
    assert not old.exists() and fresh.exists()


def test_a_folder_macos_refuses_is_explained_not_hidden(mac, monkeypatch):
    """MUTATION: in `ensure` go back to a bare `raise` without `folder_unusable`. The customer must be told it is
    a macOS permission and where to grant it."""
    real = Path.mkdir

    def mkdir(self, *a, **k):
        if self == mac.folder:
            raise PermissionError(errno.EPERM, "Operation not permitted")
        return real(self, *a, **k)
    monkeypatch.setattr(Path, "mkdir", mkdir)
    with pytest.raises(FolderError) as e:
        mac.pp.ensure()
    assert "Privacy & Security" in e.value.fix and "Documents" in e.value.fix


def test_a_successful_move_really_moves(mac):
    """MUTATION: skip `src.unlink()` for "move" (making it a copy). The original must be gone, the file in the
    folder byte-identical."""
    src = mac.make("Desktop", "benchy.3mf")
    out = mac.pp.choose(str(src), "move")
    assert not src.exists()
    assert Path(out["path"]).parent == mac.folder.resolve() and Path(out["path"]).read_bytes() == ORIGINAL
    assert folder_contents(mac.folder) == ["benchy.3mf"]          # and no part file left behind


def test_a_copy_leaves_the_original_alone(mac):
    """MUTATION: make "copy" unlink the source. The original must still be there, untouched."""
    src = mac.make("Desktop", "benchy.3mf")
    out = mac.pp.choose(str(src), "copy")
    assert src.read_bytes() == ORIGINAL and Path(out["path"]).read_bytes() == ORIGINAL
    assert Path(out["path"]) != src


# ---- 2. a collision never overwrites ---------------------------------------------------------------------------
@pytest.mark.parametrize("hard_links", [True, False], ids=["hard-links", "no-hard-links"])
@pytest.mark.parametrize("choice", ["move", "copy"])
def test_a_name_already_taken_is_never_overwritten(mac, monkeypatch, hard_links, choice):
    """MUTATION: in `safe_files.publish` replace the `os.link` / exclusive-create with `os.replace(part, dest)`.
    The file already in the folder must keep its own bytes, the new one gets the next free name, and the answer
    says what happened. Run both with and without hard links: the fallback path must not overwrite either."""
    mac.folder.mkdir(parents=True)
    existing = mac.folder / "benchy.3mf"
    existing.write_bytes(b"THE-FILE-ALREADY-HERE")
    src = mac.make("Desktop", "benchy.3mf")
    if not hard_links:
        def nolink(a, b, *x, **k):
            raise OSError(errno.EPERM, "Operation not permitted")
        monkeypatch.setattr(safe_files.os, "link", nolink)
    out = mac.pp.choose(str(src), choice)
    assert existing.read_bytes() == b"THE-FILE-ALREADY-HERE"
    assert out["path"] == str(mac.folder.resolve() / "benchy 2.3mf") and out["renamed"] is True
    assert Path(out["path"]).read_bytes() == ORIGINAL
    assert any("already in the folder" in n and "Nothing was replaced" in n for n in out["notes"])
    assert folder_contents(mac.folder) == ["benchy 2.3mf", "benchy.3mf"]


def test_the_third_file_of_a_name_gets_the_next_number(mac):
    """MUTATION: in `_candidates` stop counting past 2 (always yield "name 2"). A third same-named file would
    collide with the second."""
    for i, where in enumerate(("Desktop", "Downloads", "Desktop/Prints")):
        mac.make(where, "benchy.3mf", b"v%d" % i)
    for where in ("Desktop", "Downloads", "Desktop/Prints"):
        mac.pp.choose(str(mac.home / where / "benchy.3mf"), "copy")
    assert folder_contents(mac.folder) == ["benchy 2.3mf", "benchy 3.3mf", "benchy.3mf"]
    assert (mac.folder / "benchy.3mf").read_bytes() == b"v0"
    assert (mac.folder / "benchy 3.3mf").read_bytes() == b"v2"


def test_the_prompt_forecasts_a_collision_before_the_choice(mac):
    """MUTATION: drop the `clash` text from `_options`. The customer must read, BEFORE choosing, that a file of
    that name is already in the folder and what this one will be called."""
    mac.folder.mkdir(parents=True)
    (mac.folder / "benchy.3mf").write_bytes(b"x")
    src = mac.make("Desktop", "benchy.3mf")
    opts = {o["choice"]: o for o in mac.pp.open(str(src))["options"]}
    assert "benchy 2.3mf" in opts["move"]["consequence"] and "benchy 2.3mf" in opts["copy"]["consequence"]
    assert opts["move"]["result_name"] == "benchy 2.3mf"
    assert not (mac.folder / "benchy 2.3mf").exists()                # a forecast only


# ---- 3. a file left in place, or in the folder, survives a Library delete -------------------------------------
@pytest.fixture
async def hub(mac, tmp_path):
    store = RecordingStore(min_free_bytes=1)
    mgr = Manager(MemoryStore(), store=store)
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=store, tokens=TokenStore(), started=time.time(), library=mac.lib, files=mac.files)
    token = ctx.tokens.create("test")
    c = TestClient(TestServer(build_app(ctx)))
    await c.start_server()
    c.h = {"Authorization": f"Bearer {token}"}
    c.ctx = ctx
    yield c
    await ctx.cameras.close()
    await c.close()
    store.close()


async def library(hub):
    return (await (await hub.get("/v1/library", headers=hub.h)).json())["items"]


async def choose_over_http(hub, path, choice):
    r = await hub.post("/v1/folder/choose", json={"path": str(path), "choice": choice}, headers=hub.h)
    assert r.status == 200, await r.text()
    return await r.json()


async def test_a_file_left_where_it_is_survives_a_library_delete(mac, hub):
    """MUTATION: in `LibraryStore.delete` remove the `_loc(entry) != LOC_STORED` early return, so every entry goes
    through the delete-the-folder path; or make `register` store "in_place" entries as "stored". The customer's
    file on the Desktop must still be there with every byte after they remove it from the Library."""
    src = mac.make("Desktop", "benchy.3mf")
    out = await choose_over_http(hub, src, "leave")
    [item] = await library(hub)
    assert item["id"] == out["library"]["id"] and item["location"] == "in_place" and item["path"] == str(src)
    assert "does not delete the file" in item["detail"] and "Desktop" in item["detail"]
    r = await hub.delete(f"/v1/library/models/{item['id']}", headers=hub.h)
    assert r.status == 204
    assert src.read_bytes() == ORIGINAL
    assert await library(hub) == []


@pytest.mark.parametrize("choice", ["move", "copy"])
async def test_a_file_in_the_printerpilot_folder_survives_a_library_delete(mac, hub, choice):
    """MUTATION: as above, for the folder location. The customer's own file in their PrinterPilot folder is deleted
    by them, in Finder; removing it from the Library list must not do it."""
    src = mac.make("Desktop", "benchy.3mf")
    out = await choose_over_http(hub, src, choice)
    [item] = await library(hub)
    assert item["location"] == "folder" and "PrinterPilot folder" in item["detail"]
    assert (await hub.delete(f"/v1/library/models/{item['id']}", headers=hub.h)).status == 204
    assert Path(out["path"]).read_bytes() == ORIGINAL


async def test_a_stored_copy_is_still_deleted_by_a_library_delete(mac, hub, monkeypatch, tmp_path):
    """The other half, so the early return cannot swallow everything. MUTATION: make `delete` return early for
    every location. The hub's own stored copy (used when the folder cannot be written) is removed with its entry,
    and the customer can tell it apart: `location` is "stored" and the words say deleting removes the copy."""
    blocker = tmp_path / "blk"
    blocker.write_text("x")
    monkeypatch.setenv("PRINTERPILOT_FOLDER_DIR", str(blocker / "PrinterPilot"))
    f = FormData()
    f.add_field("metadata", json.dumps({"client_id": "c1", "kind": "file", "filename": "Vase.stl"}), content_type="application/json")
    f.add_field("file", b"solid", filename="Vase.stl", content_type="application/octet-stream")
    assert (await hub.post("/v1/library/models", data=f, headers=hub.h)).status == 201
    [item] = await library(hub)
    assert item["location"] == "stored" and "deletes this copy" in item["detail"]
    stored = Path(item["path"])
    assert stored.is_file()
    assert (await hub.delete(f"/v1/library/models/{item['id']}", headers=hub.h)).status == 204
    assert not stored.exists()


async def test_a_download_that_cannot_use_the_folder_says_why_and_where_to_grant_access(mac, hub, monkeypatch):
    """MUTATION: in `LibraryStore._place`'s fallback drop `folder_problem` (or the detail text that shows it). The
    download is kept in the hub's hidden copy, but the customer is told the folder was not used, why, and where
    to allow access, in the answer to the add AND in every later list."""
    real = Path.mkdir

    def mkdir(self, *a, **k):
        if self == mac.folder:
            raise PermissionError(errno.EPERM, "Operation not permitted")
        return real(self, *a, **k)
    monkeypatch.setattr(Path, "mkdir", mkdir)
    f = FormData()
    f.add_field("metadata", json.dumps({"client_id": "cp", "kind": "file", "filename": "Vase.stl"}), content_type="application/json")
    f.add_field("file", b"downloaded", filename="Vase.stl", content_type="application/octet-stream")
    r = await hub.post("/v1/library/models", data=f, headers=hub.h)
    assert r.status == 201
    item = await r.json()
    assert item["location"] == "stored" and Path(item["path"]).read_bytes() == b"downloaded"
    for d in (item["detail"], (await library(hub))[0]["detail"]):
        assert "NOT in your PrinterPilot folder" in d and "Privacy & Security" in d


async def test_a_download_lands_in_the_printerpilot_folder_and_never_replaces_a_file(mac, hub):
    """MUTATION: in `LibraryStore._place` go back to storing under the hub's data directory; or let it publish with
    `os.replace`. A model added through the share sheet is kept where the customer can see it, and a file already
    called that is not overwritten."""
    mac.folder.mkdir(parents=True)
    (mac.folder / "Vase.stl").write_bytes(b"THEIRS")
    f = FormData()
    f.add_field("metadata", json.dumps({"client_id": "c9", "kind": "file", "filename": "Vase.stl"}), content_type="application/json")
    f.add_field("file", b"downloaded", filename="Vase.stl", content_type="application/octet-stream")
    r = await hub.post("/v1/library/models", data=f, headers=hub.h)
    item = await r.json()
    assert item["location"] == "folder" and Path(item["path"]) == mac.folder.resolve() / "Vase 2.stl"
    assert (mac.folder / "Vase.stl").read_bytes() == b"THEIRS" and (mac.folder / "Vase 2.stl").read_bytes() == b"downloaded"
    recents = await (await hub.get("/v1/folder/recents", headers=hub.h)).json()
    assert [i["name"] for i in recents["items"]] == ["Vase 2.stl"]       # a download is work done


# ---- 4. opening never moves anything ---------------------------------------------------------------------------
def test_opening_a_file_from_elsewhere_asks_and_touches_nothing(mac):
    """MUTATION: have `open` call `choose` (or copy "to be helpful"). Opening must only report: the original is
    where it was, the folder has nothing, and the three answers come with what each one DOES."""
    src = mac.make("Downloads", "dragon.3mf")
    out = mac.pp.open(str(src))
    assert out["decision"] == "ask" and out["path"] == str(src)
    assert [o["choice"] for o in out["options"]] == ["move", "copy", "leave"]
    c = {o["choice"]: o["consequence"] for o in out["options"]}
    assert "leaves Downloads" in c["move"] and "Every future edit is made there" in c["move"]
    assert "untouched" in c["copy"] and "edit is made on the copy" in c["copy"]
    assert "Nothing is moved or copied" in c["leave"] and "not kept in your PrinterPilot folder" in c["leave"]
    assert src.read_bytes() == ORIGINAL
    assert folder_contents(mac.folder) == []
    assert mac.pp.choices() == [] and mac.lib.list_models() == []


def test_a_file_already_in_the_folder_is_not_asked_about(mac):
    """MUTATION: remove the `_inside(src, folder)` test in `open`. A file already in the PrinterPilot folder has
    nothing to decide."""
    mac.folder.mkdir(parents=True)
    f = mac.folder / "mine.stl"
    f.write_bytes(b"x")
    out = mac.pp.open(str(f))
    assert out["decision"] == "in_folder" and out["path"] == str(f)


def test_moving_from_a_cloud_drive_says_it_leaves_the_drive_too(mac):
    """MUTATION: drop the `cloud` clause in `_options`. Moving a file out of Google Drive removes it on every device
    that syncs it, which the customer must read BEFORE choosing."""
    gd = mac.home / "Library" / "CloudStorage" / "GoogleDrive-alex@example.com" / "My Drive"
    gd.mkdir(parents=True)
    f = gd / "gear.stl"
    f.write_bytes(b"x")
    opts = {o["choice"]: o["consequence"] for o in mac.pp.open(str(f))["options"]}
    assert "Google Drive" in opts["move"] and "every device" in opts["move"]
    assert "every device" not in opts["copy"]


def test_a_move_of_a_shortcut_is_refused(mac):
    """MUTATION: remove the `os.path.islink(raw)` guard. Moving the target would leave the customer's shortcut
    pointing at nothing."""
    real = mac.make("Documents/Elsewhere", "gear.stl")
    link = mac.home / "Desktop" / "gear.stl"
    link.symlink_to(real)
    with pytest.raises(FolderError) as e:
        mac.pp.choose(str(link), "move")
    assert e.value.status == 422 and "shortcut" in e.value.reason
    assert real.read_bytes() == ORIGINAL and link.is_symlink()


# ---- 5. the answer is remembered per file ---------------------------------------------------------------------
@pytest.mark.parametrize("choice", ["move", "copy", "leave"])
def test_the_same_file_opened_twice_asks_once(mac, choice):
    """MUTATION: drop the `doc["choices"].get(real)` lookup in `open`. The second open must not ask, and must say
    where to work on the file."""
    src = mac.make("Desktop", "benchy.3mf")
    chosen = mac.pp.choose(str(src), choice)
    again = mac.pp.open(str(src))
    assert again["decision"] == "remembered" and again["choice"] == choice and again["path"] == chosen["path"]
    if choice == "leave":
        assert again["path"] == str(src)
    else:
        assert Path(again["path"]).parent == mac.folder.resolve()


def test_a_moved_file_is_found_at_its_new_place_when_the_old_path_is_opened_again(mac):
    """MUTATION: make `open` check the file exists (`model_file`) BEFORE looking up the remembered answer. After a
    move the original path is gone, and a stale browser listing would answer "not there any more" for a file the
    customer still has."""
    src = mac.make("Desktop", "benchy.3mf")
    chosen = mac.pp.choose(str(src), "move")
    assert not src.exists()
    out = mac.pp.open(str(src))
    assert out["decision"] == "remembered" and out["path"] == chosen["path"]


def test_a_second_answer_for_the_same_file_is_refused_until_the_first_is_reset(mac):
    """MUTATION: drop the 409. A second "move" of a file already copied would put a second version in the folder
    beside the one being edited."""
    src = mac.make("Desktop", "benchy.3mf")
    mac.pp.choose(str(src), "copy")
    with pytest.raises(FolderError) as e:
        mac.pp.choose(str(src), "move")
    assert e.value.status == 409
    assert src.exists() and folder_contents(mac.folder) == ["benchy.3mf"]


def test_the_answer_can_be_changed_later(mac):
    """MUTATION: make `forget` also delete the file, or leave the record. Forgetting moves and deletes nothing, and
    the next open asks again. It works from the original path or the file's current path."""
    src = mac.make("Desktop", "benchy.3mf")
    chosen = mac.pp.choose(str(src), "copy")
    out = mac.pp.forget(chosen["path"])                  # by where it lives now
    assert out["forgotten"] is True and src.exists() and Path(chosen["path"]).exists()
    assert mac.pp.choices() == []
    assert mac.pp.open(str(src))["decision"] == "ask"
    with pytest.raises(FolderError) as e:
        mac.pp.forget(str(src))
    assert e.value.status == 404


def test_a_remembered_answer_whose_file_is_gone_asks_again_and_says_why(mac):
    """MUTATION: return the stale remembered path without checking it exists. The customer deleted their copy in
    Finder ("until they explicitly delete it"); they must be asked again, with the reason, not handed a dead path."""
    src = mac.make("Desktop", "benchy.3mf")
    chosen = mac.pp.choose(str(src), "copy")
    Path(chosen["path"]).unlink()
    out = mac.pp.open(str(src))
    assert out["decision"] == "ask" and "not there now" in out["note"]
    again = mac.pp.choose(str(src), "copy")              # and the stale record is replaced, not a 409
    assert Path(again["path"]).read_bytes() == ORIGINAL


# ---- 6. Recent files is a real record --------------------------------------------------------------------------
def test_recents_are_the_last_twenty_files_that_exist_newest_first(mac):
    """MUTATION: drop the `limit` cut, or the `is_file()` skip, or the newest-first insert in `touch`. The door
    promises "the last 20 you worked on": 25 files worked on gives exactly 20, newest first, and a deleted file is
    skipped BEFORE counting (so it does not eat a slot)."""
    mac.folder.mkdir(parents=True)
    made = []
    for i in range(25):
        f = mac.folder / f"part{i:02}.stl"
        f.write_bytes(b"x")
        mac.pp.open(str(f))
        made.append(f)
    made[24].unlink()                                    # the newest is deleted
    names = [r["name"] for r in mac.pp.recents()]
    assert len(names) == 20 and names[0] == "part23.stl" and names[-1] == "part04.stl"
    assert "part24.stl" not in names


def test_opening_the_same_file_again_moves_it_to_the_top_once(mac):
    """MUTATION: drop the de-duplication in `touch`. One file may appear once, as the newest."""
    mac.folder.mkdir(parents=True)
    a, b = mac.folder / "a.stl", mac.folder / "b.stl"
    a.write_bytes(b"x"); b.write_bytes(b"x")
    for f in (a, b, a):
        mac.pp.open(str(f))
    assert [r["name"] for r in mac.pp.recents()] == ["a.stl", "b.stl"]


def test_a_file_opened_straight_off_the_mac_is_in_recents(mac):
    """MUTATION: stop calling `touch` from `choose`. This is the file the old Library-derived list missed: opened
    off the Desktop, left where it is, never downloaded."""
    src = mac.make("Desktop", "benchy.3mf")
    mac.pp.choose(str(src), "leave")
    [r] = mac.pp.recents()
    assert r["path"] == str(src) and r["in_folder"] is False and "Desktop" in r["detail"]


def test_recents_follow_a_moved_file(mac):
    """MUTATION: stop calling `touch` from `choose`. A file opened, then moved in, must appear once at its new
    place; the dead entry at the old one is not listed."""
    src = mac.make("Desktop", "benchy.3mf")
    mac.pp.choose(str(src), "leave")
    mac.pp.forget(str(src))
    mac.pp.choose(str(src), "move")
    [r] = mac.pp.recents()
    assert r["path"].startswith(str(mac.folder.resolve())) and r["in_folder"] is True


# ---- 7. the folder is the top place, and nothing the browser refuses is reachable through it -------------------
def test_the_printerpilot_folder_is_the_first_place_and_only_once_it_exists(mac):
    """MUTATION: move the `put("printerpilot", ...)` after the Desktop loop, or list it when it is absent. The
    folder tops every list of places; an absent folder is never invented."""
    assert "printerpilot" not in [p["id"] for p in mac.files.places()]
    mac.pp.ensure()
    places = mac.files.places()
    assert places[0]["id"] == "printerpilot" and places[0]["path"] == str(mac.folder.resolve())
    assert [p["id"] for p in places].index("desktop") > 0


async def test_the_places_route_creates_the_folder_and_lists_it_first(mac, hub):
    r = await hub.get("/v1/files/places", headers=hub.h)
    places = (await r.json())["places"]
    assert places[0] == {"id": "printerpilot", "name": "PrinterPilot", "kind": "folder", "path": str(mac.folder.resolve())}
    assert mac.folder.is_dir()


@pytest.mark.parametrize("bad", ["/etc/hosts", "~/x.stl", "relative.stl", "/x/../etc/passwd.stl", ""])
def test_open_and_choose_cannot_reach_what_the_browser_refuses(mac, bad):
    """MUTATION: skip `files.model_file` (the browser's confinement) in `open` / `choose`. A path outside the
    customer's folders, or a hidden one, is refused and nothing is copied."""
    with pytest.raises(FolderError):
        mac.pp.open(bad)
    with pytest.raises(FolderError):
        mac.pp.choose(bad, "copy")
    assert folder_contents(mac.folder) == []


def test_a_hidden_file_cannot_be_adopted(mac):
    secret = mac.make(".ssh", "key.stl")
    with pytest.raises(FolderError) as e:
        mac.pp.choose(str(secret), "copy")
    assert e.value.status == 403
    assert folder_contents(mac.folder) == []


def test_a_damaged_state_file_is_an_error_not_an_empty_list(mac):
    """MUTATION: return the empty document on a ValueError in `_load`. That would forget which files were moved."""
    mac.pp.state_path.parent.mkdir(parents=True, exist_ok=True)
    mac.pp.state_path.write_text("{not json")
    with pytest.raises(FolderError) as e:
        mac.pp.choices()
    assert e.value.status == 500
    src = mac.make("Desktop", "benchy.3mf")
    with pytest.raises(FolderError):
        mac.pp.open(str(src))
    assert mac.pp.state_path.read_text() == "{not json"


def test_choice_must_be_one_of_the_three(mac):
    src = mac.make("Desktop", "benchy.3mf")
    for bad in ("delete", None, "MOVE", ""):
        with pytest.raises(FolderError) as e:
            mac.pp.choose(str(src), bad)
        assert e.value.status == 422
    assert src.exists() and folder_contents(mac.folder) == []


# ---- 8. the routes ---------------------------------------------------------------------------------------------
async def test_the_routes_round_trip_and_need_the_token(mac, hub):
    """MUTATION: add any of the routes to PUBLIC_PATHS, or change a key the app parses."""
    for method, path in (("get", "/v1/folder"), ("post", "/v1/folder/open"), ("post", "/v1/folder/choose"),
                         ("post", "/v1/folder/forget"), ("get", "/v1/folder/choices"), ("get", "/v1/folder/recents")):
        assert (await getattr(hub, method)(path)).status == 401, path
    info = await (await hub.get("/v1/folder", headers=hub.h)).json()
    assert info == {"path": str(mac.folder.resolve()), "name": "PrinterPilot", "exists": True}
    src = mac.make("Desktop", "benchy.3mf")
    ask = await (await hub.post("/v1/folder/open", json={"path": str(src)}, headers=hub.h)).json()
    assert ask["decision"] == "ask" and [o["choice"] for o in ask["options"]] == ["move", "copy", "leave"]
    done = await choose_over_http(hub, src, "copy")
    assert done["decision"] == "chosen" and done["choice"] == "copy" and done["renamed"] is False
    again = await (await hub.post("/v1/folder/open", json={"path": str(src)}, headers=hub.h)).json()
    assert again["decision"] == "remembered" and again["path"] == done["path"]
    ch = (await (await hub.get("/v1/folder/choices", headers=hub.h)).json())["choices"]
    assert ch == [{"origin": str(src), "path": done["path"], "name": "benchy.3mf", "choice": "copy",
                   "chosen_at": ch[0]["chosen_at"], "exists": True}]
    assert (await hub.post("/v1/folder/choose", json={"path": str(src), "choice": "move"}, headers=hub.h)).status == 409
    forgotten = await (await hub.post("/v1/folder/forget", json={"path": str(src)}, headers=hub.h)).json()
    assert forgotten["forgotten"] is True
    rec = (await (await hub.get("/v1/folder/recents", headers=hub.h)).json())["items"]
    assert rec[0]["name"] == "benchy.3mf" and set(rec[0]) == {"path", "name", "opened_at", "in_folder", "detail"}


@pytest.mark.parametrize("body", [b"not json", b"[]", b'{"choice":"copy"}'])
async def test_a_bad_body_is_a_422_with_words(mac, hub, body):
    for route in ("open", "choose", "forget"):
        r = await hub.post(f"/v1/folder/{route}", data=body, headers=hub.h)
        assert r.status == 422 and (await r.json())["reason"]


async def test_the_folder_routes_work_through_the_relay(mac, hub):
    """MUTATION: mark any of the folder routes `not_tunnelled`. They carry JSON only, so the phone must be able to
    use them away from home."""
    from printerpilot_hub.tunnel import call_route
    src = mac.make("Desktop", "benchy.3mf")
    status, body = await call_route(hub.server.app, "peer", "POST", "/v1/folder/open", None, {"path": str(src)})
    assert status == 200 and body["decision"] == "ask"
