"""Renaming and deleting a file in the PrinterPilot folder, and a CAD design landing in it.

WHY THESE EXIST. settling where his models live The Library listing on the Make screen collapses into the folder
listing -- and four working features lived in that Library listing and nowhere else. Two of them, swipe-to-delete and
long-press rename, needed the hub to be able to touch a file in the folder at all, which it could not: `library.delete`
deliberately never deletes a file in that folder and `library.rename` deliberately never touches a file's name.

Separately: a design built in the CAD engine lived ONLY in `<data>/cad/designs/<id>/`, under `~/.local/share`,
which is hidden. The one model the customer made themselves was the one model missing from the folder they look
in. `folder.place_design` is the fix and `CadService` calls it after every successful commit.

THE RULES PINNED HERE, most important first (each test names the MUTATION that must turn it red):
  * a DELETE IS A MOVE TO THE TRASH, never an unlink -- a mis-swipe has an undo the customer already knows;
  * a rename NEVER REPLACES a file already in the folder, and never changes what KIND of file it is;
  * a rename or delete may only ever touch a file INSIDE the PrinterPilot folder;
  * everything that remembered where the file was follows it: recents, a remembered move/copy/leave answer, and
    the Library entry;
  * ONE FILE PER DESIGN, not one per revision, and the first build never replaces a file already there;
  * a folder the mirror cannot write COSTS THE MIRROR, never the design.

Clear `__pycache__` and run one mutation at a time: a same-second .pyc makes a revert-check lie.
"""
import asyncio
import json
import logging
import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from printerpilot_hub import paths
from printerpilot_hub.filebrowse import FileBrowser
from printerpilot_hub.folder import FolderError, PrinterPilotFolder
from printerpilot_hub.library import LibraryStore

BYTES = b"THE-CUSTOMERS-ONLY-COPY-" * 500


@pytest.fixture
def mac(tmp_path, monkeypatch):
    """A fake Mac with a PrinterPilot folder under Documents, and a Trash of its own."""
    root = tmp_path.resolve()
    home = root / "home"
    (home / "Desktop").mkdir(parents=True)
    folder = home / "Documents" / "PrinterPilot"
    trash = root / "Trash"
    monkeypatch.setenv("PRINTERPILOT_FOLDER_DIR", str(folder))
    monkeypatch.setenv("PRINTERPILOT_TRASH_DIR", str(trash))
    files = FileBrowser(home=home, volumes=root / "Volumes", extra=[])
    lib = LibraryStore()
    pp = PrinterPilotFolder(files, lib)

    def in_folder(name: str, data: bytes = BYTES) -> Path:
        folder.mkdir(parents=True, exist_ok=True)
        p = folder / name
        p.write_bytes(data)
        return p

    def elsewhere(name: str, data: bytes = BYTES) -> Path:
        p = home / "Desktop" / name
        p.write_bytes(data)
        return p

    return SimpleNamespace(home=home, folder=folder, trash=trash, files=files, lib=lib, pp=pp,
                           in_folder=in_folder, elsewhere=elsewhere, root=root)


@pytest.fixture
async def hub(mac):
    """The real app, so the two new routes are exercised through HTTP and not only as methods."""
    from aiohttp.test_utils import TestClient, TestServer

    from printerpilot_hub.audit import AuditLog
    from printerpilot_hub.auth import TokenStore
    from printerpilot_hub.camera import CameraHub
    from printerpilot_hub.credentials import MemoryStore
    from printerpilot_hub.executor import Executor
    from printerpilot_hub.ledger import Ledger
    from printerpilot_hub.manager import Manager
    from printerpilot_hub.recorder import RecordingStore
    from printerpilot_hub.server import Context, build_app

    store = RecordingStore(min_free_bytes=1)
    mgr = Manager(MemoryStore(), store=store)
    ledger = Ledger(mac.root / "ledger.sqlite")
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()),
                  cameras=CameraHub(mgr.driver_for_camera), store=store, tokens=TokenStore(),
                  started=time.time(), library=mac.lib, files=mac.files, ledger=ledger)
    token = ctx.tokens.create("test")
    c = TestClient(TestServer(build_app(ctx)))
    await c.start_server()
    c.h = {"Authorization": f"Bearer {token}"}
    yield c
    await ctx.cameras.close()
    await c.close()
    ledger.close()
    store.close()


