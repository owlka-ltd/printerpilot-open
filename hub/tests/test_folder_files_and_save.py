"""The PrinterPilot folder as a LIST OF THE FOLDER, and Save / Save As into it.

WHAT WENT WRONG, and what these tests exist to stop happening again. The user had 24 models (176 MB) sitting in
~/Documents/PrinterPilot and the app showed him ONE file. Nothing was lost and nothing had crashed: the screen was
reading `GET /v1/folder/recents`, a record of files OPENED THROUGH PRINTERPILOT, and his folder_state.json held
exactly one entry -- a file the Library had opened, not even one of his models. Files copied in with Finder were
never "opened", so they were never recorded, so they could not be shown.

THE RULES THESE TESTS PIN, most important first (each docstring names the MUTATION that must turn it red):
  * the list is a LISTING OF THE FOLDER, so it can never under-report what is in the folder, whatever the
    hub's record of opens happens to contain;
  * an INTERRUPTED SAVE leaves the customer's original file byte-for-byte intact, with nothing half-written;
  * SAVE AS can never replace a file that is already there;
  * `last_printed` is the print ledger's answer and is only given when it is HONEST: a generic slicer plate name
    is attributed to nothing, and two equally-good names are ambiguous and match nothing;
  * `last_opened` is the hub's own record, NEVER `st_atime` (see test_last_opened_is_not_the_access_time);
  * a print history that cannot be read costs the DATES, never the list of files.

Clear `__pycache__` and run one mutation at a time: a same-second .pyc makes a revert-check lie.
"""
import errno
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from aiohttp.test_utils import TestClient, TestServer

from printerpilot_hub import last_printed, safe_files
from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.executor import Executor
from printerpilot_hub.filebrowse import FileBrowser
from printerpilot_hub.folder import FolderError, PrinterPilotFolder
from printerpilot_hub.ledger import Ledger
from printerpilot_hub.library import LibraryStore
from printerpilot_hub.manager import Manager
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import Context, build_app

ORIGINAL = b"THE-CUSTOMERS-ONLY-COPY-" * 500
EDITED = b"THE-EDITED-VERSION-" * 700          # a different length AND different bytes


@pytest.fixture
def mac(tmp_path, monkeypatch):
    """A fake Mac with a PrinterPilot folder under Documents, and a ledger of its own."""
    root = tmp_path.resolve()
    home = root / "home"
    (home / "Desktop").mkdir(parents=True)
    folder = home / "Documents" / "PrinterPilot"
    monkeypatch.setenv("PRINTERPILOT_FOLDER_DIR", str(folder))
    files = FileBrowser(home=home, volumes=root / "Volumes", extra=[])
    lib = LibraryStore()
    pp = PrinterPilotFolder(files, lib)
    ledger = Ledger(root / "ledger.sqlite")

    def make(where: str, name: str, data: bytes = ORIGINAL) -> Path:
        p = home / where / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return p

    def in_folder(name: str, data: bytes = ORIGINAL) -> Path:
        folder.mkdir(parents=True, exist_ok=True)
        p = folder / name
        p.write_bytes(data)
        return p

    yield SimpleNamespace(home=home, folder=folder, files=files, lib=lib, pp=pp, ledger=ledger,
                          make=make, in_folder=in_folder, root=root)
    ledger.close()


@pytest.fixture
async def hub(mac):
    store = RecordingStore(min_free_bytes=1)
    mgr = Manager(MemoryStore(), store=store)
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=store, tokens=TokenStore(), started=time.time(), library=mac.lib, files=mac.files,
                  ledger=mac.ledger)
    token = ctx.tokens.create("test")
    c = TestClient(TestServer(build_app(ctx)))
    await c.start_server()
    c.h = {"Authorization": f"Bearer {token}"}
    c.ctx = ctx
    yield c
    await ctx.cameras.close()
    await c.close()
    store.close()


def folder_contents(folder: Path) -> list[str]:
    """Every entry, hidden part files included: a half-written file left behind is a failure too."""
    return sorted(p.name for p in folder.iterdir()) if folder.exists() else []


