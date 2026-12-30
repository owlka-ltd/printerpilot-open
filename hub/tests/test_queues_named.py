"""Named queues: "set up a queue and name the queue and link a queue to a printer (or a collection of printers, inc all
printers)". Plus adding to a queue from anywhere, the plan each row shows, and "done by".

THE RULES PINNED HERE, each with the MUTATION that makes its test fail:
  * out of the box: one queue per printer plus "All printers", made ONCE (a deleted default stays deleted);
  * a free printer is offered the next job from the FIRST queue linked to it, in the order HE put the queues in;
  * a job only starts on a printer its queue is linked to, AND that its file suits;
  * nothing is ever started by listing, adding, moving or reordering -- only by a Start tap;
  * a model or a link that is not prepared is never offered and cannot be started;
  * a queue with jobs in it is never deleted with its jobs; they move, or nothing changes;
  * an entry from before named queues prints exactly where it always would have.
"""
import asyncio
import json
from datetime import datetime, timezone

import pytest

from printerpilot_hub import queue_plan
from printerpilot_hub.drivers.base import DriverError
from printerpilot_hub.print_queue import ALL, QueueStore, can_take, queue_of, ready_prompts

from test_queue import MB, add, gcode, hub, settle  # noqa: F401 - the fixture is used by name


async def view(hub):
    r = await hub.get("/v1/queue", headers=hub.h)
    assert r.status == 200, await r.text()
    return await r.json()


def qid(doc, name):
    return next(q["id"] for q in doc["queues"] if q["name"] == name)


def nothing_sent(hub):
    return all(d.uploads == [] and d.sent == [] for d in hub.drv.values())


# ---------------------------------------------------------------------------------------------------- defaults
async def test_out_of_the_box_every_printer_has_a_queue_and_there_is_all_printers(hub):
    doc = await view(hub)
    names = [q["name"] for q in doc["queues"]]
    assert names == ["SV08 Max", "SV08 Two", "U1", "All printers"]
    by = {q["name"]: q for q in doc["queues"]}
    assert by["SV08 Max"]["printers"] == ["sv08-max"] and by["All printers"]["printers"] == ALL
    assert by["All printers"]["all_printers"] is True


async def test_a_deleted_default_queue_is_not_put_back(hub):
    """MUTATION: drop the `seeded` check in `ensure_defaults` -- every list would resurrect a queue he deleted."""
    doc = await view(hub)
    r = await hub.delete(f"/v1/queues/{qid(doc, 'U1')}", headers=hub.h)
    assert r.status == 200
    for _ in range(2):
        assert "U1" not in [q["name"] for q in (await view(hub))["queues"]]


def test_a_newly_paired_printer_gets_its_own_queue_once(tmp_path):
    s = QueueStore(tmp_path / "q.json", tmp_path / "f")
    s.ensure_defaults([("a", "A")])
    assert [q["name"] for q in s.queues()] == ["A", "All printers"]
    assert s.ensure_defaults([("a", "A"), ("b", "B")]) is True
    assert [q["name"] for q in s.queues()] == ["A", "All printers", "B"]
    assert s.ensure_defaults([("a", "A"), ("b", "B")]) is False, "nothing to do is no write"


def test_a_queue_file_from_before_named_queues_still_reads_and_keeps_its_jobs_where_they_were(tmp_path):
    """MUTATION: read a v1 file as having no entries, or migrate a targeted job into All printers."""
    p = tmp_path / "q.json"
    p.write_text(json.dumps({"version": 1, "entries": [
        {"id": "old1", "name": "Owl", "file_name": "e.gcode", "target_printer": "u1", "prepared_for": None},
        {"id": "old2", "name": "Any", "file_name": "a.gcode", "target_printer": None, "prepared_for": None}]}))
    s = QueueStore(p, tmp_path / "f")
    assert [e["id"] for e in s.entries()] == ["old1", "old2"]
    s.ensure_defaults([("sv08-max", "SV08 Max"), ("u1", "U1")])
    queues, entries = s.snapshot()
    assert queue_of(entries[0], queues)["name"] == "U1"
    assert queue_of(entries[1], queues)["name"] == "All printers"
    assert all(e.get("queue_id") for e in entries), "migrated, so relinking the queue carries them with it"


