"""The Library: `GET /v1/library` and `POST /v1/library/models`, the two routes the phone's Make tab calls.

THE RULES THESE TESTS PIN (each docstring names the MUTATION that must turn it red):
  * both routes return the shape `LibraryItem` / `LibraryResponse` parse in the app (HubModelsExtra.swift);
  * an empty Library is a 200 with no items, and a Library that cannot be read is an ERROR, never an empty list
    (the app shows "isn't available" for an error and "is empty" for a 200, and must not mix them up);
  * a model whose file has gone missing does not break the list, and does not claim a path;
  * nothing is invented: no size, thumbnail or print time unless it is known;
  * the same client_id twice is one model.
"""
import json
import re
import time

import pytest
from aiohttp import FormData
from aiohttp.test_utils import TestClient, TestServer

from printerpilot_hub import paths
from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.executor import Executor
from printerpilot_hub.manager import Manager
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import Context, build_app

ISO = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")


@pytest.fixture
async def hub(isolated_dirs):
    store = RecordingStore(min_free_bytes=1)
    mgr = Manager(MemoryStore(), store=store)
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=store, tokens=TokenStore(), started=time.time())
    token = ctx.tokens.create("test")
    c = TestClient(TestServer(build_app(ctx)))
    await c.start_server()
    c.h = {"Authorization": f"Bearer {token}"}
    c.ctx = ctx
    yield c
    await ctx.cameras.close()
    await c.close()
    store.close()


@pytest.fixture
def stored_only(tmp_path, monkeypatch):
    """The PrinterPilot folder cannot be created (its parent is a FILE), so a download falls back to the hub's own
    stored copy. Several tests below are about that older, hub-owned storage and its delete machinery; this keeps
    them pointed at it. It is also the fallback's own test: a folder that cannot be written must not lose a download."""
    blocker = tmp_path / "not-a-folder"
    blocker.write_text("x")
    monkeypatch.setenv("PRINTERPILOT_FOLDER_DIR", str(blocker / "PrinterPilot"))


def form(meta: dict, file: bytes | None = None, filename="Benchy.3mf") -> FormData:
    f = FormData()
    f.add_field("metadata", json.dumps(meta), content_type="application/json")
    if file is not None:
        f.add_field("file", file, filename=filename, content_type="application/octet-stream")
    return f


async def add_file(hub, cid="c1", data=b"x" * 2048, filename="Benchy.3mf", **meta):
    return await hub.post("/v1/library/models", data=form({"client_id": cid, "kind": "file", "filename": filename, **meta},
                                                          data, filename), headers=hub.h)


async def items(hub):
    r = await hub.get("/v1/library", headers=hub.h)
    assert r.status == 200
    return (await r.json())["items"]


async def test_empty_library_is_a_200_with_no_items(hub):
    """MUTATION: make `library_list` answer 404 (or any error) when there is nothing stored. The app would then say
    'this hub doesn't offer a Library' to a customer who simply has no models yet."""
    r = await hub.get("/v1/library", headers=hub.h)
    assert r.status == 200
    assert await r.json() == {"items": []}


async def test_unreadable_library_is_an_error_not_an_empty_list(hub):
    """MUTATION: in `LibraryStore._load`, return [] instead of raising when index.json will not parse. Damaged
    would then read as 'your Library is empty'."""
    assert (await add_file(hub)).status == 201
    (paths.data_dir() / "library" / "index.json").write_text("{not json")
    r = await hub.get("/v1/library", headers=hub.h)
    assert r.status == 500
    body = await r.json()
    assert "damaged" in body["reason"] and body["fix"]
    for bad in ('{"models": 3}', '{"models": [1]}', '[]'):
        (paths.data_dir() / "library" / "index.json").write_text(bad)
        assert (await hub.get("/v1/library", headers=hub.h)).status == 500


async def test_requires_the_token(hub):
    """MUTATION: add '/v1/library' to PUBLIC_PATHS in server.py."""
    assert (await hub.get("/v1/library")).status == 401
    assert (await hub.post("/v1/library/models", data=form({"client_id": "a", "kind": "bookmark"}))).status == 401


