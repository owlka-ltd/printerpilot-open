"""The /v1/prints/* routes end to end through the real app: asking, answering, photos and the diagnosis.

Every control is on the phone, so each of these must work with nothing but HTTP and a bearer token.
"""
from __future__ import annotations

import json
import time

import pytest
from aiohttp.test_utils import TestClient, TestServer

from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.executor import Executor
from printerpilot_hub.howwasit import AskStore
from printerpilot_hub.llm.config import LLMStore
from printerpilot_hub.manager import Manager
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import Context, build_app

from ask_helpers import SeqProvider
from fakes import FakeDriver, ManagedFake


@pytest.fixture
async def hub(isolated_dirs):
    tmp = isolated_dirs
    rec = RecordingStore(min_free_bytes=1)
    mgr = Manager(MemoryStore(), store=rec, driver_factory=lambda fam: ManagedFake)
    mgr.entries["sv08-max"] = {"id": "sv08-max", "name": "SV08 Max", "colour": "#fff", "family": "moonraker",
                               "host": "fake.local", "brand": "Sovol", "model": "SV08 Max",
                               "shape": "corexy_enclosed"}
    mgr.drivers["sv08-max"] = FakeDriver("sv08-max", "standby")
    mgr.connected.add("sv08-max")
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()),
                  cameras=CameraHub(mgr.driver_for_camera), store=rec, tokens=TokenStore(), started=time.time(),
                  asks=AskStore(tmp / "howwasit.sqlite"))
    provider = SeqProvider(text=json.dumps({"causes": [], "cannot_tell": "I cannot tell from this.",
                                            "next_step": "Send a photo of a corner."}))
    ctx.llm = LLMStore(keys=MemoryStore(), provider_factory=lambda **kw: provider)
    ctx.llm.put("fake", {"kind": "openai_compatible", "base_url": "http://localhost:1/v1", "model": "m",
                         "default": True})
    token = ctx.tokens.create("test")
    client = TestClient(TestServer(build_app(ctx)))
    await client.start_server()
    client.h = {"Authorization": f"Bearer {token}"}
    client.ctx, client.provider = ctx, provider
    yield client
    await ctx.cameras.close()
    await client.close()
    rec.close()
    ctx.asks.close()


def a_print(hub, aid="01AAA", outcome="success"):
    """A real ledger attempt plus the ask that the end of a print would have opened."""
    key = hub.ctx.ledger.start_attempt("sv08-max", family="moonraker", brand="Sovol", model="SV08 Max",
                                       nozzle_diameter=0.4)
    hub.ctx.ledger.finish_attempt(key, outcome)
    attempt = hub.ctx.ledger.attempt(key)
    return hub.ctx.asks.open_ask(attempt, "SV08 Max")


ROUTES = [("GET", "/v1/prints/asks"), ("GET", "/v1/prints/ratings"), ("GET", "/v1/prints/k/ask"),
          ("POST", "/v1/prints/k/answer"), ("POST", "/v1/prints/k/photos"), ("POST", "/v1/prints/k/diagnose")]


@pytest.mark.parametrize("method,path", ROUTES)
async def test_every_route_requires_the_bearer_token(hub, method, path):
    r = await hub.request(method, path)
    assert r.status == 401


# ------------------------------------------------------------------------------------------------ asking
async def test_the_waiting_asks_are_listed_so_a_question_is_never_lost(hub):
    a_print(hub)
    r = await hub.get("/v1/prints/asks", headers=hub.h)
    out = await r.json()
    assert r.status == 200 and len(out["asks"]) == 1
    assert out["asks"][0]["answered_at"] is None


async def test_one_ask_carries_the_words_and_the_buttons_the_phone_shows(hub):
    ask = a_print(hub)
    r = await hub.get(f"/v1/prints/{ask['print_key']}/ask", headers=hub.h)
    out = await r.json()
    assert r.status == 200 and out["title"] == "How did it come out?"
    assert [o["id"] for o in out["options"]] == ["great", "ok", "poor", "failed"]
    assert "SV08 Max" not in out["title"], "a finished print is asked about plainly"


