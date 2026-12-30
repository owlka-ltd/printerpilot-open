"""GET /v1/ledger/attempts/{id}/settings and POST /v1/prints/asks/dismiss-older. Each docstring names the
MUTATION that must turn it red."""
from datetime import datetime, timedelta, timezone

import pytest

from test_howwasit_routes import hub, a_print  # noqa: F401  (the real-app fixture and helper)

SET = {"layer_height": "0.2", "wall_loops": "2", "sparse_infill_density": "15%"}


def attempt_with(hub, settings=None, **kw):
    return hub.ctx.ledger.start_attempt("sv08-max", family="moonraker", brand="Sovol", model="SV08 Max",
                                        settings=settings, **kw)


async def test_the_settings_a_print_was_sliced_with_are_served(hub):
    """MUTANT: delete the `r.add_get(.../settings)` registration (404 from the router, no `settings` key)."""
    aid = attempt_with(hub, SET)
    r = await hub.get(f"/v1/ledger/attempts/{aid}/settings", headers=hub.h)
    body = await r.json()
    assert r.status == 200 and body == {"attempt_id": aid, "settings": SET, "count": 3}


@pytest.mark.parametrize("status,words", [("unsupported", "does not let"), ("ambiguous", "guess"),
                                          ("unreachable", "could not be reached"), ("no_block", "carries no slicer")])
async def test_a_print_without_settings_says_why_in_words(hub, status, words):
    """MUTANT: answer a generic sentence regardless of `settings_status`."""
    aid = attempt_with(hub, settings_status=status)
    r = await hub.get(f"/v1/ledger/attempts/{aid}/settings", headers=hub.h)
    body = await r.json()
    assert r.status == 404 and words in body["reason"] and body["settings_status"] == status


async def test_settings_of_an_unknown_attempt_is_a_404_and_needs_the_token(hub):
    assert (await hub.get("/v1/ledger/attempts/nope/settings", headers=hub.h)).status == 404
    assert (await hub.get("/v1/ledger/attempts/nope/settings")).status == 401


def make_old(hub, key, days):
    old = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    db = hub.ctx.asks._conn()
    with db:
        db.execute("UPDATE asked SET asked_at=? WHERE print_key=?", (old, key))


async def test_dismiss_older_clears_only_asks_past_the_cutoff_and_touches_no_print(hub):
    """MUTANT: drop the `asked_at<?` condition (everything is dismissed) or flip it to `>`."""
    old = a_print(hub)["print_key"]
    fresh = a_print(hub)["print_key"]
    make_old(hub, old, 10)
    r = await hub.post("/v1/prints/asks/dismiss-older", headers=hub.h, json={"older_than_days": 7})
    assert r.status == 200 and await r.json() == {"dismissed": 1, "remaining": 1}
    row = hub.ctx.asks.get(old)
    assert row["rating"] == "dismissed" and row["answered_at"]
    assert hub.ctx.asks.get(fresh)["rating"] is None
    assert hub.ctx.ledger.attempts()                      # the print records are untouched
    again = await (await hub.post("/v1/prints/asks/dismiss-older", headers=hub.h, json={"older_than_days": 7})).json()
    assert again == {"dismissed": 0, "remaining": 1}


@pytest.mark.parametrize("body", [{}, {"older_than_days": 0}, {"older_than_days": 366}, {"older_than_days": "7"},
                                  {"older_than_days": True}, [7]])
async def test_dismiss_older_validates_the_number_of_days(hub, body):
    """MUTANT: remove the 1..365 check."""
    r = await hub.post("/v1/prints/asks/dismiss-older", headers=hub.h, json=body)
    assert r.status == 422


async def test_dismiss_older_needs_the_token(hub):
    assert (await hub.post("/v1/prints/asks/dismiss-older", json={"older_than_days": 7})).status == 401


async def test_pending_asks_carry_a_display_name(hub):
    """MUTANT: delete `display_name` from `asks_pending`."""
    key = hub.ctx.ledger.start_attempt("sv08-max", family="moonraker", brand="Sovol", model="SV08 Max")
    hub.ctx.ledger.note_print(key, printer_file="0.2mm layer, 2 walls, 15% infill.3mf")
    hub.ctx.ledger.finish_attempt(key, "success")
    hub.ctx.asks.open_ask(hub.ctx.ledger.attempt(key), "SV08 Max")
    [row] = (await (await hub.get("/v1/prints/asks", headers=hub.h)).json())["asks"]
    assert row["display_name"] == "Unnamed model" and row["display_detail"] == "0.2mm layer, 2 walls, 15% infill"


async def test_an_ask_identifies_its_print(hub):
    """print_id, name, times and the end photo come from the recorder via the attempt's recording id; a print without
    frames has no end_photo_url. MUTANT: drop `_ask_print_identity` from `asks_pending`."""
    from test_print_picture import jpeg
    st = hub.ctx.store
    t0 = datetime(2026, 10, 18, 12, 0, tzinfo=timezone.utc)
    out = {}
    for label, frames in (("with", 2), ("without", 0)):
        start = t0 + timedelta(hours=5 if frames else 0)
        jid = st.start_job("sv08-max", "cam", "0.2mm layer, 2 walls, 15% infill.3mf", start)
        for i in range(frames):
            st.write_frame(jid, "sv08-max", start + timedelta(minutes=i), i, "printing", jpeg((9, 9, 9)))
        st.end_job(jid, "complete", start + timedelta(hours=1))
        st.note_title_try(jid, "Twisty Narwhal", True)
        key = hub.ctx.ledger.start_attempt("sv08-max", family="moonraker", brand="Sovol", model="SV08 Max")
        hub.ctx.ledger.note_print(key, printer_file="0.2mm layer, 2 walls, 15% infill.3mf")
        hub.ctx.ledger.finish_attempt(key, "success", recording_id=jid)
        hub.ctx.asks.open_ask(hub.ctx.ledger.attempt(key), "SV08 Max")
        out[label] = jid
    rows = {r["print_id"]: r for r in (await (await hub.get("/v1/prints/asks", headers=hub.h)).json())["asks"]}
    w, wo = rows[out["with"]], rows[out["without"]]
    assert w["display_name"] == "Twisty Narwhal" and w["duration_s"] == 3600 and w["ended_at"] and w["started_at"]
    assert w["end_photo_url"].startswith(f"/v1/recordings/{out['with']}/frame/")
    assert "end_photo_url" not in wo and wo["print_id"] == out["without"]