def test_a_job_queued_for_one_printer_before_named_queues_still_starts_on_that_printer(tmp_path):
    """MUTATION: drop `pinned_printer` in the migration. A file prepared for the SV08 that he queued for the U1 was
    startable on the U1 before; after migration `compatible` would fall back to prepared_for and refuse it."""
    p = tmp_path / "q.json"
    p.write_text(json.dumps({"version": 1, "entries": [
        {"id": "old1", "name": "Owl", "file_name": "e.gcode", "target_printer": "u1",
         "prepared_for": {"printer_id": "sv", "brand": "Sovol", "model": "SV08 Max"}}]}))
    s = QueueStore(p, tmp_path / "f")
    s.ensure_defaults([("sv", "SV08 Max"), ("u1", "U1")])
    queues, entries = s.snapshot()
    assert can_take(entries[0], U1, queues) and not can_take(entries[0], SV, queues)


# ---------------------------------------------------------------------------------------------------- who is offered what
SV = {"id": "sv", "name": "SV08 Max", "brand": "Sovol", "model": "SV08 Max", "online": True, "state": "idle",
      "capabilities": ["status", "start"]}
SV2 = {**SV, "id": "sv2", "name": "SV08 Two"}
U1 = {"id": "u1", "name": "U1", "brand": "Snapmaker", "model": "U1", "online": True, "state": "idle",
      "capabilities": ["status", "start"]}


def job(eid, q, model="SV08 Max", brand="Sovol", kind="file"):
    return {"id": eid, "name": eid, "kind": kind, "queue_id": q,
            "prepared_for": {"printer_id": "sv", "brand": brand, "model": model}}


def test_a_free_printer_takes_from_its_queues_in_the_order_he_set():
    """MUTATION: walk entries in file order instead of queues in his order (the 'christmas' job would lose)."""
    queues = [{"id": "xmas", "name": "Christmas", "printers": ["sv"]},
              {"id": "svq", "name": "SV08 Max", "printers": ["sv"]}]
    entries = [job("everyday", "svq"), job("trinket", "xmas")]
    out = ready_prompts(entries, [SV], queues=queues)
    assert [(r["entry_id"], r["queue_name"]) for r in out] == [("trinket", "Christmas")]
    queues.reverse()
    assert ready_prompts(entries, [SV], queues=queues)[0]["entry_id"] == "everyday"


def test_a_queue_linked_to_a_set_of_printers_feeds_only_those():
    """MUTATION: make `links` always True."""
    queues = [{"id": "pair", "name": "The two SV08s", "printers": ["sv", "sv2"]}]
    entries = [job("a", "pair"), job("b", "pair"), job("c", "pair")]
    sv3 = {**SV, "id": "sv3", "name": "SV08 Three"}       # the same machine, but not linked: must not be offered
    out = ready_prompts(entries, [sv3, SV, SV2, U1], queues=queues)
    assert [(r["printer_id"], r["entry_id"]) for r in out] == [("sv", "a"), ("sv2", "b")]


def test_all_printers_still_never_puts_gcode_on_a_different_machine():
    """MUTATION: drop `compatible` from the pick -- SV08 G-code would be offered to the U1."""
    queues = [{"id": "all", "name": "All printers", "printers": ALL}]
    out = ready_prompts([job("a", "all")], [U1], queues=queues)
    assert out == []
    assert can_take(job("a", "all"), SV2, queues) and not can_take(job("a", "all"), U1, queues)


def test_a_model_or_link_not_yet_prepared_is_never_offered():
    """MUTATION: drop `startable` from `ready_prompts`."""
    queues = [{"id": "q", "name": "Q", "printers": ["sv"]}]
    entries = [job("m", "q", kind="model"), job("l", "q", kind="link"), job("f", "q")]
    assert [r["entry_id"] for r in ready_prompts(entries, [SV], queues=queues)] == ["f"]


