"""Lists: named collections of models he means to print ("To print", "Christmas", "Gifts").

PINNED, each with the MUTATION that makes its test fail:
  * there is always a default "To print" list, and it cannot be deleted (Add to list always has somewhere to go);
  * a list item is a reference: removing it, or deleting a list, touches no model and no file;
  * the same model twice on one list is one row;
  * a damaged lists file is an error, never an empty set of lists;
  * a Library model removed later stays on the list and says so.
"""
import json

import pytest

from printerpilot_hub.lists import ListError, ListStore, site_of

from test_queue import hub  # noqa: F401


async def lists(hub):
    r = await hub.get("/v1/lists", headers=hub.h)
    assert r.status == 200, await r.text()
    return (await r.json())["lists"]


def model(hub, tmp_path, name="Dragon.stl"):
    p = tmp_path / name
    p.write_bytes(b"solid x\nendsolid x\n")
    return hub.ctx.library.register("c-" + name, p, "in_place", name=name.rsplit(".", 1)[0]), p


async def test_there_is_always_a_default_to_print_list_and_it_stays(hub):
    """MUTATION: let `delete` remove the default list."""
    ls = await lists(hub)
    assert [(x["name"], x["default"]) for x in ls] == [("To print", True)]
    r = await hub.delete(f"/v1/lists/{ls[0]['id']}", headers=hub.h)
    body = await r.json()
    assert r.status == 409 and body["fix"]
    r = await hub.patch(f"/v1/lists/{ls[0]['id']}", json={"name": "Someday"}, headers=hub.h)
    assert [x["name"] for x in (await r.json())["lists"]] == ["Someday"]


async def test_make_rename_reorder_and_delete_lists(hub):
    r = await hub.post("/v1/lists", json={"name": "Christmas"}, headers=hub.h)
    assert r.status == 201
    xmas = (await r.json())["created"]
    gifts = (await (await hub.post("/v1/lists", json={"name": "Gifts"}, headers=hub.h)).json())["created"]
    ids = [x["id"] for x in await lists(hub)]
    r = await hub.put("/v1/lists/order", json={"order": [gifts, xmas, ids[0]]}, headers=hub.h)
    assert [x["name"] for x in (await r.json())["lists"]] == ["Gifts", "Christmas", "To print"]
    assert (await hub.put("/v1/lists/order", json={"order": [gifts]}, headers=hub.h)).status == 409
    assert (await hub.delete(f"/v1/lists/{xmas}", headers=hub.h)).status == 200
    assert [x["name"] for x in await lists(hub)] == ["Gifts", "To print"]
    assert (await hub.post("/v1/lists", json={"name": "  "}, headers=hub.h)).status == 422


async def test_library_models_and_links_go_on_a_list_once_each(hub, tmp_path):
    """MUTATION: drop the duplicate check in `add_item` -- a double tap would make two rows."""
    m, path = model(hub, tmp_path)
    lid = (await lists(hub))[0]["id"]
    r = await hub.post(f"/v1/lists/{lid}/items", json={"library_id": m["id"]}, headers=hub.h)
    assert r.status == 201
    again = await hub.post(f"/v1/lists/{lid}/items", json={"library_id": m["id"]}, headers=hub.h)
    assert again.status == 200 and (await again.json())["created"] is False
    r = await hub.post(f"/v1/lists/{lid}/items", json={"url": "https://www.printables.com/model/1-dragon",
                                                       "title": "Dragon", "thumbnail_url": "https://x/y.jpg"},
                       headers=hub.h)
    items = (await r.json())["lists"][0]["items"]
    assert [(i["kind"], i["title"]) for i in items] == [("library", "Dragon"), ("link", "Dragon")]
    assert items[0]["path"] == str(path) and items[1]["site"] == "Printables"
    assert all(i["picture_url"].startswith(f"/v1/lists/{lid}/items/") for i in items)
    assert (await hub.post(f"/v1/lists/{lid}/items", json={"url": "ftp://x"}, headers=hub.h)).status == 422
    assert (await hub.post(f"/v1/lists/{lid}/items", json={"library_id": "m-nope"}, headers=hub.h)).status == 404