def a_print(ledger: Ledger, printer_file: str, *, started: str, ended: str | None = None) -> str:
    """One finished print of `printer_file` in the ledger, the way the recorder writes one."""
    aid = ledger.start_attempt("p1", started_at=started)
    ledger.note_print(aid, printer_job_id=f"job-{printer_file}-{started}", printer_file=printer_file)
    if ended:
        ledger.finish_attempt(aid, "success", ended_at=ended)
    return aid


# ---- 1. THE LIST IS THE FOLDER -------------------------------------------------------------------------------
def test_the_list_is_the_folder_not_the_record_of_what_was_opened(mac):
    """THE BUG, pinned. 24 files in the folder and the hub's open-record naming only one: the list must still be
    24. This is the whole point of the change.

    MUTATION: make `files()` build its list from `doc["recents"]` (as `recents()` does) instead of from
    `list_dir`. It then returns 1 and this goes red -- which is exactly what the user saw on his phone.
    """
    for i in range(24):
        mac.in_folder(f"model_{i:02d}.3mf")
    mac.pp.touch(mac.folder / "model_07.3mf")              # only ONE file has ever been opened

    assert len(mac.pp.recents()) == 1                       # the old screen's source, unchanged and still right
    listing = mac.pp.files()
    assert len(listing["items"]) == 24
    assert {i["name"] for i in listing["items"]} == {f"model_{i:02d}.3mf" for i in range(24)}


def test_the_list_does_not_hide_a_sub_folder_it_will_not_list(mac):
    """A flat list of work, but a sub-folder full of models must not be silently invisible: it is COUNTED.

    MUTATION: drop the `folders` key (or stop incrementing it). A customer whose models are one level down would
    be shown an empty list with nothing saying why.
    """
    mac.in_folder("top.3mf")
    (mac.folder / "Wyverns").mkdir()
    (mac.folder / "Wyverns" / "deep.3mf").write_bytes(ORIGINAL)

    listing = mac.pp.files()
    assert [i["name"] for i in listing["items"]] == ["top.3mf"]
    assert listing["folders"] == 1


def test_a_file_that_is_not_a_model_is_not_listed(mac):
    """MUTATION: drop the `is_model` check. A customer's PDFs and photos are not printable work."""
    mac.in_folder("keep.3mf")
    mac.in_folder("notes.txt")
    mac.in_folder("invoice.pdf")
    assert [i["name"] for i in mac.pp.files()["items"]] == ["keep.3mf"]


# ---- 2. LAST OPENED is the hub's record, not the access time -------------------------------------------------
def test_last_opened_is_not_the_access_time(mac):
    """`st_atime` is NOT the source, and this test is the reason that is written down.

    Measured on the real folder: all 24 files carried an access time inside the same three seconds -- the
    moment a bulk copy READ them -- and macOS's own `kMDItemLastUsedDate` was null for every one. Anything that reads
    a file rewrites its access time, this hub included when it makes a thumbnail, so access time measures OUR
    activity, not the customer's.

    Here both files are read (so both have a fresh access time) but only one was ever OPENED through the hub.

    MUTATION: set `last_opened` from `p.stat().st_atime`. Both files then carry a date and the assertion that the
    unopened one is `None` goes red.
    """
    opened = mac.in_folder("opened.3mf")
    never = mac.in_folder("never_opened.3mf")
    mac.pp.touch(opened)
    never.read_bytes()                                      # a read: this is all it takes to refresh st_atime
    opened.read_bytes()
    assert never.stat().st_atime > 0

    by_name = {i["name"]: i for i in mac.pp.files()["items"]}
    assert by_name["opened.3mf"]["last_opened"] is not None
    assert by_name["never_opened.3mf"]["last_opened"] is None


def test_every_file_carries_the_date_it_last_changed(mac):
    """`modified` is the dense column: true for every file, which is what makes the list useful on day one, when
    nothing has been opened or printed through the hub yet.

    MUTATION: drop `modified` from the item. Sorting then has only two sparse columns and a brand-new folder of
    24 models sorts arbitrarily.
    """
    mac.in_folder("a.3mf")
    assert all(i["modified"] for i in mac.pp.files()["items"])