async def test_added_file_comes_back_in_the_shape_the_app_parses(hub):
    """MUTATION: in `LibraryStore.view` rename "updated_at" to "updated", or drop "path". The app's LibraryItem
    needs id, name, kind; reads path to enable Adapt; reads ISO-8601 updated_at."""
    r = await add_file(hub, title="My Benchy", author="Alex", license="CC-BY", source_site="MakerWorld",
                       source_url="https://makerworld.com/x")
    assert r.status == 201
    created = await r.json()
    [it] = await items(hub)
    assert it == created
    assert it["id"].startswith("m-") and it["name"] == "My Benchy" and it["kind"] == "model"
    assert ISO.fullmatch(it["updated_at"])
    assert it["detail"].startswith("3MF file, 2 KB") and "PrinterPilot folder" in it["detail"]
    assert it["location"] == "folder"
    assert it["author"] == "Alex" and it["license"] == "CC-BY" and it["source_site"] == "MakerWorld"
    assert open(it["path"], "rb").read() == b"x" * 2048
    assert it.get("bookmark") in (None, False)


async def test_nothing_is_invented(hub):
    """MUTATION: in `LibraryStore.view` fill `thumbnail_url` (or a print time / size) with a placeholder when the
    entry has none. A stored file has no thumbnail and no print time that the hub knows; the keys must be absent."""
    await add_file(hub)
    [it] = await items(hub)
    assert "thumbnail_url" not in it and "print_time" not in it and "bookmark" not in it
    assert it["name"] == "Benchy"            # from the file name, not made up


@pytest.mark.usefixtures("stored_only")
async def test_a_missing_file_does_not_break_the_list(hub):
    """MUTATION: in `LibraryStore.file_path` drop the `is_file()` test (return the path regardless), or let
    `view` call `stat()` on it unguarded. The list would claim a path that is gone, or raise and blank the tab."""
    await add_file(hub, cid="a", filename="One.3mf")
    await add_file(hub, cid="b", filename="Two.stl")
    one = next(i for i in await items(hub) if i["name"] == "One")
    import os
    os.unlink(one["path"])
    got = {i["name"]: i for i in await items(hub)}
    assert set(got) == {"One", "Two"}
    assert "path" not in got["One"] and "no longer on the hub" in got["One"]["detail"]
    assert "path" in got["Two"]


async def test_missing_file_can_be_put_back_by_adding_it_again(hub):
    """MUTATION: in `LibraryStore.add`, delete the `existing` re-place branch. The detail text tells the customer
    to 'add it again'; that must actually restore the file instead of returning the empty shell."""
    await add_file(hub, cid="a")
    [it] = await items(hub)
    import os
    os.unlink(it["path"])
    r = await add_file(hub, cid="a", data=b"new" * 10)
    assert r.status == 200
    [again] = await items(hub)
    assert again["id"] == it["id"] and open(again["path"], "rb").read() == b"new" * 10


async def test_same_client_id_is_one_model(hub):
    """MUTATION: in `LibraryStore.add` skip the `existing` lookup. A re-send after a lost connection would add a
    duplicate (the app retries by design)."""
    a = await add_file(hub, cid="same")
    b = await add_file(hub, cid="same", data=b"different")
    assert (a.status, b.status) == (201, 200)
    assert (await a.json())["id"] == (await b.json())["id"]
    assert len(await items(hub)) == 1
    original = (await items(hub))[0]
    assert open(original["path"], "rb").read() == b"x" * 2048     # the first copy is kept


async def test_bookmark_stores_the_link_and_no_file(hub):
    """MUTATION: have a bookmark set `path` (or accept it without a web address). The app only offers Adapt when
    `path` is present and the item is not a bookmark."""
    r = await hub.post("/v1/library/models", headers=hub.h, data=form(
        {"client_id": "bk", "kind": "bookmark", "source_url": "https://www.printables.com/model/1", "source_site": "Printables",
         "title": "Vase", "thumbnail_url": "https://img.example/v.jpg"}))
    assert r.status == 201
    [it] = await items(hub)
    assert it["bookmark"] is True and "path" not in it and it["name"] == "Vase"
    assert it["thumbnail_url"] == "https://img.example/v.jpg" and "not been downloaded" in it["detail"]
    bad = await hub.post("/v1/library/models", headers=hub.h, data=form({"client_id": "b2", "kind": "bookmark",
                                                                         "source_url": "javascript:x"}))
    assert bad.status == 422