async def test_removing_an_item_or_a_list_touches_no_model_and_no_file(hub, tmp_path):
    """MUTATION: delete the Library entry when its list item is removed."""
    m, path = model(hub, tmp_path)
    xmas = (await (await hub.post("/v1/lists", json={"name": "Christmas"}, headers=hub.h)).json())["created"]
    doc = await (await hub.post(f"/v1/lists/{xmas}/items", json={"library_id": m["id"]}, headers=hub.h)).json()
    item = doc["item"]
    assert (await hub.delete(f"/v1/lists/{xmas}/items/{item}", headers=hub.h)).status == 200
    await hub.post(f"/v1/lists/{xmas}/items", json={"library_id": m["id"]}, headers=hub.h)
    assert (await hub.delete(f"/v1/lists/{xmas}", headers=hub.h)).status == 200
    assert path.is_file() and hub.ctx.library.entry(m["id"]) is not None


async def test_a_model_removed_from_the_library_stays_on_the_list_and_says_so(hub, tmp_path):
    m, _ = model(hub, tmp_path)
    lid = (await lists(hub))[0]["id"]
    await hub.post(f"/v1/lists/{lid}/items", json={"library_id": m["id"]}, headers=hub.h)
    hub.ctx.library.delete(m["id"])
    item = (await lists(hub))[0]["items"][0]
    assert item["missing"] is True and "removed from your Library" in item["detail"]


async def test_moving_an_item_between_lists_and_reordering(hub, tmp_path):
    a, _ = model(hub, tmp_path, "A.stl")
    b, _ = model(hub, tmp_path, "B.stl")
    lid = (await lists(hub))[0]["id"]
    gifts = (await (await hub.post("/v1/lists", json={"name": "Gifts"}, headers=hub.h)).json())["created"]
    ia = (await (await hub.post(f"/v1/lists/{lid}/items", json={"library_id": a["id"]}, headers=hub.h)).json())["item"]
    ib = (await (await hub.post(f"/v1/lists/{lid}/items", json={"library_id": b["id"]}, headers=hub.h)).json())["item"]
    r = await hub.put(f"/v1/lists/{lid}/items/order", json={"order": [ib, ia]}, headers=hub.h)
    assert [i["id"] for i in (await r.json())["lists"][0]["items"]] == [ib, ia]
    r = await hub.patch(f"/v1/lists/{lid}/items/{ia}", json={"list": gifts}, headers=hub.h)
    by = {x["id"]: x for x in (await r.json())["lists"]}
    assert [i["id"] for i in by[lid]["items"]] == [ib] and [i["id"] for i in by[gifts]["items"]] == [ia]


async def test_queue_this_from_a_list_item_queues_it_and_starts_nothing(hub, tmp_path):
    m, _ = model(hub, tmp_path)
    r = await hub.post("/v1/queue", json={"library_id": m["id"]}, headers=hub.h)
    assert r.status == 201 and (await r.json())["kind"] == "model"
    assert all(d.uploads == [] and d.sent == [] for d in hub.drv.values())


def test_a_damaged_lists_file_is_an_error_not_an_empty_set(tmp_path):
    """MUTATION: make `_load` return [] on bad JSON -- the next write would replace every list."""
    p = tmp_path / "lists.json"
    p.write_text("{ nope")
    s = ListStore(p)
    with pytest.raises(ListError) as e:
        s.all()
    assert e.value.status == 503
    with pytest.raises(ListError):
        s.create("X")
    assert p.read_text() == "{ nope"


def test_lists_survive_a_restart(tmp_path):
    s = ListStore(tmp_path / "l.json")
    new = s.create("Gifts")
    s.add_item(new["id"], {"kind": "link", "url": "https://makerworld.com/x", "title": "X"})
    again = ListStore(tmp_path / "l.json").all()
    assert [x["name"] for x in again] == ["To print", "Gifts"] and again[1]["items"][0]["url"] == "https://makerworld.com/x"
    assert json.loads((tmp_path / "l.json").read_text())["version"] == 1


def test_site_names():
    assert site_of("https://makerworld.com/en/models/1") == "MakerWorld"
    assert site_of("https://www.printables.com/model/1") == "Printables"
    assert site_of("https://example.org/a") == "example.org"