def names(d: Path) -> list[str]:
    return sorted(p.name for p in d.iterdir()) if d.exists() else []


# ---- 1. DELETING IS A MOVE TO THE TRASH ----------------------------------------------------------------------
def test_a_delete_moves_the_file_to_the_trash_and_never_unlinks_it(mac):
    """THE MOST IMPORTANT RULE IN THIS FILE. A swipe is one gesture, a mis-swipe is the ordinary accident, and
    these are files the customer dragged in from Finder with no other copy. So the bytes must still exist
    afterwards, somewhere the customer already knows how to look.

    MUTATION: replace `shutil.move` in `_move_out` with `src.unlink()`. The folder is still empty, so a test that
    only checked the folder would stay green -- which is why this asserts the BYTES are in the Trash.
    """
    f = mac.in_folder("Robin.3mf")

    out = mac.pp.delete(str(f))

    assert out["deleted"] is True and out["trashed"] is True
    assert not f.exists(), "it has left the folder"
    assert names(mac.trash) == ["Robin.3mf"]
    assert (mac.trash / "Robin.3mf").read_bytes() == BYTES, "the customer's bytes must survive a delete"
    assert "Trash" in out["note"], out["note"]


def test_a_delete_does_not_destroy_a_same_named_file_already_in_the_trash(mac):
    """The Trash very often holds a file of the same name -- an earlier version of the same model is the normal
    case. Moving the second one over it would destroy the undo for the first.

    MUTATION: in `_move_out`, move to `folder / src.name` instead of `safe_files.free_name(...)`. The first
    file's bytes are gone and this goes red.
    """
    mac.trash.mkdir(parents=True, exist_ok=True)
    (mac.trash / "Robin.3mf").write_bytes(b"THE-EARLIER-ONE")
    f = mac.in_folder("Robin.3mf")

    out = mac.pp.delete(str(f))

    assert (mac.trash / "Robin.3mf").read_bytes() == b"THE-EARLIER-ONE", "what was already in the Trash stays"
    assert Path(out["where"]).read_bytes() == BYTES
    assert names(mac.trash) == ["Robin.3mf", "Robin 2.3mf"] or names(mac.trash) == ["Robin 2.3mf", "Robin.3mf"]


def test_a_trash_that_cannot_be_used_still_moves_the_file_and_says_where(mac, monkeypatch):
    """A Trash on another volume, or one the hub may not write. The file must still exist and the answer must
    name where it went: "deleted" and "moved somewhere else" are different promises.

    MUTATION: make `_move_out` raise instead of trying `deleted_holding_dir()`. The customer is then told the
    delete failed for a file that is still sitting in their folder, or worse, it is unlinked.
    """
    # A Trash that cannot be a directory, which is what an unwritable or missing one looks like from `mkdir`.
    blocked = mac.root / "not-a-directory"
    blocked.write_bytes(b"x")
    monkeypatch.setenv("PRINTERPILOT_TRASH_DIR", str(blocked))
    f = mac.in_folder("Robin.3mf")

    out = mac.pp.delete(str(f))

    assert out["deleted"] is True and out["trashed"] is False
    held = paths.deleted_holding_dir()
    assert names(held) == ["Robin.3mf"]
    assert (held / "Robin.3mf").read_bytes() == BYTES
    assert "not deleted" in out["note"], out["note"]