# ---------------------------------------------------------------------------------------------------- routes
async def test_named_queue_create_rename_relink_reorder_delete(hub, tmp_path):
    r = await hub.post("/v1/queues", json={"name": "Christmas batch", "printers": ["sv08-max", "sv08-two"]},
                       headers=hub.h)
    assert r.status == 201
    doc = await r.json()
    xmas = doc["created"]
    r = await hub.patch(f"/v1/queues/{xmas}", json={"name": "Wyverns", "printers": ALL}, headers=hub.h)
    doc = await r.json()
    q = next(q for q in doc["queues"] if q["id"] == xmas)
    assert (q["name"], q["printers"]) == ("Wyverns", ALL)
    order = [xmas] + [q["id"] for q in doc["queues"] if q["id"] != xmas]
    doc = await (await hub.put("/v1/queues/order", json={"order": order}, headers=hub.h)).json()
    assert doc["queues"][0]["name"] == "Wyverns"
    stale = await hub.put("/v1/queues/order", json={"order": order[:-1]}, headers=hub.h)
    assert stale.status == 409
    assert (await hub.delete(f"/v1/queues/{xmas}", headers=hub.h)).status == 200
    assert xmas not in [q["id"] for q in (await view(hub))["queues"]]


@pytest.mark.parametrize("body,status", [({"name": "", "printers": ALL}, 422), ({"name": "X", "printers": []}, 422),
                                         ({"name": "X", "printers": ["nope"]}, 404), ({"name": "X"}, 422)])
async def test_a_queue_needs_a_name_and_real_printers(hub, body, status):
    r = await hub.post("/v1/queues", json=body, headers=hub.h)
    assert r.status == status and (await r.json())["reason"]


async def test_adding_to_a_named_queue_and_listing_it(hub, tmp_path):
    doc = await view(hub)
    r, e = await add(hub, tmp_path, queue=qid(doc, "SV08 Two"))
    assert r.status == 201 and e["queue_id"] == qid(doc, "SV08 Two") and e["target_printer"] == "sv08-two"
    doc = await view(hub)
    assert next(q for q in doc["queues"] if q["name"] == "SV08 Two")["entry_ids"] == [e["id"]]
    assert [r["printer_id"] for r in doc["ready"]] == ["sv08-two"], "only the printer its queue is linked to"
    assert nothing_sent(hub)


async def test_a_queued_file_names_where_the_hub_keeps_it_so_its_layers_can_be_opened(hub, tmp_path):
    """MUTATION: drop the `file_path` line in `QueueManager.public`: the app has nothing to open the layers from."""
    _, e = await add(hub, tmp_path)
    doc = await view(hub)
    row = next(x for x in doc["entries"] if x["id"] == e["id"])
    assert row["file_path"].endswith(".gcode") and row["file_path"] != ""
    assert "file_name" not in row
    r = await hub.post("/v1/preview/toolpaths", json={"path": row["file_path"]}, headers=hub.h)
    assert r.status in (200, 422), await r.text()      # the route reads the path (a toy G-code may have no layers)
    assert r.status != 404


async def test_the_older_printer_field_lands_in_that_printers_own_queue(hub, tmp_path):
    doc = await view(hub)
    _, e = await add(hub, tmp_path, printer="u1")
    assert e["queue_id"] == qid(doc, "U1")
    _, e2 = await add(hub, tmp_path)
    assert e2["queue_id"] == qid(doc, "All printers")


async def test_start_is_refused_on_a_printer_the_queue_is_not_linked_to(hub, tmp_path):
    """MUTATION: drop the `links(queue, pid)` check in `QueueService.start`."""
    doc = await view(hub)
    _, e = await add(hub, tmp_path, queue=qid(doc, "SV08 Max"))
    r = await hub.post(f"/v1/queue/{e['id']}/start", json={"printer": "sv08-two"}, headers=hub.h)
    body = await r.json()
    assert r.status == 422 and "does not print on SV08 Two" in body["reason"] and body["fix"]
    await asyncio.sleep(0.05)
    assert nothing_sent(hub)