# ---- 3. LAST PRINTED, and what it refuses to guess -----------------------------------------------------------
def test_last_printed_matches_a_slicers_decorated_output_name(mac):
    """The real shape, from the user's own ledger: he printed `Owl_Beacon.3mf` and the printer holds
    `10x_Owl_Beacon_U1_5h48m.gcode`. An exact-name rule would find nothing, so the model's name being INSIDE the
    printer's file name is the match.

    MUTATION: delete the substring branch in `attribute` and keep only exact equality. This goes red, and so does
    the usefulness of the whole column: on this host NOTHING matches exactly.
    """
    got = last_printed.attribute(["Owl_Beacon.3mf", "Owl_Pip.3mf"],
                                 [("10x_Owl_Beacon_U1_5h48m.gcode", "2025-04-14T13:44:33Z")])
    assert got == {"Owl_Beacon.3mf": "2025-04-14T13:44:33Z"}


def test_a_generic_slicer_plate_name_is_attributed_to_nothing(mac):
    """Bambu names a plate after the SETTINGS: `0.15mm layer, 1 walls, 19% infill.3mf`. It names no model, and three of the
    eight rows in the user's ledger look like this. Guessing one of his 24 files would put a wrong date on a real model.

    MUTATION: remove the `MIN_KEY_FOR_SUBSTRING` guard. "a.3mf" (key "a") is then inside this name and collects
    a print it never had.
    """
    names = ["Owl_Beacon.3mf", "a.3mf", "Turnip.3mf"]
    assert last_printed.attribute(names, [("0.15mm layer, 1 walls, 19% infill.3mf", "2025-04-14T13:44:33Z")]) == {}


def test_a_short_name_is_never_matched_as_a_substring_but_is_matched_exactly(mac):
    """Both halves of the length guard. "owl" is too short to claim a print by being inside another name, but an
    EXACT match is not a guess and still counts at any length.

    MUTATION: apply the length floor to exact matches too -- the second assertion goes red.
    """
    assert last_printed.attribute(["owl.3mf"], [("my_owl_model_4h.gcode", "2025-04-14T10:00:00Z")]) == {}
    assert last_printed.attribute(["owl.3mf"], [("owl.gcode", "2025-04-14T10:00:00Z")]) == \
        {"owl.3mf": "2025-04-14T10:00:00Z"}


def test_the_most_specific_name_wins_rather_than_both_being_called_ambiguous(mac):
    """The user really has both `Owl_Nightlight_for_Upload.3mf` and `Owl_Nightlight_for_Upload_lots.3mf`. A print of the
    longer one contains BOTH names; the longer is the right answer, not a tie.

    MUTATION: refuse whenever more than one name is inside. The print is then attributed to neither and the file
    he actually printed reads "not printed yet".
    """
    got = last_printed.attribute(["Owl_Nightlight_for_Upload.3mf", "Owl_Nightlight_for_Upload_lots.3mf"],
                                 [("Owl_Nightlight_for_Upload_lots_U1_2h.gcode", "2025-04-14T09:00:00Z")])
    assert got == {"Owl_Nightlight_for_Upload_lots.3mf": "2025-04-14T09:00:00Z"}


def test_two_equally_good_names_are_ambiguous_and_match_nothing(mac):
    """A genuine tie: two different names of the SAME length both inside the printer's file name. There is no
    honest answer, so neither gets a date.

    MUTATION: replace the tie check with "take the first". One of the two files then shows a print that might be
    the other's.
    """
    assert last_printed.attribute(["dragon.3mf", "castle.stl"],
                                  [("dragon_castle_pair.gcode", "2025-04-14T09:00:00Z")]) == {}


def test_last_printed_keeps_the_latest_of_several_prints(mac):
    """MUTATION: keep the first time seen instead of the greatest. The column is called LAST printed."""
    rows = [("benchy_v2.gcode", "2025-04-10T09:00:00Z"),
            ("benchy_v2.gcode", "2025-04-14T18:30:00Z"),
            ("benchy_v2.gcode", "2025-04-12T12:00:00Z")]
    assert last_printed.attribute(["benchy_v2.3mf"], rows) == {"benchy_v2.3mf": "2025-04-14T18:30:00Z"}