def test_a_file_outside_the_folder_cannot_be_deleted_through_this_route(mac):
    """CONFINEMENT. These two routes exist for the one folder; a path to the customer's Desktop must be refused
    with the file untouched.

    MUTATION: drop the `_inside` check in `_folder_file`. Anything the file browser can reach becomes deletable
    from a swipe on a list that claims to be one folder.
    """
    f = mac.elsewhere("NotYours.3mf")

    with pytest.raises(FolderError) as e:
        mac.pp.delete(str(f))

    assert e.value.status == 422
    assert "PrinterPilot folder" in e.value.reason
    assert f.read_bytes() == BYTES, "nothing outside the folder is touched"


# ---- 1b. THE LISTING COUNTS EVERY KIND THE LIBRARY PUTS IN THE FOLDER ----------------------------------------
def test_the_listing_shows_a_step_or_obj_file_and_not_only_the_five_the_browser_knows(mac):
    """FOUND BY A REVIEW, not by a test. `list_dir`'s `is_model` is `.3mf/.stl/.gcode/.gco/.gc`, and
    `LIBRARY_ACCEPTED` also takes `.step`, `.stp` and `.obj` -- which `LibraryStore._place` puts straight INTO
    this folder. A STEP download from Printables therefore sat in the folder and this listing did not count it.

    That was already the "one file of twenty-four" bug in miniature. It is worse, because this listing is the
    ONLY list of his models on the Make screen: the file was in the folder, absent from the listing, and
    dropped from the Library list below as a file that was "in the folder".

    MUTATION: put `if not e.get("is_model"): continue` back in `files()`. The STEP, STP and OBJ rows disappear
    and the count under-reports by three.
    """
    mac.in_folder("Turnip.3mf")
    mac.in_folder("Bracket.step")
    mac.in_folder("Bracket2.stp")
    mac.in_folder("Scan.obj")
    mac.in_folder("notes.txt")                       # not a model: still not listed
    mac.in_folder("plate.gcode")

    items = mac.pp.files()["items"]

    assert {i["name"] for i in items} == {"Turnip.3mf", "Bracket.step", "Bracket2.stp", "Scan.obj", "plate.gcode"}
    by_name = {i["name"]: i for i in items}
    assert by_name["Bracket.step"]["kind"] == "step", "a row with no kind draws a blank icon"
    assert by_name["Scan.obj"]["kind"] == "obj"
    assert by_name["Bracket.step"]["kind_word"] == "STEP file"
    assert by_name["Scan.obj"]["has_thumbnail"] is False, "no slicer render can be inside an OBJ"
    assert by_name["Turnip.3mf"]["kind"] == "3mf", "and the five the browser knows are unchanged"


# ---- 2. RENAMING ---------------------------------------------------------------------------------------------
def test_a_rename_changes_the_file_on_disk_and_keeps_the_ending(mac):
    """A file in a folder has no display name, so renaming it means renaming it. The suffix is the customer's
    whether they type it or not.

    MUTATION: make `_name_for_rename` return the typed text unchanged. "Robin big" then becomes a file with no
    suffix, which the viewer, the slicer and the adapt flow all read, so the model silently stops opening.
    """
    f = mac.in_folder("Robin.3mf")

    out = mac.pp.rename(str(f), "  Robin big  ")

    assert out["name"] == "Robin big.3mf" and out["renamed"] is True
    assert names(mac.folder) == ["Robin big.3mf"]
    assert (mac.folder / "Robin big.3mf").read_bytes() == BYTES


def test_a_rename_never_replaces_a_file_already_in_the_folder(mac):
    """`os.rename` on a POSIX filesystem silently destroys what is at the destination, and a customer typing a
    name they already used is the ordinary accident. Both files must survive and nothing must move.

    MUTATION: delete the `dest.exists()` check in `rename`. Turnip.3mf is destroyed and this goes red.
    """
    a = mac.in_folder("Robin.3mf")
    mac.in_folder("Turnip.3mf", b"THE-OTHER-MODEL")

    with pytest.raises(FolderError) as e:
        mac.pp.rename(str(a), "Turnip")

    assert e.value.status == 409
    assert (mac.folder / "Turnip.3mf").read_bytes() == b"THE-OTHER-MODEL"
    assert a.read_bytes() == BYTES, "the file being renamed is left exactly as it was"