async def test_a_queue_relinked_to_another_printer_takes_its_jobs_with_it(hub, tmp_path):
    doc = await view(hub)
    q = qid(doc, "SV08 Max")
    _, e = await add(hub, tmp_path, queue=q)
    await hub.patch(f"/v1/queues/{q}", json={"printers": ["sv08-two"]}, headers=hub.h)
    doc = await view(hub)
    assert [r["printer_id"] for r in doc["ready"]] == ["sv08-two"]
    assert next(x for x in doc["entries"] if x["id"] == e["id"])["queue_id"] == q


async def test_reordering_one_queue_never_moves_another_queues_jobs(hub, tmp_path):
    """MUTATION: in a scoped reorder, rebuild the whole list from `ids` (the other queue's jobs would vanish or move)."""
    doc = await view(hub)
    a, b = qid(doc, "SV08 Max"), qid(doc, "U1")
    ids = []
    for i, q in enumerate([a, b, a, b, a]):
        _, e = await add(hub, tmp_path, queue=q, name=f"j{i}")
        ids.append(e["id"])
    mine = [ids[4], ids[0], ids[2]]
    r = await hub.put("/v1/queue/order", json={"queue": a, "order": mine}, headers=hub.h)
    assert r.status == 200
    doc = await r.json()
    assert next(q for q in doc["queues"] if q["id"] == a)["entry_ids"] == mine
    assert next(q for q in doc["queues"] if q["id"] == b)["entry_ids"] == [ids[1], ids[3]]
    bad = await hub.put("/v1/queue/order", json={"queue": a, "order": mine[:2]}, headers=hub.h)
    assert bad.status == 409


async def test_moving_a_job_to_another_queue_puts_it_last_there(hub, tmp_path):
    doc = await view(hub)
    a, b = qid(doc, "SV08 Max"), qid(doc, "SV08 Two")
    _, x = await add(hub, tmp_path, queue=b, name="already there")
    _, y = await add(hub, tmp_path, queue=a, name="moving")
    r = await hub.patch(f"/v1/queue/{y['id']}", json={"queue": b}, headers=hub.h)
    assert r.status == 200
    doc = await r.json()
    assert next(q for q in doc["queues"] if q["id"] == b)["entry_ids"] == [x["id"], y["id"]]
    assert nothing_sent(hub)


async def test_moving_gcode_to_a_queue_none_of_whose_printers_can_print_it_is_refused_in_words(hub, tmp_path):
    """MUTATION: skip the compatibility check in `queue_edit` -- the job would sit in a queue where Start must refuse."""
    doc = await view(hub)
    _, y = await add(hub, tmp_path, queue=qid(doc, "SV08 Max"))
    r = await hub.patch(f"/v1/queue/{y['id']}", json={"queue": qid(doc, "U1")}, headers=hub.h)
    body = await r.json()
    assert r.status == 422 and "prepared for Sovol SV08 Max" in body["reason"] and "Prepare it again" in body["fix"]
    assert next(x for x in (await view(hub))["entries"] if x["id"] == y["id"])["queue_id"] == qid(doc, "SV08 Max")


async def test_deleting_a_queue_never_deletes_its_jobs(hub, tmp_path):
    """MUTATION: in `delete_queue`, drop the jobs with the queue."""
    doc = await view(hub)
    a, allq = qid(doc, "SV08 Max"), qid(doc, "All printers")
    _, e = await add(hub, tmp_path, queue=a)
    r = await hub.delete(f"/v1/queues/{a}", headers=hub.h)
    body = await r.json()
    assert r.status == 409 and "1 job" in body["reason"] and body["fix"]
    assert a in [q["id"] for q in (await view(hub))["queues"]]
    r = await hub.delete(f"/v1/queues/{a}?move_to={allq}", headers=hub.h)
    doc = await r.json()
    assert r.status == 200 and a not in [q["id"] for q in doc["queues"]]
    assert next(q for q in doc["queues"] if q["id"] == allq)["entry_ids"] == [e["id"]]
    assert hub.ctx.queue.file_path(hub.ctx.queue.get(e["id"])).is_file(), "the hub's copy is kept with the job"