def test_a_file_the_hub_has_no_print_of_has_no_last_printed(mac):
    """It must be `None`, not a date and not a guess. The PHONE turns `None` into words a person can read; what
    matters here is that the hub never invents one.

    MUTATION: fall back to `modified` when no print matches. Every file then claims to have been printed.
    """
    mac.in_folder("never_printed.3mf")
    [item] = mac.pp.files()["items"]
    assert item["last_printed"] is None


def test_the_ledger_supplies_the_date_and_a_finished_print_uses_its_end(mac):
    """End to end against a real ledger, through the real `printed_files` query: a finished print is dated by
    when it ENDED, and a print still running by when it started.

    MUTATION: in `Ledger.printed_files`, stop decoding `ended` with `json.loads`. The fact is stored as JSON, so
    the date arrives wrapped in quotes and the assertion goes red -- the exact bug that would have shipped a
    `"2026-01-02T..."` string to the phone.
    """
    a_print(mac.ledger, "swan_v1.gcode", started="2025-04-10T08:00:00Z", ended="2025-04-10T11:30:00Z")
    a_print(mac.ledger, "heron_v1.gcode", started="2025-04-11T08:00:00Z")          # still printing

    rows = dict(mac.ledger.printed_files())
    assert rows["swan_v1.gcode"] == "2025-04-10T11:30:00Z"
    assert rows["heron_v1.gcode"] == "2025-04-11T08:00:00Z"


def test_a_print_history_that_cannot_be_read_costs_the_dates_not_the_files(mac):
    """A broken ledger must not empty the customer's folder listing. Every file reads "not printed yet", which is
    wrong-but-harmless and fixes itself; an exception here would lose the whole screen.

    MUTATION: let `prints_from_ledger` propagate. This goes red, and on a real Mac the file list disappears
    because one date was unavailable.
    """
    class Broken:
        def printed_files(self, limit: int = 500):
            raise RuntimeError("the ledger is locked")

    assert last_printed.prints_from_ledger(Broken()) == []


# ---- 4. SAVE: an interrupted save must leave the original intact ---------------------------------------------
def _fail_during_staging(monkeypatch):
    """The disk fills while the new bytes are being written to the part file."""
    def boom(fd):
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(safe_files.os, "fsync", boom)


def _fail_during_the_swap(monkeypatch):
    """The part file is written and verified, and the rename onto the target then fails."""
    real = os.replace

    def boom(a, b):
        raise OSError(errno.EIO, "Input/output error")
    monkeypatch.setattr(safe_files.os, "replace", boom)
    return real


@pytest.mark.parametrize("how", ["while_staging", "during_the_swap"])
def test_an_interrupted_save_leaves_the_original_intact(mac, monkeypatch, how):
    """THE PROPERTY THIS WHOLE FEATURE TURNS ON. Save replaces the customer's file, so a save that dies partway
    is the one way this code could destroy hours of their work.

    It cannot, because the new bytes go to a hidden part file in the same folder and are verified there, and the
    target is only ever changed by ONE atomic rename. Either failure point leaves every original byte in place
    and nothing half-written behind.

    MUTATION: in `folder.save`, replace the `stage_copy` + `commit_over` pair with a direct write --
    `dest.write_bytes(src.read_bytes())`. Both cases go red: the original is destroyed the instant the write
    begins, and with no fsync and no rename to fail the "failed" save silently succeeds.
    """
    target = mac.in_folder("hours_of_work.3mf", ORIGINAL)
    source = mac.make("Desktop", "edited.3mf", EDITED)
    if how == "while_staging":
        _fail_during_staging(monkeypatch)
    else:
        _fail_during_the_swap(monkeypatch)

    with pytest.raises(FolderError) as e:
        mac.pp.save(str(source), str(target))

    assert e.value.status == 500
    assert target.read_bytes() == ORIGINAL                   # every original byte, untouched
    assert source.read_bytes() == EDITED                     # and the edit is still safe where it was
    assert folder_contents(mac.folder) == ["hours_of_work.3mf"]   # no part file, nothing half-written