def test_a_rename_cannot_change_what_kind_of_file_it_is(mac):
    """Renaming a 3MF to .stl would produce a file that lies about its own format, and every reader of it goes by
    the suffix. Refused in words that say what to do.

    MUTATION: accept any suffix in `_name_for_rename`. The rename succeeds and the model opens as nothing.
    """
    f = mac.in_folder("Robin.3mf")

    with pytest.raises(FolderError) as e:
        mac.pp.rename(str(f), "Robin.stl")

    assert e.value.status == 422
    assert ".3mf" in e.value.fix, e.value.fix
    assert names(mac.folder) == ["Robin.3mf"]
    # The SAME suffix typed out is fine, and is not treated as a second one.
    out = mac.pp.rename(str(f), "Robin two.3mf")
    assert out["name"] == "Robin two.3mf"


def test_a_rename_refuses_a_path_rather_than_a_name(mac):
    """`publish`/`os.rename` join the name onto the folder, so a separator here would write outside it.

    MUTATION: drop the slash check. A name of "../../Robin" moves the customer's model out of the folder.
    """
    f = mac.in_folder("Robin.3mf")
    for bad in ("../Robin", "a/b", ".hidden", "   "):
        with pytest.raises(FolderError):
            mac.pp.rename(str(f), bad)
    assert names(mac.folder) == ["Robin.3mf"]


def test_changing_only_the_case_of_a_name_is_allowed_and_is_not_a_clash(mac):
    """APFS is case-INSENSITIVE by default, so the destination of `Turnip.3mf` -> `turnip.3mf` "exists": it is
    the very file being renamed. Refusing that told the customer another file had the name when none did.

    MUTATION: drop the `_same_file` test from `rename`. A 409 comes back naming a file that does not exist.
    """
    f = mac.in_folder("Turnip.3mf")

    out = mac.pp.rename(str(f), "turnip")

    assert out["name"] == "turnip.3mf" and out["renamed"] is True
    assert len(names(mac.folder)) == 1, "one file, not two"
    assert Path(out["path"]).read_bytes() == BYTES


def test_renaming_to_the_same_name_changes_nothing_and_is_not_an_error(mac):
    """The sheet already refuses an unchanged name, but the hub must not depend on the phone's manners.

    MUTATION: remove the early return and the `dest.exists()` check then refuses a no-op with a 409.
    """
    f = mac.in_folder("Robin.3mf")
    out = mac.pp.rename(str(f), "Robin.3mf")
    assert out["renamed"] is False and out["name"] == "Robin.3mf"
    assert f.read_bytes() == BYTES


# ---- 3. EVERYTHING THAT REMEMBERED THE FILE FOLLOWS IT -------------------------------------------------------
def test_a_rename_re_points_the_recents_the_remembered_choice_and_the_library(mac):
    """A path remembered in three places and a file that is no longer at it. "Last opened" would read as never
    opened, the customer would be asked again about a file they already answered for, and the Library would point
    at a name that is gone.

    MUTATION: make `_retarget` a no-op (`return []`). The rename still works, so a screenshot looks right, and
    all three records are stale -- which is the exact class of silent wrongness this whole folder exists to fix.
    """
    src = mac.elsewhere("Robin.3mf")
    moved = mac.pp.choose(str(src), "move")                 # remembered answer + recents + Library entry
    now = Path(moved["path"])
    assert mac.lib.entry_for_path(str(now)) is not None

    out = mac.pp.rename(str(now), "Robin big")

    after = Path(out["path"])
    assert out["notes"] == [], out["notes"]
    assert [r["path"] for r in mac.pp.recents()] == [os.path.realpath(after)]
    assert [c["path"] for c in mac.pp.choices()] == [str(after)]
    assert mac.lib.entry_for_path(str(now)) is None, "the Library must not still point at the old name"
    entry = mac.lib.entry_for_path(str(after))
    assert entry is not None and entry["name"] == "Robin big"