# ---------------------------------------------------------------------------------------------------- from anywhere
def library_file(hub, tmp_path, name):
    p = tmp_path / name
    if name.endswith(".gcode"):
        p.write_bytes(b"; printer_model = SV08 Max\nG1 X1\n")
    else:
        p.write_bytes(b"solid x\nendsolid x\n")
    return hub.ctx.library.register("c-" + name, p, "in_place", name=name.rsplit(".", 1)[0])


async def test_a_library_model_is_queued_as_not_prepared_and_cannot_start(hub, tmp_path):
    """MUTATION: queue an STL as a "file" entry -- Start would upload a mesh to a printer."""
    m = library_file(hub, tmp_path, "Dragon.stl")
    doc = await view(hub)
    r = await hub.post("/v1/queue", json={"library_id": m["id"], "queue": qid(doc, "U1")}, headers=hub.h)
    e = await r.json()
    assert r.status == 201 and e["kind"] == "model" and e["startable"] is False
    doc = await view(hub)
    row = next(x for x in doc["entries"] if x["id"] == e["id"])
    assert row["plan"]["needs"].startswith("Not prepared yet. Prepare it for U1")
    assert doc["ready"] == []
    r = await hub.post(f"/v1/queue/{e['id']}/start", json={}, headers=hub.h)
    assert r.status == 409 and "Prepare" in (await r.json())["fix"]
    assert nothing_sent(hub)


async def test_a_prepared_file_takes_the_place_and_queue_of_the_model_it_replaces(hub, tmp_path):
    """MUTATION: ignore `replaces` (the prepared file would go to the end of All printers, and the model row stay)."""
    m = library_file(hub, tmp_path, "Dragon.stl")
    doc = await view(hub)
    u1 = qid(doc, "SV08 Max")
    _, first = await add(hub, tmp_path, queue=u1, name="first")
    model = await (await hub.post("/v1/queue", json={"library_id": m["id"], "queue": u1}, headers=hub.h)).json()
    _, last = await add(hub, tmp_path, queue=u1, name="last")
    r, e = await add(hub, tmp_path, replaces=model["id"], name="Dragon prepared")
    assert r.status == 201 and e["queue_id"] == u1
    doc = await view(hub)
    assert next(q for q in doc["queues"] if q["id"] == u1)["entry_ids"] == [first["id"], e["id"], last["id"]]


async def test_a_library_gcode_file_is_queued_ready_to_start(hub, tmp_path):
    m = library_file(hub, tmp_path, "Owl.gcode")
    r = await hub.post("/v1/queue", json={"library_id": m["id"], "prepared_for": "sv08-max"}, headers=hub.h)
    e = await r.json()
    assert r.status == 201, e
    assert e["kind"] == "file" and e["startable"] is True and e["library_id"] == m["id"]


async def test_a_link_is_queued_as_a_reminder(hub):
    r = await hub.post("/v1/queue", json={"url": "https://makerworld.com/en/models/123", "title": "Dragon"},
                       headers=hub.h)
    e = await r.json()
    assert r.status == 201 and e["kind"] == "link" and e["site"] == "MakerWorld" and e["startable"] is False
    assert (await hub.post("/v1/queue", json={"url": "javascript:alert(1)"}, headers=hub.h)).status == 422


