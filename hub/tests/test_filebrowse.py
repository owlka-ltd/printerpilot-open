"""Browsing the Mac's folders must never become "read any file on the Mac".

Every escape test below builds a REAL tree on disk (real symlinks, real files) and asks the real FileBrowser,
so removing the confinement in `FileBrowser.resolve` fails them. Run the mutation by hand if you change that
function: make `resolve` return `os.path.realpath(raw)` unchecked and watch the escape tests go red.
"""
import os
import time

import pytest
from aiohttp.test_utils import TestClient, TestServer

from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.executor import Executor
from printerpilot_hub.filebrowse import FileBrowseError, FileBrowser
from printerpilot_hub.manager import Manager
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import Context, build_app

from fakes import ManagedFake
from platform_marks import WINDOWS


@pytest.fixture
def mac(tmp_path):
    """A fake Mac: a home with the usual folders, secrets, and a file OUTSIDE home to try to reach."""
    home = tmp_path / "home"
    for d in ("Desktop", "Downloads", "Documents", ".ssh", ".aws", "Library/Preferences", "Library/CloudStorage"):
        (home / d).mkdir(parents=True)
    (home / ".ssh" / "id_ed25519").write_text("PRIVATE KEY")
    (home / "Library" / "Preferences" / "secret.stl").write_text("prefs")
    (home / "Desktop" / "benchy.3mf").write_bytes(b"PK3mf")
    (home / "Desktop" / "notes.txt").write_text("not a model")
    (home / "Desktop" / ".hidden.stl").write_text("x")
    (home / "Desktop" / "sub").mkdir()
    (home / "Desktop" / "sub" / "gear.stl").write_bytes(b"solid")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "passwords.stl").write_text("outside the home folder")
    vols = tmp_path / "Volumes"
    vols.mkdir()
    return home, outside, vols


def fb(mac, extra=None):
    home, _, vols = mac
    return FileBrowser(home=home, volumes=vols, extra=extra if extra is not None else [])


def code(call, *a):
    with pytest.raises(FileBrowseError) as e:
        call(*a)
    return e.value.status


# ---- escape attempts --------------------------------------------------------------------------------------
def test_symlink_out_of_home_is_refused(mac):
    home, outside, _ = mac
    os.symlink(outside, home / "Desktop" / "shortcut")
    b = fb(mac)
    assert code(b.list_dir, str(home / "Desktop" / "shortcut")) == 403
    assert code(b.model_file, str(home / "Desktop" / "shortcut" / "passwords.stl")) == 403


def test_symlink_to_a_single_file_outside_is_refused(mac):
    home, outside, _ = mac
    os.symlink(outside / "passwords.stl", home / "Desktop" / "pw.stl")
    assert code(fb(mac).model_file, str(home / "Desktop" / "pw.stl")) == 403


def test_symlink_into_a_dot_folder_inside_home_is_refused(mac):
    """Inside home, but into .ssh: the dotted-folder rule applies to where the link LANDS."""
    home, _, _ = mac
    os.symlink(home / ".ssh", home / "Desktop" / "keys")
    assert code(fb(mac).list_dir, str(home / "Desktop" / "keys")) == 403
    (home / ".ssh" / "evil.stl").write_text("x")
    assert code(fb(mac).model_file, str(home / "Desktop" / "keys" / "evil.stl")) == 403


def test_symlink_into_library_is_refused(mac):
    home, _, _ = mac
    os.symlink(home / "Library" / "Preferences", home / "Desktop" / "prefs")
    assert code(fb(mac).model_file, str(home / "Desktop" / "prefs" / "secret.stl")) == 403


def test_dot_dot_traversal_is_refused_before_resolving(mac):
    home, outside, _ = mac
    b = fb(mac)
    assert code(b.list_dir, str(home / "Desktop" / ".." / ".." / "outside")) == 400
    # even a ".." that stays inside home is refused: the rule is simple and has no exceptions
    assert code(b.list_dir, str(home / "Desktop" / "sub" / "..")) == 400
    assert code(b.model_file, str(home) + "/Desktop/../.ssh/id_ed25519") == 400