def test_a_delete_forgets_the_file_everywhere_rather_than_leaving_a_dangling_record(mac):
    """MUTATION: make `_retarget` keep the records when `new is None`. The deleted file keeps a "last opened"
    date and a remembered choice, so the next open asks about a file in the Trash.

    IT ASSERTS ON THE RAW STATE FILE, not on `recents()`. `recents()` already hides a file that is not on disk,
    so the obvious assertion (`recents() == []`) stayed GREEN under this mutation -- measured, not assumed. What
    has to be gone is the ENTRY itself, because a later file of the same name would inherit it.
    """
    src = mac.elsewhere("Robin.3mf")
    moved = mac.pp.choose(str(src), "move")
    now = Path(moved["path"])
    before = json.loads(paths.folder_state_path().read_text())
    assert [r["path"] for r in before["recents"]] == [os.path.realpath(now)]
    assert len(before["choices"]) == 1

    mac.pp.delete(str(now))

    state = json.loads(paths.folder_state_path().read_text())
    assert state["recents"] == [], "the open record must not outlive the file"
    assert state["choices"] == {}, "nor the remembered move/copy/leave answer"
    assert mac.lib.entry_for_path(str(now)) is None
    assert names(mac.trash) == ["Robin.3mf"], "and it is in the Trash, not gone"


# ---- 3b. THE ROUTES THEMSELVES -------------------------------------------------------------------------------
async def test_the_rename_and_delete_routes_exist_and_answer(hub, mac):
    """The phone can only use what is REGISTERED. A method the router never reaches is the shape of bug that
    shipped a Design screen nothing presented: it compiled, it was tested, and tapping did nothing.

    MUTATION: remove either `r.add_post("/v1/folder/rename", ...)` or the delete line from `build_app`. Every
    test above still passes and the phone gets a 404.
    """
    f = mac.in_folder("Robin.3mf")

    r = await hub.post("/v1/folder/rename", json={"path": str(f), "name": "Robin big"}, headers=hub.h)
    assert r.status == 200, await r.text()
    body = await r.json()
    assert body["name"] == "Robin big.3mf" and body["renamed"] is True

    r = await hub.post("/v1/folder/delete", json={"path": body["path"]}, headers=hub.h)
    assert r.status == 200, await r.text()
    out = await r.json()
    assert out["deleted"] is True and out["trashed"] is True
    assert names(mac.folder) == []
    assert names(mac.trash) == ["Robin big.3mf"], "and the bytes are in the Trash, not gone"


async def test_the_routes_refuse_a_file_outside_the_folder_with_the_hubs_own_words(hub, mac):
    """A refusal carries `reason` and `fix`, which is what the phone shows. A bare 422 would be a dead end.

    MUTATION: raise a plain `web.HTTPBadRequest` instead of going through `_folder_fail`.
    """
    f = mac.elsewhere("NotYours.3mf")
    r = await hub.post("/v1/folder/delete", json={"path": str(f)}, headers=hub.h)
    assert r.status == 422
    body = await r.json()
    assert "PrinterPilot folder" in body["reason"] and body["fix"]
    assert f.read_bytes() == BYTES


# ---- 4. A DESIGN LANDS IN THE FOLDER -------------------------------------------------------------------------
def test_a_design_is_put_in_the_folder_under_its_own_name(mac, tmp_path):
    """-- which includes the ones he makes here.

    MUTATION: make `place_design` write into `paths.data_dir()`. The design is built and is nowhere he looks,
    which is the state this fixes.
    """
    built = tmp_path / "geometry.3mf"
    built.write_bytes(BYTES)

    out = mac.pp.place_design("01ABC", "Phone stand", built)

    assert out["name"] == "Phone stand.3mf"
    assert (mac.folder / "Phone stand.3mf").read_bytes() == BYTES
    assert built.read_bytes() == BYTES, "the store's own copy is read, never moved out of the store"
    assert mac.pp.files()["items"][0]["name"] == "Phone stand.3mf", "and it shows up in the one list"