async def test_a_file_on_a_printer_is_queued_for_that_printer_and_started_where_it_is(hub, tmp_path):
    """MUTATION: upload the hub's (absent) copy in `start`, or let it start on another printer."""
    drv = hub.drv["sv08-two"]

    async def meta(path):
        return {"estimated_time_s": 3600, "filament_weight_g": 12.5, "filament_total_mm": 4000}
    drv.file_metadata = meta
    r = await hub.post("/v1/queue", json={"printer_file": {"printer": "sv08-two", "path": "Owl.gcode"}}, headers=hub.h)
    e = await r.json()
    doc = await view(hub)
    assert r.status == 201 and e["kind"] == "printer_file" and e["queue_id"] == qid(doc, "SV08 Two")
    row = next(x for x in doc["entries"] if x["id"] == e["id"])
    assert row["plan"]["grams"] == 12.5 and row["plan"]["time_s"] == 3600
    assert (await hub.post(f"/v1/queue/{e['id']}/start", json={"printer": "sv08-max"}, headers=hub.h)).status == 422
    r = await hub.post(f"/v1/queue/{e['id']}/start", json={}, headers=hub.h)
    assert r.status == 202
    await settle(hub)
    assert drv.uploads == [] and drv.sent == [("start", {"file": "Owl.gcode"})]
    assert hub.drv["sv08-max"].sent == []
    assert (await view(hub))["entries"] == []


async def test_a_printer_file_that_has_gone_is_said_not_started(hub):
    drv = hub.drv["sv08-two"]

    async def gone(path):
        raise DriverError("not found", "")
    drv.file_metadata = gone
    e = await (await hub.post("/v1/queue", json={"printer_file": {"printer": "sv08-two", "path": "x.gcode"}},
                              headers=hub.h)).json()
    r = await hub.post(f"/v1/queue/{e['id']}/start", json={}, headers=hub.h)
    assert r.status == 409 and "no longer on SV08 Two" in (await r.json())["reason"]
    assert drv.sent == []


async def test_a_printer_file_whose_bed_is_under_50c_is_not_queued(hub):
    """THE BED FLOOR (bed_floor.py) for a file already on a printer: read from the printer, refused in words, nothing queued.
    Found by the Mac UX sweep (SweepMacControl), which queued a 40 C file from Files on a printer.
    MUTATION: drop the bed reading from `_queue_add_printer_file` -> red."""
    from printerpilot_hub import bed_floor
    drv = hub.drv["sv08-two"]

    async def cold(path):
        return bed_floor.read_text("M140 S40\nM190 S40\nG28\n")
    drv.bed_reading = cold
    before = len((await view(hub))["entries"])
    r = await hub.post("/v1/queue", json={"printer_file": {"printer": "sv08-two", "path": "Cold.gcode"}}, headers=hub.h)
    body = await r.json()
    assert r.status == 422 and "40°C" in body["reason"] and "not queued" in body["reason"] and "50°C" in body["fix"]
    assert len((await view(hub))["entries"]) == before

    async def warm(path):
        return bed_floor.read_text("M140 S60\nM190 S60\n")
    drv.bed_reading = warm
    assert (await hub.post("/v1/queue", json={"printer_file": {"printer": "sv08-two", "path": "Warm.gcode"}},
                           headers=hub.h)).status == 201


async def test_a_printer_file_is_refused_by_a_queue_that_does_not_print_on_its_printer(hub):
    doc = await view(hub)
    r = await hub.post("/v1/queue", json={"printer_file": {"printer": "sv08-two", "path": "x.gcode"},
                                          "queue": qid(doc, "U1")}, headers=hub.h)
    assert r.status == 422 and "only print on that printer" in (await r.json())["fix"]


async def test_nothing_on_the_new_routes_starts_a_print(hub, tmp_path):
    """MUTATION: call `start` from any write route. Every route below runs with free printers and ready jobs."""
    doc = await view(hub)
    a = qid(doc, "SV08 Max")
    _, e = await add(hub, tmp_path, queue=a)
    _, e2 = await add(hub, tmp_path, queue=a)
    await hub.put("/v1/queue/order", json={"queue": a, "order": [e2["id"], e["id"]]}, headers=hub.h)
    await hub.patch(f"/v1/queue/{e['id']}", json={"queue": qid(doc, "SV08 Two")}, headers=hub.h)
    await hub.post("/v1/queues", json={"name": "N", "printers": ALL}, headers=hub.h)
    await hub.patch(f"/v1/queues/{a}", json={"name": "Renamed"}, headers=hub.h)
    await view(hub)
    await asyncio.sleep(0.05)
    assert nothing_sent(hub)