def test_a_save_that_succeeds_replaces_the_file_and_nothing_else(mac):
    """MUTATION: have `save` call `publish` instead of `commit_over`. The customer's edit then lands as
    "hours_of_work 2.3mf" and the file they were editing still holds the old bytes -- a save that saved nothing.
    """
    target = mac.in_folder("hours_of_work.3mf", ORIGINAL)
    source = mac.make("Desktop", "edited.3mf", EDITED)

    out = mac.pp.save(str(source), str(target))

    assert out["saved"] is True and out["renamed"] is False
    assert Path(out["path"]) == target
    assert target.read_bytes() == EDITED
    assert folder_contents(mac.folder) == ["hours_of_work.3mf"]


def test_the_source_of_a_save_is_the_hubs_own_adapt_output(mac, tmp_path):
    """THE CASE THAT BROKE SAVE COMPLETELY, and that every other test here missed.

    The editor's output is not one of the customer's browsable files: `adapt/engine.py` writes it to
    `data_dir()/adapt/<id>/`, under `~/.local/share`, which begins with a DOT. `FileBrowser.model_file` refuses
    any hidden path with *403 "Hidden files and folders are not shared."* So sending a save's source through the
    browser -- which is what the first version of this did -- refused EVERY real save, while passing every test in
    this file, because they all put their source on a fake Desktop.

    MUTATION: route `source` through `self._files.model_file` again (i.e. delete the adapt-root branch in
    `_source_file`). Both saves below go red with a 403, which is what the user's phone would have shown.
    """
    target = mac.in_folder("hours_of_work.3mf", ORIGINAL)
    adapted = Path(os.environ["PRINTERPILOT_DATA_DIR"]) / "adapt" / "ab12cd34" / "hours_of_work-u1.3mf"
    adapted.parent.mkdir(parents=True, exist_ok=True)
    adapted.write_bytes(EDITED)

    out = mac.pp.save(str(adapted), str(target))
    assert out["saved"] is True
    assert target.read_bytes() == EDITED

    copy = mac.pp.save_as(str(adapted), "another go.3mf")
    assert (mac.folder / "another go.3mf").read_bytes() == EDITED
    assert copy["renamed"] is False


def test_a_save_source_outside_the_adapt_root_is_still_confined(mac, tmp_path):
    """The adapt-root branch is an exception for ONE directory, not an opening. Anything else still goes through
    the browser, so a path the browser refuses is still refused.

    MUTATION: accept any absolute path as a source. A save could then copy a file from anywhere on the Mac into
    the customer's folder, and `/v1/folder/save-as` becomes a way to read a file the browser confines.
    """
    target = mac.in_folder("work.3mf", ORIGINAL)
    outside = tmp_path / "elsewhere" / "secret.3mf"
    outside.parent.mkdir(parents=True, exist_ok=True)
    outside.write_bytes(EDITED)

    with pytest.raises(FolderError) as e:
        mac.pp.save(str(outside), str(target))
    assert e.value.status in (400, 403, 404)
    assert target.read_bytes() == ORIGINAL


def test_the_hubs_other_data_is_not_a_save_source(mac):
    """The branch is the ADAPT root, not the data directory: that directory also holds the ledger, the credential
    store and the Library's own copies of files.

    MUTATION: widen the check to `paths.data_dir()`. The ledger could then be copied into the customer's folder
    under any name a caller chose.
    """
    target = mac.in_folder("work.3mf", ORIGINAL)
    sneaky = Path(os.environ["PRINTERPILOT_DATA_DIR"]) / "library" / "files" / "m-1" / "thing.3mf"
    sneaky.parent.mkdir(parents=True, exist_ok=True)
    sneaky.write_bytes(EDITED)

    with pytest.raises(FolderError):
        mac.pp.save(str(sneaky), str(target))
    assert target.read_bytes() == ORIGINAL