def test_a_second_build_of_one_design_replaces_its_file_rather_than_adding_another(mac, tmp_path):
    """The folder is a list of WORK. A design with eleven versions is one piece of work, and every version is
    still in the CAD store, which is the record.

    MUTATION: drop the `doc["designs"]` lookup so every build publishes. Eleven revisions give "Phone stand.3mf"
    through "Phone stand 11.3mf" and the folder he wanted to be able to read becomes unreadable.

    THREE BUILDS, NOT TWO, and the third is the one that matters. `commit_over` is a rename, so the file at that
    name has a new inode afterwards; a record written only on the FIRST build would stop matching and the third
    build would publish "Phone stand 2.3mf". Two builds cannot see that -- measured.
    """
    built = tmp_path / "geometry.3mf"
    built.write_bytes(BYTES)
    first = mac.pp.place_design("01ABC", "Phone stand", built)

    built.write_bytes(b"THE-SECOND-VERSION")
    second = mac.pp.place_design("01ABC", "Phone stand", built)
    built.write_bytes(b"THE-THIRD-VERSION")
    third = mac.pp.place_design("01ABC", "Phone stand", built)

    assert second["path"] == first["path"] and second["renamed"] is False
    assert third["path"] == first["path"] and third["renamed"] is False
    assert names(mac.folder) == ["Phone stand.3mf"]
    assert (mac.folder / "Phone stand.3mf").read_bytes() == b"THE-THIRD-VERSION"


def test_a_designs_first_build_never_replaces_a_file_the_customer_already_had(mac, tmp_path):
    """A customer with a model called "Phone stand.3mf" who then designs one of the same name must keep both.

    MUTATION: use `commit_over` for the first build too. Their own file is destroyed by a design they made.
    """
    mine = mac.in_folder("Phone stand.3mf", b"THE-ONE-I-DOWNLOADED")
    built = tmp_path / "geometry.3mf"
    built.write_bytes(BYTES)

    out = mac.pp.place_design("01ABC", "Phone stand", built)

    assert out["renamed"] is True and out["name"] != "Phone stand.3mf"
    assert mine.read_bytes() == b"THE-ONE-I-DOWNLOADED"
    assert Path(out["path"]).read_bytes() == BYTES


def test_a_recorded_path_is_only_reused_while_it_is_still_that_designs_file(mac, tmp_path):
    """The recorded path is trusted only while a file is actually at it. Once the customer has deleted that file,
    the next build must go through `publish`, which cannot replace anything -- and that matters because the
    freed-up name may now be a file of THEIRS.

    MUTATION: in `place_design`, use the recorded path without the `is_file()` check. `commit_over` then
    REPLACES whatever is at that name, which here is the customer's own download. Note that a weaker version of
    this test -- delete the file, rebuild, assert a file is there -- stayed GREEN under that mutation, because
    `os.replace` onto a missing name simply creates it. The customer's file is what makes the difference visible.
    """
    built = tmp_path / "geometry.3mf"
    built.write_bytes(BYTES)
    first = mac.pp.place_design("01ABC", "Phone stand", built)
    assert first["name"] == "Phone stand.3mf"
    Path(first["path"]).unlink()
    mine = mac.in_folder("Phone stand.3mf", b"THE-ONE-I-DOWNLOADED-AFTERWARDS")

    again = mac.pp.place_design("01ABC", "Phone stand", built)

    assert mine.read_bytes() == b"THE-ONE-I-DOWNLOADED-AFTERWARDS", "the customer's file is never replaced"
    assert Path(again["path"]).read_bytes() == BYTES
    assert again["renamed"] is True and again["path"] != first["path"]