# ---------------------------------------------------------------------------------------------------- the plan
NOW = datetime(2025, 8, 12, 12, 0, tzinfo=timezone.utc)


def test_done_by_follows_the_print_running_now_then_each_job_in_order():
    """MUTATION: start the first queued job at `now` on a printer that is mid-print."""
    busy = {**SV, "state": "printing", "job": {"eta_at": "2025-08-12T14:00:00Z"}}
    queues = [{"id": "q", "name": "Q", "printers": ["sv"]}]
    entries = [job("a", "q"), job("b", "q")]
    fc = queue_plan.forecast(queues, entries, [busy], lambda e, p: 3600.0, NOW)
    assert fc["assigned"]["a"]["starts_at"] == "2025-08-12T14:00:00Z"
    assert fc["queues"][0]["done_by"] == "2025-08-12T16:00:00Z"
    assert fc["printers"][0]["done_by"] == "2025-08-12T16:00:00Z" and fc["printers"][0]["next_entry_id"] == "a"
    assert "Nothing in a queue starts on its own" in fc["basis"]


def test_a_queue_on_several_printers_spreads_to_whichever_is_free_first():
    busy = {**SV, "state": "printing", "job": {"eta_at": "2025-08-12T15:00:00Z"}}
    queues = [{"id": "q", "name": "Q", "printers": ALL}]
    fc = queue_plan.forecast(queues, [job("a", "q"), job("b", "q")], [busy, SV2], lambda e, p: 3600.0, NOW)
    assert [fc["assigned"][x]["printer_id"] for x in "ab"] == ["sv2", "sv2"]
    assert fc["queues"][0]["done_by"] == "2025-08-12T14:00:00Z"


def test_an_unknown_time_is_said_never_guessed():
    """MUTATION: treat a missing time as 0 -- "done by" would be a confident lie."""
    queues = [{"id": "q", "name": "Q", "printers": ["sv"]}]
    entries = [job("a", "q"), job("b", "q")]
    fc = queue_plan.forecast(queues, entries, [SV], lambda e, p: None if e["id"] == "a" else 60.0, NOW)
    assert fc["queues"][0]["done_by"] is None and "does not say how long" in fc["queues"][0]["note"]
    assert fc["printers"][0]["done_by"] is None
    paused = {**SV, "state": "paused"}
    fc = queue_plan.forecast(queues, entries, [paused], lambda e, p: 60.0, NOW)
    assert fc["queues"][0]["done_by"] is None and "paused" in fc["queues"][0]["note"]


def test_an_unprepared_model_makes_its_queue_finish_unknown_but_the_timed_part_is_still_said():
    """MUTATION: fill `done_by` while a job is untimed, or drop `timed_done_by`."""
    queues = [{"id": "q", "name": "Q", "printers": ["sv"]}]
    fc = queue_plan.forecast(queues, [job("a", "q"), job("m", "q", kind="model")], [SV], lambda e, p: 60.0, NOW)
    q = fc["queues"][0]
    assert q["done_by"] is None and q["unknown"] == 1
    assert q["timed_done_by"] == "2025-08-12T12:01:00Z" and q["note"] == "Not counting 1 job not prepared or not timed yet."
    only_model = queue_plan.forecast(queues, [job("m", "q", kind="model")], [SV], lambda e, p: 60.0, NOW)["queues"][0]
    assert only_model["timed_done_by"] is None and "finish is not known" in only_model["note"]