async def test_a_print_the_printer_stopped_is_offered_help_by_name(hub):
    ask = a_print(hub, outcome="failed")
    out = await (await hub.get(f"/v1/prints/{ask['print_key']}/ask", headers=hub.h)).json()
    assert out["title"] == "SV08 Max stopped this print."
    assert [o["id"] for o in out["options"]] == ["failed", "dismissed"]


async def test_an_unknown_print_is_a_404_not_an_invented_ask(hub):
    assert (await hub.get("/v1/prints/hub:nope/ask", headers=hub.h)).status == 404


# ------------------------------------------------------------------------------------------------ answering
async def test_answering_records_it_and_takes_it_out_of_the_waiting_list(hub):
    ask = a_print(hub)
    r = await hub.post(f"/v1/prints/{ask['print_key']}/answer", headers=hub.h, json={"rating": "poor"})
    out = await r.json()
    assert r.status == 200 and out["rating"] == "poor" and out["wants_help"] is True
    assert out["photo_promise"], "a print that went badly is told where a photo would go"
    assert (await (await hub.get("/v1/prints/asks", headers=hub.h)).json())["asks"] == []


async def test_a_good_print_is_not_asked_for_a_photo(hub):
    ask = a_print(hub)
    out = await (await hub.post(f"/v1/prints/{ask['print_key']}/answer", headers=hub.h,
                                json={"rating": "great"})).json()
    assert out["wants_help"] is False and out["photo_promise"] is None


async def test_dismissing_is_accepted_as_an_answer(hub):
    ask = a_print(hub)
    r = await hub.post(f"/v1/prints/{ask['print_key']}/answer", headers=hub.h, json={"rating": "dismissed"})
    assert r.status == 200 and (await r.json())["answered_at"]


async def test_a_rating_outside_the_vocabulary_is_refused_with_the_list(hub):
    ask = a_print(hub)
    r = await hub.post(f"/v1/prints/{ask['print_key']}/answer", headers=hub.h, json={"rating": "awful"})
    assert r.status == 422 and "great" in (await r.json())["fix"]


async def test_the_ratings_add_up_per_printer(hub):
    for rating in ("great", "poor"):
        ask = a_print(hub)
        await hub.post(f"/v1/prints/{ask['print_key']}/answer", headers=hub.h, json={"rating": rating})
    out = await (await hub.get("/v1/prints/ratings", headers=hub.h)).json()
    assert out["printers"]["sv08-max"]["counts"] == {"great": 1, "poor": 1}


# ------------------------------------------------------------------------------------------------ photos
async def test_a_photo_is_stored_and_the_customer_is_told_where_it_goes(hub):
    ask = a_print(hub)
    form = {"file": ("x.jpg", b"\xff\xd8jpegbytes", "image/jpeg")}
    data = _multipart(form)
    r = await hub.post(f"/v1/prints/{ask['print_key']}/photos", headers=hub.h, data=data)
    out = await r.json()
    assert r.status == 201 and out["photo_count"] == 1 and out["added"] == 1
    assert "stay on this Mac" in out["photo_promise"]
    assert "send them to the AI you set up" in out["photo_promise"], "if it leaves the Mac, say so"
    assert "nothing is sent until you ask" in out["photo_promise"]


async def test_several_photos_can_be_sent_at_once(hub):
    ask = a_print(hub)
    data = _multipart({"file": ("a.jpg", b"aaa", "image/jpeg")}, {"file": ("b.jpg", b"bbb", "image/jpeg")})
    out = await (await hub.post(f"/v1/prints/{ask['print_key']}/photos", headers=hub.h, data=data)).json()
    assert out["added"] == 2 and out["photo_count"] == 2


async def test_a_request_with_no_photo_in_it_says_so(hub):
    ask = a_print(hub)
    r = await hub.post(f"/v1/prints/{ask['print_key']}/photos", headers=hub.h,
                       data=_multipart({"notfile": ("a.txt", b"x", "text/plain")}))
    assert r.status == 422