# ---- 5. THE MIRROR NEVER COSTS THE DESIGN --------------------------------------------------------------------
def test_a_folder_that_cannot_be_written_costs_the_mirror_and_not_the_design(tmp_path, monkeypatch):
    """`CadService` commits the revision FIRST and mirrors afterwards, and a mirror that raises is logged and
    dropped. A design the engine built correctly must never be reported as a failure because `~/Documents` was
    read-only.

    MUTATION: let `_mirror_revision` propagate (drop the `except Exception`). A customer with a locked Documents
    folder can then never save a design at all.
    """
    from printerpilot_hub.cad.service import CadService

    calls: list[tuple[str, str]] = []

    def mirror(design_id: str, name: str, src: Path) -> None:
        calls.append((design_id, name))
        raise OSError("read-only file system")

    svc = CadService(tmp_path / "cad", kernel=object(), mirror=mirror)
    did = svc.store.create("Phone stand")
    staged = svc.store.staging(did)
    for f in ("geometry.step", "geometry.stl", "geometry.3mf", "geometry.glb"):
        (staged / f).write_bytes(BYTES)
    rec = svc.store.commit(did, parent=None, features={}, record={"name": "Phone stand", "ok": True},
                           checks={}, stamp={}, staged=staged)

    asyncio.run(svc._mirror_revision(did, "Phone stand", rec["id"]))

    assert calls == [(did, "Phone stand")], "it was attempted"
    assert svc.store.revision(did, rec["id"])["record"]["id"] == rec["id"], "and the design is still there"
    assert svc.store.file(did, rec["id"], "3mf").read_bytes() == BYTES, "with its geometry intact"


def test_the_mirror_is_wired_for_the_real_hub_and_not_only_for_tests(tmp_path, monkeypatch):
    """The whole fix is one keyword argument in `server._cad`. A `CadService` built without `mirror=` works
    perfectly and puts nothing in the folder, so every other test in the suite stays green while the customer's
    designs go on living in a hidden directory. This is the only test that looks at the wiring.

    MUTATION: drop `mirror=mirror` from the `CadService(...)` call in `server._cad`. Nothing else in the suite
    notices.

    It drives the REAL `_cad` and then the mirror it was given, rather than grepping the source: a text scan
    would pin the spelling of one line and would stay green if `place_design` stopped placing anything.
    """
    from printerpilot_hub import server

    ctx = SimpleNamespace(cad=None, slicer=None, folder=None,
                          files=FileBrowser(home=tmp_path / "home", volumes=tmp_path / "Volumes", extra=[]),
                          library=LibraryStore())
    (tmp_path / "home").mkdir(parents=True, exist_ok=True)
    svc = server._cad(SimpleNamespace(app={server.CTX: ctx}))
    assert svc._mirror is not None, "server._cad must hand CadService the folder mirror"

    built = tmp_path / "geometry.3mf"
    built.write_bytes(BYTES)
    svc._mirror("01ABC", "Phone stand", built)

    assert (paths.printerpilot_folder() / "Phone stand.3mf").read_bytes() == BYTES


def test_no_mirror_configured_is_silent_rather_than_a_warning_per_revision(tmp_path, caplog):
    """Every CAD test and every CAD script builds a `CadService` with no customer folder behind it. That is not a
    fault and must not be reported as one.

    MUTATION: drop the `if self._mirror is None: return` guard. Nothing raises -- calling `None` is caught by the
    broad `except` one line down -- so the only visible difference is a WARNING in the hub log for every single
    revision anyone ever builds, blaming a folder that was never asked for. A warning that is always there is a
    log nobody reads, so this asserts on the log and not on an exception.
    """
    from printerpilot_hub.cad.service import CadService

    svc = CadService(tmp_path / "cad", kernel=object())
    did = svc.store.create("Phone stand")
    staged = svc.store.staging(did)
    for f in ("geometry.step", "geometry.stl", "geometry.3mf", "geometry.glb"):
        (staged / f).write_bytes(BYTES)
    rec = svc.store.commit(did, parent=None, features={}, record={"name": "Phone stand"},
                           checks={}, stamp={}, staged=staged)

    with caplog.at_level(logging.WARNING, logger="printerpilot.cad"):
        asyncio.run(svc._mirror_revision(did, "Phone stand", rec["id"]))

    assert caplog.records == [], [r.getMessage() for r in caplog.records]