def test_absolute_path_outside_every_root_is_refused(mac):
    home, outside, _ = mac
    b = fb(mac)
    assert code(b.list_dir, str(outside)) == 403
    assert code(b.model_file, str(outside / "passwords.stl")) == 403
    assert code(b.list_dir, "/") == 403
    assert code(b.list_dir, "/etc") == 403
    assert code(b.list_dir, str(outside / "does-not-exist")) == 403    # same answer whether or not it exists


def test_a_sibling_folder_with_the_same_prefix_is_not_inside_home(mac):
    home, _, _ = mac
    sib = home.parent / (home.name + "-evil")
    sib.mkdir()
    assert code(fb(mac).list_dir, str(sib)) == 403


def test_relative_empty_and_nul_paths_are_refused(mac):
    b = fb(mac)
    assert code(b.list_dir, "Desktop") == 400
    assert code(b.list_dir, "") == 422
    assert code(b.list_dir, None) == 422
    assert code(b.list_dir, "/tmp/x\x00/y") == 400


def test_hidden_and_system_folders_are_refused(mac):
    home, _, _ = mac
    b = fb(mac)
    assert code(b.list_dir, str(home / ".ssh")) == 403
    assert code(b.list_dir, str(home / ".aws")) == 403
    assert code(b.list_dir, str(home / "Library")) == 403
    assert code(b.list_dir, str(home / "Library" / "Preferences")) == 403
    assert code(b.model_file, str(home / "Desktop" / ".hidden.stl")) == 403


def test_library_is_refused_whatever_its_case(mac):
    """The Mac's disk ignores case, so `~/library` is `~/Library`. This tmp filesystem may be case-sensitive and
    these paths do not exist, so realpath leaves the spelling alone and ONLY the casefold rule can refuse them."""
    home, _, _ = mac
    assert code(fb(mac).list_dir, str(home / "library" / "Preferences")) == 403
    assert code(fb(mac).list_dir, str(home / "LIBRARY")) == 403


def test_listing_never_names_a_way_out(mac):
    home, outside, _ = mac
    os.symlink(outside, home / "Desktop" / "escape")
    os.symlink(home / "Documents", home / "Desktop" / "docs-link")      # an in-bounds link IS fine
    os.symlink(home / "Desktop" / "nope", home / "Desktop" / "broken")
    names = {e["name"] for e in fb(mac).list_dir(str(home / "Desktop"))["entries"]}
    assert "escape" not in names and "broken" not in names
    assert "docs-link" in names


def test_home_listing_hides_library_and_dotted_folders(mac):
    home, _, _ = mac
    names = {e["name"] for e in fb(mac).list_dir(str(home))["entries"]}
    assert {"Desktop", "Downloads", "Documents"} <= names
    assert not names & {".ssh", ".aws", "Library"}


# ---- what browsing does show ------------------------------------------------------------------------------
def test_listing_shape_and_model_flag(mac):
    home, _, _ = mac
    out = fb(mac).list_dir(str(home / "Desktop"))
    by = {e["name"]: e for e in out["entries"]}
    assert ".hidden.stl" not in by
    assert by["benchy.3mf"]["is_model"] is True and by["benchy.3mf"]["kind"] == "3mf" and by["benchy.3mf"]["size"] == 5
    assert by["notes.txt"]["is_model"] is False
    assert by["sub"]["is_dir"] is True and "size" not in by["sub"]
    assert by["benchy.3mf"]["modified"].endswith("Z")
    assert [e["name"] for e in out["entries"]][0] == "sub"          # folders first
    assert out["parent"] == str(home.resolve())


def test_parent_is_none_at_the_top_of_a_root(mac):
    home, _, _ = mac
    assert fb(mac).list_dir(str(home))["parent"] is None


def test_content_only_for_model_files(mac):
    home, _, _ = mac
    b = fb(mac)
    assert b.model_file(str(home / "Desktop" / "benchy.3mf")).endswith("benchy.3mf")
    assert code(b.model_file, str(home / "Desktop" / "notes.txt")) == 422
    assert code(b.model_file, str(home / "Desktop")) == 404
    assert code(b.model_file, str(home / "Desktop" / "gone.stl")) == 404