async def test_a_photo_for_a_print_nobody_was_asked_about_is_refused(hub):
    r = await hub.post("/v1/prints/hub:nope/photos", headers=hub.h,
                       data=_multipart({"file": ("a.jpg", b"x", "image/jpeg")}))
    assert r.status == 404


async def test_a_photo_is_written_inside_the_photos_folder_even_for_an_odd_key(hub, isolated_dirs):
    """A print key comes from a PRINTER. It is hashed into the path, so it cannot steer a write out of the folder."""
    from printerpilot_hub import howwasit, paths
    d = howwasit.photo_dir("moonraker:../../escape")
    assert paths.print_photos_dir() in d.parents or d.parent == paths.print_photos_dir()
    assert ".." not in str(d)


# ------------------------------------------------------------------------------------------------ the diagnosis
async def test_the_diagnosis_runs_with_no_photo_at_all(hub):
    """A photo is never required: it must answer from the file and the machine alone, and say which it had."""
    ask = a_print(hub)
    await hub.post(f"/v1/prints/{ask['print_key']}/answer", headers=hub.h, json={"rating": "poor"})
    r = await hub.post(f"/v1/prints/{ask['print_key']}/diagnose", headers=hub.h, json={})
    out = await r.json()
    assert r.status == 200
    assert out["evidence"]["looked_at"], "it must say what it looked at"
    assert any(m["source"] == "photo" for m in out["evidence"]["could_not_see"])
    assert out["next_step"] == "Send a photo of a corner."


async def test_a_printer_that_cannot_share_its_config_is_named_not_guessed_at(hub):
    """A Bambu has no printer.cfg and the fake driver raises Unsupported, exactly as it does. That must be reported
    as a source it could not see, never a 500 and never a silent omission."""
    ask = a_print(hub)
    out = await (await hub.post(f"/v1/prints/{ask['print_key']}/diagnose", headers=hub.h, json={})).json()
    gone = out["evidence"]["could_not_see"]
    cfg = [m for m in gone if "printer.cfg" in m["what"]]
    assert cfg, f"printer.cfg must be named as unread; got {[m['what'] for m in gone]}"
    assert "could not be read from the printer" in cfg[0]["why"]
    assert [m for m in gone if m["source"] == "macros"], "the macros must be named as unread too"
    assert "the printer's own configuration" not in out["evidence"]["looked_at"], \
        "a source that could not be read must not be claimed as looked at"


async def test_the_customers_own_question_reaches_the_diagnosis(hub):
    ask = a_print(hub)
    await hub.post(f"/v1/prints/{ask['print_key']}/diagnose", headers=hub.h,
                   json={"question": "is my bed warped?"})
    assert "is my bed warped?" in json.loads(hub.provider.calls[-1][1])["question"]


async def test_a_diagnosis_for_an_unknown_print_is_a_404(hub):
    assert (await hub.post("/v1/prints/hub:nope/diagnose", headers=hub.h, json={})).status == 404


async def test_with_no_ai_set_up_the_hub_says_so_in_its_own_words(hub):
    from printerpilot_hub import paths
    paths.llm_config_path().unlink(missing_ok=True)      # the fixture's provider is written to this file
    hub.ctx.llm = LLMStore(keys=MemoryStore())
    assert hub.ctx.llm.configured_count() == 0
    ask = a_print(hub)
    r = await hub.post(f"/v1/prints/{ask['print_key']}/diagnose", headers=hub.h, json={})
    assert r.status == 422 and "No AI is set up" in (await r.json())["reason"]


async def test_the_health_route_reports_what_is_waiting_to_be_answered(hub):
    a_print(hub)
    out = await (await hub.get("/v1/health", headers=hub.h)).json()
    assert out["asks"] == {"asked": 1, "answered": 0, "pending": 1, "failed_writes": 0}


# ------------------------------------------------------------------------------------------------ helpers
def _multipart(*parts):
    from aiohttp import FormData
    d = FormData()
    for p in parts:
        for name, (filename, body, ctype) in p.items():
            d.add_field(name, body, filename=filename, content_type=ctype)
    return d