def test_an_expired_adapt_output_says_to_prepare_the_file_again(mac):
    """The hub clears old adapt working directories, so "the file you were editing is gone" is ordinary. It must
    say what to do, not 500.

    MUTATION: drop the `is_file` check. `stage_copy` then fails on a missing source and reports a disk problem
    instead of "prepare it again".
    """
    target = mac.in_folder("work.3mf", ORIGINAL)
    gone = Path(os.environ["PRINTERPILOT_DATA_DIR"]) / "adapt" / "swept" / "x.3mf"

    with pytest.raises(FolderError) as e:
        mac.pp.save(str(gone), str(target))
    assert e.value.status == 404
    assert "again" in e.value.fix
    assert target.read_bytes() == ORIGINAL


def test_save_refuses_a_target_that_is_not_in_the_printerpilot_folder(mac):
    """Save is for a file the customer is editing IN their folder. Pointing it at the Desktop would overwrite a
    file this screen does not own, and the words say what to do instead.

    MUTATION: drop the `_inside` check. `save` will then replace any model file on the Mac the browser can reach.
    """
    outside = mac.make("Desktop", "someone_elses.3mf", ORIGINAL)
    source = mac.make("Desktop", "edited.3mf", EDITED)

    with pytest.raises(FolderError) as e:
        mac.pp.save(str(source), str(outside))

    assert e.value.status == 422
    assert "Save as" in e.value.fix
    assert outside.read_bytes() == ORIGINAL


def test_a_saved_file_is_in_the_list_afterwards(mac):
    """"Both must appear in the list afterwards without the customer doing anything to refresh it." The list is
    the folder, so a saved file is in it by construction -- which is the point of listing the folder.

    MUTATION: make `files()` read `doc["recents"]`. A Save As of a file that was never "opened" then does not
    appear, and the customer's new file looks lost.
    """
    mac.in_folder("original.3mf", ORIGINAL)
    source = mac.make("Desktop", "edited.3mf", EDITED)

    mac.pp.save_as(str(source), "a brand new name.3mf")
    names = {i["name"] for i in mac.pp.files()["items"]}
    assert names == {"original.3mf", "a brand new name.3mf"}


# ---- 5. SAVE AS: never replaces anything ---------------------------------------------------------------------
def test_save_as_never_replaces_a_file_that_is_already_there(mac):
    """A customer typing a name that is already taken must not lose the file that had it. They get the next free
    name and are TOLD, in a sentence that says nothing was replaced.

    MUTATION: have `save_as` call `commit_over` instead of `publish`. The existing file is then silently
    destroyed -- the single worst outcome this feature could have.
    """
    existing = mac.in_folder("dragon.3mf", ORIGINAL)
    source = mac.make("Desktop", "edited.3mf", EDITED)

    out = mac.pp.save_as(str(source), "dragon.3mf")

    assert out["renamed"] is True
    assert Path(out["path"]).name == "dragon 2.3mf"
    assert existing.read_bytes() == ORIGINAL                 # untouched
    assert (mac.folder / "dragon 2.3mf").read_bytes() == EDITED
    assert any("Nothing was replaced" in n for n in out["notes"])


def test_save_as_leaves_the_original_alone(mac):
    """MUTATION: have `save_as` unlink the source. Save As is a copy: the file being edited stays where it is."""
    original = mac.in_folder("original.3mf", ORIGINAL)
    source = mac.make("Desktop", "edited.3mf", EDITED)

    mac.pp.save_as(str(source), "copy.3mf")
    assert original.read_bytes() == ORIGINAL
    assert source.read_bytes() == EDITED


def test_save_as_keeps_the_files_extension_so_it_stays_openable(mac):
    """MUTATION: drop the suffix check. A 3MF saved as "my model" is a 3MF nothing on the Mac will open."""
    source = mac.make("Desktop", "edited.3mf", EDITED)
    out = mac.pp.save_as(str(source), "my model")
    assert Path(out["path"]).name == "my model.3mf"