async def test_refusals_are_plain_and_store_nothing(hub):
    """MUTATION: in `LibraryStore.add` remove `check_suffix` or the file-required check. An .exe, or a 'file' with no
    file, would be stored."""
    r = await add_file(hub, cid="e", filename="virus.exe")
    assert r.status == 422 and "3MF, STL, STEP, OBJ or G-code" in (await r.json())["fix"]
    r = await hub.post("/v1/library/models", headers=hub.h, data=form({"client_id": "n", "kind": "file", "filename": "a.3mf"}))
    assert r.status == 422
    r = await hub.post("/v1/library/models", headers=hub.h, json={"client_id": "j"})
    assert r.status == 415
    assert await items(hub) == []
    leftovers = [p for p in (paths.data_dir() / "library").rglob("*") if p.is_file()]
    assert leftovers == []                      # staged uploads are cleaned up when refused


@pytest.mark.usefixtures("stored_only")
async def test_the_file_name_cannot_choose_where_it_is_stored(hub):
    """MUTATION: in `safe_file_name` stop taking `.name` (use the raw string). A name like ../../x.3mf would write
    outside the model's own folder."""
    r = await add_file(hub, cid="t", filename="../../../evil name.3mf")
    assert r.status == 201
    [it] = await items(hub)
    lib = (paths.data_dir() / "library" / "files").resolve()
    from pathlib import Path
    assert Path(it["path"]).resolve().parent.parent == lib
    assert Path(it["path"]).name == "evil name.3mf"


async def test_cad_designs_appear_as_projects_and_a_bad_one_does_not_break_the_list(hub):
    """MUTATION: in `design_items` drop the `damaged` branch's tolerance (e.g. index s["revisions"] unguarded) or stop appending designs in
    `library_list`, or read them from `<data>/cad` instead of the CAD service's own `<data>/cad/designs` (the bug: no design was ever listed).
    Designs made with the CAD engine must show as kind 'project', and a damaged design folder must not take the models down with it."""
    cad = paths.data_dir() / "cad" / "designs"          # where CadService keeps them (root / "designs")
    good = cad / "bracket.printerpilot"
    good.mkdir(parents=True)
    (good / "manifest.json").write_text(json.dumps({"name": "Bracket", "created_at": "2026-10-01T10:00:00Z"}))
    (cad / "broken.printerpilot").mkdir()           # no manifest: the store reports it as damaged
    await add_file(hub)
    got = {i["name"]: i for i in await items(hub)}
    assert got["Bracket"]["kind"] == "project" and got["Bracket"]["id"] == "design-bracket"
    assert got["Bracket"]["updated_at"] == "2026-10-01T10:00:00Z"
    assert got["broken"]["kind"] == "project" and "could not be read" in got["broken"]["detail"]
    assert got["Benchy"]["kind"] == "model"


async def test_step_and_obj_are_kept_in_the_library(hub):
    """The CAD kernel reads STEP, so the Library keeps it.
    MUTATION: drop ".step"/".stp"/".obj" from `LIBRARY_ACCEPTED` and this 422s."""
    for i, name in enumerate(["parametric-laptop-stand.shapr.step", "Part.STP", "bunny.obj"]):
        r = await add_file(hub, cid=f"cad{i}", filename=name)
        assert r.status == 201, (name, await r.text())
    detail = {it["name"]: it["detail"] for it in await items(hub)}
    assert any(d.startswith("STEP file") for d in detail.values()) and any(d.startswith("OBJ file") for d in detail.values())
    r = await add_file(hub, cid="zip1", filename="ALL MODEL FILES.zip")
    assert r.status == 422, "a bundle is still not a model"
# ---- delete and rename ------------------------------------------------------------------------------------------
@pytest.mark.usefixtures("stored_only")
async def test_delete_removes_the_entry_and_the_stored_file(hub):
    """MUTATION: in `LibraryStore.delete` skip the folder removal (or skip the index save). The model must leave the
    list AND its file must leave the disk; 204 on success."""
    created = await (await add_file(hub)).json()
    stored = paths.data_dir() / "library" / "files" / created["id"]
    assert stored.is_dir() and (await items(hub))
    r = await hub.delete(f"/v1/library/models/{created['id']}", headers=hub.h)
    assert r.status == 204
    assert await items(hub) == []
    assert not stored.exists()
    assert not list((paths.data_dir() / "library" / "files").glob(".deleting-*"))