# ------------------------------------------------------------------------------------------------ the phone's list
def many_prints(hub, n, file_prefix="part"):
    """n real asks, each its own ledger attempt with its own printer job id and file, asked at distinct times."""
    keys = []
    for i in range(n):
        aid = hub.ctx.ledger.start_attempt("sv08-max", family="moonraker", brand="Sovol", model="SV08 Max",
                                           nozzle_diameter=0.4)
        hub.ctx.ledger.note_print(aid, printer_job_id=f"{i:06X}", printer_file=f"{file_prefix}{i}.gcode")
        hub.ctx.ledger.finish_attempt(aid, "success")
        ask = hub.ctx.asks.open_ask(hub.ctx.ledger.attempt(aid), "SV08 Max")
        keys.append(ask["print_key"])
    return keys


async def test_the_list_can_be_read_newest_first_without_losing_the_newest_to_the_cap(hub):
    """72 waiting on the user's Mac and the default read returned the OLDEST 50: the 22 newest, which are the ones he can still
    remember, were exactly what it cut, and no client-side sort can bring back rows that were never sent."""
    keys = many_prints(hub, 6)
    old = await (await hub.get("/v1/prints/asks?limit=4", headers=hub.h)).json()
    assert [a["print_key"] for a in old["asks"]] == keys[:4], "the default stays oldest first, for older phones"
    new = await (await hub.get("/v1/prints/asks?order=newest&limit=4", headers=hub.h)).json()
    assert [a["print_key"] for a in new["asks"]] == list(reversed(keys))[:4]
    assert new["total"] == 6, "the phone says how many are waiting, not how many it was sent"


async def test_each_row_names_the_printer_and_the_file_so_the_list_is_readable(hub):
    keys = many_prints(hub, 1, file_prefix="benchy")
    row = (await (await hub.get("/v1/prints/asks?order=newest", headers=hub.h)).json())["asks"][0]
    assert row["print_key"] == keys[0]
    assert row["printer_name"] == "SV08 Max" and row["file"] == "benchy0.gcode"
    assert row["title"] == "How did it come out?"


async def test_a_bad_order_or_limit_is_refused_in_words(hub):
    assert (await hub.get("/v1/prints/asks?order=sideways", headers=hub.h)).status == 400
    assert (await hub.get("/v1/prints/asks?limit=lots", headers=hub.h)).status == 400


async def test_dismissing_closes_the_ask_and_keeps_the_print_record(hub):
    key = many_prints(hub, 1)[0]
    aid = hub.ctx.asks.get(key)["attempts"][0]
    r = await hub.post(f"/v1/prints/{key}/answer", json={"rating": "dismissed"}, headers=hub.h)
    assert r.status == 200
    assert (await (await hub.get("/v1/prints/asks", headers=hub.h)).json())["total"] == 0
    assert hub.ctx.ledger.attempt(aid) is not None, "dismissing an ask never deletes the print record"
    assert hub.ctx.asks.get(key)["rating"] == "dismissed"


async def test_the_list_and_an_answer_reach_the_hub_over_the_relay_door_with_a_colon_in_the_key(hub):
    """The phone's relay client sends these same paths through the tunnel when he is away from home, and a print key
    carries a colon (`moonraker:000000`). Pins that the relay door serves the list with the new query and takes the
    answer for that key, rather than the PR's "relay not proved" staying an unknown."""
    from printerpilot_hub.tunnel import call_route
    keys = many_prints(hub, 2)
    assert ":" in keys[0]
    status, body = await call_route(hub.server.app, "phone-routing-key", "GET", "/v1/prints/asks",
                                    {"order": "newest", "limit": "1"}, None)
    assert status == 200 and body["total"] == 2 and [a["print_key"] for a in body["asks"]] == [keys[1]]
    status, body = await call_route(hub.server.app, "phone-routing-key", "POST", f"/v1/prints/{keys[1]}/answer", None,
                                    {"rating": "great"})
    assert status == 200 and body["rating"] == "great"
    assert hub.ctx.asks.pending_count() == 1