# ---- places: detected by what exists ----------------------------------------------------------------------
def test_places_lists_only_what_exists(mac):
    home, _, _ = mac
    p = {x["id"]: x for x in fb(mac).places()}
    assert set(p) == {"desktop", "downloads", "documents", "home"}
    (home / "Documents").rmdir()
    assert "documents" not in {x["id"] for x in fb(mac).places()}


def test_cloud_roots_are_detected_and_browsable(mac):
    home, _, vols = mac
    (home / "Library" / "CloudStorage" / "GoogleDrive-alex@example.com" / "My Drive").mkdir(parents=True)
    (home / "Library" / "CloudStorage" / "GoogleDrive-alex@example.com" / "My Drive" / "cube.stl").write_text("s")
    (home / "Dropbox").mkdir()
    (home / "OneDrive - Acme").mkdir()
    (home / "Library" / "Mobile Documents" / "com~apple~CloudDocs").mkdir(parents=True)
    (vols / "GoogleDrive").mkdir()
    b = fb(mac)
    got = {x["path"]: x for x in b.places() if x["kind"] == "cloud"}
    names = sorted(x["name"] for x in got.values())
    assert names == ["Dropbox", "Google Drive", "Google Drive (alex@example.com)", "OneDrive (Acme)", "iCloud Drive"]
    gd = str(home.resolve() / "Library" / "CloudStorage" / "GoogleDrive-alex@example.com")
    assert gd in got
    # a cloud folder under ~/Library is browsable even though the rest of ~/Library is not
    listing = b.list_dir(gd + "/My Drive")
    assert [e["name"] for e in listing["entries"]] == ["cube.stl"]
    assert b.model_file(gd + "/My Drive/cube.stl")
    assert code(b.list_dir, str(home / "Library" / "CloudStorage")) == 403
    assert code(b.list_dir, str(home / "Library" / "Mobile Documents")) == 403


def test_no_cloud_place_is_claimed_when_none_exists(mac):
    assert [x for x in fb(mac).places() if x["kind"] == "cloud"] == []


def test_a_cloud_volume_outside_home_is_a_root_but_its_neighbours_are_not(mac):
    _, outside, vols = mac
    (vols / "GoogleDrive").mkdir()
    (vols / "GoogleDrive" / "a.stl").write_text("s")
    (vols / "Macintosh HD").mkdir()
    b = fb(mac)
    assert b.model_file(str(vols / "GoogleDrive" / "a.stl"))
    assert code(b.list_dir, str(vols / "Macintosh HD")) == 403
    assert code(b.list_dir, str(vols)) == 403


def test_explicit_extra_place_is_allowed_and_the_filesystem_root_never_is(mac):
    _, outside, _ = mac
    b = fb(mac, extra=[str(outside), "/", "relative/dir", str(outside / "missing")])
    assert [x["path"] for x in b.places() if x["id"].startswith("place-")] == [str(outside.resolve())]
    assert b.model_file(str(outside / "passwords.stl"))
    assert code(b.list_dir, "/etc") == 403


def test_extra_places_come_from_the_config_file(mac, isolated_dirs):
    import json
    _, outside, _ = mac
    (isolated_dirs / "config" / "file_places.json").write_text(json.dumps([str(outside)]))
    home, _, vols = mac
    b = FileBrowser(home=home, volumes=vols)
    assert any(x["path"] == str(outside.resolve()) for x in b.places())


def test_a_symlinked_cloud_shortcut_in_home_resolves_to_one_place(mac):
    """`~/Google Drive` is often a link into ~/Library/CloudStorage: it must appear once, not twice."""
    home, _, _ = mac
    real = home / "Library" / "CloudStorage" / "GoogleDrive-a@b.c"
    real.mkdir()
    os.symlink(real, home / "Google Drive")
    assert [x["name"] for x in fb(mac).places() if x["kind"] == "cloud"] == ["Google Drive (a@b.c)"]