async def test_delete_unknown_id_is_a_404_with_a_sentence(hub):
    """MUTATION: make `_find` return None instead of raising. An unknown id must be 404 with reason and fix."""
    r = await hub.delete("/v1/library/models/m-nope", headers=hub.h)
    assert r.status == 404
    body = await r.json()
    assert body["reason"] and body["fix"]


async def test_delete_leaves_other_models_alone(hub):
    """MUTATION: delete the whole `files` folder, or save an empty list. Only the named model goes."""
    a = await (await add_file(hub, cid="a", filename="A.3mf")).json()
    b = await (await add_file(hub, cid="b", filename="B.3mf")).json()
    assert (await hub.delete(f"/v1/library/models/{a['id']}", headers=hub.h)).status == 204
    left = await items(hub)
    assert [i["id"] for i in left] == [b["id"]] and "path" in left[0]


@pytest.mark.usefixtures("stored_only")
async def test_delete_that_cannot_remove_the_file_keeps_the_entry_and_says_so(hub, monkeypatch):
    """MUTATION: save the index before moving the folder aside, or swallow the OSError. If the file cannot be
    removed the model must stay in the list, the file must still be there, and the answer must not be a success."""
    created = await (await add_file(hub)).json()
    import printerpilot_hub.library as lib

    def boom(src, dst):
        raise OSError(13, "Permission denied")
    with monkeypatch.context() as m:
        m.setattr(lib.os, "replace", boom)
        r = await hub.delete(f"/v1/library/models/{created['id']}", headers=hub.h)
    assert r.status == 500
    body = await r.json()
    assert "still in your Library" in body["reason"] and body["fix"]
    got = await items(hub)
    assert [i["id"] for i in got] == [created["id"]] and "path" in got[0]


@pytest.mark.usefixtures("stored_only")
async def test_delete_whose_index_save_fails_restores_the_file(hub, monkeypatch):
    """MUTATION: drop the move-back in the save-failure branch. A failed index save must not leave an entry whose
    file has gone."""
    created = await (await add_file(hub)).json()
    import printerpilot_hub.library as lib

    def boom(self, models):
        raise OSError(28, "No space left on device")
    with monkeypatch.context() as m:
        m.setattr(lib.LibraryStore, "_save", boom)
        r = await hub.delete(f"/v1/library/models/{created['id']}", headers=hub.h)
    assert r.status == 500 and "not deleted" in (await r.json())["reason"]
    got = await items(hub)
    assert [i["id"] for i in got] == [created["id"]] and "path" in got[0]


async def test_delete_a_bookmark_works(hub):
    """MUTATION: require a file folder to exist. A bookmark has no stored file and must still delete."""
    r = await hub.post("/v1/library/models", data=form({"client_id": "bk", "kind": "bookmark",
                                                        "source_url": "https://example.com/m"}), headers=hub.h)
    mid = (await r.json())["id"]
    assert (await hub.delete(f"/v1/library/models/{mid}", headers=hub.h)).status == 204
    assert await items(hub) == []


async def test_rename_changes_the_display_name_only_and_the_path_still_resolves(hub):
    """MUTATION: in `rename` also rename the stored file or rewrite entry["file"]. `path` (which the adapt flow
    holds) must be byte-identical after a rename and the file must still be there."""
    from pathlib import Path
    created = await (await add_file(hub, data=b"abc" * 100)).json()
    path = created["path"]
    r = await hub.patch(f"/v1/library/models/{created['id']}", json={"name": "  My Benchy  "}, headers=hub.h)
    assert r.status == 200
    after = await r.json()
    assert after["name"] == "My Benchy" and after["path"] == path and after["id"] == created["id"]
    assert Path(path).is_file() and Path(path).read_bytes() == b"abc" * 100
    listed = (await items(hub))[0]
    assert listed == after            # same shape as the list; and the rename was persisted