@pytest.mark.parametrize("name", ["../escape.3mf", "sub/escape.3mf", "..\\escape.3mf", ".hidden.3mf", "", "   "])
def test_save_as_refuses_a_name_that_is_not_a_name(mac, name):
    """`publish` joins this onto the folder, so a separator or a `..` in here writes OUTSIDE the customer's
    folder. A leading dot would make the file invisible to them.

    MUTATION: delete `_name_for_save_as`'s checks and pass the name straight through. `../escape.3mf` then
    writes into Documents.
    """
    source = mac.make("Desktop", "edited.3mf", EDITED)
    with pytest.raises(FolderError) as e:
        mac.pp.save_as(str(source), name)
    assert e.value.status == 422
    assert folder_contents(mac.folder) in ([], ["edited.3mf"])
    assert not (mac.home / "Documents" / "escape.3mf").exists()


def test_an_interrupted_save_as_leaves_the_folder_as_it_was(mac, monkeypatch):
    """MUTATION: in `stage_copy`, remove the `_quiet_unlink(part)` on failure. A hidden half-copy of the
    customer's file is then left in their folder, where iCloud would sync it.
    """
    existing = mac.in_folder("dragon.3mf", ORIGINAL)
    source = mac.make("Desktop", "edited.3mf", EDITED)
    _fail_during_staging(monkeypatch)

    with pytest.raises(FolderError):
        mac.pp.save_as(str(source), "new.3mf")

    assert existing.read_bytes() == ORIGINAL
    assert folder_contents(mac.folder) == ["dragon.3mf"]


# ---- 6. over HTTP ---------------------------------------------------------------------------------------------
async def test_the_files_route_lists_the_folder_with_both_dates(hub, mac):
    """The whole thing through the real route, with a real ledger: the folder's files, the print attributed by
    name, and the file nobody printed left honestly empty.

    MUTATION: delete `r.add_get("/v1/folder/files", ...)`. `test_health_contract` catches that too, deliberately.
    """
    mac.in_folder("Owl_Beacon.3mf")
    mac.in_folder("Turnip.3mf")
    mac.pp.touch(mac.folder / "Owl_Beacon.3mf")
    a_print(mac.ledger, "10x_Owl_Beacon_U1_5h48m.gcode",
            started="2025-04-14T07:00:00Z", ended="2025-04-14T13:44:33Z")

    r = await hub.get("/v1/folder/files", headers=hub.h)
    assert r.status == 200
    body = await r.json()
    by_name = {i["name"]: i for i in body["items"]}

    assert set(by_name) == {"Owl_Beacon.3mf", "Turnip.3mf"}
    assert by_name["Owl_Beacon.3mf"]["last_printed"] == "2025-04-14T13:44:33Z"
    assert by_name["Owl_Beacon.3mf"]["last_opened"] is not None
    assert by_name["Turnip.3mf"]["last_printed"] is None
    assert by_name["Turnip.3mf"]["last_opened"] is None
    assert by_name["Turnip.3mf"]["size_text"]


async def test_the_save_routes_work_over_http(hub, mac):
    """MUTATION: swap the `source`/`target` arguments in `folder_save`. The customer's edit is then overwritten
    by the file they were editing from -- a save that destroys the edit instead of keeping it.
    """
    target = mac.in_folder("work.3mf", ORIGINAL)
    source = mac.make("Desktop", "edited.3mf", EDITED)

    r = await hub.post("/v1/folder/save", headers=hub.h,
                       json={"source": str(source), "target": str(target)})
    assert r.status == 200 and (await r.json())["saved"] is True
    assert target.read_bytes() == EDITED

    r = await hub.post("/v1/folder/save-as", headers=hub.h, json={"source": str(source), "name": "work.3mf"})
    assert r.status == 200
    out = await r.json()
    assert out["renamed"] is True and out["name"] == "work 2.3mf"
    assert target.read_bytes() == EDITED                     # the first save is still there


async def test_the_save_routes_refuse_an_unsigned_caller(hub, mac):
    """MUTATION: add either route to `server.PUBLIC_PATHS`. These two WRITE the customer's files."""
    for path, body in (("/v1/folder/save", {"source": "/a.3mf", "target": "/b.3mf"}),
                       ("/v1/folder/save-as", {"source": "/a.3mf", "name": "b.3mf"})):
        r = await hub.post(path, json=body)
        assert r.status == 401, path
    assert (await hub.get("/v1/folder/files")).status == 401