# ---- over HTTP ----------------------------------------------------------------------------------------------
@pytest.fixture
async def client(isolated_dirs, mac):
    creds = MemoryStore()
    rec = RecordingStore(min_free_bytes=1)
    mgr = Manager(creds, store=rec, driver_factory=lambda fam: ManagedFake)
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()),
                  cameras=CameraHub(mgr.driver_for_camera), store=rec,
                  tokens=TokenStore(), started=time.time(), files=fb(mac))
    token = ctx.tokens.create("test")
    c = TestClient(TestServer(build_app(ctx)))
    await c.start_server()
    c.h = {"Authorization": f"Bearer {token}"}
    yield c
    await ctx.cameras.close()
    await c.close()
    rec.close()


async def test_routes_need_the_token(client):
    for path in ("/v1/files/places", "/v1/files/list?path=/", "/v1/files/content?path=/"):
        assert (await client.get(path)).status == 401


async def test_places_and_list_over_http(client, mac):
    home, _, _ = mac
    places = (await (await client.get("/v1/files/places", headers=client.h)).json())["places"]
    desktop = next(p for p in places if p["id"] == "desktop")
    r = await client.get("/v1/files/list", params={"path": desktop["path"]}, headers=client.h)
    assert r.status == 200
    names = [e["name"] for e in (await r.json())["entries"]]
    assert "benchy.3mf" in names


async def test_http_refusals_carry_plain_words_and_the_right_status(client, mac):
    home, outside, _ = mac
    os.symlink(outside, home / "Desktop" / "out")
    for path, status in ((str(outside), 403), (str(home / "Desktop" / "out"), 403), (str(home / ".ssh"), 403),
                         (str(home / "Desktop") + "/../.ssh", 400)):
        r = await client.get("/v1/files/list", params={"path": path}, headers=client.h)
        body = await r.json()
        assert r.status == status, (path, r.status, body)
        assert body["reason"]
    r = await client.get("/v1/files/list", headers=client.h)
    assert r.status == 422


async def test_content_streams_a_model_and_refuses_the_rest(client, mac):
    home, outside, _ = mac
    ok = await client.get("/v1/files/content", params={"path": str(home / "Desktop" / "benchy.3mf")}, headers=client.h)
    assert ok.status == 200 and await ok.read() == b"PK3mf"
    for path in (str(home / ".ssh" / "id_ed25519"), str(outside / "passwords.stl"), str(home / "Desktop" / "notes.txt")):
        r = await client.get("/v1/files/content", params={"path": path}, headers=client.h)
        assert r.status in (403, 422), path
        assert b"PRIVATE KEY" not in await r.read()


def test_a_cloud_link_pointing_at_the_filesystem_root_is_not_a_root(mac):
    """`~/Dropbox -> /` would otherwise make the whole disk browsable."""
    home, _, _ = mac
    os.symlink("/", home / "Dropbox")
    b = fb(mac)
    assert [x for x in b.places() if x["kind"] == "cloud"] == []
    assert code(b.list_dir, "/etc") == 403
    assert code(b.list_dir, "/") == 403


def test_a_cloud_link_into_a_dot_folder_or_elsewhere_is_not_a_root(mac):
    home, outside, _ = mac
    os.symlink(home / ".ssh", home / "OneDrive-keys")
    os.symlink(outside, home / "Google Drive")                 # outside home and not under /Volumes
    os.symlink(home / "Library" / "Preferences", home / "OneDrive-prefs")
    b = fb(mac)
    assert [x for x in b.places() if x["kind"] == "cloud"] == []
    assert code(b.model_file, str(home / ".ssh" / "id_ed25519")) == 403
    assert code(b.list_dir, str(outside)) == 403


@pytest.mark.skipif(WINDOWS, reason="the test names a folder with * and [ ] in it; Windows file names cannot contain *")
def test_a_home_folder_with_glob_characters_still_finds_its_cloud_folders(tmp_path):
    home = tmp_path / "ho[me]*x"
    (home / "Dropbox").mkdir(parents=True)
    (home / "Desktop").mkdir()
    vols = tmp_path / "Volumes"
    vols.mkdir()
    b = FileBrowser(home=home, volumes=vols, extra=[])
    assert [x["name"] for x in b.places() if x["kind"] == "cloud"] == ["Dropbox"]