async def test_rename_unknown_id_is_a_404(hub):
    """MUTATION: skip the lookup. Unknown id is 404."""
    r = await hub.patch("/v1/library/models/m-nope", json={"name": "x"}, headers=hub.h)
    assert r.status == 404 and (await r.json())["fix"]


@pytest.mark.parametrize("body", [{"name": ""}, {"name": "   "}, {"name": "x" * 201}, {}, {"name": 5}])
async def test_rename_to_a_bad_name_is_422_and_changes_nothing(hub, body):
    """MUTATION: drop the blank or length check. Refused in plain words, and the old name stays."""
    created = await (await add_file(hub)).json()
    r = await hub.patch(f"/v1/library/models/{created['id']}", json=body, headers=hub.h)
    assert r.status == 422
    j = await r.json()
    assert j["reason"] and j["fix"]
    assert (await items(hub))[0]["name"] == created["name"]


async def test_rename_with_a_body_that_is_not_json_is_422(hub):
    """MUTATION: remove the ValueError handling. A garbled body is a 422, not a 500."""
    created = await (await add_file(hub)).json()
    r = await hub.patch(f"/v1/library/models/{created['id']}", data=b"not json", headers=hub.h)
    assert r.status == 422


async def test_a_cad_design_is_refused_by_both_routes_and_nothing_is_touched(hub):
    """MUTATION: let `_find` fall through to the 404 / index path for design ids, or route them to a delete. A design
    id must be refused with a sentence naming the Design screen, and the design must still be listed."""
    cad = paths.data_dir() / "cad" / "designs"          # where CadService keeps them (root / "designs")
    d = cad / "bracket.printerpilot"
    d.mkdir(parents=True)
    (d / "manifest.json").write_text(json.dumps({"name": "Bracket", "created_at": "2026-10-01T10:00:00Z"}))
    for r in (await hub.delete("/v1/library/models/design-bracket", headers=hub.h),
              await hub.patch("/v1/library/models/design-bracket", json={"name": "New"}, headers=hub.h)):
        assert r.status == 422
        j = await r.json()
        assert "Design screen" in j["fix"] and "CAD" in j["reason"]
    assert (d / "manifest.json").is_file()
    assert [i["name"] for i in await items(hub)] == ["Bracket"]


async def test_delete_and_rename_need_the_token(hub):
    """MUTATION: add the routes to PUBLIC_PATHS. Both are behind the same token as the rest."""
    assert (await hub.delete("/v1/library/models/m-x")).status == 401
    assert (await hub.patch("/v1/library/models/m-x", json={"name": "x"})).status == 401


async def test_delete_goes_through_the_relay_as_204_not_502(hub):
    """MUTATION: return a bare `web.Response(status=204)`. The relay turns a body-less response into a 502."""
    from printerpilot_hub.tunnel import call_route
    created = await (await add_file(hub)).json()
    status, body = await call_route(hub.server.app, "peer", "DELETE", f"/v1/library/models/{created['id']}", None, None)
    assert status == 204 and body is None


@pytest.mark.usefixtures("stored_only")
async def test_delete_with_save_and_put_back_both_failing_names_where_the_file_is(hub, monkeypatch):
    """MUTATION: put `pass` back in the move-back `except`, or drop `aside` from the fix text. When the index save
    fails AND the file cannot be moved back, the customer must be told where the file is."""
    created = await (await add_file(hub)).json()
    import printerpilot_hub.library as lib
    real_replace = lib.os.replace
    calls = []

    def replace(src, dst):
        calls.append((src, dst))
        if len(calls) == 1:
            return real_replace(src, dst)          # the move-aside succeeds
        raise OSError(5, "Input/output error")     # the move-back fails

    def boom(self, models):
        raise OSError(28, "No space left on device")
    with monkeypatch.context() as m:
        m.setattr(lib.os, "replace", replace)
        m.setattr(lib.LibraryStore, "_save", boom)
        r = await hub.delete(f"/v1/library/models/{created['id']}", headers=hub.h)
    assert r.status == 500
    body = await r.json()
    assert "not deleted" in body["reason"]
    aside = paths.data_dir() / "library" / "files" / f".deleting-{created['id']}"
    assert str(aside) in body["fix"] and (aside / "Benchy.3mf").is_file()