def test_colours_needed_against_whats_loaded():
    """MUTATION: compare colours with `==`, or warn on a single-colour job's colour."""
    u1 = {**U1, "materials": [
        {"slot": 1, "tool": 0, "colour_hex": "#F8F81C", "type": "PLA", "name": "Yellow PLA", "remaining_pct": None, "active": False},
        {"slot": 2, "tool": 1, "colour_hex": "#000000", "type": "PLA", "name": "Black PLA", "remaining_pct": None, "active": False}]}
    ok = queue_plan.colour_check([{"hex": "#FCEF01", "type": "PLA"}, {"hex": "#161616", "type": "PLA"}], u1)
    assert ok["warning"] is None and [r["slot"] for r in ok["rows"]] == [1, 2]
    three = queue_plan.colour_check([{"hex": "#FCEF01", "type": "PLA"}, {"hex": "#161616", "type": "PLA"},
                                     {"hex": "#FFFFFF", "type": "PLA"}], u1)
    assert "Needs 3 colours; U1 has 2 loaded." in three["warning"]
    petg = queue_plan.colour_check([{"hex": "#FFFFFF", "type": "PETG"}], u1)
    assert "Needs PETG" in petg["warning"]
    one = queue_plan.colour_check([{"hex": "#FF0000", "type": "PLA"}], {**SV, "materials": u1["materials"][:1]})
    assert one["warning"] is None, "a single-colour job on one reel is not warned about colour"
    unknown = queue_plan.colour_check([{"hex": "#FF0000", "type": "PLA"}], {**SV, "materials": []})
    assert unknown["warning"] is None and "has not said" in unknown["note"]


async def test_each_row_has_its_estimate_for_the_printer_that_would_take_it(hub, tmp_path):
    p = tmp_path / "Timed.gcode"
    p.write_text("; printer_model = SV08 Max\nG1 X1\n; estimated printing time (normal mode) = 1h 0m 0s\n"
                 "; total filament used [g] = 21.50\n; filament_type = PETG\n; filament_colour = #FF0000\n")

    async def bias():
        return 1.1
    hub.drv["sv08-two"].eta_bias = bias
    doc = await view(hub)
    _, e = await add(hub, tmp_path, path=str(p), queue=qid(doc, "SV08 Two"))
    doc = await view(hub)
    plan = next(x for x in doc["entries"] if x["id"] == e["id"])["plan"]
    assert plan["printer_name"] == "SV08 Two"
    assert plan["time_s"] == 3960 and "Corrected" in plan["time_basis"], plan
    assert plan["grams"] == 21.5
    fq = next(f for f in doc["forecast"]["queues"] if f["queue_id"] == qid(doc, "SV08 Two"))
    assert set(fq) >= {"done_by", "note", "unknown"}
    assert doc["forecast"]["basis"]


async def test_a_reel_that_will_not_last_is_a_warning_on_the_row(tmp_path):
    """MUTATION: drop the `filament` sentence from `warnings` (the row would say nothing about the reel)."""
    p = tmp_path / "Long.gcode"
    p.write_text("; printer_model = SV08 Max\nG1 X1\n; filament used [mm] = 90000.00\n")
    queues = [{"id": "q", "name": "Q", "printers": ["sv"]}]
    e = {"id": "a", "name": "Long", "kind": "file", "queue_id": "q", "file_name": "Long.gcode",
         "prepared_for": {"printer_id": "sv", "brand": "Sovol", "model": "SV08 Max"}}
    asked = []

    async def fit(pid, need_mm_per_tool):
        asked.append((pid, need_mm_per_tool))
        return {"verdict": "wont_fit", "headline": "The reel on SV08 Max has about 20 m left; this needs 90 m."}

    async def no_bias(pid):
        return None
    doc = {"entries": [{"id": "a"}]}
    await queue_plan.build(doc, queues=queues, entries=[e], printers=[SV], printer_cfg={}, path_of=lambda x: p,
                           bias_of=no_bias, filament_fit=fit, now=NOW)
    plan = doc["entries"][0]["plan"]
    assert asked == [("sv", [90000.0])], "the reel check is asked with the file's own length"
    assert plan["filament"]["verdict"] == "wont_fit"
    assert "20 m left" in " ".join(plan["warnings"])
